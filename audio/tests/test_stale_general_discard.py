"""Stale general utterances are discarded when Fast Path preempts during STT/NLLB."""
import unittest
from pathlib import Path
from unittest.mock import Mock

from tests.test_construction_stt_recovery import _compile_ui_process

TEXT = "내일 아침 7시까지 현장 사무실 앞에 모여 주세요."
TRANSLATION = {
    "zh": "明天早上七点前请到现场办公室前集合。", "vi": "Hãy tập trung trước văn phòng công trường.",
    "checked": False, "all_safe": None, "blocked": False, "fallback_used": False,
    "general_unchecked": True, "safety_validation": {"checked": False},
}


def _setup(bump_in=None):
    generation = [7]
    holder = {}

    def translate(_text):
        if bump_in == "nllb":
            generation[0] += 1
        return dict(TRANSLATION)

    def stt(_path):
        if bump_in == "stt":
            generation[0] += 1
        return TEXT

    ns = _compile_ui_process(Mock(side_effect=translate))
    playback = Mock()
    playback.current_generation.side_effect = lambda: generation[0]
    ns["get_auracast_playback"] = Mock(return_value=playback)
    ns["transcribe_audio"].side_effect = stt
    ns["TTS_ROOT"] = Path("/unused")
    return ns, generation


class StaleGeneralDiscardTests(unittest.TestCase):
    def test_no_fast_path_general_utterance_is_broadcast(self):
        ns, _ = _setup()
        self.assertEqual(ns["process_wav"](Path("/unused/a.wav")), "ok")
        self.assertEqual(ns["run_one_tts_streaming"].call_count, 2)

    def test_preempt_during_stt_discards_utterance(self):
        ns, _ = _setup("stt")
        self.assertEqual(ns["process_wav"](Path("/unused/a.wav")), "preempted_by_fast_path")
        ns["run_one_tts_streaming"].assert_not_called()
        row = ns["append_csv"].call_args.args[0]
        self.assertEqual(row["status"], "preempted_by_fast_path")
        self.assertEqual(row["stt_raw"], TEXT)

    def test_preempt_during_nllb_discards_utterance(self):
        ns, _ = _setup("nllb")
        self.assertEqual(ns["process_wav"](Path("/unused/a.wav")), "preempted_by_fast_path")
        ns["run_one_tts_streaming"].assert_not_called()

    def test_utterance_during_active_emergency_is_discarded_then_next_is_normal(self):
        from src.safety import fast_path
        ns, _ = _setup()
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        for output in ("BIG0", "BIG1"):                         # building-mode emergency on both nRF outputs
            fast_path._building_output_until[output] = fast_path._monotonic() + 100
        self.assertEqual(ns["process_wav"](Path("/unused/a.wav")), "preempted_by_fast_path")
        ns["run_one_tts_streaming"].assert_not_called()
        fast_path._reset_event_state_for_tests()               # emergency finished
        self.assertEqual(ns["process_wav"](Path("/unused/b.wav")), "ok")

    def test_next_utterance_after_preempt_is_processed_normally(self):
        ns, generation = _setup("nllb")
        ns["process_wav"](Path("/unused/a.wav"))
        ns["transcribe_audio"].side_effect = lambda _p: TEXT
        ns["translate_dual_safe"].side_effect = lambda _t: dict(TRANSLATION)
        self.assertEqual(ns["process_wav"](Path("/unused/b.wav")), "ok")
        self.assertEqual(ns["run_one_tts_streaming"].call_count, 2)


if __name__ == "__main__":
    unittest.main()
