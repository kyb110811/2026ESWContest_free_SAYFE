import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from src.ui import safety_web_final as web


class VisionWatchdogUiTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.saved = {
            "VISION_STATUS_JSON": web.VISION_STATUS_JSON,
            "CONTROL_STATUS_JSON": web.CONTROL_STATUS_JSON,
            "GAS_STATUS_JSON": web.GAS_STATUS_JSON,
        }
        root = Path(self.temporary.name)
        web.VISION_STATUS_JSON = root / "vision_status.json"
        web.CONTROL_STATUS_JSON = root / "control_status.json"
        web.GAS_STATUS_JSON = root / "gas_status.json"

    def tearDown(self):
        for name, value in self.saved.items():
            setattr(web, name, value)
        self.temporary.cleanup()

    def write_vision(self, status, **extra):
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        payload = {
            "watchdog_status": status,
            "online": status == "NORMAL",
            "timestamp": now,
            "published_at": now,
            "last_heartbeat_at": now,
            "heartbeat_age_sec": 0.1,
            "heartbeat_timeout_sec": 3.5,
            "event": "NONE",
            "camera_ok": status == "NORMAL",
            "inference_ok": status == "NORMAL",
            "control_reenable_allowed": False,
        }
        payload.update(extra)
        web.VISION_STATUS_JSON.write_text(json.dumps(payload), encoding="utf-8")

    def test_comm_lost_is_visible_and_not_online(self):
        self.write_vision(
            "COMM_LOST",
            fault_component="COMMUNICATION",
            fault_reason="no heartbeat",
        )
        state = web._build_final_state()
        self.assertFalse(state["vision"]["online"])
        self.assertEqual(state["vision"]["link_status"], "COMM_LOST")
        self.assertEqual(state["system"]["status"], "COMM_LOST")
        self.assertEqual(state["watchdog"]["status"], "COMM_LOST")

    def test_device_fault_component_is_exposed(self):
        self.write_vision(
            "DEVICE_FAULT",
            fault_component="INFERENCE",
            fault_reason="inference heartbeat stale",
        )
        state = web._build_final_state()
        self.assertEqual(state["vision"]["link_status"], "DEVICE_FAULT")
        self.assertEqual(state["vision"]["fault_component"], "INFERENCE")
        self.assertEqual(state["system"]["status"], "DEVICE_FAULT")
        self.assertFalse(state["vision"]["control_reenable_allowed"])

    def test_normal_health_still_does_not_authorize_control(self):
        self.write_vision("NORMAL", camera_ok=True, inference_ok=True)
        state = web._build_final_state()
        self.assertTrue(state["vision"]["online"])
        self.assertEqual(state["vision"]["link_status"], "NORMAL")
        self.assertFalse(state["vision"]["control_reenable_allowed"])


if __name__ == "__main__":
    unittest.main()
