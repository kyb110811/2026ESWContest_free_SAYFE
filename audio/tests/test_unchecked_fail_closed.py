import unittest
from unittest.mock import patch

from src.translation import nllb_engine
from tests import test_phase3a_production_integration as phase3a_tests


def _translation_state(*, zh_safe, vi_safe, all_safe, blocked=False):
    return {
        "zh": "未验证的中文。",
        "vi": "Bản dịch chưa được xác minh.",
        "zh_safe": zh_safe,
        "vi_safe": vi_safe,
        "all_safe": all_safe,
        "blocked": blocked,
        "fallback_used": False,
        "safety_validation": {
            "checked": all_safe is not None,
            "zh_safe": zh_safe,
            "vi_safe": vi_safe,
            "all_safe": all_safe,
        },
    }


class UncheckedUiBoundaryTests(unittest.TestCase):
    def _run(self, state, *, verified=None):
        return phase3a_tests.ProductionTtsBoundaryTests()._run_process(
            state,
            verified=verified,
        )

    def test_case_1_all_safe_true_allows_tts(self):
        state = _translation_state(
            zh_safe=True, vi_safe=True, all_safe=True,
        )
        status, tts, _, _ = self._run(state)
        self.assertEqual(status, "ok")
        self.assertEqual(tts.call_count, 2)

    def test_case_2_all_safe_false_blocks_both_tts(self):
        state = _translation_state(
            zh_safe=False, vi_safe=False, all_safe=False,
        )
        status, tts, _, _ = self._run(state)
        self.assertEqual(status, "translation_blocked")
        tts.assert_not_called()

    def test_case_3_all_safe_none_blocks_both_tts(self):
        state = _translation_state(
            zh_safe=None, vi_safe=None, all_safe=None,
        )
        status, tts, _, _ = self._run(state)
        self.assertEqual(status, "translation_blocked")
        tts.assert_not_called()

    def test_case_5_guard_unchecked_equivalent_blocks_both_tts(self):
        state = _translation_state(
            zh_safe=None, vi_safe=None, all_safe=None, blocked=False,
        )
        self.assertFalse(state["safety_validation"]["checked"])
        status, tts, _, _ = self._run(state)
        self.assertEqual(status, "translation_blocked")
        tts.assert_not_called()

    def test_case_6_verified_safe_translation_still_runs_tts(self):
        verified = _translation_state(
            zh_safe=True, vi_safe=True, all_safe=True,
        )
        verified["verified_translation_used"] = True
        status, tts, translate, _ = self._run(
            _translation_state(
                zh_safe=False, vi_safe=False, all_safe=False,
            ),
            verified=verified,
        )
        self.assertEqual(status, "ok")
        translate.assert_not_called()
        self.assertEqual(tts.call_count, 2)

    def test_cases_8_and_9_one_unchecked_language_block_both_tts(self):
        cases = (
            _translation_state(
                zh_safe=True, vi_safe=None, all_safe=None,
            ),
            _translation_state(
                zh_safe=None, vi_safe=True, all_safe=None,
            ),
        )
        for state in cases:
            with self.subTest(zh_safe=state["zh_safe"], vi_safe=state["vi_safe"]):
                status, tts, _, _ = self._run(state)
                self.assertEqual(status, "translation_blocked")
                tts.assert_not_called()

    def test_j08_and_j13_stored_unchecked_states_block_both_tts(self):
        for case_id in ("J08", "J13"):
            with self.subTest(case_id=case_id):
                stored_state = _translation_state(
                    zh_safe=None, vi_safe=None, all_safe=None, blocked=False,
                )
                status, tts, _, _ = self._run(stored_state)
                self.assertEqual(status, "translation_blocked")
                tts.assert_not_called()


class UncheckedTranslationBoundaryTests(unittest.TestCase):
    @staticmethod
    def _translate(source, zh, vi):
        with patch(
            "src.translation.verified_site_translations.get_guarded_verified_translation",
            return_value=None,
        ), patch.object(
            nllb_engine,
            "translate_dual_batch",
            return_value={"zh": zh, "vi": vi, "translation_time": 0.0},
        ):
            return nllb_engine.translate_dual_safe(source)

    def test_case_4_translation_layer_marks_unchecked_as_blocked(self):
        cases = (
            (
                "자재 운반 끝나면 통로정리해주세요.",
                "运输完毕，请向我们转移。",
                "Khi vận chuyển kết thúc, hãy đi đường.",
            ),
            (
                "틀 작업전에 작업 준비부터 하세요.",
                "现在，我们要做好准备。",
                "Hãy chuẩn bị trước khi làm việc.",
            ),
        )
        for source, zh, vi in cases:
            with self.subTest(source=source):
                result = self._translate(source, zh, vi)
                self.assertEqual(result["required_concepts"], [])
                self.assertIsNone(result["zh_safe"])
                self.assertIsNone(result["vi_safe"])
                self.assertIsNone(result["all_safe"])
                self.assertTrue(result["blocked"])
                self.assertEqual(result["zh"], "")
                self.assertEqual(result["vi"], "")

    def test_case_7_role_preserving_fallback_safe_result_is_unchanged(self):
        outputs = iter((
            {"zh": "浇筑混凝土前。", "vi": "Trước khi đổ bê tông.",
             "translation_time": 0.0},
            {"zh": "请浇筑混凝土。", "vi": "Hãy đổ bê tông.",
             "translation_time": 0.0},
        ))
        with patch(
            "src.translation.verified_site_translations.get_guarded_verified_translation",
            return_value=None,
        ), patch.object(
            nllb_engine,
            "translate_dual_batch",
            side_effect=lambda _unit: next(outputs),
        ):
            result = nllb_engine.translate_dual_safe(
                "타설하기 전에. 준비를 다시 확인하세요."
            )
        self.assertTrue(result["fallback_used"], result)
        self.assertTrue(result["all_safe"], result)
        self.assertFalse(result["blocked"], result)
        self.assertTrue(result["zh"])
        self.assertTrue(result["vi"])


if __name__ == "__main__":
    unittest.main()
