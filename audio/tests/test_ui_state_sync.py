from __future__ import annotations

import json
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.ui import safety_web_final as web


class UiStateSyncTests(unittest.TestCase):
    def setUp(self):
        self._saved_process = web.broadcast_process
        self._saved_state = dict(web.state)
        self._saved_paths = {
            "ADMIN_MIC_STATE_JSON": web.ADMIN_MIC_STATE_JSON,
            "LOG_CSV": web.LOG_CSV,
            "VISION_STATUS_JSON": web.VISION_STATUS_JSON,
            "CONTROL_STATUS_JSON": web.CONTROL_STATUS_JSON,
            "GAS_STATUS_JSON": web.GAS_STATUS_JSON,
        }
        self._temporary = tempfile.TemporaryDirectory()
        root = Path(self._temporary.name)
        web.ADMIN_MIC_STATE_JSON = root / "admin_mic_state.json"
        web.LOG_CSV = root / "safe_path_log.csv"
        web.VISION_STATUS_JSON = root / "vision_status.json"
        web.CONTROL_STATUS_JSON = root / "control_status.json"
        web.GAS_STATUS_JSON = root / "gas_status.json"
        web.broadcast_process = None
        web.state.update({
            "running": False,
            "languages": ["ko", "zh", "vi"],
            "started_at": None,
            "mic_session_id": None,
        })
        self.client = web.app.test_client()

    def tearDown(self):
        web.broadcast_process = self._saved_process
        web.state.clear()
        web.state.update(self._saved_state)
        for name, value in self._saved_paths.items():
            setattr(web, name, value)
        self._temporary.cleanup()

    def _process(self, pid=4242, session_id="web-session-current", alive=True):
        process = Mock()
        process.pid = pid
        process.poll.return_value = None if alive else 7
        setattr(process, web._MIC_SESSION_ATTR, session_id)
        return process

    def _write_mic_state(self, *, status, pid, session_id):
        web.ADMIN_MIC_STATE_JSON.write_text(
            json.dumps({
                "status": status,
                "pid": pid,
                "session_id": session_id,
                "timestamp": "2026-10-26T12:00:00.000+09:00",
            }),
            encoding="utf-8",
        )

    def _get_state(self):
        with patch.object(web, "_nrf_usb_audio_present", return_value=False):
            response = self.client.get("/api/state")
        self.assertEqual(response.status_code, 200)
        return response.get_json()

    def test_alive_process_repairs_running_and_current_ready_session(self):
        session_id = "web-session-current"
        web.broadcast_process = self._process(session_id=session_id)
        web.state["running"] = False
        web.state["mic_session_id"] = None
        self._write_mic_state(status="ready", pid=4242, session_id=session_id)

        payload = self._get_state()

        self.assertTrue(payload["running"])
        self.assertEqual(payload["mic"]["status"], "ready")
        self.assertEqual(web.state["mic_session_id"], session_id)

    def test_api_start_repairs_state_before_reporting_already_running(self):
        session_id = "web-session-current"
        web.broadcast_process = self._process(session_id=session_id)
        web.state["running"] = False
        web.state["mic_session_id"] = None

        # Exercise the already-running branch with the gate mocked; never
        # enable real devices or permit a process launch in an isolated test.
        with patch.object(web, "hardware_enabled", return_value=True), \
                patch.object(web.subprocess, "Popen") as launch:
            response = self.client.post(
                "/api/start",
                json={"languages": ["ko", "zh", "vi"]},
            )
        launch.assert_not_called()

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json()["error"], "이미 방송이 실행 중입니다.")
        self.assertTrue(web.state["running"])
        self.assertEqual(web.state["mic_session_id"], session_id)

    def test_dead_process_reports_stopped_and_clears_session(self):
        web.broadcast_process = self._process(alive=False)
        web.state["running"] = True
        web.state["mic_session_id"] = "web-session-current"
        self._write_mic_state(
            status="ready",
            pid=4242,
            session_id="web-session-current",
        )

        payload = self._get_state()

        self.assertFalse(payload["running"])
        self.assertEqual(payload["mic"], {"status": "stopped", "timestamp": None})
        self.assertIsNone(web.broadcast_process)
        self.assertIsNone(web.state["mic_session_id"])

    def test_stale_pid_or_session_never_reports_ready(self):
        session_id = "web-session-current"
        web.broadcast_process = self._process(session_id=session_id)

        stale_values = (
            {"pid": 9999, "session_id": session_id},
            {"pid": 4242, "session_id": "old-session"},
        )
        for stale in stale_values:
            with self.subTest(stale=stale):
                self._write_mic_state(status="ready", **stale)
                payload = self._get_state()
                self.assertTrue(payload["running"])
                self.assertEqual(
                    payload["mic"],
                    {"status": "starting", "timestamp": None},
                )

    def test_stopped_file_does_not_turn_a_live_broadcast_off(self):
        session_id = "web-session-current"
        web.broadcast_process = self._process(session_id=session_id)
        self._write_mic_state(status="stopped", pid=4242, session_id=session_id)

        payload = self._get_state()

        self.assertTrue(payload["running"])
        self.assertEqual(payload["mic"]["status"], "starting")

    def test_one_shot_ready_request_uses_mocked_signal_and_marks_requested(self):
        session_id = "web-session-current"
        web.broadcast_process = self._process(session_id=session_id)
        web.state["running"] = False
        self._write_mic_state(status="ready", pid=4242, session_id=session_id)

        with patch.object(web, "hardware_enabled", return_value=True), \
                patch.object(web.os, "kill") as send_signal:
            response = self.client.post("/api/mic/start")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"ok": True, "status": "requested"})
        send_signal.assert_called_once_with(4242, signal.SIGUSR1)
        mic_state = json.loads(web.ADMIN_MIC_STATE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(mic_state["status"], "requested")
        self.assertEqual(mic_state["pid"], 4242)
        self.assertEqual(mic_state["session_id"], session_id)

    def test_disabled_hardware_gate_blocks_start_and_mic_without_commands(self):
        with patch.object(web, "hardware_enabled", return_value=False), \
                patch.object(web.subprocess, "Popen") as launch, \
                patch.object(web.os, "kill") as send_signal:
            for endpoint in ("/api/start", "/api/mic/start"):
                with self.subTest(endpoint=endpoint):
                    response = self.client.post(endpoint, json={})
                    self.assertEqual(response.status_code, 403)
            launch.assert_not_called()
            send_signal.assert_not_called()

    def test_stop_failure_does_not_report_a_live_process_as_stopped(self):
        process = self._process()
        web.broadcast_process = process
        web.state["running"] = True
        web.state["mic_session_id"] = "web-session-current"

        with patch.object(web.os, "getpgid", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                web.stop_broadcast_process()

        self.assertIs(web.broadcast_process, process)
        self.assertTrue(web.state["running"])
        self.assertEqual(web.state["mic_session_id"], "web-session-current")

    def test_mic_off_wording_is_reserved_for_broadcast_stopped(self):
        self.assertIn(
            "MIC OFF · 방송 시스템을 먼저 시작해주세요.",
            web.HTML,
        )
        self.assertNotIn("MIC OFF · Worker 초기화 중", web.HTML)
        self.assertNotIn("MIC OFF · STT / 번역 / 방송 처리 중", web.HTML)


if __name__ == "__main__":
    unittest.main()
