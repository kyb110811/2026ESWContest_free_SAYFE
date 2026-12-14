"""Mocked launcher invariants; run the copied files inside RUN_ISOLATED.sh."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import demo_runtime as demo


class DemoLauncherTests(unittest.TestCase):
    def state(self):
        return {"telemetry": {key: str(demo.STATUS / name) for key, name in (
            ("vision_status_json", "vision_status.json"), ("gas_status_json", "gas_status.json"),
            ("control_status_json", "control_status.json"), ("events_jsonl", "events.jsonl"))},
            "broadcast_mode": {"mode": "building"}, "vision": {"online": True, "manual_reset_required": True},
            "gas": {"online": True}, "channels": [{"usb_ok": True}] * 3, "running": True,
            "mic": {"status": "ready"}, "watchdog": {"status": "NORMAL"}, "devices": [], "broadcast": {}}

    def test_foreign_port_owner_rejected(self):
        with patch.object(demo, "listening_pids", return_value={99}), \
                patch.object(demo, "owns_ui", return_value=False):
            with self.assertRaisesRegex(RuntimeError, "not owned"):
                demo.require_own_ui()

    def test_live_old_telemetry_path_rejected(self):
        state = self.state()
        state["telemetry"]["vision_status_json"] = "/home/user/output_finals_20261106/final_ui/vision_status.json"
        with self.assertRaisesRegex(RuntimeError, "unexpected telemetry"):
            demo.validate_state_paths(state)

    def test_current_health_normal_ignores_preserved_recovery_flag(self):
        with patch.object(demo, "require_own_ui", return_value=123), \
                patch.object(demo, "request_json", return_value=self.state()) as request, \
                patch.object(demo, "demo_processes", return_value=[]):
            result = demo.report(ui_only=True)
        self.assertEqual(result["result"], "SOFTWARE_READY")
        request.assert_called_once_with("/api/state")

    def test_full_stack_not_ready_if_worker_missing(self):
        with patch.object(demo, "require_own_ui", return_value=123), \
                patch.object(demo, "request_json", return_value=self.state()), \
                patch.object(demo, "demo_processes", return_value=[]), \
                patch.object(demo, "port_open", return_value=False):
            result = demo.report()
        self.assertEqual(result["result"], "NOT_READY")
        self.assertFalse(result["checks"]["worker_process"])

    def test_enabled_control_requires_live_direct_receiver(self):
        for control, expected in (
            ({}, "NOT_READY"),
            ({"configured": True, "online": False, "monitor_enabled": True, "source": "control_ble"}, "NOT_READY"),
            ({"configured": True, "online": True, "monitor_enabled": False, "source": "control_ble"}, "NOT_READY"),
            ({"configured": True, "online": True, "monitor_enabled": True, "source": "control_ble"}, "SOFTWARE_READY"),
        ):
            with self.subTest(control=control), \
                    patch.dict(demo.os.environ, {"SAYFE_CONTROL_BLE_ENABLED": "1"}), \
                    patch.object(demo, "require_own_ui", return_value=123), \
                    patch.object(demo, "request_json", return_value={**self.state(), "control": control}), \
                    patch.object(demo, "demo_processes", return_value=[]):
                self.assertEqual(demo.report(ui_only=True)["result"], expected)

    def test_vision_control_requires_selected_source_and_no_direct_ble(self):
        for control, expected in (
            ({}, "NOT_READY"),
            ({"online": True, "monitor_enabled": True, "source": "control_ble", "direct_ble_enabled": True}, "NOT_READY"),
            ({"online": False, "monitor_enabled": True, "source": "vision_http", "direct_ble_enabled": False}, "NOT_READY"),
            ({"online": True, "monitor_enabled": True, "source": "vision_http", "direct_ble_enabled": False}, "SOFTWARE_READY"),
        ):
            with self.subTest(control=control), \
                    patch.dict(demo.os.environ, {"SAYFE_CONTROL_STATUS_SOURCE": "vision_http", "SAYFE_CONTROL_BLE_ENABLED": "1"}), \
                    patch.object(demo, "require_own_ui", return_value=123), \
                    patch.object(demo, "request_json", return_value={**self.state(), "control": control}), \
                    patch.object(demo, "demo_processes", return_value=[]):
                result = demo.report(ui_only=True)
                self.assertEqual(result["result"], expected)
                self.assertNotIn("control_ble_monitor", result["checks"])

    def test_heartbeat_control_requires_receiver_file_source(self):
        base = {"online": True, "monitor_enabled": True, "source": "vision_heartbeat",
                "direct_ble_enabled": False, "source_file": str(demo.STATUS / 'vision_status.json')}
        for changes, expected in (({}, "SOFTWARE_READY"), ({"source": "vision_http"}, "NOT_READY"),
                                  ({"online": False}, "NOT_READY"), ({"source_file": "wrong.json"}, "NOT_READY")):
            with self.subTest(changes=changes), \
                    patch.dict(demo.os.environ, {"SAYFE_CONTROL_STATUS_SOURCE": "vision_heartbeat", "SAYFE_CONTROL_BLE_ENABLED": "1"}), \
                    patch.object(demo, "require_own_ui", return_value=123), \
                    patch.object(demo, "request_json", return_value={**self.state(), "control": {**base, **changes}}), \
                    patch.object(demo, "demo_processes", return_value=[]):
                result = demo.report(ui_only=True)
                self.assertEqual(result["result"], expected)
                self.assertNotIn("control_ble_monitor", result["checks"])

    def test_already_running_demo_is_idempotent_and_sends_no_post(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(demo, "STATUS", Path(tmp)), \
                patch.object(demo, "validate_environment"), \
                patch.object(demo, "validate_state_paths"), \
                patch.object(demo, "port_open", return_value=True), \
                patch.object(demo, "require_own_ui", return_value=123), \
                patch.object(demo, "request_json", return_value={"running": True}) as request, \
                patch.object(demo, "report", return_value={"result": "SOFTWARE_READY"}), \
                patch.object(demo.subprocess, "Popen") as launch:
            self.assertEqual(demo.start(ui_only=False, wait=0), 0)
        launch.assert_not_called()
        request.assert_called_once_with("/api/state")

    def test_new_controller_start_uses_exact_three_outputs(self):
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(demo, "STATUS", Path(tmp)), \
                patch.object(demo, "validate_environment"), \
                patch.object(demo, "validate_state_paths"), \
                patch.object(demo, "port_open", side_effect=lambda port: port == 15000), \
                patch.object(demo, "require_own_ui", return_value=123), \
                patch.object(demo, "request_json", side_effect=[{"running": False}, {"ok": True}]) as request, \
                patch.object(demo, "report", return_value={"result": "SOFTWARE_READY"}), \
                patch.object(demo.subprocess, "Popen") as launch:
            self.assertEqual(demo.start(ui_only=False, wait=0), 0)
        launch.assert_not_called()
        self.assertEqual(request.call_args_list[-1].args,
            ("/api/start", {"outputs": ["BTD700", "BIG0", "BIG1"]}))


if __name__ == "__main__":
    unittest.main()
