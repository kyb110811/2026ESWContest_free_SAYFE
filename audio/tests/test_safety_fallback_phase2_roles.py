import unittest

from src.translation.safety_fallback import (
    _candidate_preserves_source_requirements,
    apply_safety_fallback,
)
from src.translation.safety_guard import extract_source_requirements, validate_translation


class SafetyFallbackPhase2RoleTests(unittest.TestCase):
    def repair(self, source, zh="x", vi="x"):
        before = validate_translation(source, zh, vi)
        result = apply_safety_fallback(
            zh, vi, before["zh_missing"], before["vi_missing"],
            source_text=source,
        )
        return result, validate_translation(source, result["zh"], result["vi"])

    def assertRepaired(self, source):
        result, after = self.repair(source)
        self.assertTrue(result["fallback_used"], result)
        self.assertTrue(after["all_safe"], after)
        return result

    def test_target_and_location_are_preserved(self):
        result = self.assertRepaired("비계 아래에는 자재를 두지 마세요.")
        self.assertIn("脚手架下方", result["zh"])
        self.assertIn("phía dưới giàn giáo", result["vi"])

        result = self.assertRepaired("콘크리트 타설 장소에는 들어가지 마세요.")
        self.assertIn("混凝土浇筑区域", result["zh"])
        self.assertIn("khu vực đổ bê tông", result["vi"])

    def test_before_preserves_check_command(self):
        result = self.assertRepaired("타설하기 전에 거푸집 준비를 다시 확인하세요.")
        self.assertIn("检查", result["zh"])
        self.assertIn("kiểm tra", result["vi"].lower())
        self.assertNotEqual(result["zh"], "浇筑混凝土。")

    def test_after_preserves_pour_command(self):
        result = self.assertRepaired("준비를 확인한 뒤 타설하세요.")
        self.assertIn("后", result["zh"])
        self.assertIn("Sau khi", result["vi"])

    def test_until_and_during_are_preserved(self):
        until = self.assertRepaired("바닥 고르기가 끝날 때까지 이쪽으로 다니지 마세요.")
        self.assertIn("完成前", until["zh"])
        self.assertIn("cho đến khi", until["vi"])

        during = self.assertRepaired("거푸집 해체 작업 중 아래 구역에 들어가지 마세요.")
        self.assertIn("期间", during["zh"])
        self.assertIn("Trong khi", during["vi"])

    def test_polarity_is_preserved(self):
        source = "콘크리트를 타설하지 마세요."
        result = self.assertRepaired(source)
        self.assertIn("请勿", result["zh"])
        self.assertIn("Không được", result["vi"])
        requirements = extract_source_requirements(source)
        self.assertFalse(_candidate_preserves_source_requirements(
            source, "请浇筑混凝土。", "zh", requirements,
        ))
        self.assertFalse(_candidate_preserves_source_requirements(
            source, "Hãy đổ bê tông.", "vi", requirements,
        ))

    def test_presence_and_absence_are_distinct(self):
        absent = self.assertRepaired("사람이 없는지 확인하세요.")
        self.assertIn("无人", absent["zh"])
        self.assertIn("không có người", absent["vi"])

        present = self.assertRepaired("사람이 있는지 확인하세요.")
        self.assertIn("是否有人", present["zh"])
        self.assertIn("có người", present["vi"])

    def test_unrepresented_inside_outside_and_above_are_refused(self):
        for source in (
            "장비 내부로 들어가지 마세요.",
            "위 구역으로 들어가지 마세요.",
            "작업장 외부로 나가지 마세요.",
        ):
            with self.subTest(source=source):
                result, _ = self.repair(source)
                self.assertFalse(result["fallback_used"], result)
                self.assertEqual(result["zh"], "x")
                self.assertEqual(result["vi"], "x")

    def test_generic_fallback_is_refused_when_relation_is_unsupported(self):
        source = "환기가 끝나면 내부 구역에 들어가지 마세요."
        result, _ = self.repair(source)
        self.assertFalse(result["fallback_used"], result)

    def test_only_failed_language_is_replaced(self):
        source = "콘크리트 타설 장소에는 들어가지 마세요."
        good_zh = "请勿进入或靠近混凝土浇筑区域。"
        result, after = self.repair(source, zh=good_zh, vi="x")
        self.assertEqual(result["zh"], good_zh)
        self.assertFalse(result["zh_added"])
        self.assertTrue(result["vi_added"])
        self.assertTrue(after["all_safe"])


if __name__ == "__main__":
    unittest.main()
