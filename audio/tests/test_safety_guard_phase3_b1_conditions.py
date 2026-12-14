import unittest

from src.translation.safety_guard import (
    extract_source_requirements,
    validate_translation,
)


class SafetyGuardPhase3B1ConditionTests(unittest.TestCase):
    def assertSafe(self, ko, zh, vi):
        result = validate_translation(ko, zh, vi)
        self.assertTrue(result["all_safe"], result)

    def assertBlocked(self, ko, zh, vi):
        result = validate_translation(ko, zh, vi)
        self.assertFalse(result["all_safe"], result)

    def test_if_normal_translation_passes(self):
        self.assertSafe(
            "가스가 감지되면 즉시 대피하세요.",
            "如果检测到气体，请立即撤离。",
            "Nếu phát hiện khí, hãy sơ tán ngay lập tức.",
        )

    def test_supported_if_source_markers_are_structured(self):
        for source in (
            "가스가 감지되면 대피하세요.",
            "가스가 감지된다면 대피하세요.",
            "가스가 감지될 경우 대피하세요.",
        ):
            with self.subTest(source=source):
                requirements = extract_source_requirements(source)
                conditional = next(
                    item for item in requirements
                    if item["kind"] == "conditional_gas_detected"
                )
                self.assertEqual(conditional["condition_sequence"], "if")

    def test_if_condition_deletion_is_blocked(self):
        self.assertBlocked(
            "가스가 감지되면 대피하세요.",
            "请立即撤离。",
            "Hãy sơ tán ngay lập tức.",
        )

    def test_if_condition_event_promoted_to_command_is_blocked(self):
        self.assertBlocked(
            "가스가 감지되면 대피하세요.",
            "请检测气体。",
            "Hãy phát hiện khí.",
        )

    def test_unless_normal_translation_passes(self):
        self.assertSafe(
            "전원을 차단하지 않으면 정비하지 마세요.",
            "除非切断电源，否则请勿维修设备。",
            "Trừ khi đã ngắt nguồn, không được bảo trì thiết bị.",
        )

    def test_other_supported_unless_conditions_pass(self):
        cases = (
            (
                "환기가 되지 않으면 작업하지 마세요.",
                "如果不通风，请勿作业。",
                "Nếu không thông gió, không được làm việc.",
            ),
            (
                "안전난간이 없으면 이 구역에 들어가지 마세요.",
                "如果没有安全护栏，请勿进入该区域。",
                "Nếu không có lan can an toàn, không được đi vào khu vực này.",
            ),
        )
        for case in cases:
            with self.subTest(source=case[0]):
                self.assertSafe(*case)

    def test_unless_condition_deletion_is_blocked(self):
        self.assertBlocked(
            "전원을 차단하지 않으면 정비하지 마세요.",
            "请勿维修设备。",
            "Không được bảo trì thiết bị.",
        )

    def test_command_polarity_inversion_is_blocked(self):
        self.assertBlocked(
            "안전난간이 없으면 이 구역에 들어가지 마세요.",
            "进入没有安全护栏的区域。",
            "Hãy đi vào khu vực không có lan can an toàn.",
        )

    def test_condition_and_main_command_are_distinct(self):
        requirements = extract_source_requirements(
            "전원을 차단하지 않으면 정비하지 마세요."
        )
        conditional = next(
            item for item in requirements
            if item["kind"] == "conditional_power_not_off"
        )
        self.assertEqual(conditional["condition_sequence"], "unless")
        self.assertEqual(conditional["action"], "maintain")
        self.assertEqual(conditional["polarity"], "prohibited")
        self.assertEqual(conditional["clause_role"], "command")
        self.assertNotEqual(conditional["action"], "power_off")

    def test_ventilation_condition_command_change_is_blocked(self):
        self.assertBlocked(
            "환기가 되지 않으면 작업하지 마세요.",
            "请通风。",
            "Hãy thông gió.",
        )

    def test_existing_before_passes(self):
        self.assertSafe(
            "타설하기 전에 준비를 다시 확인하세요.",
            "浇筑前请再次检查准备工作。",
            "Hãy kiểm tra lại công tác chuẩn bị trước khi đổ bê tông.",
        )

    def test_existing_after_passes(self):
        self.assertSafe(
            "준비를 확인한 뒤 타설하세요.",
            "确认准备工作后，请浇筑混凝土。",
            "Sau khi kiểm tra công tác chuẩn bị, hãy đổ bê tông.",
        )

    def test_existing_until_passes(self):
        self.assertSafe(
            "타설이 끝날 때까지 아래 구역에 들어가지 마세요.",
            "直到混凝土浇筑结束，请勿进入下方区域。",
            "Không được đi vào khu vực phía dưới cho đến khi đổ bê tông kết thúc.",
        )

    def test_existing_during_passes(self):
        self.assertSafe(
            "거푸집 해체 작업 중 아래 구역에 들어가지 마세요.",
            "模板拆除作业期间，请勿进入下方区域。",
            "Trong khi tháo dỡ cốp pha, không được đi vào khu vực phía dưới.",
        )


if __name__ == "__main__":
    unittest.main()
