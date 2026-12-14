"""Pure judgments of Vision HTTP/controller observations; no BLE or HTTP I/O."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

from src.ui.device_health import control_vision_health
from src.ui.broadcast_view import control_device


NOW = datetime(2026, 11, 6, 5, 38, tzinfo=timezone(timedelta(hours=9)))


def observation(**changes):
    payload = {
        "available": True, "fresh": True, "last_fetch_ok": True,
        "received_at": NOW.isoformat(), "age_sec": 0.1, "poll_error": None,
        "control": {
            "present": True, "invalid_fields": [], "invalid": False,
            "control_connected": True, "connected": True, "ble_connected": True,
            "online": True, "enabled": True, "fault": False,
            "status": "OK", "ble_status": "OK", "connection_state": "CONNECTED",
            "heartbeat_status": "ONLINE", "heartbeat_age_sec": 0.2,
            "heartbeat_timeout_sec": 3.0, "heartbeat_at": NOW.isoformat(),
            "ack_verified": False, "hazard_latched": True, "restriction_required": True,
            "last_sent": "excavator_danger", "last_error": None,
        },
    }
    payload.update(changes)
    return payload


class ControlVisionHealthTests(unittest.TestCase):
    def health(self, payload):
        return control_vision_health(payload, now=NOW)

    def changed(self, **changes):
        payload = observation()
        payload["control"].update(changes)
        return payload

    def test_full_fresh_report_is_normal_without_releasing_hazard_or_claiming_ack(self):
        raw = observation()
        before = deepcopy(raw)
        result = self.health(raw)
        self.assertTrue(result["online"])
        self.assertEqual(result["status"], "ONLINE")
        self.assertEqual(result["source"], "vision_http")
        self.assertEqual(raw, before)
        self.assertTrue(result["data"]["hazard_latched"])
        self.assertTrue(result["data"]["restriction_required"])
        self.assertFalse(result["data"]["ack_verified"])
        card = control_device("ONLINE", result)
        self.assertEqual(card["label"], "정상")
        self.assertIn("Vision 보고", card["note"])
        self.assertIn("별도 확인", card["note"])

    def test_http_unavailable_does_not_mean_controller_disconnected(self):
        for raw in (None, {}, observation(last_fetch_ok=False, poll_error="Connection refused")):
            with self.subTest(raw=raw):
                result = self.health(raw)
                self.assertEqual(result["status"], "UNAVAILABLE")
                self.assertTrue(result["configured"])
                self.assertFalse(result["online"])
                self.assertEqual(control_device("ONLINE", result)["label"], "상태 확인 불가")

    def test_http_error_invalidates_still_fresh_cached_healthy_value(self):
        result = self.health(observation(last_fetch_ok=False, poll_error="TimeoutError", error=None))
        self.assertFalse(result["online"])
        self.assertIn("TimeoutError", result["detail"])
        self.assertEqual(result["source_error"], "TimeoutError")

    def test_stale_http_response_cannot_remain_normal(self):
        for changes in ({"age_sec": 5.01}, {"fresh": False}, {"available": False},
                        {"age_sec": None}, {"age_sec": float("nan")}, {"age_sec": True}):
            with self.subTest(changes=changes):
                result = self.health(observation(**changes))
                self.assertEqual(result["status"], "STATUS_STALE")
                self.assertTrue(result["stale"])
                self.assertFalse(result["online"])

    def test_actual_disconnected_report_with_no_heartbeat_is_disconnected(self):
        raw = self.changed(control_connected=False, connected=False, ble_connected=False,
                           online=False, fault=True, status="ERROR", ble_status="ERROR",
                           connection_state="DISCONNECTED", heartbeat_status="DISCONNECTED",
                           heartbeat_age_sec=None, heartbeat_at=None,
                           last_error="지정된 굴착기 ESP32 MAC/이름을 찾을 수 없습니다")
        result = self.health(raw)
        self.assertEqual(result["status"], "DISCONNECTED")
        self.assertIn("MAC/이름", result["detail"])
        self.assertEqual(control_device("ONLINE", result)["label"], "장애")

    def test_any_explicit_disconnection_wins_over_aggregate_connected(self):
        for changes in ({"ble_connected": False}, {"connection_state": "DISCONNECTED"},
                        {"heartbeat_status": "DISCONNECTED"}):
            with self.subTest(changes=changes):
                result = self.health(self.changed(**changes))
                self.assertEqual(result["status"], "DISCONNECTED")
                self.assertFalse(result["online"])

    def test_online_flag_or_fault_cannot_be_overridden_by_connected(self):
        for changes in ({"online": False}, {"control_connected": False}, {"connected": False},
                        {"fault": True}, {"status": "ERROR"},
                        {"ble_status": "ERROR"}):
            with self.subTest(changes=changes):
                self.assertEqual(self.health(self.changed(**changes))["status"], "ERROR")

    def test_disabled_and_waiting_are_not_normal(self):
        cases = (({"enabled": False}, "DISABLED"),
                 ({"connection_state": "CONNECTING"}, "WAITING_HEARTBEAT"),
                 ({"heartbeat_status": "WAITING_FIRST_HEARTBEAT", "heartbeat_age_sec": None}, "WAITING_HEARTBEAT"))
        for changes, status in cases:
            with self.subTest(changes=changes):
                result = self.health(self.changed(**changes))
                self.assertEqual(result["status"], status)
                self.assertEqual(control_device("ONLINE", result)["label"], "연결 확인 필요")

    def test_heartbeat_age_includes_time_elapsed_since_http_receipt(self):
        raw = self.changed(heartbeat_age_sec=2.7)
        raw["age_sec"] = 0.4
        result = self.health(raw)
        self.assertEqual(result["status"], "HEARTBEAT_TIMEOUT")
        self.assertAlmostEqual(result["heartbeat_age_sec"], 3.1)
        self.assertTrue(result["stale"])

    def test_heartbeat_boundary_and_reported_timeout(self):
        raw = self.changed(heartbeat_age_sec=2.8)
        self.assertTrue(self.health(raw)["online"])
        raw["control"]["heartbeat_age_sec"] = 2.9
        self.assertEqual(self.health(raw)["status"], "HEARTBEAT_TIMEOUT")
        raw["control"]["heartbeat_timeout_sec"] = 2.0
        self.assertEqual(self.health(raw)["status"], "HEARTBEAT_TIMEOUT")

    def test_physical_connected_but_aggregate_false_after_heartbeat_loss(self):
        result = self.health(self.changed(control_connected=False, connected=False,
                           ble_connected=True, online=False, fault=True,
                           heartbeat_status="HEARTBEAT_LOST", heartbeat_age_sec=3.5))
        self.assertEqual(result["status"], "HEARTBEAT_TIMEOUT")
        self.assertTrue(result["connected"])

    def test_explicit_heartbeat_failure_wins_over_fresh_healthy_flags(self):
        self.assertEqual(self.health(self.changed(heartbeat_status="TIMEOUT"))["status"], "HEARTBEAT_TIMEOUT")

    def test_missing_control_or_malformed_fields_never_become_disconnected_or_normal(self):
        for changes, status in (({"present": False}, "UNKNOWN"),
                                ({"invalid_fields": ["excavator_ble.connected"]}, "INVALID_JSON"),
                                ({"invalid": True}, "INVALID_JSON")):
            result = self.health(self.changed(**changes))
            self.assertEqual(result["status"], status)
            self.assertEqual(control_device("ONLINE", result)["label"], "상태 확인 불가")

    def test_missing_or_non_boolean_health_evidence_never_normal(self):
        for key in ("connected", "ble_connected", "online", "enabled", "fault"):
            for bad in (None, "true", 1):
                with self.subTest(key=key, bad=bad):
                    result = self.health(self.changed(**{key: bad}))
                    self.assertEqual(result["status"], "UNKNOWN")

    def test_invalid_heartbeat_age_or_timeout_cannot_substitute_normal(self):
        for key in ("heartbeat_age_sec", "heartbeat_timeout_sec"):
            for bad in (None, -1, True, float("nan"), float("inf")):
                with self.subTest(key=key, bad=bad):
                    self.assertFalse(self.health(self.changed(**{key: bad}))["online"])

    def test_unknown_statuses_do_not_claim_normal(self):
        for key in ("status", "ble_status", "connection_state", "heartbeat_status"):
            self.assertEqual(self.health(self.changed(**{key: "MYSTERY"}))["status"], "UNKNOWN")

    def test_receipt_timestamp_must_be_valid_local_time(self):
        for value in (None, "bad", (NOW + timedelta(seconds=10)).isoformat()):
            self.assertEqual(self.health(observation(received_at=value))["status"], "INVALID_JSON")

    def test_disconnect_error_and_http_failure_recover_automatically(self):
        for broken in (self.changed(connected=False), self.changed(fault=True),
                       self.changed(heartbeat_age_sec=4), observation(last_fetch_ok=False)):
            self.assertFalse(self.health(broken)["online"])
            self.assertTrue(self.health(observation())["online"])


if __name__ == "__main__":
    unittest.main()
