"""Safety repairs tested with altered contexts and adversarial target relations."""
import unittest

from src.stt.construction_stt_recovery import recover_construction_stt, unverified_field_block_reason
from src.translation.safety_guard import validate_translation
from src.translation.safety_fallback import apply_safety_fallback


class FinalSemanticsTests(unittest.TestCase):
    def test_lifted_load_below_relation_is_preserved(self):
        sources = (
            "인양 중인 하중 아래로 지나가지 마세요.",
            "들어 올리고 있는 화물 아래로 통행하지 마십시오.",
            "매달린 하중 아래를 지나가지 마세요.",
        )
        safe = (
            ("不要通过起吊中的载荷下方。", "Không được đi qua phía dưới tải đang được nâng."),
            ("别过上升的货物下面。", "Đừng đi dưới những thứ đang được nâng lên."),
        )
        for source in sources:
            for zh, vi in safe:
                with self.subTest(source=source, zh=zh, vi=vi):
                    self.assertTrue(validate_translation(source, zh, vi)['all_safe'])

    def test_generic_below_area_cannot_replace_lifted_load(self):
        source = "들어 올리고 있는 화물 아래로 지나가지 마십시오."
        cases = (
            ("请勿通过下方区域。", "Không được đi qua khu vực phía dưới."),
            ("起吊中的载荷很危险。请勿通过下方区域。",
             "Tải đang được nâng rất nguy hiểm. Không được đi qua khu vực phía dưới."),
            ("请勿从固定货物下方通过。", "Không được đi qua phía dưới hàng đã đặt cố định."),
        )
        for zh, vi in cases:
            with self.subTest(zh=zh, vi=vi):
                result = validate_translation(source, zh, vi)
                self.assertFalse(result['zh_safe'])
                self.assertFalse(result['vi_safe'])

    def test_lifted_load_fallback_preserves_target_state_and_relation(self):
        source = "인양 중인 화물 아래를 통행하지 마세요."
        bad = validate_translation(source, "请勿通过下方区域。", "Không được đi qua khu vực phía dưới.")
        fixed = apply_safety_fallback('', '', bad['zh_missing'], bad['vi_missing'], source)
        self.assertTrue(validate_translation(source, fixed['zh'], fixed['vi'])['all_safe'])
        self.assertIn('起吊中的载荷', fixed['zh'])
        self.assertIn('tải đang được nâng', fixed['vi'])

    def test_worksite_must_not_narrow_to_office(self):
        for source in ("작업장에 들어가지 마세요.", "작업 현장에 들어오지 마십시오."):
            with self.subTest(source=source):
                bad = validate_translation(source, "不要进入工作室。", "Đừng vào phòng làm việc.")
                self.assertFalse(bad['zh_safe'])
                self.assertFalse(bad['vi_safe'])
                fixed = apply_safety_fallback('', '', bad['zh_missing'], bad['vi_missing'], source)
                self.assertTrue(validate_translation(source, fixed['zh'], fixed['vi'])['all_safe'])

    def test_heavy_equipment_is_not_large_construction(self):
        source = "중장비 작업이 끝날 때까지 위험 구역에 들어오지 마십시오."
        good_zh = "重型设备作业结束前，请勿进入危险区域。"
        bad = validate_translation(source, good_zh, "Đừng vào khu vực nguy hiểm cho đến khi công việc xây dựng lớn kết thúc.")
        self.assertTrue(bad['zh_safe'])
        self.assertFalse(bad['vi_safe'])
        fixed = apply_safety_fallback(good_zh, '', [], bad['vi_missing'], source)
        self.assertTrue(validate_translation(source, fixed['zh'], fixed['vi'])['all_safe'])

    def test_below_location_belongs_to_prohibited_action(self):
        source = "아래 구역으로 들어오지 마세요."
        for zh, vi in (
            ("请勿往下走。", "Đừng đi xuống."),
            ("下方有人。请勿进入上方区域。", "Có người phía dưới. Đừng vào khu vực phía trên."),
        ):
            result = validate_translation(source, zh, vi)
            self.assertFalse(result['zh_safe'])
            self.assertFalse(result['vi_safe'])
        self.assertTrue(validate_translation(source, "请勿进入下方区域。", "Không được vào khu vực phía dưới.")['all_safe'])

    def test_uncertain_source_cannot_be_overridden_by_safe_translation(self):
        for source in (
            "장비를 전비하기 전에 전원을 차단하십시오.",
            "나라시 작업 중입니다. 뷰러오지 마십시오.",
            "비계 아래 살람 있는지 점검하세요.",
        ):
            with self.subTest(source=source):
                recovery = recover_construction_stt(source)
                self.assertEqual(recovery['corrected'], source)
                self.assertIn('safety_source_corruption_unverified', recovery['candidate_types'])
                self.assertTrue(unverified_field_block_reason(source, source, source,
                    {'all_safe': True, 'safety_validation': {'checked': True}}, recovery))
                self.assertFalse(validate_translation(source, '请切断电源。', 'Hãy ngắt nguồn điện.')['all_safe'])

    def test_corrupt_tokens_need_safety_context(self):
        for source in ("전비 지출을 확인하세요.", "바다 사진을 확인하세요.", "살람이라는 이름을 확인하세요."):
            self.assertNotIn('safety_source_corruption_unverified', recover_construction_stt(source)['candidate_types'])


if __name__ == '__main__':
    unittest.main()
