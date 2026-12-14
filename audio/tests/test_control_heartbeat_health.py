"""CONTROL reports through the existing Vision TCP heartbeat receiver."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import unittest

from src.ui.broadcast_view import control_device
from src.ui.device_health import control_heartbeat_health
from src.ui.vision_bridge import summarize_control_status


NOW = datetime(2026, 11, 6, 6, 10, tzinfo=timezone(timedelta(hours=9)))


def controller_report(**changes):
    result = {
        "connected": True, "online": True, "enabled": True, "fault": False,
        "status": "ONLINE", "connection_state": "CONNECTED", "heartbeat_status": "ONLINE",
        "heartbeat_age_sec": 0.2, "heartbeat_timeout_sec": 3.0,
        "last_heartbeat_at": NOW.isoformat(), "ack_verified": False,
        "last_sent": "excavator_danger", "last_error": None,
    }
    result.update(changes)
    return result


def receiver(**changes):
    result = {
        "watchdog_status": "NORMAL", "online": True, "published_at": NOW.isoformat(),
        "last_heartbeat_at": NOW.isoformat(), "heartbeat_age_sec": 0.1,
        "heartbeat_timeout_sec": 3.5, "pid": 1234, "camera_ok": True,
        "inference_ok": True, "manual_reset_required": True,
        "vision": {"excavator_ble": controller_report(), "control_connected": True,
                   "control_status": "ONLINE", "hazard_latched": True,
                   "restriction_required": True},
    }
    result.update(changes)
    return result


class ControlHeartbeatHealthTests(unittest.TestCase):
    def health(self, data, *, alive=True):
        control = summarize_control_status(data) if isinstance(data, dict) else {}
        return control_heartbeat_health(data, control=control, now=NOW,
                                        node_timeout_sec=3.0, pid_alive=lambda pid: alive and pid == 1234)

    def test_fresh_heartbeat_report_is_normal_and_does_not_modify_any_permissions(self):
        data = receiver()
        before = deepcopy(data)
        result = self.health(data)
        self.assertTrue(result["online"])
        self.assertEqual(result["source"], "vision_heartbeat")
        self.assertTrue(result["transport_available"])
        self.assertAlmostEqual(result["heartbeat_age_sec"], 0.3)
        self.assertTrue(result["data"]["hazard_latched"])
        self.assertTrue(result["data"]["restriction_required"])
        self.assertFalse(result["data"]["ack_verified"])
        self.assertEqual(data, before)
        card = control_device("ONLINE", result)
        self.assertEqual(card["label"], "정상")
        self.assertIn("8766", card["note"])
        self.assertNotIn("HTTP", card["note"])

    def test_camera_or_inference_fault_does_not_hide_fresh_controller_report(self):
        for change in ({"camera_ok": False}, {"inference_ok": False},
                       {"camera_ok": False, "inference_ok": False}):
            with self.subTest(change=change):
                result = self.health(receiver(watchdog_status="DEVICE_FAULT", online=False, **change))
                self.assertTrue(result["online"])
                self.assertEqual(result["transport_status"], "DEVICE_FAULT")

    def test_missing_receiver_file_stays_configured_and_unknown(self):
        result = self.health(None)
        self.assertTrue(result["configured"])
        self.assertEqual(result["status"], "UNAVAILABLE")
        self.assertFalse(result["online"])
        self.assertEqual(control_device("ONLINE", result)["label"], "상태 확인 불가")

    def test_stopped_error_lost_and_initial_waiting_never_trust_retained_controller(self):
        for state in ("STOPPED", "ERROR", "COMM_LOST", "WAITING_FIRST_HEARTBEAT"):
            with self.subTest(state=state):
                result = self.health(receiver(watchdog_status=state))
                self.assertEqual(result["status"], "UNAVAILABLE")
                self.assertFalse(result["transport_available"])
                self.assertFalse(result["online"])
                self.assertIn("8766", result["source_error"])
                self.assertNotIn("HTTP", result["detail"])

    def test_fresh_republication_cannot_refresh_an_old_heartbeat_payload(self):
        result = self.health(receiver(heartbeat_age_sec=4.0))
        self.assertEqual(result["status"], "STATUS_STALE")
        self.assertFalse(result["online"])
        self.assertTrue(result["stale"])

    def test_publication_age_is_added_to_receiver_age(self):
        result = self.health(receiver(
            published_at=(NOW - timedelta(seconds=2.0)).isoformat(), heartbeat_age_sec=2.0))
        self.assertEqual(result["status"], "STATUS_STALE")
        self.assertAlmostEqual(result["receiver_heartbeat_age_sec"], 4.0)

    def test_controller_age_adds_receiver_age_and_publication_age(self):
        data = receiver(published_at=(NOW - timedelta(seconds=.6)).isoformat(), heartbeat_age_sec=1.0)
        data["vision"]["excavator_ble"]["heartbeat_age_sec"] = 1.5
        result = self.health(data)
        self.assertTrue(result["transport_available"])
        self.assertEqual(result["status"], "HEARTBEAT_TIMEOUT")
        self.assertAlmostEqual(result["heartbeat_age_sec"], 3.1)
        self.assertAlmostEqual(result["receiver_heartbeat_age_sec"], 1.6)
        self.assertAlmostEqual(result["publish_age_sec"], .6)

    def test_frozen_publisher_with_newer_controller_age_is_still_stale(self):
        result = self.health(receiver(published_at=(NOW - timedelta(seconds=3.1)).isoformat()))
        self.assertEqual(result["status"], "STATUS_STALE")
        self.assertFalse(result["transport_available"])

    def test_dead_or_missing_or_invalid_receiver_pid_never_normal(self):
        self.assertEqual(self.health(receiver(), alive=False)["status"], "UNAVAILABLE")
        for pid in (None, True, "1234", 0, 5678):
            with self.subTest(pid=pid):
                self.assertFalse(self.health(receiver(pid=pid))["online"])

    def test_invalid_receiver_publication_is_unknown(self):
        for timestamp in (None, "bad", (NOW + timedelta(seconds=5)).isoformat()):
            self.assertEqual(self.health(receiver(published_at=timestamp))["status"], "INVALID_JSON")

    def test_invalid_receiver_ages_and_timeouts_never_normal(self):
        for key in ("heartbeat_age_sec", "heartbeat_timeout_sec"):
            for value in (None, True, -1, float("nan"), float("inf"), "0.1"):
                with self.subTest(key=key, value=value):
                    self.assertFalse(self.health(receiver(**{key: value}))["online"])

    def test_valid_receiver_with_no_control_fields_is_unknown(self):
        result = self.health(receiver(vision={"status": "SAFE"}))
        self.assertTrue(result["transport_available"])
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertFalse(result["online"])

    def test_actual_disconnected_controller_report_not_receiver_fault(self):
        data = receiver()
        data["vision"].update(control_connected=False, control_status="ERROR",
            excavator_ble=controller_report(connected=False, online=False, fault=True,
                status="ERROR", connection_state="DISCONNECTED", heartbeat_status="DISCONNECTED",
                heartbeat_age_sec=None, last_heartbeat_at=None, last_error="ESP32 not found"))
        result = self.health(data)
        self.assertTrue(result["transport_available"])
        self.assertEqual(result["status"], "DISCONNECTED")
        self.assertEqual(control_device("ONLINE", result)["label"], "장애")
        self.assertIn("ESP32 not found", result["detail"])

    def test_connected_but_controller_heartbeat_lost_is_distinct(self):
        data = receiver()
        data["vision"].update(control_connected=False, control_status="ERROR",
            excavator_ble=controller_report(online=False, fault=True,
                status="ERROR", heartbeat_status="HEARTBEAT_LOST", heartbeat_age_sec=3.4))
        result = self.health(data)
        self.assertTrue(result["connected"])
        self.assertEqual(result["status"], "HEARTBEAT_TIMEOUT")

    def test_receiver_and_controller_faults_recover_with_next_fresh_report(self):
        for broken in (receiver(watchdog_status="COMM_LOST"), receiver(heartbeat_age_sec=10),
                       receiver(vision={}), receiver(pid=999)):
            self.assertFalse(self.health(broken)["online"])
            self.assertTrue(self.health(receiver())["online"])

    def test_remote_wall_clock_does_not_control_transport_freshness(self):
        result = self.health(receiver(last_heartbeat_at="2099-01-01T00:00:00Z"))
        self.assertTrue(result["online"])

    def test_malformed_receiver_and_status_are_never_normal(self):
        for raw in ({}, [], "NORMAL", receiver(watchdog_status="MYSTERY")):
            result = self.health(raw)
            self.assertEqual(result["status"], "INVALID_JSON")
            self.assertFalse(result["online"])


if __name__ == "__main__":
    unittest.main()
