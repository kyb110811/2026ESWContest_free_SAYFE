import copy
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from src.sensors.esp32_ble_receiver import DEFAULT_THRESHOLD
from src.sensors.esp32_ble_ui_service import GasUiStatus
from src.sensors.esp32_ble_auto_client import GasTelemetry
from src.sensors import gas_status_fast_path as gsf

T0 = datetime(2026, 11, 3, 9, 0, 0, tzinfo=timezone(timedelta(hours=9)))


def iso(offset=0.0):
    return (T0 + timedelta(seconds=offset)).isoformat(timespec="milliseconds")


def payload(mq=1200, count=5, rx_at=0.0, published=0.1, since=0.1, **over):
    data = {
        "watchdog_status": "NORMAL", "ble_connected": True, "mq": mq,
        "valid_count": count, "last_valid_rx_at": iso(rx_at),
        "published_at": iso(published), "seconds_since_valid_rx": since,
        "rx_timeout_sec": 3.0, "pid": 42, "gas_state": "UNKNOWN",
        "threshold": None, "danger_evaluation_enabled": False,
    }
    data.update(over)
    return data


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.fire = Mock()
        self.now = [T0.timestamp() + 0.2]
        self.bridge = gsf.GasStatusFastPathBridge(
            "/unused.json", self.fire, wall=lambda: self.now[0])

    def test_uses_existing_threshold_constant(self):
        self.assertEqual(self.bridge._latch.threshold, DEFAULT_THRESHOLD)

    def test_fresh_reading_above_threshold_fires_once(self):
        self.assertEqual(self.bridge.evaluate(payload(1001)), "used")
        self.fire.assert_called_once_with(1001)

    def test_threshold_is_exclusive_like_existing_latch(self):
        self.bridge.evaluate(payload(DEFAULT_THRESHOLD))
        self.fire.assert_not_called()

    def test_sustained_danger_does_not_repeat(self):
        for i in range(5):
            self.now[0] = T0.timestamp() + 0.2 + i
            self.bridge.evaluate(payload(1500, count=5 + i, rx_at=i, published=i + 0.1, since=0.1))
        self.assertEqual(self.fire.call_count, 1)

    def test_same_reading_is_not_processed_twice(self):
        self.bridge.evaluate(payload(900))
        self.assertEqual(self.bridge.evaluate(payload(900)), "no_new_reading")

    def test_rearm_after_safe_reading_then_fire_again(self):
        self.bridge.evaluate(payload(1500, count=1))
        self.bridge.evaluate(payload(500, count=2, rx_at=0.2))
        self.bridge.evaluate(payload(1500, count=3, rx_at=0.2))
        self.assertEqual(self.fire.call_count, 2)

    def test_invalid_states_never_fire_or_rearm(self):
        base = payload(1500)
        cases = {
            "link": {"watchdog_status": "RX_TIMEOUT"},
            "disc": {"watchdog_status": "DISCONNECTED"},
            "err": {"watchdog_status": "ERROR"},
            "unknown_first": {"watchdog_status": "WAITING_FIRST_DATA"},
            "notconn": {"ble_connected": False},
            "nomq": {"mq": None},
            "strmq": {"mq": "1500"},
            "boolmq": {"mq": True},
            "nocount": {"valid_count": 0},
            "notimeout": {"rx_timeout_sec": None},
            "badtime": {"last_valid_rx_at": "garbage"},
            "nonfinite": {"seconds_since_valid_rx": float("nan")},
        }
        for name, over in cases.items():
            with self.subTest(name):
                self.bridge.evaluate({**base, **over})
        self.assertEqual(self.bridge.evaluate(None), "invalid_payload")
        self.assertEqual(self.bridge.evaluate("x"), "invalid_payload")
        self.fire.assert_not_called()

    def test_stale_published_or_old_mq_is_ignored(self):
        self.now[0] = T0.timestamp() + 10
        self.assertEqual(self.bridge.evaluate(payload(1500)), "status_stale")
        self.now[0] = T0.timestamp() + 0.2
        self.assertEqual(
            self.bridge.evaluate(payload(1500, rx_at=-5.0, since=5.0)), "mq_stale")
        self.fire.assert_not_called()

    def test_publish_fresh_but_last_mq_old_is_ignored(self):
        # watchdog still says NORMAL but the writer's own age exceeds the limit
        self.assertEqual(
            self.bridge.evaluate(payload(1500, since=9.0)), "mq_stale")
        self.fire.assert_not_called()

    def test_high_value_left_over_in_stale_file_does_not_rearm_or_fire(self):
        self.bridge.evaluate(payload(1500, count=1))
        self.now[0] += 60
        self.bridge.evaluate(payload(100, count=2))   # stale 'safe' must not re-arm
        self.assertEqual(self.bridge._latch._armed, False)
        self.now[0] = T0.timestamp() + 60.2
        self.bridge.evaluate(payload(1500, count=3, rx_at=60, published=60.1))
        self.assertEqual(self.fire.call_count, 1)

    def test_reconnect_needs_new_valid_mq(self):
        # after a reconnect the UI reports DISCONNECTED until a new MQ arrives
        self.assertEqual(
            self.bridge.evaluate(payload(1500, watchdog_status="DISCONNECTED")),
            "link_not_normal")
        self.fire.assert_not_called()

    def test_real_ui_snapshot_shape_is_accepted(self):
        mono = [100.0]
        status = GasUiStatus(mono=lambda: mono[0], wall=lambda: iso(0.1))
        status.on_link_state("CONNECTED", {"at": iso(0.0)})
        status.on_telemetry(GasTelemetry("OK", 1234, 0, "STATUS=OK,MQ=1234,MOTOR=0", iso(0.0)))
        snap = json.loads(json.dumps(status.snapshot()))
        self.assertEqual(snap["gas_state"], "UNKNOWN")
        self.assertEqual(self.bridge.evaluate(snap), "used")
        self.fire.assert_called_once_with(1234)

    def test_real_ui_snapshot_after_link_loss_is_ignored(self):
        status = GasUiStatus(wall=lambda: iso(0.1))
        status.on_link_state("CONNECTED", {"at": iso(0.0)})
        status.on_telemetry(GasTelemetry("OK", 1234, 0, "x", iso(0.0)))
        status.on_link_state("DISCONNECTED", {"at": iso(0.1)})
        self.assertEqual(self.bridge.evaluate(status.snapshot()), "link_not_normal")
        self.fire.assert_not_called()


class FileAndStartTests(unittest.TestCase):
    def test_polling_thread_reads_file_and_survives_bad_json(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "gas_status.json"
            fire = Mock()
            bridge = gsf.GasStatusFastPathBridge(path, fire, wall=lambda: T0.timestamp() + 0.2)
            path.write_text("{not json")
            with patch.object(gsf, "POLL_SECONDS", 0.01):
                bridge.start()
                import time
                time.sleep(0.05)
                fire.assert_not_called()
                path.write_text(json.dumps(payload(2000)))
                time.sleep(0.1)
                bridge.stop()
            fire.assert_called_once_with(2000)

    def test_env_opt_out_and_default_path(self):
        with patch.dict("os.environ", {"SAYFE_GAS_FASTPATH_BRIDGE": "0"}):
            self.assertIsNone(gsf.start_gas_status_fast_path(Mock()))


if __name__ == "__main__":
    unittest.main()
