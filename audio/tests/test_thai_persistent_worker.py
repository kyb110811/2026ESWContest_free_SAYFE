"""Model-free contracts for the isolated persistent Thai TTS worker."""

import ast
import io
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

from src.translation.language_support import get_language_capabilities
from src.tts import thai_persistent as client_module
from src.tts import thai_persistent_worker as worker_module


ROOT = Path(__file__).resolve().parents[1]
BACKUP = ROOT / "backup/th_persistent_worker_before_20261001_155618"


class FakeChunk:
    sample_rate = 22050
    sample_width = 2
    sample_channels = 1
    audio_int16_bytes = b"\x01\x00" * 2205
    audio_int16_array = range(2205)


class FakeConnection:
    def __init__(self, payload):
        self.payload = payload

    def makefile(self, _mode):
        return io.BytesIO(self.payload)


class ThaiPersistentWorkerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.output = self.root / "thai.wav"

    def test_capability_stays_non_broadcast(self):
        self.assertEqual(get_language_capabilities("th"), {
            "translation_supported": True,
            "tts_supported": True,
            "broadcast_supported": False,
        })

    def test_existing_standalone_wrappers_are_byte_identical_to_backup(self):
        for relative in ("src/tts/piper_th_wav.py", "src/tts/piper_wav.py"):
            self.assertEqual((ROOT / relative).read_bytes(), (BACKUP / relative).read_bytes())

    def test_existing_translation_and_slot_files_are_byte_identical_to_backup(self):
        for relative in ("src/translation/language_support.py",):
            self.assertEqual((ROOT / relative).read_bytes(), (BACKUP / relative).read_bytes())

    def test_worker_is_unix_socket_cpu_only_and_has_no_broadcast_import(self):
        source = (ROOT / "src/tts/thai_persistent_worker.py").read_text()
        self.assertIn("socket.AF_UNIX", source)
        self.assertIn("use_cuda=False", source)
        for forbidden in ("auracast_output", "foreign_slots", "nrf", "aplay"):
            self.assertNotIn(forbidden, source.lower())

    def test_client_uses_isolated_interpreter_without_environment_injection(self):
        source = (ROOT / "src/tts/thai_persistent.py").read_text()
        tree = ast.parse(source)
        self.assertIn('"-I", "-B"', source)
        self.assertIn('"PYTHONPATH", "PYTHONHOME", "LD_LIBRARY_PATH", "LD_PRELOAD"', source)
        restart = next(node for node in ast.walk(tree)
                       if isinstance(node, ast.FunctionDef) and node.name == "restart")
        self.assertFalse(any(isinstance(node, (ast.For, ast.While)) for node in ast.walk(restart)))

    def test_malformed_json_is_rejected_without_exception_escape(self):
        with self.assertRaisesRegex(ValueError, "malformed_json"):
            worker_module._read_request(FakeConnection(b"{bad json}\n"))

    def test_non_object_request_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "request_must_be_object"):
            worker_module._read_request(FakeConnection(b"[]\n"))

    def test_synthesis_writes_native_wav_and_safety_is_never_claimed(self):
        voice = Mock()
        voice.synthesize.return_value = [FakeChunk()]
        response = worker_module._synthesize(
            voice, object(), {
                "text": "ทดสอบ", "output_path": str(self.output), "timeout_sec": 5,
            }, True,
        )
        self.assertTrue(response["ok"])
        self.assertEqual(response["sample_rate"], 22050)
        self.assertAlmostEqual(response["duration_sec"], 0.1)
        self.assertTrue(response["first_synthesis"])
        self.assertTrue(self.output.is_file())

    def test_existing_output_is_not_overwritten(self):
        self.output.write_bytes(b"keep")
        voice = Mock()
        with self.assertRaisesRegex(FileExistsError, "output_exists"):
            worker_module._synthesize(
                voice, object(), {
                    "text": "ทดสอบ", "output_path": str(self.output), "timeout_sec": 5,
                }, False,
            )
        self.assertEqual(self.output.read_bytes(), b"keep")
        voice.synthesize.assert_not_called()

    def test_request_failure_is_contained(self):
        voice = Mock()
        voice.synthesize.side_effect = RuntimeError("one request failed")
        response, stop = worker_module._handle_request(
            voice, object(), {
                "text": "ทดสอบ", "output_path": str(self.output), "timeout_sec": 5,
            }, True,
        )
        self.assertFalse(response["ok"])
        self.assertIn("one request failed", response["error"])
        self.assertFalse(stop)

    def test_worker_timeout_is_contained(self):
        with patch.object(worker_module, "_synthesize", side_effect=worker_module.SynthesisTimedOut):
            response, stop = worker_module._handle_request(Mock(), object(), {}, True)
        self.assertEqual(response["error"], "synthesis_timeout")
        self.assertFalse(stop)

    def test_shutdown_is_explicit(self):
        response, stop = worker_module._handle_request(Mock(), object(), {"op": "shutdown"}, True)
        self.assertTrue(response["ok"])
        self.assertTrue(stop)

    def test_dead_worker_is_detected_before_connect(self):
        client = client_module.ThaiPersistentTtsClient()
        self.assertEqual(client.request({"op": "status"})["status"], "worker_dead")

    def test_client_invalid_text_and_existing_output_fail_closed(self):
        client = client_module.ThaiPersistentTtsClient()
        self.assertEqual(client.synthesize_wav(" ", self.output)["status"], "invalid_text")
        self.output.write_bytes(b"keep")
        self.assertEqual(client.synthesize_wav("ทดสอบ", self.output)["status"], "output_exists")
        self.assertEqual(self.output.read_bytes(), b"keep")

    def test_status_does_not_consume_first_synthesis_marker(self):
        response, stop = worker_module._handle_request(Mock(), object(), {"op": "status"}, True)
        self.assertTrue(response["ok"])
        self.assertEqual(response["status"], "ready")
        self.assertFalse(stop)


if __name__ == "__main__":
    unittest.main()
