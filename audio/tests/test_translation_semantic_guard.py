import unittest
from unittest.mock import patch

from src.translation.nllb_engine import translate_dual_safe
from src.translation.safety_fallback import apply_safety_fallback
from src.translation.safety_guard import validate_translation
from src.translation.safety_preprocessor import preprocess_for_translation


class TranslationSemanticGuardTests(unittest.TestCase):
    def _replace_failed_unit(self, source, raw_zh, raw_vi):
        processed = preprocess_for_translation(source)["processed"]
        before = validate_translation(processed, raw_zh, raw_vi)
        fallback = apply_safety_fallback(
            "", "", before["zh_missing"], before["vi_missing"], source_text=processed
        )
        final_zh = fallback["zh"] or raw_zh
        final_vi = fallback["vi"] or raw_vi
        return before, validate_translation(processed, final_zh, final_vi), final_zh, final_vi

    def test_formwork_recheck_is_not_reduced_to_concrete_pouring(self):
        before, after, zh, vi = self._replace_failed_unit(
            "콘크리트 치기 전에 틀 작업 준비 다시 확인하세요",
            "浇筑混凝土。",
            "Đổ bê tông.",
        )
        self.assertIn("formwork_prepare_recheck_before_pouring", before["zh_missing"])
        self.assertTrue(after["zh_safe"])
        self.assertTrue(after["vi_safe"])
        self.assertIn("模板", zh)
        self.assertIn("cốp pha", vi)

    def test_transport_instruction_requires_all_operational_concepts(self):
        before, after, zh, vi = self._replace_failed_unit(
            "자재 운반하는 사람들은 하이바 쓰고 통로로 이동하세요",
            "运输材料的人戴安全帽。",
            "Hãy đội mũ bảo hộ.",
        )
        self.assertIn("material_transport_helmet_passage_move", before["vi_missing"])
        self.assertTrue(after["zh_safe"])
        self.assertTrue(after["vi_safe"])
        self.assertIn("通道", zh)
        self.assertIn("lối đi", vi)

    def test_compound_fallbacks_preserve_all_required_meanings(self):
        cases = (
            (
                "가스 누출이 의심됩니다. 안전구역으로 대피하세요.",
                "气体泄漏。",
                "Có rò rỉ khí.",
                "gas_leak_evacuate_safe_area",
            ),
            (
                "굴착기가 이동 중입니다. 작업 반경 안으로 들어가지 마세요.",
                "正在移动。",
                "Đang di chuyển.",
                "excavator_moving_keep_out",
            ),
            (
                "감전 위험이 있습니다. 전원을 차단한 후 작업하세요.",
                "切断电源后作业。",
                "Làm việc sau khi ngắt nguồn điện.",
                "electric_shock_power_off_before_work",
            ),
        )
        for source, raw_zh, raw_vi, concept in cases:
            before, after, _, _ = self._replace_failed_unit(
                source, raw_zh, raw_vi
            )
            self.assertIn(concept, before["zh_missing"])
            self.assertIn(concept, before["vi_missing"])
            self.assertTrue(after["zh_safe"])
            self.assertTrue(after["vi_safe"])

    def test_scaffold_move_preprocessing_is_guarded(self):
        source = "비계 옮길 작업 준비 하세요"
        processed = preprocess_for_translation(source)
        validation = validate_translation(processed["processed"], "x", "x")
        self.assertIn("prepare_before_scaffold_move", validation["required_concepts"])
        _, after, zh, vi = self._replace_failed_unit(source, "x", "x")
        self.assertTrue(after["zh_safe"])
        self.assertTrue(after["vi_safe"])
        self.assertIn("脚手架", zh)
        self.assertIn("giàn giáo", vi)

    def test_split_compound_is_replaced_after_final_join(self):
        translations = {
            "가스 누출이 의심됩니다.": ("气体泄露疑似存在。", "Có khả năng bị rò rỉ khí."),
            "안전구역으로 즉시 대피하십시오.": ("请立即撤离。", "Hãy chạy trốn ngay lập tức."),
            "굴착기가 이동 중입니다.": ("机正在移动。", "Máy sấy động đang di chuyển."),
            "작업 반경 안으로 들어가지 마십시오.": ("让你不要进入工作半径。", "Đừng vào trong bán kính làm việc."),
            "감전 위험이 있습니다.": ("现在，我们有很多人。", "Có nguy cơ bị cảm lạnh."),
            "전원을 완전히 차단한 후 작업하십시오.": ("完全切断电源后，就工作。", "Làm việc sau khi tắt điện hoàn toàn."),
        }

        def fake_translate(unit):
            zh, vi = translations[unit]
            return {"zh": zh, "vi": vi, "translation_time": 0.0}

        cases = (
            ("가스 누출이 의심됩니다. 안전구역으로 대피하세요.", "gas_leak_evacuate_safe_area"),
            ("굴착기가 이동 중입니다. 작업 반경 안으로 들어가지 마세요.", "excavator_moving_keep_out"),
            ("감전 위험이 있습니다. 전원을 차단한 후 작업하세요.", "electric_shock_power_off_before_work"),
        )
        for source, concept in cases:
            with patch("src.translation.nllb_engine.translate_dual_batch", fake_translate):
                result = translate_dual_safe(source)
            self.assertIn(concept, result["required_concepts"])
            self.assertTrue(result["zh_safe"])
            self.assertTrue(result["vi_safe"])

    def test_general_text_does_not_enter_safety_fallback(self):
        for text in ("밥 먹었니?", "안녕하세요.", "오늘 날씨가 좋네요."):
            processed = preprocess_for_translation(text)
            validation = validate_translation(processed["processed"], "x", "x")
            self.assertEqual(processed["processed"], text)
            self.assertFalse(processed["matches"])
            self.assertFalse(validation["required_concepts"])


if __name__ == "__main__":
    unittest.main()
