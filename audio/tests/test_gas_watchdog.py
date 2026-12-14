import json
import os
import tempfile
import unittest
from pathlib import Path

from src.sensors.esp32_ble_receiver import (
    Esp32BleGasReceiver,
    GasLinkMonitor,
    write_status_atomic,
)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def make_monitor(timeout=None):
    clock = FakeClock()
    return GasLinkMonitor(1000, timeout, mono=clock, wall=lambda: "T"), clock


class LinkMonitorTests(unittest.TestCase):
    def test_waiting_first_data_even_after_connect(self):
        m, _ = make_monitor(3.0)
        self.assertEqual(m.snapshot()["watchdog_status"], "WAITING_FIRST_DATA")
        m.on_connected()  # connection alone is not a valid reading
        snap = m.snapshot()
        self.assertEqual(snap["watchdog_status"], "WAITING_FIRST_DATA")
        self.assertEqual(snap["gas_state"], "UNKNOWN")
        self.assertIsNone(snap["last_valid_rx_at"])

    def test_periodic_rx_is_normal(self):
        m, clock = make_monitor(3.0)
        m.on_connected()
        for _ in range(5):
            m.on_valid_mq(300)
            clock.now += 1.0
        snap = m.snapshot()
        self.assertEqual(snap["watchdog_status"], "NORMAL")
        self.assertEqual(snap["gas_state"], "SAFE")
        self.assertEqual(snap["seconds_since_valid_rx"], 1.0)

    def test_rx_timeout_keeps_gas_unknown_not_safe(self):
        m, clock = make_monitor(3.0)
        m.on_connected()
        m.on_valid_mq(300)
        clock.now += 3.5
        snap = m.snapshot()
        self.assertEqual(snap["watchdog_status"], "RX_TIMEOUT")
        self.assertEqual(snap["gas_state"], "UNKNOWN")

    def test_timeout_disabled_never_reports_rx_timeout(self):
        m, clock = make_monitor(None)
        m.on_connected()
        m.on_valid_mq(300)
        clock.now += 9999
        self.assertEqual(m.snapshot()["watchdog_status"], "NORMAL")

    def test_danger_is_preserved_through_comm_fault(self):
        m, clock = make_monitor(3.0)
        m.on_connected()
        m.on_valid_mq(1500)
        clock.now += 10
        snap = m.snapshot()
        self.assertEqual(snap["watchdog_status"], "RX_TIMEOUT")
        self.assertEqual(snap["gas_state"], "DANGER")

    def test_disconnect_and_recovery_needs_new_valid_mq(self):
        m, _ = make_monitor(3.0)
        m.on_connected()
        m.on_valid_mq(300)
        m.on_disconnected()
        self.assertEqual(m.snapshot()["watchdog_status"], "DISCONNECTED")
        m.on_connected()  # reconnect only
        snap = m.snapshot()
        self.assertEqual(snap["watchdog_status"], "DISCONNECTED")
        self.assertEqual(snap["gas_state"], "UNKNOWN")
        m.on_valid_mq(310)
        self.assertEqual(m.snapshot()["watchdog_status"], "NORMAL")

    def test_invalid_message_is_error_and_not_a_valid_rx(self):
        m, _ = make_monitor(3.0)
        m.on_connected()
        m.on_invalid()
        snap = m.snapshot()
        self.assertEqual(snap["watchdog_status"], "ERROR")
        self.assertIsNone(snap["last_valid_rx_at"])
        self.assertEqual(snap["invalid_count"], 1)
        m.on_valid_mq(100)
        self.assertEqual(m.snapshot()["watchdog_status"], "NORMAL")

    def test_stopped(self):
        m, _ = make_monitor(3.0)
        m.on_connected()
        m.on_valid_mq(100)
        m.on_stopped()
        self.assertEqual(m.snapshot()["watchdog_status"], "STOPPED")


class ReceiverIntegrationTests(unittest.TestCase):
    def test_existing_gas_danger_latch_still_fires_once(self):
        calls = []
        r = Esp32BleGasReceiver(calls.append, status_path=None)
        for payload in (b"STATUS=OK,MQ=900", b"STATUS=OK,MQ=1100",
                        b"STATUS=OK,MQ=1200", b"garbage", b"STATUS=OK,MQ=900",
                        b"STATUS=OK,MQ=1300"):
            r.handle_message(payload)
        self.assertEqual(calls, [1100, 1300])
        self.assertEqual(r.monitor.snapshot()["invalid_count"], 1)

    def test_status_file_atomic_and_stop_publishes_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gas_status.json"
            r = Esp32BleGasReceiver(lambda mq: None, status_path=path)
            r.monitor.on_connected()
            r.handle_message(b"STATUS=OK,MQ=500")
            r.publish_status()
            data = json.loads(path.read_text())
            self.assertEqual(data["watchdog_status"], "NORMAL")
            self.assertEqual(data["pid"], os.getpid())
            for key in ("last_valid_rx_at", "published_at", "seconds_since_valid_rx",
                        "ble_connected", "last_error"):
                self.assertIn(key, data)
            self.assertEqual([p.name for p in Path(tmp).iterdir() if p.name.endswith(".tmp")], [])
            r.stop()
            self.assertEqual(json.loads(path.read_text())["watchdog_status"], "STOPPED")

    def test_write_failure_does_not_raise(self):
        r = Esp32BleGasReceiver(lambda mq: None, status_path="/proc/nope/x.json")
        r.publish_status()


if __name__ == "__main__":
    unittest.main()
