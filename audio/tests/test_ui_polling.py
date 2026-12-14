"""Exercise production polling JavaScript, not a Python reimplementation."""
import json
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from src.ui import broadcast_view as bv
from src.ui import safety_web_final as web
from src.ui.vision_bridge import VisionStatusBridge, summarize_vision_status


ROOT = Path(__file__).resolve().parents[1]


def actual_api_fixtures(root):
    """Actual file-to-Flask snapshots and production main views; no services."""
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    with ExitStack() as stack:
        for name in ("VISION_STATUS_JSON", "GAS_STATUS_JSON", "CONTROL_STATUS_JSON",
                     "ADMIN_MIC_STATE_JSON", "EVENTS_JSONL", "LOG_CSV"):
            stack.enter_context(patch.object(web, name, root / name))
        stack.enter_context(patch.object(web, "FINAL_UI_DIR", root))
        stack.enter_context(patch.object(web, "VISION_HTTP_ENABLED", False))
        stack.enter_context(patch.object(web, "_health_now", return_value=now))
        stack.enter_context(patch.object(web, "_health_last_seen", {
            "web": None, "audio": None, "nrf_usb_audio": None}))
        for name in ("_pid_alive", "_nrf_usb_audio_present", "_btd700_usb_audio_present"):
            stack.enter_context(patch.object(web, name, return_value=True))
        running = stack.enter_context(patch.object(web, "_controller_running", return_value=False))
        stack.enter_context(patch.object(web.fast_path_timing, "timing_path", return_value=root / "timing"))
        client = web.app.test_client()
        default = client.get("/api/state").get_json()
        web.VISION_STATUS_JSON.write_text(json.dumps({
            "watchdog_status": "NORMAL", "online": True, "published_at": stamp,
            "heartbeat_age_sec": 0.1, "heartbeat_timeout_sec": 3.5,
            "camera_ok": True, "inference_ok": True,
            "manual_reset_required": True, "recovery_pending": True,
        }), encoding="utf-8")
        web.GAS_STATUS_JSON.write_text(json.dumps({
            "watchdog_status": "NORMAL", "published_at": stamp, "pid": 1,
            "ble_connected": True, "seconds_since_valid_rx": 0.1,
            "last_valid_rx_at": stamp, "rx_timeout_sec": 3.0,
        }), encoding="utf-8")
        web.CONTROL_STATUS_JSON.write_text(json.dumps({"timestamp": stamp, "online": True}), encoding="utf-8")
        running.return_value = True
        recovered = client.get("/api/state").get_json()
        assert recovered["vision"]["link_status"] == "NORMAL"
        assert recovered["watchdog"]["status"] == "NORMAL"
        general = bv.build_broadcast_view(now=now.timestamp(), groups=[], running=True,
            mic_status="listening", admin=None, problems=[])
        group = bv.describe_group([{"journal_id": "schema-test", "stage": "REQUESTED",
            "kind": "FIRE", "zone": "A", "timestamp": stamp}], now=now.timestamp())
        emergency = bv.build_broadcast_view(now=now.timestamp(), groups=[group], running=True,
            mic_status="ready", admin=None, problems=[])
        unavailable = VisionStatusBridge().snapshot()
        observed = {**summarize_vision_status({"hazard_latched": True,
            "episode_id": "schema-episode", "site_state": "SAFE", "risk": "DANGER",
            "observation": "OBSERVING", "observation_fault": False,
            "inference_alive": True, "running": True, "reset_allowed": True,
            "cameras": [{"id": cid, "observation_valid": True} for cid in ("CAM1", "CAM2")]}),
            "available": True, "fresh": True}
        return [{"name": "default API standby", "data": default},
                {"name": "recovered API", "data": recovered},
                {"name": "production general view", "data": {**recovered, "broadcast": general}},
                {"name": "production emergency view", "data": {**recovered, "broadcast": emergency}},
                {"name": "HTTP unavailable snapshot", "data": {**recovered, "vision_observation": unavailable}},
                {"name": "HTTP summarized fresh LATCH", "data": {**recovered, "vision_observation": observed}},
                {"name": "HTTP LATCH without episode ID", "data": {**recovered,
                    "vision_observation": {**observed, "episode_id": ""}}}]


class UiPollingJavaScriptTests(unittest.TestCase):
    def test_production_polling_transitions(self):
        engine = shutil.which("gjs")
        self.assertIsNotNone(engine, "GJS is required to verify frontend behavior")
        with tempfile.TemporaryDirectory() as tmp:
            report = Path(tmp) / "report.json"
            fixture = Path(tmp) / "api_fixtures.json"
            fixture.write_text(json.dumps(actual_api_fixtures(Path(tmp))), encoding="utf-8")
            result = subprocess.run(
                [engine, str(ROOT / "scripts/test_ui_polling_gjs.js"),
                 str(ROOT / "src/ui/safety_web_final.py"), str(report), str(fixture)],
                text=True, capture_output=True, timeout=30, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            data = json.loads(report.read_text(encoding="utf-8"))
            self.assertEqual(data["total"], 12)
            for case in data["cases"]:
                with self.subTest(case=case["name"]):
                    self.assertTrue(case["passed"], case.get("error"))


if __name__ == "__main__":
    unittest.main()
