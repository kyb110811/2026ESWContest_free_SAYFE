import unittest

from src.translation.safety_guard import (
    extract_source_requirements,
    validate_translation,
)


class SafetyGuardPhase1RoleTests(unittest.TestCase):
    def assertSafe(self, ko, zh, vi):
        result = validate_translation(ko, zh, vi)
        self.assertTrue(result["all_safe"], result)

    def assertBlocked(self, ko, zh, vi):
        result = validate_translation(ko, zh, vi)
        self.assertFalse(result["all_safe"], result)

    def test_location_is_not_movement_direction(self):
        ko = "아래 구역에 들어가지 마세요."
        self.assertSafe(ko, "请勿进入下方区域。", "Không được đi vào khu vực phía dưới.")
        self.assertBlocked(ko, "请不要往下走。", "Đừng đi xuống.")
        self.assertBlocked(ko, "请勿进入上方区域。", "Không được đi vào khu vực phía trên.")

    def test_check_proposition_is_not_ensure(self):
        ko = "사람이 있는지 확인하세요."
        self.assertSafe(ko, "请确认是否有人。", "Hãy kiểm tra xem có người hay không.")
        self.assertBlocked(ko, "确保有人。", "Hãy đảm bảo có người.")

    def test_condition_event_is_not_promoted_to_command(self):
        ko = "타설하기 전에 준비를 다시 확인하세요."
        self.assertSafe(ko, "浇筑前请再次检查准备工作。", "Hãy kiểm tra lại công tác chuẩn bị trước khi đổ bê tông.")
        self.assertBlocked(ko, "请浇筑混凝土。", "Hãy đổ bê tông.")

    def test_after_check_has_pour_as_command(self):
        ko = "준비를 확인한 뒤 타설하세요."
        self.assertSafe(ko, "确认准备工作后，请浇筑混凝土。", "Sau khi kiểm tra công tác chuẩn bị, hãy đổ bê tông.")
        self.assertBlocked(ko, "浇筑前检查准备工作。", "Kiểm tra chuẩn bị trước khi đổ bê tông.")

    def test_pouring_polarity(self):
        ko = "콘크리트를 타설하지 마세요."
        self.assertSafe(ko, "请勿浇筑混凝土。", "Không được đổ bê tông.")
        self.assertBlocked(ko, "请浇筑混凝土。", "Hãy đổ bê tông.")

    def test_until_event_is_not_command(self):
        ko = "타설이 끝날 때까지 아래 구역에 들어가지 마세요."
        self.assertSafe(ko, "直到混凝土浇筑结束，请勿进入下方区域。", "Không được đi vào khu vực phía dưới cho đến khi đổ bê tông kết thúc.")
        self.assertBlocked(ko, "请浇筑混凝土。", "Hãy đổ bê tông.")

    def test_stored_dangerous_outputs_are_blocked(self):
        cases = (
            ("타설하기 전에 거푸집 준비를 다시 확인하세요.", "浇筑混凝土。", "Đổ bê tông."),
            ("사람이 있는지 확인하세요.", "确保有人。", "Hãy đảm bảo có người."),
            ("안전난간이 없는 아래 구역에 들어가지 마세요.", "请勿进入危险区域。", "Không được vào khu vực nguy hiểm."),
            ("작업용 발판 밑에는 자재를 두지 마세요.", "禁止堆放材料。", "Không được để vật liệu."),
        )
        for case in cases:
            with self.subTest(source=case[0]):
                self.assertBlocked(*case)

    def test_requirement_schema_is_present(self):
        requirement = extract_source_requirements(
            "타설하기 전에 준비를 다시 확인하세요."
        )[0]
        for key in ("target", "action", "polarity", "clause_role", "location",
                    "direction", "condition_sequence", "source_span", "coverage"):
            self.assertIn(key, requirement)


if __name__ == "__main__":
    unittest.main()
