import unittest

from src.translation.safety_guard import (
    extract_source_requirements,
    validate_translation,
)


class Phase4APersonLocationTests(unittest.TestCase):
    source = "틀 주변에 사람이 있는지 확인하세요."
    valid_zh = "请确认模板周围是否有人。"
    valid_vi = "Hãy kiểm tra xem có ai ở bên cạnh khung."

    def validate(self, zh=None, vi=None, source=None):
        return validate_translation(
            source or self.source,
            zh or self.valid_zh,
            vi or self.valid_vi,
        )

    def test_01_specific_entity_around_person_check_zh_passes(self):
        result = self.validate(zh="请确认框架附近是否有人。")
        self.assertIs(result["zh_safe"], True)

    def test_02_specific_entity_around_person_check_vi_passes(self):
        result = self.validate(vi="Hãy kiểm tra xem xung quanh cốp pha có ai không.")
        self.assertIs(result["vi_safe"], True)

    def test_03_entity_deletion_blocks(self):
        result = self.validate(zh="请确认该区域是否有人。")
        self.assertIs(result["zh_safe"], False)

    def test_04_around_relation_deletion_blocks(self):
        result = self.validate(zh="请确认模板是否有人。")
        self.assertIs(result["zh_safe"], False)

    def test_05_different_entity_blocks(self):
        result = self.validate(zh="请确认脚手架周围是否有人。")
        self.assertIs(result["zh_safe"], False)

    def test_06_entity_in_another_clause_does_not_satisfy_location(self):
        result = self.validate(zh="请检查模板。请确认该区域是否有人。")
        self.assertIs(result["zh_safe"], False)

    def test_07_generic_source_allows_generic_translation(self):
        result = self.validate(
            source="사람이 있는지 확인하세요.",
            zh="请确认该区域是否有人。",
            vi="Hãy kiểm tra xem trong khu vực có người hay không.",
        )
        self.assertIs(result["all_safe"], True)

    def test_08_check_changed_to_ensure_blocks(self):
        result = self.validate(
            zh="请确保模板周围有人。",
            vi="Hãy đảm bảo có người ở bên cạnh khung.",
        )
        self.assertIs(result["zh_safe"], False)
        self.assertIs(result["vi_safe"], False)

    def test_09_presence_polarity_inversion_blocks(self):
        present_source = self.validate(
            zh="请确认模板周围没有人。",
            vi="Hãy kiểm tra để xác nhận không có người bên cạnh khung.",
        )
        absent_source = self.validate(
            source="틀 주변에 사람이 없는지 확인하세요.",
            zh="请确认模板周围是否有人。",
            vi="Hãy kiểm tra xem có ai ở bên cạnh khung.",
        )
        self.assertIs(present_source["all_safe"], False)
        self.assertIs(absent_source["all_safe"], False)


class Phase4AAfterSequenceTests(unittest.TestCase):
    valid_zh = "混凝土浇筑后，开始进行地面找平作业。"
    valid_vi = "Sau khi đổ bê tông, bắt đầu công việc san phẳng mặt sàn."

    def validate(self, source, zh=None, vi=None):
        return validate_translation(
            source,
            zh or self.valid_zh,
            vi or self.valid_vi,
        )

    def test_10_compact_and_spaced_pouring_after_forms_extract_equally(self):
        compact = extract_source_requirements(
            "콘크리트치고 바닥을 평평하게 고르는 작업을 시작합니다."
        )
        spaced = extract_source_requirements(
            "콘크리트 치고 바닥을 평평하게 고르는 작업을 시작합니다."
        )
        self.assertEqual([item["kind"] for item in compact], ["leveling_after_pouring"])
        self.assertEqual(compact, [
            {**spaced[0], "source_span": compact[0]["source_span"]}
        ])
        self.assertEqual(compact[0]["condition_sequence"], "after_pouring")

    def test_11_correct_after_relation_passes_both_languages(self):
        result = self.validate(
            "콘크리트를 타설한 후 바닥 평탄화 작업을 시작합니다."
        )
        self.assertIs(result["all_safe"], True)

    def test_12_preceding_concrete_event_deletion_blocks(self):
        result = self.validate(
            "콘크리트치고 바닥을 평평하게 고르는 작업을 시작합니다.",
            zh="开始进行地面找平作业。",
            vi="Bắt đầu công việc san phẳng mặt sàn.",
        )
        self.assertIs(result["zh_safe"], False)
        self.assertIs(result["vi_safe"], False)

    def test_13_after_marker_deletion_blocks(self):
        result = self.validate(
            "콘크리트치고 바닥을 평평하게 고르는 작업을 시작합니다.",
            zh="混凝土浇筑，开始进行地面找平作业。",
            vi="Đổ bê tông, bắt đầu công việc san phẳng mặt sàn.",
        )
        self.assertIs(result["all_safe"], False)

    def test_14_before_inversion_blocks(self):
        result = self.validate(
            "콘크리트 타설 후 바닥 평탄화 작업을 시작합니다.",
            zh="在混凝土浇筑前，开始进行地面找平作业。",
            vi="Trước khi đổ bê tông, bắt đầu công việc san phẳng mặt sàn.",
        )
        self.assertIs(result["all_safe"], False)

    def test_15_simple_leveling_start_does_not_create_after_requirement(self):
        requirements = extract_source_requirements(
            "바닥을 평평하게 고르는 작업을 시작합니다."
        )
        self.assertNotIn("leveling_after_pouring", [item["kind"] for item in requirements])


class Phase4AUntilChineseTests(unittest.TestCase):
    source = "대형 건설 장비 작업이 끝날 때까지 위험구역에 들어가지 마세요."
    valid_vi = "Đừng vào khu vực nguy hiểm cho đến khi công việc xây dựng lớn kết thúc."

    def validate_zh(self, marker, *, event="大型建筑设备工作", command="不要进入危险区"):
        return validate_translation(
            self.source,
            f"在{event}{marker}，{command}。",
            self.valid_vi,
        )

    def test_16_completion_before_passes(self):
        self.assertIs(self.validate_zh("完成前")["zh_safe"], True)

    def test_17_completion_before_zhiqian_passes(self):
        self.assertIs(self.validate_zh("完成之前")["zh_safe"], True)

    def test_18_end_before_passes(self):
        self.assertIs(self.validate_zh("结束前")["zh_safe"], True)

    def test_19_end_before_zhiqian_passes(self):
        self.assertIs(self.validate_zh("结束之前")["zh_safe"], True)

    def test_20_after_completion_blocks(self):
        self.assertIs(self.validate_zh("完成之后")["zh_safe"], False)

    def test_21_positive_entry_command_blocks(self):
        result = self.validate_zh("完成之前", command="可以进入危险区")
        self.assertIs(result["zh_safe"], False)

    def test_22_different_completion_event_blocks(self):
        result = self.validate_zh("完成之前", event="混凝土浇筑")
        self.assertIs(result["zh_safe"], False)


if __name__ == "__main__":
    unittest.main()
