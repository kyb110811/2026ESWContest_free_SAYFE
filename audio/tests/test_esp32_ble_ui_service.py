import json
import tempfile
import threading
import unittest
from pathlib import Path

from src.sensors.esp32_ble_auto_client import GasTelemetry
from src.sensors.esp32_ble_ui_service import Esp32BleUiService, GasUiStatus


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value


class GasUiStatusTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.status = GasUiStatus(
            rx_timeout_sec=3.0,
            mono=self.clock,
            wall=lambda: "WALL",
        )

    def reading(self, mq=284, status="NORMAL", motor=0):
        return GasTelemetry(status, mq, motor, "raw", "RX_TIME")

    def test_connection_without_data_is_not_normal(self):
        self.status.on_link_state("CONNECTED", {"at": "T1"})
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["watchdog_status"], "WAITING_FIRST_DATA")
        self.assertTrue(snapshot["ble_connected"])
        self.assertEqual(snapshot["gas_state"], "UNKNOWN")

    def test_received_fields_are_published_without_danger_decision(self):
        self.status.on_link_state("CONNECTED", {"at": "T1"})
        self.status.on_telemetry(self.reading(mq=286, status="NORMAL", motor=0))
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["watchdog_status"], "NORMAL")
        self.assertEqual(snapshot["esp_status"], "NORMAL")
        self.assertEqual(snapshot["mq"], 286)
        self.assertEqual(snapshot["motor"], 0)
        self.assertEqual(snapshot["gas_state"], "UNKNOWN")
        self.assertIsNone(snapshot["threshold"])
        self.assertFalse(snapshot["danger_evaluation_enabled"])
        self.assertFalse(snapshot["write_operations_enabled"])

    def test_disconnect_never_keeps_normal(self):
        self.status.on_telemetry(self.reading())
        self.status.on_link_state("DISCONNECTED", {"at": "T2"})
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["watchdog_status"], "DISCONNECTED")
        self.assertFalse(snapshot["ble_connected"])
        self.assertEqual(snapshot["esp_status"], "NORMAL")

    def test_reconnect_requires_new_payload_before_normal(self):
        self.status.on_telemetry(self.reading())
        self.status.on_link_state("DISCONNECTED", {"at": "T2"})
        self.status.on_link_state("CONNECTED", {"at": "T3"})
        self.assertEqual(self.status.snapshot()["watchdog_status"], "DISCONNECTED")
        self.status.on_telemetry(self.reading(mq=290))
        self.assertEqual(self.status.snapshot()["watchdog_status"], "NORMAL")

    def test_silent_connected_link_becomes_rx_timeout(self):
        self.status.on_telemetry(self.reading())
        self.clock.value += 3.1
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["watchdog_status"], "RX_TIMEOUT")
        self.assertTrue(snapshot["ble_connected"])

    def test_notify_interval_statistics_support_timeout_calibration(self):
        self.status.on_telemetry(self.reading(mq=280))
        self.clock.value += 1.0
        self.status.on_telemetry(self.reading(mq=281))
        self.clock.value += 1.2
        self.status.on_telemetry(self.reading(mq=282))
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["notify_interval_sample_count"], 2)
        self.assertEqual(snapshot["notify_interval_mean_sec"], 1.1)
        self.assertEqual(snapshot["notify_interval_p95_sec"], 1.2)
        self.assertEqual(snapshot["notify_interval_max_sec"], 1.2)
        self.assertEqual(snapshot["timeout_to_mean_ratio"], 2.73)

    def test_error_is_not_normal(self):
        self.status.on_link_state(
            "ERROR",
            {"at": "T2", "stage": "scan", "type": "BleakError", "message": "x"},
        )
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["watchdog_status"], "ERROR")
        self.assertIn("scan: BleakError: x", snapshot["last_error"])


class GasUiPublisherTests(unittest.TestCase):
    def test_concurrent_callback_and_watchdog_publishes_are_atomic(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "gas_status.json"
            service = Esp32BleUiService(status_path=path, log_path=None)
            service.status.on_telemetry(
                GasTelemetry("NORMAL", 284, 0, "raw", "2026-10-31T15:00:00+09:00")
            )
            threads = [
                threading.Thread(
                    target=lambda: [service.publish_status() for _ in range(20)]
                )
                for _ in range(4)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["mq"], 284)
            self.assertEqual(payload["esp_status"], "NORMAL")
            self.assertEqual(
                [item for item in path.parent.iterdir() if item.name.endswith(".tmp")],
                [],
            )


if __name__ == "__main__":
    unittest.main()
