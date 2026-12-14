import unittest
from unittest.mock import patch

from src.translation import nllb_engine
from src.translation import safety_fallback


class Phase3B2FullSentenceFallbackTests(unittest.TestCase):
    SOURCE = "타설하기 전에. 준비를 다시 확인하세요."

    @staticmethod
    def _translate(source, outputs, fallback_mock=None):
        iterator = iter(outputs)

        def fake_batch(_unit):
            zh, vi = next(iterator)
            return {"zh": zh, "vi": vi, "translation_time": 0.0}

        contexts = [
            patch(
                "src.translation.verified_site_translations.get_guarded_verified_translation",
                return_value=None,
            ),
            patch.object(nllb_engine, "translate_dual_batch", side_effect=fake_batch),
        ]
        if fallback_mock is not None:
            contexts.append(
                patch.object(
                    safety_fallback,
                    "apply_safety_fallback",
                    side_effect=fallback_mock,
                )
            )

        entered = []
        try:
            for context in contexts:
                entered.append(context)
                context.__enter__()
            return nllb_engine.translate_dual_safe(source)
        finally:
            for context in reversed(entered):
                context.__exit__(None, None, None)

    def test_case_a_both_languages_use_full_sentence_role_fallback(self):
        result = self._translate(self.SOURCE, [
            ("浇筑混凝土前。", "Trước khi đổ bê tông."),
            ("请浇筑混凝土。", "Hãy đổ bê tông."),
        ])
        self.assertTrue(result["fallback_used"], result)
        self.assertTrue(result["zh_safe"], result)
        self.assertTrue(result["vi_safe"], result)
        self.assertTrue(result["all_safe"], result)
        self.assertFalse(result["blocked"], result)
        self.assertTrue(all(not item["zh_replaced"] for item in result["unit_results"]))
        self.assertTrue(all(not item["vi_replaced"] for item in result["unit_results"]))

    def test_case_b_only_zh_is_replaced(self):
        original_vi = (
            "Trước khi đổ bê tông. "
            "Hãy kiểm tra lại công tác chuẩn bị."
        )
        result = self._translate(self.SOURCE, [
            ("浇筑混凝土前。", "Trước khi đổ bê tông."),
            ("请浇筑混凝土。", "Hãy kiểm tra lại công tác chuẩn bị."),
        ])
        self.assertTrue(result["fallback_used"], result)
        self.assertTrue(result["all_safe"], result)
        self.assertFalse(result["blocked"], result)
        self.assertEqual(result["vi"], original_vi)
        self.assertEqual(result["zh"], "浇筑混凝土前，请再次检查准备工作。")

    def test_case_c_only_vi_is_replaced(self):
        original_zh = "浇筑混凝土前。 请再次检查准备工作。"
        result = self._translate(self.SOURCE, [
            ("浇筑混凝土前。", "Trước khi đổ bê tông."),
            ("请再次检查准备工作。", "Hãy đổ bê tông."),
        ])
        self.assertTrue(result["fallback_used"], result)
        self.assertTrue(result["all_safe"], result)
        self.assertFalse(result["blocked"], result)
        self.assertEqual(result["zh"], original_zh)
        self.assertEqual(
            result["vi"],
            "Trước khi đổ bê tông, hãy kiểm tra lại công tác chuẩn bị.",
        )

    def test_case_d_unsupported_full_sentence_role_stays_blocked(self):
        source = "장비를 세척하기 전에. 전원을 차단하세요."
        result = self._translate(source, [
            ("清洗设备前。", "Trước khi vệ sinh thiết bị."),
            ("请切断电源。", "Hãy ngắt nguồn điện."),
        ])
        self.assertFalse(result["fallback_used"], result)
        self.assertFalse(result["all_safe"], result)
        self.assertTrue(result["blocked"], result)
        self.assertIn("role_power_off_before_event", result["zh_missing"])
        self.assertIn("role_power_off_before_event", result["vi_missing"])

    def test_case_e_candidate_failing_guard_is_not_adopted(self):
        def unsafe_fallback(**kwargs):
            return {
                "zh": "请浇筑混凝土。" if kwargs["zh_missing"] else "",
                "vi": "Hãy đổ bê tông." if kwargs["vi_missing"] else "",
                "zh_added": [],
                "vi_added": [],
                "fallback_used": True,
            }

        result = self._translate(self.SOURCE, [
            ("浇筑混凝土前。", "Trước khi đổ bê tông."),
            ("请浇筑混凝土。", "Hãy đổ bê tông."),
        ], fallback_mock=unsafe_fallback)
        self.assertFalse(result["fallback_used"], result)
        self.assertFalse(result["all_safe"], result)
        self.assertTrue(result["blocked"], result)

    def test_case_f_existing_compound_fallback_is_preserved(self):
        source = "가스 누출이 의심됩니다. 안전구역으로 대피하세요."
        result = self._translate(source, [
            ("气体泄漏。", "Có rò rỉ khí."),
            ("请立即撤离。", "Hãy sơ tán ngay lập tức."),
        ])
        self.assertTrue(result["fallback_used"], result)
        self.assertTrue(result["all_safe"], result)
        self.assertFalse(result["blocked"], result)
        self.assertIn("安全区域", result["zh"])
        self.assertIn("khu vực an toàn", result["vi"])

    def test_case_g_already_safe_joined_role_is_not_changed(self):
        calls = []
        real_fallback = safety_fallback.apply_safety_fallback

        def tracked_fallback(*args, **kwargs):
            calls.append((args, kwargs))
            return real_fallback(*args, **kwargs)

        original_zh = "浇筑混凝土前。 请再次检查准备工作。"
        original_vi = (
            "Trước khi đổ bê tông. "
            "Hãy kiểm tra lại công tác chuẩn bị."
        )
        result = self._translate(self.SOURCE, [
            ("浇筑混凝土前。", "Trước khi đổ bê tông."),
            ("请再次检查准备工作。", "Hãy kiểm tra lại công tác chuẩn bị."),
        ], fallback_mock=tracked_fallback)
        self.assertEqual(calls, [])
        self.assertFalse(result["fallback_used"], result)
        self.assertEqual(result["zh"], original_zh)
        self.assertEqual(result["vi"], original_vi)
        self.assertTrue(result["all_safe"], result)


if __name__ == "__main__":
    unittest.main()
