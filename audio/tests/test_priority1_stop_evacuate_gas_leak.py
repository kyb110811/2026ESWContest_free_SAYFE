"""Priority-1 changes: stop-work / evacuate / excavator-radius fallbacks and the gas-leak
description check. Model-free. Each test checks that the *meaning* is preserved or the
sentence is still withheld, not merely that something is produced."""
import unittest

from src.translation import safety_fallback as sf
from src.translation.safety_guard import (
    detect_required_concepts, extract_source_requirements, validate_translation,
)


def candidate(source, language):
    return sf._build_role_preserving_candidate(source, language, extract_source_requirements(source))


class StopEvacuateFallbackTests(unittest.TestCase):
    def test_plain_stop_work_uses_existing_verified_wording_and_passes_guard(self):
        source = "작업을 즉시 중단하세요."
        zh, vi = candidate(source, "zh"), candidate(source, "vi")
        self.assertEqual(zh, sf.SAFETY_FALLBACKS["stop"]["zh"])
        self.assertEqual(vi, sf.SAFETY_FALLBACKS["stop"]["vi"])
        self.assertIs(validate_translation(source, zh, vi)["all_safe"], True)

    def test_plain_evacuate_uses_existing_wording_and_passes_guard(self):
        source = "즉시 대피하십시오."
        zh, vi = candidate(source, "zh"), candidate(source, "vi")
        self.assertEqual((zh, vi), (sf.SAFETY_FALLBACKS["evacuate"]["zh"], sf.SAFETY_FALLBACKS["evacuate"]["vi"]))
        self.assertIs(validate_translation(source, zh, vi)["all_safe"], True)

    def test_stop_then_evacuate_keeps_both_commands_in_source_order(self):
        source = "작업을 중단하고 대피하세요."
        zh, vi = candidate(source, "zh"), candidate(source, "vi")
        self.assertEqual(zh, "请立即停止作业。请立即撤离。")
        self.assertLess(zh.index("停止"), zh.index("撤离"))
        self.assertLess(vi.index("dừng"), vi.index("sơ tán"))
        self.assertIs(validate_translation(source, zh, vi)["all_safe"], True)

    def test_reverse_order_is_refused(self):
        self.assertIsNone(candidate("대피하고 작업을 중단하세요.", "zh"))

    def test_negated_commands_are_never_replaced_by_a_positive_command(self):
        for source in ("작업을 중단하지 마세요.", "대피하지 마세요.", "작업을 중단하지 말고 대피하세요."):
            with self.subTest(source=source):
                self.assertIsNone(candidate(source, "zh"))
                self.assertIsNone(candidate(source, "vi"))

    def test_conditional_or_destination_sentences_are_refused(self):
        for source in ("작업을 중단한 후에 대피하세요.", "안전한 곳으로 대피하세요.",
                       "지금 즉시 작업을 중단하고 안전한 곳으로 대피하세요.", "건물 밖으로 대피하세요."):
            with self.subTest(source=source):
                self.assertIsNone(candidate(source, "zh"))
                self.assertIsNone(candidate(source, "vi"))

    def test_apply_safety_fallback_replaces_only_the_failed_language(self):
        out = sf.apply_safety_fallback("立即停止工作.", "Hãy dừng lại ngay lập tức.", [], ["role_stop_work"],
                                       source_text="작업을 즉시 중단하세요.")
        self.assertEqual(out["zh"], "立即停止工作.")
        self.assertEqual(out["vi"], sf.SAFETY_FALLBACKS["stop"]["vi"])
        self.assertTrue(out["fallback_used"])

    def test_negated_source_keeps_the_original_text(self):
        out = sf.apply_safety_fallback("让我们继续工作.", "Đừng ngừng làm việc.", ["role_stop_work"], ["role_stop_work"],
                                       source_text="작업을 중단하지 마세요.")
        self.assertEqual((out["zh"], out["vi"], out["fallback_used"]), ("让我们继续工作.", "Đừng ngừng làm việc.", False))


class ExcavatorRadiusTests(unittest.TestCase):
    def test_radius_prohibition_uses_the_validated_pair(self):
        source = "굴착기 작업 반경 안에 들어가지 마세요."
        zh, vi = candidate(source, "zh"), candidate(source, "vi")
        self.assertEqual(zh, "请勿进入挖掘机的作业范围内。")
        self.assertEqual(vi, "Không được đi vào phạm vi hoạt động của máy đào.")
        self.assertIs(validate_translation(source, zh, vi)["all_safe"], True)

    def test_approach_and_other_excavator_prohibitions_are_not_covered(self):
        for source in ("굴착기 작업 반경에 접근하지 마세요.", "굴착기 옆에 접근하지 마세요.", "굴착기 후방에 들어가지 마세요."):
            with self.subTest(source=source):
                self.assertIsNone(candidate(source, "zh"))

    def test_wrong_equipment_translation_is_still_not_safe(self):
        source = "굴착기 작업 반경 안에 들어가지 마세요."
        result = validate_translation(source, "让你不要进入钻机的工作半径.", "Đừng vào trong vòng tròn của máy đào.")
        self.assertIsNot(result["all_safe"], True)


class GasLeakDescriptionTests(unittest.TestCase):
    SOURCE = "가스가 새고 있습니다. 즉시 대피하십시오."

    def test_correct_translation_passes(self):
        result = validate_translation(self.SOURCE, "气体正在泄漏。请立即撤离。", "Khí đang rò rỉ. Hãy sơ tán ngay lập tức.")
        self.assertIs(result["all_safe"], True)

    def test_mistranslated_leak_statement_is_withheld_even_if_evacuation_is_right(self):
        result = validate_translation(self.SOURCE, "现在,我们在着气体。请立即撤离。", "Nó đang sôi. Hãy sơ tán ngay lập tức.")
        self.assertIsNot(result["all_safe"], True)
        self.assertIn("gas_leak", result["zh_missing"])
        self.assertIn("gas_leak", result["vi_missing"])

    def test_one_language_wrong_blocks(self):
        good_zh = "气体正在泄漏。请立即撤离。"
        self.assertIs(validate_translation(self.SOURCE, good_zh, "Nó đang sôi. Hãy sơ tán ngay lập tức.")["vi_safe"], False)
        self.assertIs(validate_translation(self.SOURCE, good_zh, "Nó đang sôi. Hãy sơ tán ngay lập tức.")["zh_safe"], True)

    def test_no_fallback_text_exists_for_leak_description(self):
        self.assertNotIn("gas_leak", sf.SAFETY_FALLBACKS)

    def test_detection_is_limited_to_leak_descriptions(self):
        self.assertIn("gas_leak", detect_required_concepts("가스가 새고 있습니다."))
        self.assertIn("gas_leak", detect_required_concepts("가스가 샙니다."))
        for text in ("가스 누출이 의심됩니다.", "유해가스가 감지되었습니다.", "이곳은 가스가 새지 않습니다.",
                     "작업을 즉시 중단하세요.", "환기를 먼저 하세요."):
            with self.subTest(text=text):
                self.assertNotIn("gas_leak", detect_required_concepts(text))

    def test_existing_gas_leak_suspected_sentence_unchanged(self):
        source = "가스 누출이 의심됩니다."
        self.assertIn("gas", detect_required_concepts(source))
        result = validate_translation(source, "怀疑气体泄漏。", "Nghi có rò rỉ khí.")
        self.assertIs(result["all_safe"], True)


class ExistingFallbackStillWorks(unittest.TestCase):
    def test_ppe_fallback_unchanged(self):
        source = "작업 전에 안전모와 안전대를 착용하세요."
        zh, vi = candidate(source, "zh"), candidate(source, "vi")
        self.assertEqual(zh, "作业前，请佩戴安全帽和安全带。")
        self.assertIs(validate_translation(source, zh, vi)["all_safe"], True)


if __name__ == "__main__":
    unittest.main()
