import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

from src.ui.device_health import gas_health, telemetry_health, vision_health


NOW = datetime(2026, 11, 6, 0, 0, 0, tzinfo=timezone.utc)


def stamp(age=0):
    return (NOW - timedelta(seconds=age)).isoformat()


def vision(**overrides):
    data = {
        "watchdog_status": "NORMAL", "online": True,
        "published_at": stamp(), "timestamp": stamp(0.1),
        "last_heartbeat_at": stamp(0.1), "heartbeat_age_sec": 0.1,
        "heartbeat_timeout_sec": 3.5, "camera_ok": True,
        "inference_ok": True, "pid": 71,
    }
    data.update(overrides)
    return data


def gas(**overrides):
    data = {
        "watchdog_status": "NORMAL", "published_at": stamp(), "pid": 72,
        "ble_connected": True, "seconds_since_valid_rx": 0.2,
        "last_valid_rx_at": stamp(0.2), "rx_timeout_sec": 3.0,
    }
    data.update(overrides)
    return data


class HealthTests(unittest.TestCase):
    def vision(self, data, **overrides):
        return vision_health(data, now=NOW, node_timeout_sec=3.0,
                             pid_alive=overrides.get("pid_alive", lambda pid: True))

    def gas(self, data, **overrides):
        return gas_health(data, now=NOW, node_timeout_sec=3.0,
                          pid_alive=overrides.get("pid_alive", lambda pid: True))

    def control(self, data):
        return telemetry_health(data, now=NOW, timeout_sec=3.0)

    def test_missing_and_invalid_remain_distinct_and_not_healthy(self):
        cases = ((self.vision, "WAITING_FIRST_HEARTBEAT", "ERROR"),
                 (self.gas, "NO_FILE", "INVALID_JSON"),
                 (self.control, "NO_FILE", "INVALID_JSON"))
        for fn, missing, invalid in cases:
            with self.subTest(helper=fn.__name__):
                result = fn(None)
                self.assertEqual(result["status"], missing)
                self.assertFalse(result["configured"])
                self.assertFalse(result["online"])
                for malformed in ({}, [], "NORMAL"):
                    result = fn(malformed)
                    self.assertEqual(result["status"], invalid)
                    self.assertTrue(result["configured"])
                    self.assertFalse(result["online"])

    def test_vision_fault_recovery_and_new_fault_preserve_hazard_and_history(self):
        raw = vision(watchdog_status="DEVICE_FAULT", camera_ok=False,
                     fault_component="CAMERA", fault_reason="CAM2 stale",
                     manual_reset_required=True, recovery_pending=True,
                     hazard_latched=True, control_reenable_allowed=False,
                     control_command=None, boot_id="new-boot")
        self.assertEqual(self.vision(raw)["status"], "DEVICE_FAULT")
        raw.update(watchdog_status="NORMAL", camera_ok=True,
                   detail="Vision recovered · MANUAL RESET REQUIRED")
        before = copy.deepcopy(raw)
        recovered = self.vision(raw)
        self.assertTrue(recovered["online"])
        self.assertEqual(recovered["detail"], "Heartbeat 수신 중")
        self.assertIsNone(recovered["fault_component"])
        self.assertIsNone(recovered["fault_reason"])
        self.assertTrue(recovered["recovery_history"])
        self.assertEqual(raw, before)
        self.assertEqual(recovered["data"], before)
        raw.update(camera_ok=False, inference_ok=False)
        fault = self.vision(raw)
        self.assertEqual(fault["status"], "DEVICE_FAULT")
        self.assertEqual(fault["fault_component"], "CAMERA+INFERENCE")

    def test_vision_uses_local_publication_and_monotonic_age_not_remote_clock(self):
        raw = vision(sent_at="2099-01-01T00:00:00Z", timestamp="broken",
                     last_heartbeat_at="2099-01-01T00:00:00Z")
        self.assertTrue(self.vision(raw)["online"])
        raw["published_at"] = stamp(30)
        self.assertEqual(self.vision(raw)["status"], "COMM_LOST")

    def test_vision_elapsed_publication_expires_frozen_normal_before_file_timeout(self):
        result = self.vision(vision(published_at=stamp(2.0), heartbeat_age_sec=1.6))
        self.assertEqual(result["status"], "COMM_LOST")
        self.assertAlmostEqual(result["heartbeat_age_sec"], 3.6)
        self.assertTrue(result["stale"])
        self.assertEqual(result["fault_component"], "COMMUNICATION")

    def test_vision_stale_device_fault_reports_lost_current_evidence(self):
        result = self.vision(vision(watchdog_status="DEVICE_FAULT", published_at=stamp(10)))
        self.assertEqual(result["status"], "COMM_LOST")

    def test_vision_current_device_fault_retains_authoritative_component(self):
        result = self.vision(vision(watchdog_status="DEVICE_FAULT", camera_ok=False,
                                    inference_ok=False, fault_component="INFERENCE",
                                    fault_reason="inference heartbeat stale"))
        self.assertEqual(result["fault_component"], "INFERENCE")
        self.assertEqual(result["fault_reason"], "inference heartbeat stale")

    def test_vision_missing_or_false_component_evidence_never_normal(self):
        for key in ("camera_ok", "inference_ok"):
            for bad in (False, None, 1, "true"):
                with self.subTest(key=key, bad=bad):
                    self.assertFalse(self.vision(vision(**{key: bad}))["online"])
        self.assertFalse(self.vision(vision(online=False))["online"])

    def test_vision_bad_ages_and_timeouts_never_normal(self):
        for key in ("heartbeat_age_sec", "heartbeat_timeout_sec"):
            for bad in (None, -1, True, "0", float("nan"), float("inf")):
                with self.subTest(key=key, bad=bad):
                    self.assertEqual(self.vision(vision(**{key: bad}))["status"], "ERROR")
        self.assertEqual(self.vision(vision(heartbeat_timeout_sec=0))["status"], "ERROR")

    def test_vision_waiting_has_no_false_camera_error(self):
        result = self.vision(vision(watchdog_status="WAITING_FIRST_HEARTBEAT",
                                    heartbeat_age_sec=None, camera_ok=None, inference_ok=None))
        self.assertEqual(result["status"], "WAITING_FIRST_HEARTBEAT")
        self.assertIsNone(result["heartbeat_age_sec"])

    def test_stopped_snapshot_remains_stopped(self):
        for fn, factory in ((self.vision, vision), (self.gas, gas)):
            result = fn(factory(watchdog_status="STOPPED", published_at=stamp(50)),
                        pid_alive=lambda pid: False)
            self.assertEqual(result["status"], "STOPPED")
            self.assertFalse(result["online"])

    def test_vision_dead_publisher_and_optional_legacy_pid(self):
        self.assertEqual(self.vision(vision(), pid_alive=lambda pid: False)["status"], "ERROR")
        raw = vision()
        raw.pop("pid")
        self.assertTrue(self.vision(raw, pid_alive=lambda pid: False)["online"])

    def test_malformed_pid_never_calls_probe(self):
        for fn, factory in ((self.vision, vision), (self.gas, gas)):
            for pid in (True, 1.0, "71", -1, None):
                probe = Mock(side_effect=AssertionError("invalid PID reached probe"))
                self.assertFalse(fn(factory(pid=pid), pid_alive=probe)["online"])
                probe.assert_not_called()

    def test_probe_failure_is_not_healthy(self):
        def failed_probe(pid):
            raise OSError("probe unavailable")
        self.assertEqual(self.gas(gas(), pid_alive=failed_probe)["status"], "WORKER_DEAD")
        self.assertEqual(self.vision(vision(), pid_alive=failed_probe)["status"], "ERROR")

    def test_invalid_future_or_ambiguous_publication_never_normal(self):
        for fn, factory in ((self.vision, vision), (self.gas, gas)):
            for timestamp in (None, "broken", "2026-11-06T00:00:00", stamp(-2)):
                self.assertFalse(fn(factory(published_at=timestamp))["online"])
            self.assertTrue(fn(factory(published_at=stamp(-0.001)))["online"])

    def test_gas_connect_without_new_notify_does_not_recover(self):
        for state in ("DISCONNECTED", "WAITING_FIRST_DATA", "ERROR", "RX_TIMEOUT"):
            self.assertEqual(self.gas(gas(watchdog_status=state))["status"], state)
        raw = gas(watchdog_status="NORMAL", seconds_since_valid_rx=None, last_valid_rx_at=None)
        self.assertEqual(self.gas(raw)["status"], "WAITING_FIRST_DATA")
        self.assertEqual(self.gas(gas(ble_connected=False))["status"], "DISCONNECTED")

    def test_gas_fresh_notify_recovers_without_clearing_danger_or_error_history(self):
        raw = gas(last_error="old BLE disconnect", gas_state="DANGER", mq=4000)
        before = copy.deepcopy(raw)
        result = self.gas(raw)
        self.assertEqual(result["status"], "NORMAL")
        self.assertNotIn("old BLE disconnect", result["detail"])
        self.assertEqual(result["data"], before)
        self.assertEqual(raw, before)

    def test_gas_effective_notify_age_times_out_while_publication_is_fresh(self):
        result = self.gas(gas(published_at=stamp(2), seconds_since_valid_rx=1.1))
        self.assertEqual(result["status"], "RX_TIMEOUT")
        self.assertAlmostEqual(result["seconds_since_valid_rx"], 3.1)
        self.assertTrue(result["stale"])

    def test_gas_missing_timeout_uses_existing_three_second_default(self):
        raw = gas()
        raw.pop("rx_timeout_sec")
        self.assertTrue(self.gas(raw)["online"])
        raw["seconds_since_valid_rx"] = 3.1
        self.assertEqual(self.gas(raw)["status"], "RX_TIMEOUT")

    def test_explicit_disabled_gas_timeout_preserves_receiver_policy_and_other_checks(self):
        raw = gas(rx_timeout_sec=None, seconds_since_valid_rx=9999,
                  last_valid_rx_at=stamp(9999))
        result = self.gas(raw)
        self.assertTrue(result["online"])
        self.assertFalse(result["rx_timeout_enabled"])
        self.assertIsNone(result["rx_timeout_sec"])
        self.assertIn("비활성", result["detail"])
        raw["ble_connected"] = False
        self.assertEqual(self.gas(raw)["status"], "DISCONNECTED")
        raw["ble_connected"] = True
        raw["published_at"] = stamp(10)
        self.assertEqual(self.gas(raw)["status"], "STATUS_STALE")

    def test_gas_publisher_must_be_fresh_and_alive(self):
        self.assertEqual(self.gas(gas(published_at=stamp(10)))["status"], "STATUS_STALE")
        self.assertEqual(self.gas(gas(), pid_alive=lambda pid: False)["status"], "WORKER_DEAD")
        raw = gas()
        raw.pop("pid")
        self.assertEqual(self.gas(raw)["status"], "WORKER_DEAD")

    def test_gas_invalid_notify_evidence_never_normal(self):
        for key in ("seconds_since_valid_rx", "rx_timeout_sec"):
            for bad in (-1, True, "0", float("nan"), float("inf")):
                self.assertEqual(self.gas(gas(**{key: bad}))["status"], "INVALID_JSON")
        for timestamp in ("broken", stamp(-10)):
            self.assertEqual(self.gas(gas(last_valid_rx_at=timestamp))["status"], "INVALID_JSON")

    def test_control_timeout_offline_and_recovery(self):
        raw = {"timestamp": stamp(10), "online": True, "decision": "STOP"}
        self.assertEqual(self.control(raw)["status"], "TIMEOUT")
        raw["timestamp"] = stamp()
        raw["online"] = False
        self.assertEqual(self.control(raw)["status"], "OFFLINE")
        raw["online"] = True
        result = self.control(raw)
        self.assertEqual(result["status"], "ONLINE")
        self.assertTrue(result["online"])
        self.assertEqual(result["data"]["decision"], "STOP")

    def test_control_needs_explicit_boolean_and_valid_timestamp(self):
        for raw in ({"online": True}, {"timestamp": stamp()},
                    {"timestamp": "broken", "online": True},
                    {"timestamp": stamp(-2), "online": True},
                    {"timestamp": stamp(), "online": "false"}):
            self.assertEqual(self.control(raw)["status"], "INVALID_JSON")

    def test_control_legacy_last_update_is_explicit_source_evidence(self):
        self.assertEqual(self.control({"last_update": stamp(), "online": True})["status"], "ONLINE")

    def test_all_outcomes_have_shared_metadata_and_specific_age_fields(self):
        common = {"configured", "online", "stale", "timestamp", "age_sec", "data",
                  "status", "detail", "published_at", "publish_age_sec"}
        for raw in (None, {}, vision(), gas()):
            for fn in (self.vision, self.gas, self.control):
                result = fn(raw)
                self.assertTrue(common.issubset(result))
            self.assertIn("heartbeat_age_sec", self.vision(raw))
            self.assertIn("seconds_since_valid_rx", self.gas(raw))


if __name__ == "__main__":
    unittest.main()
