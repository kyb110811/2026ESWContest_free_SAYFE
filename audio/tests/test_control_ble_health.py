"""CONTROL display consumes real heartbeat evidence without changing control state."""
import copy
import unittest
from datetime import datetime, timedelta, timezone

from src.ui import broadcast_view as bv
from src.ui.device_health import control_ble_health, telemetry_health


NOW = datetime(2026, 11, 6, 0, 0, tzinfo=timezone.utc)


def stamp(age=0):
    return (NOW - timedelta(seconds=age)).isoformat()


def snapshot(**overrides):
    value = {
        "source": "control_ble", "schema_version": 1, "timestamp": stamp(),
        "state": "ONLINE", "online": True, "connected": True,
        "heartbeat_at": stamp(0.1), "heartbeat_age_sec": 0.1,
        "heartbeat_timeout_sec": 3.0, "pid": 42,
        "device_name": "ESP32C3_EXCAVATOR",
    }
    value.update(overrides)
    return value


class ControlBleHealthTests(unittest.TestCase):
    def health(self, payload, *, now=NOW, alive=True):
        return telemetry_health(payload, now=now, timeout_sec=3.0,
                                pid_alive=lambda pid: alive and pid == 42)

    def card(self, payload, **kwargs):
        health = self.health(payload, **kwargs)
        # Legacy status must not override the direct receiver's diagnosis.
        return bv.control_device("ONLINE", health)

    def test_valid_heartbeat_is_normal_but_not_control_authorization(self):
        raw = snapshot()
        result = self.health(raw)
        self.assertTrue(result["online"])
        self.assertEqual(result["status"], "ONLINE")
        card = self.card(raw)
        self.assertEqual((card["label"], card["tone"]), ("정상", "ok"))
        self.assertIn("Heartbeat", card["note"])
        self.assertIn("ACK/조작 허용은 별도 확인", card["note"])

    def test_connected_without_first_heartbeat_never_normal(self):
        raw = snapshot(state="WAITING_HEARTBEAT", online=False,
                       heartbeat_at=None, heartbeat_age_sec=None)
        self.assertFalse(self.health(raw)["online"])
        self.assertEqual(self.card(raw)["label"], "연결 확인 필요")
        raw.update(state="ONLINE", online=True)
        self.assertEqual(self.health(raw)["status"], "INVALID_JSON")

    def test_frozen_online_snapshot_expires_before_publication_timeout(self):
        raw = snapshot(timestamp=stamp(1.0), heartbeat_age_sec=2.1)
        result = self.health(raw)
        self.assertEqual(result["status"], "HEARTBEAT_TIMEOUT")
        self.assertAlmostEqual(result["heartbeat_age_sec"], 3.1)
        self.assertTrue(result["stale"])
        self.assertEqual(self.card(raw)["label"], "장애")

    def test_timeout_boundary_matches_greater_than_policy(self):
        self.assertTrue(self.health(snapshot(heartbeat_age_sec=3.0))["online"])
        self.assertFalse(self.health(snapshot(heartbeat_age_sec=3.001))["online"])

    def test_ui_time_advances_without_any_new_file_write(self):
        raw = snapshot()
        self.assertTrue(self.health(raw)["online"])
        later = self.health(raw, now=NOW + timedelta(seconds=2.95))
        self.assertEqual(later["status"], "HEARTBEAT_TIMEOUT")
        stopped = self.health(raw, now=NOW + timedelta(seconds=4))
        self.assertEqual(stopped["status"], "STATUS_STALE")

    def test_fresh_publication_does_not_replace_missing_heartbeat(self):
        for change in ({"heartbeat_age_sec": None}, {"heartbeat_at": None},
                       {"heartbeat_at": "broken"}, {"heartbeat_at": stamp(-10)}):
            with self.subTest(change=change):
                self.assertFalse(self.health(snapshot(**change))["online"])

    def test_disconnect_is_immediate_even_with_recent_heartbeat(self):
        for change in ({"state": "DISCONNECTED", "online": False, "connected": False},
                       {"connected": False}):
            with self.subTest(change=change):
                raw = snapshot(**change)
                self.assertEqual(self.health(raw)["status"], "DISCONNECTED")
                self.assertEqual(self.card(raw)["label"], "장애")

    def test_failure_reconnect_first_heartbeat_recovery_cycle(self):
        raw = snapshot()
        self.assertEqual(self.card(raw)["label"], "정상")
        raw.update(state="HEARTBEAT_TIMEOUT", online=False, heartbeat_age_sec=3.5)
        self.assertEqual(self.card(raw)["label"], "장애")
        raw.update(state="DISCONNECTED", connected=False)
        self.assertEqual(self.card(raw)["label"], "장애")
        raw.update(state="WAITING_HEARTBEAT", connected=True,
                   heartbeat_age_sec=None, heartbeat_at=None)
        self.assertEqual(self.card(raw)["label"], "연결 확인 필요")
        raw.update(state="ONLINE", online=True, heartbeat_age_sec=0,
                   heartbeat_at=stamp(), last_error="historical disconnect")
        self.assertEqual(self.card(raw)["label"], "정상")
        self.assertNotIn("historical", self.card(raw)["note"])

    def test_waiting_and_error_states_remain_configured_for_watchdog(self):
        for state in ("SCANNING", "CONNECTING", "WAITING_HEARTBEAT", "HEARTBEAT_TIMEOUT",
                      "DISCONNECTED", "ERROR", "STOPPED"):
            with self.subTest(state=state):
                result = self.health(snapshot(state=state, online=False))
                self.assertTrue(result["configured"])
                self.assertFalse(result["online"])
                self.assertEqual(result["status"], state)

    def test_current_error_detail_reaches_card(self):
        raw = snapshot(state="ERROR", online=False, last_error="characteristic not found")
        self.assertIn("characteristic not found", self.card(raw)["note"])

    def test_dead_monitor_is_fault_before_heartbeat_expires(self):
        raw = snapshot()
        self.assertEqual(self.health(raw, alive=False)["status"], "WORKER_DEAD")
        self.assertEqual(self.card(raw, alive=False)["label"], "장애")

    def test_stopped_snapshot_retains_stop_reason(self):
        raw = snapshot(state="STOPPED", online=False, timestamp=stamp(30))
        self.assertEqual(self.health(raw, alive=False)["status"], "STOPPED")

    def test_invalid_schema_timestamps_and_boolean_fields_cannot_be_normal(self):
        cases = {
            "schema_version": (None, True, 2, "1"),
            "timestamp": (None, "broken", "2026-11-06T00:00:00", stamp(-2)),
            "state": (None, True, "NORMAL", []),
            "connected": (None, 1, "true"),
            "online": (None, 1, "true"),
        }
        for key, values in cases.items():
            for value in values:
                with self.subTest(key=key, value=value):
                    raw = snapshot(**{key: value})
                    self.assertEqual(self.health(raw)["status"], "INVALID_JSON")
                    self.assertNotEqual(self.card(raw)["label"], "정상")

    def test_invalid_numeric_evidence_never_normal(self):
        for key in ("heartbeat_age_sec", "heartbeat_timeout_sec"):
            for value in (None, -1, True, "0.1", float("nan"), float("inf")):
                with self.subTest(key=key, value=value):
                    self.assertFalse(self.health(snapshot(**{key: value}))["online"])
        self.assertFalse(self.health(snapshot(heartbeat_timeout_sec=0))["online"])

    def test_invalid_pid_is_not_process_evidence(self):
        for pid in (None, True, "42", 42.0, -1):
            self.assertEqual(self.health(snapshot(pid=pid))["status"], "WORKER_DEAD")

    def test_health_read_preserves_hazard_permission_and_raw_payload(self):
        raw = snapshot(hazard_latched=True, control_reenable_allowed=False,
                       control_command=None, ack_verified=False)
        before = copy.deepcopy(raw)
        result = self.health(raw)
        self.assertTrue(result["online"])
        self.assertEqual(result["data"], before)
        self.assertEqual(raw, before)

    def test_build_devices_passes_control_health_without_changing_other_cards(self):
        kwargs = dict(vision={"online": True, "link_status": "NORMAL"},
                      gas={"online": True, "link_status": "NORMAL"},
                      control_node_status="ONLINE", running=True, on_air=False,
                      nrf_usb_present=True)
        before = bv.build_devices(**kwargs)
        after = bv.build_devices(**kwargs, control_health=self.health(
            snapshot(state="DISCONNECTED", connected=False, online=False)))
        self.assertEqual([row for row in before if row["key"] != "control"],
                         [row for row in after if row["key"] != "control"])
        self.assertEqual(next(row for row in after if row["key"] == "control")["label"], "장애")

    def test_legacy_status_contract_stays_unchanged(self):
        for raw, status in ((None, "NO_FILE"), ({}, "INVALID_JSON"),
                            ({"timestamp": stamp(10), "online": True}, "TIMEOUT"),
                            ({"timestamp": stamp(), "online": False}, "OFFLINE"),
                            ({"timestamp": stamp(), "online": True}, "ONLINE")):
            self.assertEqual(self.health(raw)["status"], status)
        self.assertEqual(bv.control_device("ONLINE")["label"], "정상")

    def test_enabled_direct_receiver_requires_its_own_source(self):
        for payload in ({"timestamp": stamp(), "online": True},
                        snapshot(source="other_monitor"), snapshot(source=None)):
            result = control_ble_health(payload, now=NOW, timeout_sec=3.0)
            self.assertEqual(result["status"], "INVALID_JSON")
            self.assertFalse(result["online"])
            self.assertEqual(result["source"], "control_ble")

    def test_missing_direct_status_never_looks_healthy(self):
        result = control_ble_health(None, now=NOW, timeout_sec=3.0)
        self.assertEqual(result["status"], "NO_FILE")
        self.assertFalse(result["online"])
        self.assertEqual(bv.control_device("ONLINE", result)["label"], "상태 확인 불가")


if __name__ == "__main__":
    unittest.main()
