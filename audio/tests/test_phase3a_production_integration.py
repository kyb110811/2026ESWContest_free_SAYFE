import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

import scripts.ui_gpu_worker as ui_worker
from src.translation import nllb_engine
from src.translation.safety_guard import extract_source_requirements
from src.translation.safety_preprocessor import preprocess_for_translation


def _translation_state(zh_safe, vi_safe, *, fallback_used=False):
    all_safe = zh_safe and vi_safe
    return {
        "zh": "安全的中文。" if zh_safe else "",
        "vi": "Bản dịch an toàn." if vi_safe else "",
        "zh_safe": zh_safe,
        "vi_safe": vi_safe,
        "all_safe": all_safe,
        "blocked": not all_safe,
        "fallback_used": fallback_used,
        "safety_validation": {
            "checked": True,
            "zh_safe": zh_safe,
            "vi_safe": vi_safe,
            "all_safe": all_safe,
        },
    }


class ProductionTtsBoundaryTests(unittest.TestCase):
    def _run_process(self, translation, *, verified=None, block_reasons=(),
                     candidate_types=()):
        tts = Mock(return_value=0.01)
        translate = Mock(return_value=translation)
        verified_lookup = Mock(return_value=verified)
        recovery = {
            "corrected": "일반 안전 지시입니다.",
            "applied_rules": [],
            "candidate_types": set(candidate_types),
            "candidate_detected": bool(candidate_types),
        }
        with ExitStack() as stack:
            stack.enter_context(patch.object(ui_worker, "OUTPUT_LANGUAGES", ("zh", "vi")))
            stack.enter_context(patch.object(ui_worker, "transcribe_audio", return_value="일반 안전 지시입니다."))
            stack.enter_context(patch.object(ui_worker, "normalize_text", side_effect=lambda value: value))
            stack.enter_context(patch.object(ui_worker, "normalize_construction_korean",
                                             side_effect=lambda value: {"normalized": value, "matches": []}))
            stack.enter_context(patch.object(ui_worker, "translate_dual_safe", translate))
            stack.enter_context(patch.object(ui_worker, "run_one_tts_streaming", tts))
            stack.enter_context(patch.object(ui_worker, "get_auracast_playback", return_value=Mock()))
            stack.enter_context(patch.object(ui_worker, "append_csv"))
            stack.enter_context(patch("src.translation.language_support.invalid_language_status",
                                      return_value=None))
            stack.enter_context(patch("src.audio.foreign_slots.runtime_assignment",
                                      return_value=(Mock(), None)))
            stack.enter_context(patch(
                "src.stt.construction_stt_recovery.recover_construction_stt",
                return_value=recovery,
            ))
            stack.enter_context(patch(
                "src.stt.construction_stt_recovery.unverified_field_block_reason",
                return_value=tuple(block_reasons),
            ))
            stack.enter_context(patch(
                "src.translation.verified_site_translations.get_guarded_verified_translation",
                verified_lookup,
            ))
            status = ui_worker.process_wav(Path("/tmp/phase3a_mock.wav"))
        return status, tts, translate, verified_lookup

    def test_case_1_zh_unsafe_blocks_both_tts(self):
        state = _translation_state(False, True)
        status, tts, _, _ = self._run_process(state)
        self.assertEqual(status, "translation_blocked")
        self.assertTrue(state["blocked"])
        tts.assert_not_called()

    def test_case_2_vi_unsafe_blocks_both_tts(self):
        state = _translation_state(True, False)
        status, tts, _, _ = self._run_process(state)
        self.assertEqual(status, "translation_blocked")
        tts.assert_not_called()

    def test_case_3_both_unsafe_blocks_both_tts(self):
        state = _translation_state(False, False)
        status, tts, _, _ = self._run_process(state)
        self.assertEqual(status, "translation_blocked")
        tts.assert_not_called()

    def test_case_5_unresolved_requirement_blocks_tts(self):
        state = _translation_state(False, False)
        state["zh_missing"] = ["role_power_off_before_event"]
        state["vi_missing"] = ["role_power_off_before_event"]
        status, tts, _, _ = self._run_process(state)
        self.assertEqual(status, "translation_blocked")
        tts.assert_not_called()

    def test_case_6_unverified_field_blocks_before_and_after_nllb(self):
        safe = _translation_state(True, True)
        status, tts, translate, _ = self._run_process(
            safe, candidate_types={"assembly_order_unverified"},
        )
        self.assertEqual(status, "translation_blocked")
        translate.assert_not_called()
        tts.assert_not_called()

        status, tts, translate, _ = self._run_process(
            safe, block_reasons=("field_semantics",),
        )
        self.assertEqual(status, "translation_blocked")
        translate.assert_called_once()
        tts.assert_not_called()

    def test_case_7_verified_translation_skips_nllb_and_runs_two_tts(self):
        verified = _translation_state(True, True)
        verified.update({
            "verified_translation_used": True,
            "zh": "请佩戴安全帽。",
            "vi": "Hãy đội mũ bảo hộ.",
        })
        status, tts, translate, verified_lookup = self._run_process(
            _translation_state(False, False), verified=verified,
        )
        self.assertEqual(status, "ok")
        translate.assert_not_called()
        self.assertGreaterEqual(verified_lookup.call_count, 1)
        self.assertEqual(tts.call_count, 2)
        self.assertEqual({call.args[0] for call in tts.call_args_list}, {"zh", "vi"})


class TranslationPipelineIntegrationTests(unittest.TestCase):
    @staticmethod
    def _translate(source, outputs):
        iterator = iter(outputs)

        def fake_batch(_unit):
            zh, vi = next(iterator)
            return {"zh": zh, "vi": vi, "translation_time": 0.0}

        with patch("src.translation.verified_site_translations.get_guarded_verified_translation",
                   return_value=None), patch.object(
                       nllb_engine, "translate_dual_batch", side_effect=fake_batch
                   ):
            return nllb_engine.translate_dual_safe(source)

    def test_case_4_failed_fallback_keeps_unit_then_finally_blocks(self):
        source = "기계를 전비하기 전에 전원을 차단하세요."
        result = self._translate(source, [
            ("请切断电源。", "Hãy ngắt nguồn điện."),
        ])
        self.assertFalse(result["all_safe"])
        self.assertTrue(result["blocked"])
        self.assertFalse(result["fallback_used"])
        unit = result["unit_results"][0]
        self.assertEqual(unit["zh"], unit["raw_zh"])
        self.assertEqual(unit["vi"], unit["raw_vi"])
        self.assertFalse(unit["zh_replaced"])
        self.assertFalse(unit["vi_replaced"])

        status, tts, _, _ = ProductionTtsBoundaryTests()._run_process(result)
        self.assertEqual(status, "translation_blocked")
        tts.assert_not_called()

    def test_case_8_only_zh_fallback_preserves_vi(self):
        source = "콘크리트 타설 장소에는 들어가지 마세요."
        original_vi = "Không được đi vào hoặc tiếp cận khu vực đổ bê tông."
        result = self._translate(source, [("错误。", original_vi)])
        self.assertTrue(result["all_safe"])
        self.assertFalse(result["blocked"])
        self.assertTrue(result["fallback_used"])
        unit = result["unit_results"][0]
        self.assertTrue(unit["zh_replaced"])
        self.assertFalse(unit["vi_replaced"])
        self.assertTrue(unit["zh_fallback"])
        self.assertFalse(unit["vi_fallback"])
        self.assertEqual(result["vi"], original_vi)
        status, tts, _, _ = ProductionTtsBoundaryTests()._run_process(result)
        self.assertEqual(status, "ok")
        self.assertEqual(tts.call_count, 2)

    def test_case_9_only_vi_fallback_preserves_zh(self):
        source = "콘크리트 타설 장소에는 들어가지 마세요."
        original_zh = "请勿进入或靠近混凝土浇筑区域。"
        result = self._translate(source, [(original_zh, "Sai.")])
        self.assertTrue(result["all_safe"])
        self.assertFalse(result["blocked"])
        self.assertTrue(result["fallback_used"])
        unit = result["unit_results"][0]
        self.assertFalse(unit["zh_replaced"])
        self.assertTrue(unit["vi_replaced"])
        self.assertFalse(unit["zh_fallback"])
        self.assertTrue(unit["vi_fallback"])
        self.assertEqual(result["zh"], original_zh)
        status, tts, _, _ = ProductionTtsBoundaryTests()._run_process(result)
        self.assertEqual(status, "ok")
        self.assertEqual(tts.call_count, 2)

    def test_case_10_full_sentence_only_role_uses_final_fallback(self):
        source = "타설하기 전에. 준비를 다시 확인하세요."
        result = self._translate(source, [
            ("浇筑混凝土前。", "Trước khi đổ bê tông."),
            ("请浇筑混凝土。", "Hãy đổ bê tông."),
        ])
        self.assertEqual(len(result["unit_results"]), 2)
        self.assertTrue(all(not item["zh_replaced"] for item in result["unit_results"]))
        self.assertTrue(all(not item["vi_replaced"] for item in result["unit_results"]))
        self.assertNotIn("role_check_before_pouring", result["zh_missing"])
        self.assertNotIn("role_check_before_pouring", result["vi_missing"])
        self.assertTrue(result["fallback_used"])
        self.assertTrue(result["all_safe"])
        self.assertFalse(result["blocked"])
        self.assertIn("检查", result["zh"])
        self.assertIn("kiểm tra", result["vi"].lower())
        status, tts, _, _ = ProductionTtsBoundaryTests()._run_process(result)
        self.assertEqual(status, "ok")
        self.assertEqual(tts.call_count, 2)


class PreprocessorRequirementAuditTests(unittest.TestCase):
    def _requirements(self, source):
        processed = preprocess_for_translation(source)["processed"]
        return processed, extract_source_requirements(processed)

    def test_before_after_until_during_and_presence_are_retained(self):
        cases = (
            ("타설하기 전에 준비를 다시 확인하세요.", "before_pouring"),
            ("준비를 확인한 뒤 타설하세요.", "after_check"),
            ("바닥 고르기가 끝날 때까지 다니지 마세요.", "until_complete"),
            ("거푸집 해체 작업 중 아래 구역에 들어가지 마세요.", "during"),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                _, requirements = self._requirements(source)
                self.assertIn(expected, {
                    item["condition_sequence"] for item in requirements
                })

        for source, expected in (("사람 있는지 확인하세요.", "presence_unknown"),
                                 ("사람 없는지 확인하세요.", "presence_absent")):
            with self.subTest(source=source):
                _, requirements = self._requirements(source)
                self.assertIn(expected, {item["polarity"] for item in requirements})

    def test_if_and_unless_are_structured_without_promoting_condition_event(self):
        cases = (
            (
                "가스가 감지되면 안으로 들어가지 마세요.",
                "감지되면", "conditional_gas_detected", "if",
            ),
            (
                "환기하지 않으면 내부로 들어가지 마세요.",
                "하지 않으면", "conditional_not_ventilated", "unless",
            ),
        )
        for source, marker, kind, sequence in cases:
            with self.subTest(source=source):
                processed, requirements = self._requirements(source)
                self.assertIn(marker, processed)
                conditional = next(
                    item for item in requirements if item["kind"] == kind
                )
                self.assertEqual(conditional["condition_sequence"], sequence)
                self.assertEqual(conditional["action"], "enter")
                self.assertEqual(conditional["polarity"], "prohibited")
                self.assertEqual(conditional["clause_role"], "command")
                self.assertNotIn(
                    conditional["action"], ("detect_gas", "ventilate")
                )


if __name__ == "__main__":
    unittest.main()
