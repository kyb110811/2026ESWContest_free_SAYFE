"""Korean stays on BTD700; translated Chinese/Vietnamese use their matching nRF BIGs."""
import ast
import json
import os
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from src.safety import fast_path


class AutomaticEventRoutingTests(unittest.TestCase):
    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        self.playback = Mock()
        self.playback.enqueue_slot_wav.return_value = 40
        self.playback.pending_slot_chunks.return_value = {}
        self.assignment = Mock()
        self.assignment.slot_for.side_effect = {"zh": "FOREIGN_A", "vi": "FOREIGN_B"}.__getitem__

    def test_event_zone_does_not_change_language_or_output_routing(self):
        for zone in ("A", "B", None):
            fast_path._reset_event_state_for_tests()
            self.playback.reset_mock()
            self.assignment.reset_mock()
            with self.subTest(zone=zone), \
                 patch.object(fast_path, "get_fast_path_wav_map", return_value={
                     "ko": Path("/mock/korean.wav"), "zh": Path("/mock/chinese.wav"),
                     "vi": Path("/mock/vietnamese.wav")}), \
                 patch.object(fast_path, "_wav_seconds", return_value=1.0), \
                 patch.object(fast_path, "get_auracast_playback", return_value=self.playback), \
                 patch.object(fast_path, "request_korean_fast_path", return_value=True) as btd, \
                 patch("src.audio.foreign_slots.runtime_assignment", return_value=(self.assignment, None)), \
                 patch.object(fast_path, "new_journal_id", return_value="test-id"), \
                 patch.object(fast_path, "_warn_if_nrf_not_ready", return_value=None), \
                 patch("builtins.print"):
                result = fast_path._trigger_building_fast_path_core("EXPLOSION_SUSPECTED", zone)

            self.assertEqual(result["output_targets"], ["BTD700", "BIG0", "BIG1"])
            self.assertEqual(result["routes"], ["ko", "zh", "vi"])
            self.assertTrue(result["ko_requested"])
            btd.assert_called_once_with(Path("/mock/korean.wav"), language="ko", zone="ALL", request_id="test-id")
            self.assertEqual([call.args for call in self.playback.enqueue_slot_wav.call_args_list], [
                ("FOREIGN_A", Path("/mock/chinese.wav")),
                ("FOREIGN_B", Path("/mock/vietnamese.wav")),
            ])


class MicrophoneRoutingTests(unittest.TestCase):
    def test_original_mic_wav_goes_to_btd_and_translations_go_to_big0_big1(self):
        from tests.test_stale_general_discard import _setup

        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        namespace, _ = _setup()
        namespace["OUTPUT_LANGUAGES"] = ("zh", "vi")
        namespace["PTT_OUTPUTS"] = ("BTD700", "BIG0", "BIG1")
        namespace["PTT_BIG_OUTPUTS"] = ("BIG0", "BIG1")
        with patch("builtins.print"):
            status = namespace["process_wav"](Path("/mock/korean_microphone.wav"))

        self.assertEqual(status, "ok")
        namespace["send_general_to_btd700"].assert_called_once_with(Path("/mock/korean_microphone.wav"))
        self.assertEqual({call.args[0] for call in namespace["run_one_tts_streaming"].call_args_list}, {"zh", "vi"})

    def test_btd_general_request_keeps_korean_language_and_original_wav_path(self):
        source = (Path(__file__).resolve().parents[1] / "scripts" / "ui_gpu_worker.py").read_text()
        function = next(node for node in ast.parse(source).body
                        if isinstance(node, ast.FunctionDef) and node.name == "send_general_to_btd700")
        isolated_function = ast.Module(body=[function], type_ignores=[])
        namespace = {"os": os, "json": json}
        exec(compile(isolated_function, "ui_gpu_worker.py", "exec"), namespace)
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        self.addCleanup(os.close, write_fd)
        with patch.dict(os.environ, {"SAYFE_KO_FAST_PATH_FD": str(write_fd)}):
            self.assertTrue(namespace["send_general_to_btd700"](Path("/mock/korean_microphone.wav")))
        payload = json.loads(os.read(read_fd, 4096).decode().strip())
        self.assertEqual(payload["wav_path"], "/mock/korean_microphone.wav")
        self.assertEqual(payload["language"], "ko")
        self.assertTrue(payload["general"])


if __name__ == "__main__":
    unittest.main()
