"""The Vision controller wire envelope must retain health and command evidence.

Uses the user's complete payload through the real normalizer, health judgment
and card builder. No device, HTTP endpoint or runtime status file is touched.
"""
from copy import deepcopy
from datetime import datetime, timezone
import unittest

from src.ui.broadcast_view import control_device
from src.ui.device_health import control_vision_health
from src.ui.vision_bridge import summarize_vision_status


NOW = datetime(2026, 11, 6, 3, 0, 1, tzinfo=timezone.utc)


def device(**changes):
    result = {
        "enabled": True,
        "connected": True,
        "connection_state": "CONNECTED",
        "heartbeat_status": "ONLINE",
        "online": True,
        "fault": False,
        "last_heartbeat_at": "2026-11-06T03:00:00+00:00",
        "heartbeat_age_sec": 0.4,
        "heartbeat_count": 120,
        "heartbeat_timeout_sec": 3.0,
        "last_heartbeat_error": None,
        "status": "ONLINE",
        "pending": False,
        "command": "DANGER",
        "episode_id": "예시-에피소드-ID",
        "last_sent": "DANGER",
        "last_error": None,
        "ack_verified": False,
    }
    result.update(changes)
    return result


def envelope(**changes):
    return {"vision": {"excavator_ble": device(**changes)}}


def observation(raw, **transport):
    result = {
        **summarize_vision_status(raw),
        "available": True,
        "fresh": True,
        "last_fetch_ok": True,
        "received_at": NOW.isoformat(),
        "age_sec": 0.1,
        "poll_error": None,
    }
    result.update(transport)
    return result


class ControlVisionEnvelopeTests(unittest.TestCase):
    def health(self, raw, **transport):
        return control_vision_health(observation(raw, **transport), now=NOW)

    def test_exact_user_payload_maps_to_normal_communication_with_unverified_danger_command(self):
        raw = envelope()
        before = deepcopy(raw)
        normalized = summarize_vision_status(raw)["control"]
        self.assertEqual(normalized["input_path"], "vision.excavator_ble")
        self.assertEqual(normalized["invalid_fields"], [])
        self.assertTrue(normalized["present"])
        self.assertTrue(normalized["connected"])
        self.assertTrue(normalized["ble_connected"])
        self.assertIsNone(normalized["control_connected"])
        self.assertEqual(normalized["heartbeat_count"], 120)
        self.assertEqual(normalized["heartbeat_age_sec"], 0.4)
        self.assertEqual(normalized["heartbeat_timeout_sec"], 3.0)
        self.assertEqual(normalized["heartbeat_at"], raw["vision"]["excavator_ble"]["last_heartbeat_at"])
        self.assertEqual(normalized["command"], "DANGER")
        self.assertEqual(normalized["last_sent"], "DANGER")
        self.assertEqual(normalized["episode_id"], "예시-에피소드-ID")
        self.assertFalse(normalized["pending"])
        self.assertFalse(normalized["ack_verified"])
        result = self.health(raw)
        self.assertTrue(result["online"])
        self.assertEqual(result["status"], "ONLINE")
        self.assertEqual(control_device(None, result)["label"], "정상")
        self.assertIsNone(result["data"]["hazard_latched"])
        self.assertIsNone(result["data"]["restriction_required"])
        self.assertIsNot(result["data"].get("control_reenable_allowed"), True)
        self.assertEqual(raw, before)

    def test_flat_api_remains_compatible_and_matches_nested_health(self):
        flat = {"excavator_ble": device()}
        nested = envelope()
        self.assertEqual(summarize_vision_status(flat)["control"]["input_path"], "excavator_ble")
        for raw in (flat, nested):
            with self.subTest(raw=raw):
                result = self.health(raw)
                self.assertEqual(result["status"], "ONLINE")
                self.assertEqual(result["data"]["command"], "DANGER")
                self.assertFalse(result["data"]["ack_verified"])

    def test_nested_disconnect_then_fresh_recovery_changes_card_without_clearing_command(self):
        disconnected = envelope(connected=False, online=False, fault=True,
            connection_state="DISCONNECTED", heartbeat_status="DISCONNECTED",
            heartbeat_age_sec=None, status="ERROR", last_error="ESP32 not found")
        fault = self.health(disconnected)
        self.assertEqual(fault["status"], "DISCONNECTED")
        self.assertEqual(control_device(None, fault)["label"], "장애")
        recovered = self.health(envelope())
        self.assertEqual(recovered["status"], "ONLINE")
        self.assertEqual(control_device(None, recovered)["label"], "정상")
        self.assertEqual(recovered["data"]["command"], "DANGER")
        self.assertFalse(recovered["data"]["ack_verified"])

    def test_nested_heartbeat_loss_does_not_claim_physical_disconnect(self):
        result = self.health(envelope(connected=True, online=False, fault=True,
            connection_state="CONNECTED", heartbeat_status="HEARTBEAT_LOST",
            heartbeat_age_sec=3.0, status="ERROR"))
        self.assertTrue(result["connected"])
        self.assertEqual(result["status"], "HEARTBEAT_TIMEOUT")
        self.assertFalse(result["online"])

    def test_cached_nested_online_expires_before_http_publication_limit(self):
        result = self.health(envelope(), age_sec=2.7)
        self.assertEqual(result["status"], "HEARTBEAT_TIMEOUT")
        self.assertFalse(result["online"])
        self.assertGreaterEqual(result["heartbeat_age_sec"], 3.0)

    def test_http_failure_and_stale_transport_cannot_reuse_nested_normal(self):
        failed = self.health(envelope(), last_fetch_ok=False, poll_error="Connection refused")
        self.assertEqual(failed["status"], "UNAVAILABLE")
        self.assertFalse(failed["online"])
        self.assertEqual(control_device(None, failed)["label"], "상태 확인 불가")
        stale = self.health(envelope(), fresh=False, age_sec=6.0)
        self.assertEqual(stale["status"], "STATUS_STALE")
        self.assertFalse(stale["online"])

    def test_missing_or_malformed_envelope_never_normal(self):
        for raw in ({}, {"vision": {}}, {"vision": None}, {"vision": []},
                    {"vision": "ONLINE"}, {"vision": True},
                    {"vision": {"excavator_ble": None}},
                    {"vision": {"excavator_ble": "ONLINE"}}):
            with self.subTest(raw=raw):
                result = self.health(raw)
                self.assertFalse(result["online"])
                self.assertNotEqual(control_device(None, result)["label"], "정상")

    def test_missing_nested_health_field_or_string_boolean_never_normal(self):
        for key in ("connected", "online", "fault", "enabled", "heartbeat_status",
                    "heartbeat_age_sec", "heartbeat_timeout_sec", "status"):
            with self.subTest(missing=key):
                raw = envelope()
                del raw["vision"]["excavator_ble"][key]
                self.assertFalse(self.health(raw)["online"])
        raw = envelope(connected="true")
        result = self.health(raw)
        self.assertEqual(result["status"], "INVALID_JSON")
        self.assertFalse(result["online"])

    def test_flat_fault_remains_authoritative_over_healthy_nested_copy(self):
        raw = envelope()
        raw["excavator_ble"] = device(connected=False, online=False, fault=True,
            connection_state="DISCONNECTED", heartbeat_status="DISCONNECTED", status="ERROR")
        result = self.health(raw)
        self.assertEqual(result["status"], "DISCONNECTED")
        self.assertEqual(result["data"]["input_path"], "excavator_ble")
        self.assertFalse(result["online"])

    def test_present_invalid_or_incomplete_flat_status_cannot_fall_through_to_nested_normal(self):
        for root_fields in ({"excavator_ble": None}, {"excavator_ble": []},
                            {"control_connected": False}, {"control_connected": None},
                            {"control_status": "ERROR"}, {"control_status": None}):
            with self.subTest(root_fields=root_fields):
                raw = {**envelope(), **root_fields}
                result = self.health(raw)
                self.assertEqual(result["data"]["input_path"], "excavator_ble")
                self.assertFalse(result["online"])

    def test_nested_hazard_restriction_and_ack_are_preserved_without_changing_link_health(self):
        raw = envelope()
        raw["vision"].update(hazard_latched=True, restriction_required=True)
        result = self.health(raw)
        self.assertTrue(result["online"])
        self.assertTrue(result["data"]["hazard_latched"])
        self.assertTrue(result["data"]["restriction_required"])
        self.assertFalse(result["data"]["ack_verified"])


if __name__ == "__main__":
    unittest.main()
