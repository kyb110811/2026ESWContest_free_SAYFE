import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from src.ui import safety_web_final as web


def payload(status="NORMAL", age=0.0, pid=1, **extra):
    published = (datetime.now().astimezone() - timedelta(seconds=age)).isoformat()
    base = {"watchdog_status": status, "gas_state": "SAFE", "mq": 100,
            "published_at": published, "pid": pid, "ble_connected": True,
            "last_valid_rx_at": published, "seconds_since_valid_rx": 0.5}
    base.update(extra)
    return base


class GasLinkViewTests(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.path = Path(self._t.name) / "gas_status.json"

    def tearDown(self):
        self._t.cleanup()

    def status(self):
        return web._gas_link_view(self.path)["status"]

    def test_missing_file_not_normal(self):
        self.assertEqual(self.status(), "NO_FILE")

    def test_broken_json_not_normal(self):
        self.path.write_text("{not json")
        self.assertEqual(self.status(), "INVALID_JSON")

    def test_unknown_status_not_normal(self):
        self.path.write_text(json.dumps(payload("BOGUS")))
        self.assertEqual(self.status(), "INVALID_JSON")

    def test_fresh_live_normal(self):
        self.path.write_text(json.dumps(payload()))
        with patch.object(web, "_pid_alive", return_value=True):
            self.assertEqual(self.status(), "NORMAL")

    def test_stale_publish_not_normal(self):
        self.path.write_text(json.dumps(payload(age=60)))
        with patch.object(web, "_pid_alive", return_value=True):
            self.assertEqual(self.status(), "STATUS_STALE")

    def test_dead_worker_not_normal(self):
        self.path.write_text(json.dumps(payload()))
        with patch.object(web, "_pid_alive", return_value=False):
            self.assertEqual(self.status(), "WORKER_DEAD")

    def test_stopped_and_fault_states_pass_through(self):
        for s in ("STOPPED", "RX_TIMEOUT", "DISCONNECTED", "ERROR", "WAITING_FIRST_DATA"):
            self.path.write_text(json.dumps(payload(s)))
            with patch.object(web, "_pid_alive", return_value=True):
                self.assertEqual(self.status(), s)

    def test_final_state_not_normal_on_fault(self):
        saved = web.GAS_STATUS_JSON
        web.GAS_STATUS_JSON = self.path
        try:
            self.assertNotEqual(web._build_final_state()["watchdog"]["status"], "NORMAL")
            self.assertFalse(web._build_final_state()["gas"]["online"])
            self.path.write_text(json.dumps(payload()))
            with patch.object(web, "_pid_alive", return_value=True):
                st = web._build_final_state()
            self.assertTrue(st["gas"]["online"])
            self.assertEqual(st["gas"]["state"], "SAFE")
        finally:
            web.GAS_STATUS_JSON = saved


if __name__ == "__main__":
    unittest.main()
