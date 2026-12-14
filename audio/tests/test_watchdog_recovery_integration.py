"""Read-only API recovery transitions using real temporary status files.

Run through the development copy's RUN_ISOLATED.sh. Hardware, publisher PIDs
and time are simulated; normalization, JSON reading, Flask routing and view
models are the actual application code.
"""
from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.ui import safety_web_final as web


class WatchdogRecoveryIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.now = datetime(2026, 11, 6, 4, 0, tzinfo=timezone(timedelta(hours=9)))
        self.old_state = dict(web.state)
        self.addCleanup(self._restore_state)
        for name, filename in {
            "VISION_STATUS_JSON": "vision_status.json",
            "GAS_STATUS_JSON": "gas_status.json",
            "CONTROL_STATUS_JSON": "control_status.json",
            "ADMIN_MIC_STATE_JSON": "admin_mic_state.json",
            "EVENTS_JSONL": "events.jsonl",
            "LOG_CSV": "safe_path_log.csv",
        }.items():
            self.stack.enter_context(patch.object(web, name, self.root / filename))
        self.stack.enter_context(patch.object(web, "FINAL_UI_DIR", self.root))
        self.stack.enter_context(patch.object(web, "VISION_HTTP_ENABLED", False))
        self.stack.enter_context(patch.object(web, "NODE_TIMEOUT_SEC", 3.0))
        self.stack.enter_context(patch.object(web, "_health_last_seen", {
            "web": None, "audio": None, "nrf_usb_audio": None,
        }))
        self.clock = self.stack.enter_context(patch.object(web, "_health_now", return_value=self.now))
        self.stack.enter_context(patch.object(web, "_now_iso", return_value=self.now.isoformat()))
        self.stack.enter_context(patch.object(web.fast_path_timing, "timing_path", return_value=self.root / "timing.jsonl"))
        self.pid_alive = self.stack.enter_context(patch.object(web, "_pid_alive", return_value=True))
        self.nrf = self.stack.enter_context(patch.object(web, "_nrf_usb_audio_present", return_value=True))
        self.btd = self.stack.enter_context(patch.object(web, "_btd700_usb_audio_present", return_value=True))
        self.process = Mock(pid=222)
        self.process.poll.return_value = None
        setattr(self.process, web._MIC_SESSION_ATTR, "integration-session")
        self.stack.enter_context(patch.object(web, "broadcast_process", self.process))
        self.guards = []
        for owner, name in (
            (web.subprocess, "Popen"), (web.subprocess, "run"),
            (web.os, "kill"), (web.os, "killpg"),
            (web, "configure_transmitter_names"), (web, "save_mode"),
            (web, "request_assignment"), (web, "_write_admin_mic_state"),
        ):
            guard = self.stack.enter_context(patch.object(
                owner, name, side_effect=AssertionError(f"GET /api/state must not call {name}"),
            ))
            self.guards.append(guard)
        self.write(web.ADMIN_MIC_STATE_JSON, {
            "status": "ready", "pid": 222, "session_id": "integration-session",
            "timestamp": self.now.isoformat(),
        })
        self.write_vision()
        self.write_gas()
        self.write_control()
        self.client = web.app.test_client()

    def _restore_state(self):
        web.state.clear()
        web.state.update(self.old_state)

    def write(self, path, payload):
        path.write_text(json.dumps(payload), encoding="utf-8")

    def write_vision(self, **changes):
        stamp = self.now.isoformat()
        payload = {
            "watchdog_status": "NORMAL", "online": True,
            "timestamp": stamp, "published_at": stamp, "last_heartbeat_at": stamp,
            "heartbeat_age_sec": 0.1, "heartbeat_timeout_sec": 3.5,
            "heartbeat_seq": 42, "boot_id": "vision-new-boot", "pid": 111,
            "camera_ok": True, "inference_ok": True,
            "manual_reset_required": True, "recovery_pending": True,
            "detail": "통신 복구됨 · 관리자 수동 확인 필요",
            "reason": "통신 복구됨 · 관리자 수동 확인 필요",
            "control_reenable_allowed": False, "control_command": None,
            "hazard_latched": False, "event": "NONE",
        }
        payload.update(changes)
        self.write(web.VISION_STATUS_JSON, payload)

    def write_gas(self, **changes):
        stamp = self.now.isoformat()
        payload = {
            "watchdog_status": "NORMAL", "pid": 333,
            "published_at": stamp, "last_valid_rx_at": stamp,
            "seconds_since_valid_rx": 0.2, "rx_timeout_sec": 3.0,
            "ble_connected": True, "gas_state": "SAFE", "esp_status": "SAFE",
            "mq": 123, "motor": 0, "last_error": "previous disconnect",
        }
        payload.update(changes)
        self.write(web.GAS_STATUS_JSON, payload)

    def write_control(self, **changes):
        payload = {"timestamp": self.now.isoformat(), "online": True, "gate": "BLOCKED"}
        payload.update(changes)
        self.write(web.CONTROL_STATUS_JSON, payload)

    def test_enabled_control_ble_missing_and_legacy_file_cannot_be_normal(self):
        with patch.object(web, "CONTROL_BLE_ENABLED", True):
            # A legacy file is insufficient when the real BLE receiver is enabled.
            legacy = self.get_state()
            self.assertFalse(legacy["control"]["online"])
            self.assertEqual(legacy["control"]["link_status"], "INVALID_JSON")
            web.CONTROL_STATUS_JSON.unlink()
            missing = self.get_state()
            self.assertTrue(missing["control"]["configured"])
            self.assertEqual(missing["control"]["link_status"], "NO_FILE")
            self.assertNotEqual(missing["watchdog"]["status"], "NORMAL")

    def vision_control_observation(self, **changes):
        from src.ui.vision_bridge import summarize_vision_status
        raw = {"control_connected": True, "control_status": "ONLINE", "hazard_latched": True,
               "restriction_required": True,
               "excavator_ble": {"connected": True, "online": True, "enabled": True,
                    "fault": False, "status": "ONLINE", "connection_state": "CONNECTED",
                    "heartbeat_status": "ONLINE", "heartbeat_age_sec": 0.2,
                    "heartbeat_timeout_sec": 3.0, "ack_verified": False,
                    "last_sent": "excavator_danger"}}
        raw.update(changes)
        return {**summarize_vision_status(raw), "available": True, "fresh": True,
                "last_fetch_ok": True, "age_sec": 0.1, "received_at": self.now.isoformat()}

    def write_control_heartbeat(self, *, ble_changes=None, **receiver_changes):
        ble = {"enabled": True, "connected": True, "connection_state": "CONNECTED",
               "heartbeat_status": "ONLINE", "online": True, "fault": False,
               "last_heartbeat_at": "2026-11-06T03:00:00+00:00", "heartbeat_age_sec": 0.4,
               "heartbeat_count": 120, "heartbeat_timeout_sec": 3.0, "last_heartbeat_error": None,
               "status": "ONLINE", "pending": False, "command": "DANGER", "episode_id": "예시-에피소드-ID",
               "last_sent": "DANGER", "last_error": None, "ack_verified": False}
        ble.update(ble_changes or {})
        self.write_vision(vision={"excavator_ble": ble}, **receiver_changes)

    def test_control_heartbeat_uses_received_vision_file_without_http_or_direct_ble(self):
        self.write_control_heartbeat()
        with patch.object(web, "CONTROL_HEARTBEAT_ENABLED", True), \
                patch.object(web.vision_http, "snapshot", side_effect=AssertionError("No HTTP fallback")):
            result = self.get_state()
            control = result["control"]
            self.assertTrue(control["online"])
            self.assertEqual(control["source"], "vision_heartbeat")
            self.assertEqual(control["source_file"], str(web.VISION_STATUS_JSON))
            self.assertEqual(control["input_path"], "vision.excavator_ble")
            self.assertEqual(control["command"], "DANGER")
            self.assertEqual(control["episode_id"], "예시-에피소드-ID")
            self.assertEqual(control["heartbeat_count"], 120)
            self.assertFalse(control["pending"])
            self.assertFalse(control["ack_verified"])
            self.assertFalse(control["direct_ble_enabled"])
            self.assertFalse(result["telemetry"]["control_status_json_active"])
            self.assertIsNone(control["hazard_latched"])
            self.assert_vision_normal(result)

    def test_control_heartbeat_fault_and_recovery_are_independent_of_camera_fault(self):
        with patch.object(web, "CONTROL_HEARTBEAT_ENABLED", True):
            self.write_control_heartbeat(ble_changes={"connected": False, "online": False,
                "connection_state": "DISCONNECTED", "heartbeat_status": "DISCONNECTED", "fault": True})
            broken = self.get_state()
            self.assertEqual(broken["control"]["link_status"], "DISCONNECTED")
            self.assertNotEqual(broken["watchdog"]["status"], "NORMAL")
            self.write_control_heartbeat(watchdog_status="DEVICE_FAULT", camera_ok=False)
            recovered = self.get_state()
            self.assertTrue(recovered["control"]["online"])
            self.assertFalse(recovered["vision"]["online"])
            self.assertEqual(recovered["watchdog"]["status"], "DEVICE_FAULT")

    def test_control_heartbeat_missing_or_frozen_fields_cannot_use_old_control_file(self):
        with patch.object(web, "CONTROL_HEARTBEAT_ENABLED", True), \
                patch.object(web.vision_http, "snapshot", side_effect=AssertionError("No HTTP fallback")):
            # A freshly rewritten local status file does not refresh the last TCP message.
            self.write_control_heartbeat(heartbeat_age_sec=2.8)
            self.assertFalse(self.get_state()["control"]["online"])
            self.write_vision(vision={})
            self.assertFalse(self.get_state()["control"]["online"])
            web.VISION_STATUS_JSON.unlink()
            self.assertFalse(self.get_state()["control"]["online"])
            self.write_control_heartbeat()
            self.assertTrue(self.get_state()["control"]["online"])

    def test_vision_control_disconnect_recovery_does_not_use_local_ble_or_release_latch(self):
        healthy = self.vision_control_observation()
        disconnected = self.vision_control_observation(control_connected=False, control_status="ERROR",
            excavator_ble={"connected": False, "online": False, "enabled": True, "fault": True,
                           "connection_state": "DISCONNECTED", "heartbeat_status": "DISCONNECTED",
                           "heartbeat_age_sec": None, "heartbeat_timeout_sec": 3.0,
                           "last_error": "ESP32 not found"})
        # Even a fresh legacy ONLINE file and leftover BLE flag must not win.
        with patch.object(web, "CONTROL_VISION_ENABLED", True), \
                patch.object(web, "CONTROL_BLE_ENABLED", False), \
                patch.object(web.vision_http, "snapshot", return_value=disconnected) as observation:
            failed = self.get_state()
            self.assertEqual(failed["control"]["source"], "vision_http")
            self.assertFalse(failed["telemetry"]["control_status_json_active"])
            self.assertFalse(failed["control"]["online"])
            self.assertEqual(failed["control"]["link_status"], "DISCONNECTED")
            self.assertNotEqual(failed["watchdog"]["status"], "NORMAL")
            observation.return_value = healthy
            recovered = self.get_state()
            self.assertTrue(recovered["control"]["online"])
            self.assertEqual(self.device(recovered, "control")["label"], "정상")
            self.assertTrue(recovered["control"]["hazard_latched"])
            self.assertTrue(recovered["control"]["restriction_required"])
            self.assertFalse(recovered["control"]["ack_verified"])
            self.assertFalse(recovered["control"]["direct_ble_enabled"])
            self.assert_vision_normal(recovered)

    def test_vision_control_http_failure_missing_fields_and_staleness_never_fall_back(self):
        healthy = self.vision_control_observation()
        for observation in (
            {**healthy, "last_fetch_ok": False, "poll_error": "Connection refused"},
            {**healthy, "available": False, "fresh": False, "age_sec": 6.0},
            self.vision_control_observation(control_connected=None, control_status=None, excavator_ble={}),
            {**healthy, "age_sec": 2.9},
        ):
            with self.subTest(observation=observation), \
                    patch.object(web, "CONTROL_VISION_ENABLED", True), \
                    patch.object(web.vision_http, "snapshot", return_value=observation):
                result = self.get_state()
                self.assertTrue(result["control"]["configured"])
                self.assertFalse(result["control"]["online"])
                self.assertNotEqual(self.device(result, "control")["label"], "정상")
                self.assertNotEqual(result["watchdog"]["status"], "NORMAL")

    def test_control_ble_faults_recover_without_modifying_vision_or_control_permissions(self):
        base = dict(source="control_ble", schema_version=1, state="ONLINE", online=True,
                    connected=True, heartbeat_at=self.now.isoformat(), heartbeat_age_sec=0.1,
                    heartbeat_timeout_sec=3.0, pid=444, ack_verified=False,
                    device_name="ESP32C3_EXCAVATOR")
        with patch.object(web, "CONTROL_BLE_ENABLED", True):
            for fault in (
                {"state": "WAITING_HEARTBEAT", "online": False, "heartbeat_at": None, "heartbeat_age_sec": None},
                {"state": "HEARTBEAT_TIMEOUT", "online": False, "heartbeat_age_sec": 3.1},
                {"state": "DISCONNECTED", "online": False, "connected": False},
                {"state": "ERROR", "online": False, "last_error": "notify failed"},
            ):
                with self.subTest(fault=fault):
                    self.write_control(**{**base, **fault})
                    failed = self.get_state()
                    self.assertFalse(failed["control"]["online"])
                    self.assertNotEqual(self.device(failed, "control")["label"], "정상")
                    self.assertNotEqual(failed["watchdog"]["status"], "NORMAL")
                    self.write_control(**base)
                    healthy = self.get_state()
                    self.assertTrue(healthy["control"]["online"])
                    self.assertEqual(self.device(healthy, "control")["label"], "정상")
                    self.assertEqual(healthy["control"]["gate"], "BLOCKED")
                    self.assertFalse(healthy["control"]["ack_verified"])
                    self.assert_vision_normal(healthy)

    def test_control_ble_frozen_online_snapshot_expires_before_publication_limit(self):
        self.write_control(source="control_ble", schema_version=1, state="ONLINE", online=True,
                           connected=True, heartbeat_at=(self.now - timedelta(seconds=3.5)).isoformat(),
                           heartbeat_age_sec=1.5, heartbeat_timeout_sec=3.0, pid=444,
                           timestamp=(self.now - timedelta(seconds=2)).isoformat())
        with patch.object(web, "CONTROL_BLE_ENABLED", True):
            stale = self.get_state()
            self.assertFalse(stale["control"]["online"])
            self.assertEqual(stale["control"]["link_status"], "HEARTBEAT_TIMEOUT")
            self.assertGreater(stale["control"]["heartbeat_age_sec"], 3.0)

    def get_state(self):
        before = {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                  for p in self.root.iterdir() if p.is_file()}
        self.clock.reset_mock()
        self.nrf.reset_mock()
        self.btd.reset_mock()
        response = self.client.get("/api/state")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        after = {p.name: (p.read_bytes(), p.stat().st_mtime_ns)
                 for p in self.root.iterdir() if p.is_file()}
        self.assertEqual(after, before, "A health read must preserve all status files")
        self.clock.assert_called_once_with()
        self.nrf.assert_called_once_with()
        self.btd.assert_called_once_with()
        for guard in self.guards:
            guard.assert_not_called()
        return response.get_json()

    @staticmethod
    def device(state, key):
        return next(item for item in state["devices"] if item["key"] == key)

    @staticmethod
    def node(state, name):
        return next(item for item in state["nodes"] if item["name"] == name)

    def assert_vision_normal(self, state):
        self.assertTrue(state["vision"]["online"])
        self.assertEqual(state["vision"]["link_status"], "NORMAL")
        self.assertEqual(self.device(state, "vision")["label"], "정상")
        self.assertEqual(self.node(state, "Vision")["status"], "ONLINE")
        self.assertNotIn("수동", state["vision"]["link_detail"])
        self.assertNotIn("수동", self.node(state, "Vision")["detail"])
        self.assertEqual(state["watchdog"]["status"], "NORMAL")
        self.assertTrue(state["vision"]["manual_reset_required"])
        self.assertTrue(state["vision"]["recovery_pending"])
        self.assertTrue(state["vision"]["recovery_history"])
        self.assertTrue(state["vision"]["history_note"])
        self.assertFalse(state["vision"]["control_reenable_allowed"])

    def test_vision_fault_recovery_and_recurrence_keeps_history(self):
        cases = (
            {"watchdog_status": "COMM_LOST", "online": False},
            {"watchdog_status": "DEVICE_FAULT", "camera_ok": False},
            {"watchdog_status": "DEVICE_FAULT", "inference_ok": False},
            {"watchdog_status": "DEVICE_FAULT", "camera_ok": False, "inference_ok": False},
        )
        for fault in cases:
            with self.subTest(fault=fault):
                self.write_vision(**fault)
                broken = self.get_state()
                self.assertFalse(broken["vision"]["online"])
                self.assertEqual(self.device(broken, "vision")["label"], "장애")
                self.assertEqual(broken["broadcast"]["tone"], "warn")
                self.write_vision(boot_id="restarted-vision", heartbeat_seq=1)
                healthy = self.get_state()
                self.assert_vision_normal(healthy)
                self.assertNotEqual(healthy["broadcast"]["tone"], "warn")
                self.assertNotIn("수동", healthy["vision"]["reason"])
                self.write_vision(**fault)
                self.assertFalse(self.get_state()["vision"]["online"])

    def test_partial_camera_recovery_never_hides_remaining_inference_fault(self):
        self.write_vision(watchdog_status="DEVICE_FAULT", camera_ok=False, inference_ok=False)
        self.assertFalse(self.get_state()["vision"]["online"])
        # Even a contradictory NORMAL field cannot override the remaining fault.
        self.write_vision(camera_ok=True, inference_ok=False)
        result = self.get_state()
        self.assertEqual(result["vision"]["link_status"], "DEVICE_FAULT")
        self.assertFalse(result["vision"]["online"])
        self.write_vision()
        self.assert_vision_normal(self.get_state())

    def test_missing_corrupt_and_list_vision_files_do_not_inherit_normal(self):
        self.assert_vision_normal(self.get_state())
        for content in (None, "{broken", "[]", "{}"):
            with self.subTest(content=content):
                if content is None:
                    web.VISION_STATUS_JSON.unlink()
                else:
                    web.VISION_STATUS_JSON.write_text(content)
                state = self.get_state()
                self.assertFalse(state["vision"]["online"])
                self.assertNotEqual(self.device(state, "vision")["label"], "정상")
                self.assertNotEqual(state["watchdog"]["status"], "NORMAL")
                self.write_vision()
                self.assert_vision_normal(self.get_state())

    def test_fresh_file_mtime_cannot_refresh_stale_invalid_or_future_publication(self):
        for stamp in (
            (self.now - timedelta(seconds=30)).isoformat(),
            (self.now + timedelta(seconds=30)).isoformat(),
            "invalid-date",
        ):
            with self.subTest(stamp=stamp):
                self.write_vision(published_at=stamp, timestamp=self.now.isoformat())
                self.assertFalse(self.get_state()["vision"]["online"])
                self.write_vision()
                self.assert_vision_normal(self.get_state())

    def test_vision_frozen_age_crosses_timeout_before_publication_timeout(self):
        self.write_vision(
            published_at=(self.now - timedelta(seconds=2.5)).isoformat(),
            heartbeat_age_sec=1.1,
        )
        state = self.get_state()
        self.assertEqual(state["vision"]["link_status"], "COMM_LOST")
        self.assertAlmostEqual(state["vision"]["heartbeat_age_sec"], 3.6)
        self.assertEqual(state["vision"]["fault_component"], "COMMUNICATION")
        self.write_vision()
        self.assert_vision_normal(self.get_state())

    def test_remote_timestamp_does_not_control_local_heartbeat_freshness(self):
        self.write_vision(sent_at="1999-01-01T00:00:00+00:00")
        self.assert_vision_normal(self.get_state())

    def test_dead_publisher_is_not_healthy_even_with_new_normal_file(self):
        self.pid_alive.return_value = False
        broken = self.get_state()
        self.assertFalse(broken["vision"]["online"])
        self.assertFalse(broken["gas"]["online"])
        self.pid_alive.return_value = True
        self.write_vision()
        self.write_gas()
        self.assert_vision_normal(self.get_state())

    def test_gas_fault_reconnect_and_new_notify_recovery(self):
        for fault in ("DISCONNECTED", "RX_TIMEOUT", "ERROR"):
            with self.subTest(fault=fault):
                self.write_gas(watchdog_status=fault, ble_connected=False)
                self.assertEqual(self.device(self.get_state(), "gas")["label"], "장애")
                self.write_gas(watchdog_status="WAITING_FIRST_DATA", last_valid_rx_at=None,
                               seconds_since_valid_rx=None, ble_connected=True)
                self.assertFalse(self.get_state()["gas"]["online"])
                self.write_gas()
                healthy = self.get_state()
                self.assertTrue(healthy["gas"]["online"])
                self.assertEqual(self.device(healthy, "gas")["label"], "정상")
                self.assertEqual(healthy["gas"]["last_error"], "previous disconnect")
                self.assertNotIn("previous disconnect", healthy["gas"]["link_detail"])
                self.assertEqual(healthy["watchdog"]["status"], "NORMAL")

    def test_gas_normal_without_notify_or_connection_is_not_recovery(self):
        for changes in (
            {"ble_connected": False},
            {"last_valid_rx_at": None, "seconds_since_valid_rx": None},
            {"published_at": (self.now - timedelta(seconds=2.5)).isoformat(),
             "seconds_since_valid_rx": 0.8},
        ):
            with self.subTest(changes=changes):
                self.write_gas(**changes)
                self.assertFalse(self.get_state()["gas"]["online"])
        self.write_gas()
        self.assertTrue(self.get_state()["gas"]["online"])

    def test_control_faults_and_valid_online_recovery(self):
        cases = (
            ({"online": False}, "OFFLINE"),
            ({"timestamp": (self.now - timedelta(seconds=30)).isoformat()}, "TIMEOUT"),
            ({"timestamp": "broken"}, "INVALID_JSON"),
        )
        for changes, expected in cases:
            with self.subTest(changes=changes):
                self.write_control(**changes)
                state = self.get_state()
                self.assertEqual(self.node(state, "Safety / Control")["status"], expected)
                self.assertNotEqual(self.device(state, "control")["label"], "정상")
                self.assertNotEqual(state["watchdog"]["status"], "NORMAL")
                self.write_control()
                healthy = self.get_state()
                self.assertEqual(self.device(healthy, "control")["label"], "정상")
                self.assertEqual(healthy["watchdog"]["status"], "NORMAL")

    def test_missing_control_is_unknown_but_corrupt_configured_control_degrades_watchdog(self):
        web.CONTROL_STATUS_JSON.unlink()
        missing = self.get_state()
        self.assertEqual(self.node(missing, "Safety / Control")["status"], "LOCAL")
        self.assertEqual(self.device(missing, "control")["label"], "상태 확인 불가")
        web.CONTROL_STATUS_JSON.write_text("{broken")
        corrupt = self.get_state()
        self.assertEqual(self.node(corrupt, "Safety / Control")["status"], "INVALID_JSON")
        self.assertNotEqual(corrupt["watchdog"]["status"], "NORMAL")
        self.write_control()
        self.assertEqual(self.device(self.get_state(), "control")["label"], "정상")

    def test_usb_disconnect_reconnect_uses_one_current_observation(self):
        for present in (True, False, True):
            with self.subTest(present=present):
                self.nrf.return_value = present
                self.btd.return_value = present
                state = self.get_state()
                self.assertEqual(self.node(state, "nRF5340 / Auracast TX")["status"],
                                 "USB AUDIO" if present else "NOT DETECTED")
                self.assertTrue(web._health_last_seen["nrf_usb_audio"])
                self.assertEqual(self.device(state, "auracast")["label"],
                                 "방송 대기" if present else "장애")
                self.assertEqual({row["key"]: row["usb_ok"] for row in state["channels"]},
                                 {"BTD700": present, "BIG0": present, "BIG1": present})

    def test_controller_exit_and_new_process_restore_current_execution_state(self):
        self.assertTrue(self.get_state()["running"])
        self.process.poll.return_value = 7
        stopped = self.get_state()
        self.assertFalse(stopped["running"])
        self.assertFalse(stopped["audio"]["running"])
        self.assertEqual(stopped["mic"]["status"], "stopped")
        self.process.poll.return_value = None
        web.broadcast_process = self.process
        resumed = self.get_state()
        self.assertTrue(resumed["running"])
        self.assertTrue(resumed["audio"]["running"])
        self.assertEqual(resumed["mic"]["status"], "ready")
        self.assertEqual(self.device(resumed, "audio")["label"], "방송 대기")

    def test_health_recovery_keeps_danger_latch_event_and_control_restriction(self):
        self.write_vision(hazard_latched=True, event="VISION_DANGER", reason="person in danger zone")
        self.write_gas(gas_state="DANGER", esp_status="DANGER", mq=900)
        observation = {
            "available": True, "fresh": True, "risk": "DANGER", "hazard_latched": True,
            "episode_id": "retained-episode", "reset_allowed": False,
        }
        with patch.object(web, "VISION_HTTP_ENABLED", True), \
                patch.object(web.vision_http, "snapshot", return_value=observation), \
                patch.object(web.vision_relay, "snapshot", return_value={}):
            state = self.get_state()
        self.assert_vision_normal(state)
        self.assertEqual(self.device(state, "gas")["label"], "정상")
        self.assertEqual(state["gas"]["state"], "DANGER")
        self.assertEqual(state["gas"]["value"], 900)
        self.assertTrue(state["vision"]["event_active"])
        self.assertEqual(state["vision"]["reason"], "person in danger zone")
        self.assertEqual(state["system"]["status"], "EMERGENCY")
        self.assertTrue(state["vision_observation"]["hazard_latched"])
        self.assertFalse(state["vision_observation"]["reset_allowed"])
        self.assertEqual(state["vision_reset"]["scope"], "VISION_LATCH_ONLY")
        raw = json.loads(web.VISION_STATUS_JSON.read_text())
        self.assertTrue(raw["hazard_latched"])
        self.assertIsNone(raw["control_command"])
        self.assertFalse(raw["control_reenable_allowed"])


if __name__ == "__main__":
    unittest.main()
