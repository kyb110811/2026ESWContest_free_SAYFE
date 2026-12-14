"""Vision's controller fields stay separate from HTTP freshness and permission."""
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading
import unittest
from urllib.error import URLError

from src.ui.vision_bridge import VisionStatusBridge, summarize_vision_status


def payload(**changes):
    raw = {
        "risk": "SAFE", "site_state": "SAFE", "cameras": [],
        "control_connected": True, "control_status": "OK",
        "hazard_latched": True, "restriction_required": True,
        "excavator_ble": {
            "connected": True, "online": True, "status": "OK",
            "connection_state": "CONNECTED", "heartbeat_status": "ONLINE",
            "heartbeat_age_sec": 0.123456, "heartbeat_timeout_sec": 3.0,
            "last_heartbeat_at": "2026-11-06T00:00:00Z", "enabled": True, "fault": False,
            "last_error": None, "last_sent": "excavator_danger", "ack_verified": False,
            "name": "ESP32C3_EXCAVATOR", "address": "00:11:22:33:44:55",
        },
    }
    raw.update(changes)
    return raw


class ControlMappingTests(unittest.TestCase):
    def test_rich_mapping_preserves_communication_and_restriction_evidence(self):
        raw = payload()
        before = deepcopy(raw)
        result = summarize_vision_status(raw)
        control = result["control"]
        self.assertTrue(control["present"])
        self.assertEqual(control["invalid_fields"], [])
        self.assertTrue(control["connected"])
        self.assertTrue(control["ble_connected"])
        self.assertTrue(control["online"])
        self.assertFalse(control["fault"])
        self.assertTrue(control["hazard_latched"])
        self.assertTrue(control["restriction_required"])
        self.assertFalse(control["ack_verified"])
        self.assertEqual(control["last_sent"], "excavator_danger")
        self.assertEqual(control["heartbeat_age_sec"], 0.123456)
        self.assertEqual(control["heartbeat_at"], "2026-11-06T00:00:00Z")
        self.assertEqual(control["device_address"], "00:11:22:33:44:55")
        self.assertEqual(raw, before)
        self.assertNotIn("control_command", result)

    def test_missing_fields_remain_unknown(self):
        control = summarize_vision_status({})["control"]
        self.assertFalse(control["present"])
        self.assertFalse(control["invalid"])
        for field in ("connected", "ble_connected", "online", "fault", "enabled", "status",
                      "ack_verified", "hazard_latched", "restriction_required", "heartbeat_age_sec"):
            self.assertIsNone(control[field], field)

    def test_contradictory_top_and_ble_fields_are_not_collapsed(self):
        raw = payload()
        raw["excavator_ble"].update(connected=False, online=False, fault=True, status="ERROR")
        control = summarize_vision_status(raw)["control"]
        self.assertTrue(control["control_connected"])
        self.assertTrue(control["connected"])
        self.assertFalse(control["ble_connected"])
        self.assertFalse(control["online"])
        self.assertTrue(control["fault"])
        self.assertEqual(control["status"], "OK")
        self.assertEqual(control["ble_status"], "ERROR")

    def test_ble_fallback_only_when_top_field_absent(self):
        raw = payload()
        del raw["control_connected"]
        del raw["control_status"]
        control = summarize_vision_status(raw)["control"]
        self.assertTrue(control["connected"])
        self.assertEqual(control["status"], "OK")
        raw.update(control_connected=None, control_status=None)
        control = summarize_vision_status(raw)["control"]
        self.assertIsNone(control["connected"])
        self.assertIsNone(control["status"])

    def test_malformed_booleans_never_become_healthy(self):
        for bad in (1, 0, "true", "false", [], {}):
            with self.subTest(bad=bad):
                raw = payload(control_connected=bad)
                raw["excavator_ble"].update(online=bad, connected=bad, fault=bad,
                                            enabled=bad, ack_verified=bad)
                result = summarize_vision_status(raw)
                control = result["control"]
                self.assertEqual(result["risk"], "SAFE")
                self.assertTrue(control["invalid"])
                self.assertIn("control_connected", control["invalid_fields"])
                for name in ("connected", "ble_connected", "online", "fault", "enabled", "ack_verified"):
                    self.assertIsNone(control[name], name)

    def test_bad_age_or_timeout_is_recorded_without_nan_in_normalized_object(self):
        for field in ("heartbeat_age_sec", "heartbeat_timeout_sec"):
            for value in (-1, True, "0", float("inf"), float("nan"), 10**500):
                with self.subTest(field=field, value=value):
                    raw = payload()
                    raw["excavator_ble"][field] = value
                    control = summarize_vision_status(raw)["control"]
                    self.assertIsNone(control[field])
                    self.assertIn("excavator_ble." + field, control["invalid_fields"])
                    json.dumps(control, allow_nan=False)
        raw = payload()
        raw["excavator_ble"].update(heartbeat_age_sec=0, heartbeat_timeout_sec=0)
        control = summarize_vision_status(raw)["control"]
        self.assertEqual(control["heartbeat_age_sec"], 0)
        self.assertIsNone(control["heartbeat_timeout_sec"])

    def test_malformed_ble_and_text_have_explicit_invalid_marker(self):
        for bad in ([], "CONNECTED", 1):
            with self.subTest(bad=bad):
                control = summarize_vision_status({"excavator_ble": bad})["control"]
                self.assertTrue(control["present"])
                self.assertIn("excavator_ble", control["invalid_fields"])
        control = summarize_vision_status(payload(control_status={"state": "OK"}))["control"]
        self.assertIsNone(control["status"])
        self.assertIn("control_status", control["invalid_fields"])

    def test_actual_disconnected_schema_preserves_fault_and_unknown_heartbeat(self):
        raw = payload(control_connected=False, control_status="ERROR")
        raw["excavator_ble"].update(connected=False, online=False, status="ERROR",
            fault=True, connection_state="DISCONNECTED", heartbeat_status="DISCONNECTED",
            heartbeat_age_sec=None, last_heartbeat_at=None,
            last_error="지정된 굴착기 ESP32 MAC/이름을 찾을 수 없습니다")
        control = summarize_vision_status(raw)["control"]
        self.assertFalse(control["connected"])
        self.assertFalse(control["invalid"])
        self.assertEqual(control["heartbeat_status"], "DISCONNECTED")
        self.assertIsNone(control["heartbeat_age_sec"])
        self.assertIn("ESP32", control["last_error"])


class ControlTransportTests(unittest.TestCase):
    def test_failure_fresh_cache_and_recovery_have_separate_transport_evidence(self):
        clock = [10.0]
        items = [payload(), URLError("offline"), payload()]
        def fetch():
            item = items.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        bridge = VisionStatusBridge(fetch=fetch, mono=lambda: clock[0])
        self.assertIsNone(bridge.snapshot()["last_fetch_ok"])
        self.assertTrue(bridge.poll_once())
        good = bridge.snapshot()
        self.assertTrue(good["last_fetch_ok"])
        self.assertIsNone(good["poll_error"])
        self.assertTrue(good["received_at"].endswith("+00:00"))
        clock[0] += 1
        self.assertFalse(bridge.poll_once())
        cached = bridge.snapshot()
        # Preserve the existing Vision card contract, expose failure for Control.
        self.assertTrue(cached["fresh"])
        self.assertEqual(cached["risk"], "SAFE")
        self.assertIsNone(cached["error"])
        self.assertFalse(cached["last_fetch_ok"])
        self.assertIn("offline", cached["poll_error"])
        self.assertEqual(cached["received_at"], good["received_at"])
        self.assertEqual(cached["age_sec"], 1)
        clock[0] += 1
        self.assertTrue(bridge.poll_once())
        self.assertTrue(bridge.snapshot()["last_fetch_ok"])
        self.assertIsNone(bridge.snapshot()["poll_error"])
        self.assertEqual(bridge.snapshot()["age_sec"], 0)

    def test_stale_snapshot_drops_old_control_evidence(self):
        clock = [0]
        bridge = VisionStatusBridge(fetch=payload, mono=lambda: clock[0], stale_sec=5)
        bridge.poll_once()
        clock[0] = 5.01
        stale = bridge.snapshot()
        self.assertFalse(stale["fresh"])
        self.assertFalse(stale["available"])
        self.assertNotIn("control", stale)
        self.assertEqual(stale["risk"], "UNKNOWN")

    def test_real_http_only_gets_status_and_transports_controller_fields(self):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                calls.append((self.command, self.path))
                body = json.dumps(payload()).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=lambda: server.serve_forever(poll_interval=.01), daemon=True)
        thread.start()
        try:
            bridge = VisionStatusBridge(host="127.0.0.1", port=server.server_port)
            self.assertTrue(bridge.poll_once())
            self.assertTrue(bridge.snapshot()["control"]["connected"])
            self.assertTrue(bridge.snapshot()["last_fetch_ok"])
            self.assertEqual(calls, [("GET", "/api/status")])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
