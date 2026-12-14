"""Admin PTT outputs in building mode: 208 CHINA (BTD700), 104 CHINA (BIG0), 104 VIETNAM (BIG1).

Korean speech -> STT -> translation -> TTS -> the selected real channels.  No device, model or process is
started: Popen, the BTD700 playback and the status files are mocked.
"""
import json
import re
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio.btd700_ipc import handle_fast_path_request_line, parse_fast_path_request_line

ROOT = Path(__file__).resolve().parents[1]


class StartApiTests(unittest.TestCase):
    def start(self, body):
        from src.ui import safety_web_final as web
        with patch.object(web, "hardware_enabled", return_value=True), \
                patch.object(web, "_controller_running", return_value=False), \
                patch.object(web, "_write_admin_mic_state"), \
                patch.object(web.subprocess, "Popen") as launch, \
                patch.object(web, "broadcast_process", None), patch.dict(web.state):
            launch.return_value.pid = 4321
            response = web.app.test_client().post("/api/start", json=body)
            env = launch.call_args.kwargs["env"] if launch.called else None
            shown = list(web.state["languages"])
        return response, env, shown, launch

    def test_all_three_outputs(self):
        response, env, shown, _ = self.start({"outputs": ["BTD700", "BIG0", "BIG1"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(env["SAYFE_PTT_OUTPUTS"], "BTD700,BIG0,BIG1")
        self.assertEqual(env["SAYFE_LANGUAGES"], "zh,vi")        # Chinese is translated once for BTD700 + BIG0
        self.assertEqual((env["SAYFE_FOREIGN_A"], env["SAYFE_FOREIGN_B"]), ("zh", "vi"))
        self.assertEqual(shown, ["ko", "zh", "vi"])               # UI card keys: ko = BTD700

    def test_btd700_only_translates_chinese_and_uses_no_nrf_language(self):
        response, env, _, _ = self.start({"outputs": ["BTD700"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual((env["SAYFE_PTT_OUTPUTS"], env["SAYFE_LANGUAGES"]), ("BTD700", "zh"))

    def test_vietnamese_only(self):
        _, env, _, _ = self.start({"outputs": ["BIG1"]})
        self.assertEqual((env["SAYFE_PTT_OUTPUTS"], env["SAYFE_LANGUAGES"]), ("BIG1", "vi"))

    def test_big0_only_is_chinese(self):
        _, env, _, _ = self.start({"outputs": ["BIG0"]})
        self.assertEqual((env["SAYFE_PTT_OUTPUTS"], env["SAYFE_LANGUAGES"]), ("BIG0", "zh"))

    def test_invalid_empty_and_duplicate_outputs_never_launch(self):
        for body in ({"outputs": []}, {"outputs": ["BIG2"]}, {"outputs": ["BIG0", "BIG0"]},
                     {"outputs": "BTD700"}, {"outputs": ["ko"]}):
            response, _, _, launch = self.start(body)
            self.assertEqual(response.status_code, 400, body)
            launch.assert_not_called()

    def test_old_languages_body_still_works(self):
        response, env, _, _ = self.start({"languages": ["ko", "zh", "vi"]})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(env["SAYFE_PTT_OUTPUTS"], "BTD700,BIG0,BIG1")


class Btd700GeneralIpcTests(unittest.TestCase):
    def line(self, **extra):
        return json.dumps({"wav_path": "/x/zh.wav", "language": "zh", "zone": "", "request_id": "", **extra})

    def test_general_request_is_normal_priority(self):
        playback = Mock()
        playback.emergency_active.return_value = False
        playback.enqueue_wav.return_value = 77
        out = handle_fast_path_request_line(self.line(general=True), playback)
        self.assertEqual((out["status"], out["pcm_chunks"]), ("queued_general", 77))
        playback.enqueue_wav.assert_called_once_with(Path("/x/zh.wav"))      # NOT emergency=True

    def test_general_request_is_dropped_during_an_emergency(self):
        playback = Mock()
        playback.emergency_active.return_value = True
        out = handle_fast_path_request_line(self.line(general=True), playback)
        self.assertEqual(out["status"], "skipped_emergency")
        playback.enqueue_wav.assert_not_called()

    def test_emergency_requests_are_unchanged(self):
        playback = Mock()
        playback.enqueue_wav.return_value = 5
        out = handle_fast_path_request_line(self.line(zone="A", request_id="r1"), playback)
        self.assertEqual(out["status"], "queued")
        self.assertIs(playback.enqueue_wav.call_args.kwargs["emergency"], True)
        self.assertFalse(parse_fast_path_request_line(self.line(zone="A")).general)

    def test_general_flag_must_be_boolean_true(self):
        self.assertFalse(parse_fast_path_request_line(self.line(general="yes")).general)


class PttWiringTests(unittest.TestCase):
    """Source-level guards for the process boundaries that cannot be started here."""

    def test_controller_no_longer_broadcasts_the_korean_original(self):
        source = (ROOT / "scripts" / "ui_mic_controller.py").read_text(encoding="utf-8")
        self.assertNotIn("ko_playback.enqueue_wav(", source)
        self.assertNotIn('if "ko" in selected_languages', source)       # BTD700 is always owned (emergencies)
        self.assertIn("get_korean_auracast_playback()", source)

    def test_worker_routes_ptt_to_the_selected_outputs(self):
        source = (ROOT / "scripts" / "ui_gpu_worker.py").read_text(encoding="utf-8")
        self.assertIn("SAYFE_PTT_OUTPUTS", source)
        self.assertIn('"general": True', source)                         # BTD700 speech is never an emergency
        self.assertIn("stream_to_nrf", source)
        self.assertRegex(source, r'"BTD700" in PTT_OUTPUTS and "zh" in OUTPUT_LANGUAGES')

    def test_ui_has_only_the_three_channel_checkboxes_and_no_mode_selector(self):
        source = (ROOT / "src" / "ui" / "safety_web_final.py").read_text(encoding="utf-8")
        for label in ("208 CHINA(BTD700)", "104 CHINA(BIG0)", "104 VIETNAM(BIG1)"):
            self.assertIn(label, source)
        self.assertNotRegex(source, r">\s*(KOREAN|CHINESE|VIETNAMESE)\s*</label>")
        self.assertNotRegex(source, r'fetch\("/api/auracast/mode"')      # no mode switch in the page
        self.assertIsNone(re.search(r"(three_channel|site_ab)", source))


class WorkerPttRoutingTests(unittest.TestCase):
    """The real process_wav (compiled with mocked STT/translation/TTS/outputs)."""

    def setUp(self):
        from src.safety import fast_path
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        self.fast_path = fast_path

    def run_utterance(self, outputs, languages, busy=()):
        from tests.test_stale_general_discard import _setup
        ns, _ = _setup()
        ns["OUTPUT_LANGUAGES"] = tuple(languages)
        ns["PTT_OUTPUTS"] = tuple(outputs)
        ns["PTT_BIG_OUTPUTS"] = tuple(o for o in outputs if o.startswith("BIG"))
        for output in busy:
            self.fast_path._building_output_until[output] = self.fast_path._monotonic() + 100
        status = ns["process_wav"](Path("/unused/a.wav"))
        return status, ns

    def test_all_three_channels(self):
        status, ns = self.run_utterance(("BTD700", "BIG0", "BIG1"), ("zh", "vi"))
        self.assertEqual(status, "ok")
        self.assertEqual(sorted(c.args[0] for c in ns["run_one_tts_streaming"].call_args_list), ["vi", "zh"])
        ns["run_one_tts"].assert_not_called()
        ns["send_general_to_btd700"].assert_called_once()
        self.assertTrue(str(ns["send_general_to_btd700"].call_args.args[0]).endswith("_zh.wav"))   # Chinese

    def test_btd700_only_synthesises_chinese_to_a_wav_and_never_touches_the_nrf(self):
        status, ns = self.run_utterance(("BTD700",), ("zh",))
        self.assertEqual(status, "ok")
        ns["run_one_tts_streaming"].assert_not_called()                    # no PCM into BIG 0 / BIG 1
        self.assertEqual([c.args[0] for c in ns["run_one_tts"].call_args_list], ["zh"])
        ns["send_general_to_btd700"].assert_called_once()

    def test_vietnamese_only_goes_to_big1_and_not_to_btd700(self):
        status, ns = self.run_utterance(("BIG1",), ("vi",))
        self.assertEqual(status, "ok")
        self.assertEqual([c.args[0] for c in ns["run_one_tts_streaming"].call_args_list], ["vi"])
        ns["send_general_to_btd700"].assert_not_called()

    def test_big0_only_streams_chinese_to_the_nrf_only(self):
        status, ns = self.run_utterance(("BIG0",), ("zh",))
        self.assertEqual(status, "ok")
        self.assertEqual([c.args[0] for c in ns["run_one_tts_streaming"].call_args_list], ["zh"])
        ns["send_general_to_btd700"].assert_not_called()

    def test_zone_a_emergency_on_btd700_does_not_silence_the_nrf_channels(self):
        status, ns = self.run_utterance(("BTD700", "BIG0", "BIG1"), ("zh", "vi"), busy=("BTD700",))
        self.assertEqual(status, "ok")
        self.assertEqual(ns["run_one_tts_streaming"].call_count, 2)
        ns["send_general_to_btd700"].assert_not_called()                   # but 208 CHINA stays free for the warning

    def test_zone_b_emergency_does_not_stop_the_btd700_speech(self):
        status, ns = self.run_utterance(("BTD700", "BIG0", "BIG1"), ("zh", "vi"), busy=("BIG0", "BIG1"))
        self.assertEqual(status, "ok")
        ns["run_one_tts_streaming"].assert_not_called()                    # nRF busy: nothing is streamed into it
        self.assertEqual([c.args[0] for c in ns["run_one_tts"].call_args_list].count("zh"), 1)
        ns["send_general_to_btd700"].assert_called_once()

    def test_global_emergency_discards_the_whole_utterance(self):
        status, ns = self.run_utterance(("BTD700", "BIG0", "BIG1"), ("zh", "vi"), busy=("BTD700", "BIG0", "BIG1"))
        self.assertEqual(status, "preempted_by_fast_path")
        ns["run_one_tts_streaming"].assert_not_called()
        ns["run_one_tts"].assert_not_called()
        ns["send_general_to_btd700"].assert_not_called()


if __name__ == "__main__":
    unittest.main()
