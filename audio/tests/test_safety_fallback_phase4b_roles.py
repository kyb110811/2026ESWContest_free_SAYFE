import unittest

from src.translation.safety_fallback import (
    _candidate_preserves_source_requirements,
    apply_safety_fallback,
)
from src.translation.safety_guard import (
    extract_source_requirements,
    validate_translation,
)


class Phase4BPersonLocationFallbackTests(unittest.TestCase):
    source = "틀 주변에 사람이 있는지 확인하세요."
    safe_zh = "请确认框架周围是否有人。"
    safe_vi = "Hãy kiểm tra xem có ai ở xung quanh khung."

    def repair(self, zh, vi):
        before = validate_translation(self.source, zh, vi)
        result = apply_safety_fallback(
            zh,
            vi,
            before["zh_missing"],
            before["vi_missing"],
            source_text=self.source,
        )
        return result, validate_translation(self.source, result["zh"], result["vi"])

    def candidate_ok(self, candidate, language="zh"):
        return _candidate_preserves_source_requirements(
            self.source,
            candidate,
            language,
            extract_source_requirements(self.source),
        )

    def test_01_generic_zh_is_repaired_with_entity_location(self):
        result, after = self.repair("请确认该区域是否有人。", self.safe_vi)
        self.assertEqual(result["zh"], self.safe_zh)
        self.assertIs(after["all_safe"], True)

    def test_02_generic_vi_is_repaired_with_entity_location(self):
        result, after = self.repair(self.safe_zh, "Hãy kiểm tra xem trong khu vực có ai không.")
        self.assertEqual(result["vi"], self.safe_vi)
        self.assertIs(after["all_safe"], True)

    def test_03_candidate_without_entity_is_rejected(self):
        self.assertFalse(self.candidate_ok("请确认周围是否有人。"))

    def test_04_candidate_without_around_relation_is_rejected(self):
        self.assertFalse(self.candidate_ok("请确认框架是否有人。"))

    def test_05_ensure_candidate_is_rejected(self):
        self.assertFalse(self.candidate_ok("请确保框架周围有人。"))

    def test_06_presence_polarity_inversion_is_rejected(self):
        self.assertFalse(self.candidate_ok("请确认框架周围无人。"))

    def test_07_only_zh_failure_preserves_vi(self):
        result, after = self.repair("请确认该区域是否有人。", self.safe_vi)
        self.assertEqual(result["vi"], self.safe_vi)
        self.assertFalse(result["vi_added"])
        self.assertTrue(result["zh_added"])
        self.assertIs(after["all_safe"], True)

    def test_08_only_vi_failure_preserves_zh(self):
        result, after = self.repair(self.safe_zh, "Hãy kiểm tra xem trong khu vực có ai không.")
        self.assertEqual(result["zh"], self.safe_zh)
        self.assertFalse(result["zh_added"])
        self.assertTrue(result["vi_added"])
        self.assertIs(after["all_safe"], True)


class Phase4BAfterFallbackTests(unittest.TestCase):
    source = "콘크리트치고 바닥을 평평하게 고르는 작업을 시작합니다."
    safe_zh = "混凝土浇筑完成后，开始进行地面找平作业。"
    safe_vi = "Sau khi đổ bê tông xong, bắt đầu công việc san phẳng mặt sàn."

    def repair(self, zh, vi):
        before = validate_translation(self.source, zh, vi)
        result = apply_safety_fallback(
            zh,
            vi,
            before["zh_missing"],
            before["vi_missing"],
            source_text=self.source,
        )
        return result, validate_translation(self.source, result["zh"], result["vi"])

    def candidate_ok(self, candidate, language="zh"):
        return _candidate_preserves_source_requirements(
            self.source,
            candidate,
            language,
            extract_source_requirements(self.source),
        )

    def test_09_leveling_only_zh_is_repaired_with_after_relation(self):
        result, after = self.repair("开始进行地面找平作业。", self.safe_vi)
        self.assertEqual(result["zh"], self.safe_zh)
        self.assertIs(after["all_safe"], True)

    def test_10_leveling_only_vi_is_repaired_with_after_relation(self):
        result, after = self.repair(self.safe_zh, "Bắt đầu công việc san phẳng mặt sàn.")
        self.assertEqual(result["vi"], self.safe_vi)
        self.assertIs(after["all_safe"], True)

    def test_11_candidate_without_concrete_event_is_rejected(self):
        self.assertFalse(self.candidate_ok("开始进行地面找平作业。"))

    def test_12_candidate_without_after_relation_is_rejected(self):
        self.assertFalse(self.candidate_ok("混凝土浇筑，开始进行地面找平作业。"))

    def test_13_before_inversion_is_rejected(self):
        self.assertFalse(self.candidate_ok("混凝土浇筑前，开始进行地面找平作业。"))

    def test_14_parallel_events_are_rejected(self):
        self.assertFalse(self.candidate_ok("浇筑混凝土并进行地面找平作业。"))

    def test_15_only_zh_failure_preserves_vi(self):
        result, after = self.repair("开始进行地面找平作业。", self.safe_vi)
        self.assertEqual(result["vi"], self.safe_vi)
        self.assertFalse(result["vi_added"])
        self.assertTrue(result["zh_added"])
        self.assertIs(after["all_safe"], True)

    def test_16_only_vi_failure_preserves_zh(self):
        result, after = self.repair(self.safe_zh, "Bắt đầu công việc san phẳng mặt sàn.")
        self.assertEqual(result["zh"], self.safe_zh)
        self.assertFalse(result["zh_added"])
        self.assertTrue(result["vi_added"])
        self.assertIs(after["all_safe"], True)


if __name__ == "__main__":
    unittest.main()
