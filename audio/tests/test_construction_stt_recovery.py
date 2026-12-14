"""Model-free regression tests for context-bound STT recovery and UI gating."""
from __future__ import annotations

import ast
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from src.stt.construction_stt_recovery import (
    recover_construction_stt,
    unverified_field_block_reason,
)
from src.translation.verified_site_translations import (
    STT_ALIASES,
    VERIFIED_SITE_TRANSLATIONS,
    get_guarded_verified_translation,
    match_verified_translation,
)


class ConstructionSttRecoveryTests(unittest.TestCase):
    RECOVERY_CASES = [
        ("된고로 조금만 들어서 맞춰봐", "덴고로 조금만 들어서 맞춰봐"),
        ("덴구로 조금만 들어서 맞춰봐", "덴고로 조금만 들어서 맞춰봐"),
        ("이 높이는 말비기면 충분해, 괜히 달지 마", "이 높이는 말비계면 충분해, 괜히 달지 마"),
        ("병민제 먼저 치고 매벽 작업 들어가", "벽린제 먼저 치고 외벽 작업 들어가"),
        ("벽린지 먼저 치고 벽 작업 들어가", "벽린제 먼저 치고 외벽 작업 들어가"),
        ("덴고로 조금만 넓어서 맞춰봐", "덴고로 조금만 들어서 맞춰봐"),
        ("이 돋비는 말비계면 충분해, 괜히 달지마", "이 높이는 말비계면 충분해, 괜히 달지마"),
        ("이 룩기는 말비계면 충분해, 괜히 달지마", "이 높이는 말비계면 충분해, 괜히 달지마"),
        ("이제 먼저 치고 외벽 작업 들어가", "벽린제 먼저 치고 외벽 작업 들어가"),
        ("노립 순서 바뀌면 다시 풀어야 돼", "조립 순서 바뀌면 다시 풀어야 돼"),
        (
            "해치는 위해서부터 순서 절대 바꾸지 마",
            "해체는 위에서부터, 순서 절대 바꾸지 마",
        ),
    ]
    NEGATIVE_CASES = [
        "해치는 사람을 찾고 있어",
        "노립이라는 이름의 카페에 갔어",
        "된고는 사전에 없는 말이야",
        "벽 작업 일정을 확인해 줘",
        "이 높이는 충분해 보인다",
        "회의실이 넓어서 쾌적해",
        "덴고로 넓어서 맞춰봐",
        "덴고로 조금만 넓어서 확인해봐",
        "이 돋비는 말비계면 충분해 보여",
        "이 룩기는 충분해, 괜히 달지마",
        "이제 먼저 치고 외벽 작업을 확인해",
        "이제 먼저 치고 내벽 작업 들어가",
        "이제 먼저 치고 외벽 작업 들어가지 마",
        "이 순서대로 다시 풀어야 해.",
        "아래에 전부 놓아 주세요.",
        "오늘 할 때 바꾸지 마.",
        "발 디딜 때 조심해.",
        "작업부터 시작해.",
        "이제 순서를 다시 확인해.",
        "사과 까기 덜 됐어. 다시 한 번 밀어.",
    ]
    FIELD_20260929_RECOVERY_CASES = [
        ("이 순서받기면 다시 풀어야 해.", "조립 순서 바뀌면 다시 풀어야 돼."),
        ("나라시 가기 덜 됐어. 다시 한번 밀어.", "나라시까기 덜 됐어, 다시 한 번 밀어."),
        ("나라시 가기 덜 냈어. 다시 한 번 밀어.", "나라시까기 덜 됐어, 다시 한 번 밀어."),
        ("여긴 발 디딜 때 없어. 달비계 아니면 작업 안 된다.",
         "여긴 발 디딜 데 없어. 달비계 아니면 작업 안 된다."),
        ("여긴 발 딜일 때 없어. 달비계 아니면 작업 안 된다.",
         "여긴 발 디딜 데 없어. 달비계 아니면 작업 안 된다."),
        ("여긴 발 디딜 때 없어. 발비계 아니면 작업 안 된다.",
         "여긴 발 디딜 데 없어. 달비계 아니면 작업 안 된다."),
        ("양중 중이니까 아래에 전부 비워.", "양중 중이니까 아래 전부 비워"),
        ("양중 중이니까 아래 정분 비워.", "양중 중이니까 아래 전부 비워"),
        ("해체는 위해서부터 순서 절 때 바꾸지 마.",
         "해체는 위에서부터, 순서 절대 바꾸지 마."),
        ("해체는 위해서부터 순서할 때 바꾸지 마.",
         "해체는 위에서부터, 순서 절대 바꾸지 마."),
        ("해체는 위해서부터 순서전일 때 바꾸지 마.",
         "해체는 위에서부터, 순서 절대 바꾸지 마."),
        ("빨리 끝내고 야리끼리 하자.", "일 빨리 끝내고 야리끼리하자"),
        ("일을 끝내고 야리끼리 하자.", "일 빨리 끝내고 야리끼리하자"),
        ("이거 안삐지니까 오한마 가져와.", "이거 안 깨지니까 오함마 가져와."),
        ("먹인 접근금지니까 절대 들어오지 마.", "여긴 접근금지니까 절대 들어오지 마."),
        ("헬멧이랑 안전화, 보호구, 작업부터 해.", "헬멧이랑 안전화, 보호구 착용부터 해"),
        ("여기, 추락주의니까, 난간 잡고 이롱해.", "여기 추락주의니까 난간 잡고 이동해."),
        ("지금 타전 들어가면 되돌릴 수 없어. 준비 끝났어?",
         "지금 타설 들어가면 되돌릴 수 없어, 준비 끝났어?"),
        ("지금 타설 들어가면 배돌릴 수 없어. 준비 끝났어?",
         "지금 타설 들어가면 되돌릴 수 없어, 준비 끝났어?"),
    ]
    FIELD_20260929_BLOCK_CASES = [
        "양중 중이니떠, 아래전복, 기워.",
        "충작주의니까 난간 잡고 이동해.",
        "순서 바뀌면 다시 뿌려야 해.",
        "그럼 금지니까 잘 되데들어오지 마.",
    ]
    CALIBRATION3_NEGATIVE_CASES = [
        "발표 순서가 바뀌면 다시 연락해야 해.",
        "요리 순서가 바뀌면 다시 확인해야 해.",
        "번호 순서가 바뀌면 다시 정리해야 해.",
        "오늘은 들어오지 마.",
        "주차 금지라고 적혀 있어.",
        "사용이 금지되어 있으니 확인해.",
        "이 순서대로 다시 진행해.",
        "사진 촬영부터 해.",
        "보호구 사진을 촬영해.",
        "보호구 작업부터 해.",
        "보호구 촬영부터 해.",
        "안전화 작업부터 해.",
        "팩매시랑 안전화 오고 촬영부터 해.",
    ]

    def test_gold1_confirmed_microphone_wavs_recover_without_changing_existing_match(self):
        root = Path(__file__).resolve().parents[1]
        runs = (
            "20261004_222818",
            "20261004_231423",
        )
        expected = "오늘 공구리 치니까 가네 먼저 잡아라."
        for run in runs:
            results = root / "output" / "gold22_live" / run / "results.jsonl"
            rows = [
                json.loads(line)
                for line in results.read_text(encoding="utf-8").splitlines()
            ]
            gold1 = [row for row in rows if row["gold_id"] == "G01"]
            self.assertEqual(len(gold1), 1)
            row = gold1[0]
            self.assertTrue(Path(row["input_wav"]).is_file())
            self.assertEqual(row["expected_korean"], expected)

            recovery = recover_construction_stt(row["stt_raw"])
            self.assertEqual(recovery["corrected"], expected)
            self.assertIn("concrete_alignment_gold1", recovery["candidate_types"])

            verified = get_guarded_verified_translation(recovery["corrected"])
            self.assertIsNotNone(verified)
            self.assertEqual(verified["canonical"], expected)
            self.assertIs(verified["all_safe"], True)
            self.assertIs(verified["blocked"], False)

    def test_gold1_unconfirmed_words_and_changed_actions_do_not_match(self):
        from src.safety.construction_rules import normalize_construction_korean
        from src.safety.normalizer import normalize_text

        unconfirmed_or_different = (
            "오늘 공구리 찌니까 간에 먼저 잡아라.",
            "오늘 공구리지니까 간에 먼저 잡아라.",
            "오늘 공구리티니까 가게 먼저 잡아라.",
            "오늘 공구리 치니까 가게 먼저 다봐라.",
            "오늘 공구리 치니까 가네 나중에 잡아라.",
            "오늘 공구리티니까 간에 나중에 잡아라.",
            "오늘 공구리티니까 간에 먼저 다봐라.",
            "오늘 공구리티니까 간에 먼저 잡지 마.",
            "오늘 공구리티니까 간에 먼저 들어가.",
            "오늘 공구리티니까 간에 먼저 들어가지 마.",
            "오늘 공구리티니까 간에 먼저 켜.",
            "오늘 공구리티니까 간에 먼저 끄지 마.",
        )
        for observed in unconfirmed_or_different:
            with self.subTest(observed=observed):
                recovery = recover_construction_stt(observed)
                self.assertEqual(recovery["corrected"], observed)
                normalized = normalize_text(recovery["corrected"])
                processed = normalize_construction_korean(normalized)["normalized"]
                for candidate in (observed, recovery["corrected"], normalized, processed):
                    self.assertIsNone(match_verified_translation(candidate))

    def test_observed_microphone_recovery(self):
        for observed, expected in self.RECOVERY_CASES:
            with self.subTest(observed=observed):
                result = recover_construction_stt(observed)
                self.assertEqual(result["corrected"], expected)
                self.assertTrue(result["changed"])
                verified = get_guarded_verified_translation(expected)
                self.assertIsNotNone(verified)
                self.assertIs(verified["all_safe"], True)

    def test_context_prevents_overcorrection(self):
        for ordinary in self.NEGATIVE_CASES:
            with self.subTest(ordinary=ordinary):
                result = recover_construction_stt(ordinary)
                self.assertEqual(result["corrected"], ordinary)
                self.assertFalse(result["changed"])

    def test_live_electrical_warning_recovers_only_with_explicit_power_subject(self):
        cases = (
            "전원 살아있어, 감전의 주위에.",
            "전원 살아있어, 감전해줘요.",
            "전원 살아 있어, 감전해 주예.",
        )
        for observed in cases:
            with self.subTest(observed=observed):
                result = recover_construction_stt(observed)
                self.assertEqual(result["corrected"], "전원 살아 있어, 감전에 주의해.")
                self.assertIn("electrical_live", result["candidate_types"])
                verified = get_guarded_verified_translation(result["corrected"])
                self.assertIsNotNone(verified)
                self.assertIs(verified["all_safe"], True)

    def test_uncertain_live_subject_is_unchanged_and_forced_fail_closed(self):
        safe_claim = {"checked": True, "all_safe": True}
        for observed in (
            "저는 살아있어, 감전해줘요.",
            "저런 사람 있어, 감전해 주예.",
        ):
            with self.subTest(observed=observed):
                result = recover_construction_stt(observed)
                self.assertEqual(result["corrected"], observed)
                self.assertFalse(result["changed"])
                self.assertIn("electrical_live_unverified", result["candidate_types"])
                self.assertEqual(
                    unverified_field_block_reason(
                        observed, observed, observed, safe_claim, result
                    ),
                    ("electrical_live_unverified",),
                )

    def test_person_alive_context_never_becomes_live_power(self):
        for ordinary in (
            "저는 살아 있어.",
            "사람이 살아 있어, 구조대가 오고 있어.",
            "저는 살아 있어, 감전 사고 뉴스를 봤어요.",
        ):
            with self.subTest(ordinary=ordinary):
                result = recover_construction_stt(ordinary)
                self.assertEqual(result["corrected"], ordinary)
                self.assertNotIn("전원", result["corrected"])

    def test_sledgehammer_observed_terms_require_tool_context(self):
        for observed in (
            "이거 안 깨지니까 오함막 가져와.",
            "벽이 깨지지 않으니까 오한마 가져와.",
        ):
            with self.subTest(observed=observed):
                result = recover_construction_stt(observed)
                self.assertIn("오함마", result["corrected"])
                self.assertNotRegex(result["corrected"], r"오함막|오한마")
                self.assertIn("sledgehammer", result["candidate_types"])

        for ordinary in (
            "오한마디만 해 주세요.",
            "오함막이라는 지명을 확인해.",
            "오한마 선생님이 가져왔어.",
            "오함막 가져와.",
        ):
            with self.subTest(ordinary=ordinary):
                result = recover_construction_stt(ordinary)
                self.assertEqual(result["corrected"], ordinary)

    def test_suspended_scaffold_observed_variants_need_all_three_context_gates(self):
        cases = (
            "여긴 발 비릴 데 없어. 달비계 아니면 작업 안 된다.",
            "여긴 발 딜일 데 없어. 발비계 아니면 작업 안 된다.",
            "여긴 발비릴 데 없어. 발비계 아니면 작업 안 된다.",
        )
        for observed in cases:
            with self.subTest(observed=observed):
                result = recover_construction_stt(observed)
                self.assertEqual(result["corrected"], "여긴 발 디딜 데 없어. 달비계 아니면 작업 안 된다.")
                self.assertIn("suspended_scaffold_context", result["candidate_types"])
                verified = get_guarded_verified_translation(result["corrected"])
                self.assertIsNotNone(verified)
                self.assertIs(verified["all_safe"], True)

    def test_suspended_scaffold_terms_do_not_recover_without_full_context(self):
        for ordinary in (
            "발비계",
            "발비계 상태를 확인해.",
            "발 비릴 데 없어.",
            "발비계 아니면 작업 안 된다.",
            "발 비릴 데 없어. 발비계로 작업할 수 있다.",
        ):
            with self.subTest(ordinary=ordinary):
                result = recover_construction_stt(ordinary)
                self.assertEqual(result["corrected"], ordinary)

    def test_20260929_observed_variants_recover_only_to_verified_gold(self):
        for observed, expected in self.FIELD_20260929_RECOVERY_CASES:
            with self.subTest(observed=observed):
                result = recover_construction_stt(observed)
                self.assertEqual(result["corrected"], expected)
                self.assertTrue(result["applied_rules"])
                verified = get_guarded_verified_translation(result["corrected"])
                self.assertIsNotNone(verified)
                self.assertIs(verified["all_safe"], True)

    def test_20260929_low_confidence_variants_fail_closed(self):
        unknown = {"checked": False, "all_safe": None}
        for observed in self.FIELD_20260929_BLOCK_CASES:
            with self.subTest(observed=observed):
                result = recover_construction_stt(observed)
                self.assertFalse(result["changed"])
                self.assertTrue(result["candidate_detected"])
                self.assertTrue(unverified_field_block_reason(
                    observed, result["corrected"], result["corrected"], unknown, result
                ))

    def test_existing_verified_fixture_sizes_are_unchanged(self):
        self.assertEqual(len(VERIFIED_SITE_TRANSLATIONS), 23)
        self.assertEqual(len(STT_ALIASES), 29)

    def test_calibration3_negative_sentences_are_not_recovered_or_candidates(self):
        for ordinary in self.CALIBRATION3_NEGATIVE_CASES:
            with self.subTest(ordinary=ordinary):
                result = recover_construction_stt(ordinary)
                self.assertEqual(result["corrected"], ordinary)
                self.assertFalse(result["changed"])
                self.assertFalse(result["candidate_detected"])
                self.assertIsNone(match_verified_translation(ordinary))

    def test_gold14_equivalent_word_order_aliases_are_verified(self):
        canonical = "헬멧이랑 안전화, 보호구 착용부터 해"
        for alias in (
            "헬멧이랑 안전화, 보호구부터 착용해.",
            "헬멧이랑 안전화, 보호구 부터 착용해.",
        ):
            with self.subTest(alias=alias):
                result = get_guarded_verified_translation(alias)
                self.assertEqual(result["canonical"], canonical)
                self.assertEqual(result["match_type"], "alias")
                self.assertIs(result["all_safe"], True)

    def test_gold_2_canonical_is_field_confirmed_compound(self):
        canonical = "나라시까기 덜 됐어, 다시 한 번 밀어."
        self.assertIn(canonical, VERIFIED_SITE_TRANSLATIONS)
        self.assertNotIn("나라기까기 덜 됐어, 다시 한 번 밀어.", VERIFIED_SITE_TRANSLATIONS)
        self.assertEqual(match_verified_translation(canonical)["match_type"], "exact")
        self.assertEqual(
            match_verified_translation("나라기까기 덜 됐어, 다시 한 번 밀어.")["canonical"],
            canonical,
        )

    def test_safe_none_blocks_only_field_like_input(self):
        unknown = {"checked": False, "all_safe": None}
        field = "말비기 작업을 확인해"
        recovery = recover_construction_stt(field)
        self.assertTrue(unverified_field_block_reason(
            field, recovery["corrected"], recovery["corrected"], unknown, recovery
        ))
        ordinary = "오늘 점심 먹었어"
        recovery = recover_construction_stt(ordinary)
        self.assertFalse(unverified_field_block_reason(
            ordinary, ordinary, ordinary, unknown, recovery
        ))


def _compile_ui_process(fake_translate):
    root = Path(__file__).resolve().parents[1]
    tree = ast.parse((root / "scripts/ui_gpu_worker.py").read_text())
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "process_wav"
    )
    from src.safety.construction_rules import normalize_construction_korean
    from src.safety.normalizer import normalize_text

    namespace = {
        "Path": Path,
        "time": __import__("time"),
        "datetime": datetime,
        "TTS_ROOT": Path("/unused"),
        "OUTPUT_LANGUAGES": ("zh", "vi"),
        "PTT_OUTPUTS": ("BIG0", "BIG1"), "PTT_BIG_OUTPUTS": ("BIG0", "BIG1"),   # BIG0 = zh, BIG1 = vi
        "run_one_tts": Mock(return_value=0.0), "send_general_to_btd700": Mock(return_value=True),
        "normalize_text": normalize_text,
        "normalize_construction_korean": normalize_construction_korean,
        "translate_dual_safe": fake_translate,
        "ThreadPoolExecutor": ThreadPoolExecutor,
        "as_completed": as_completed,
        "get_auracast_playback": Mock(),
        "run_one_tts_streaming": Mock(return_value=0.0),
        "append_csv": Mock(),
        "print": Mock(),
        "transcribe_audio": Mock(),
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), "ui_gpu_worker.py", "exec"), namespace)
    return namespace


class UiTranslationGateTests(unittest.TestCase):
    def test_uncertain_live_electrical_observation_cannot_reach_tts(self):
        unsafe_semantic_pass = {
            "zh": "有触电危险。", "vi": "Có nguy cơ điện giật.",
            "checked": True, "all_safe": True, "blocked": False,
            "fallback_used": True,
        }
        fake_translate = Mock(return_value=unsafe_semantic_pass)
        namespace = _compile_ui_process(fake_translate)
        namespace["transcribe_audio"].return_value = "저는 살아있어, 감전해줘요."
        status = namespace["process_wav"](Path("/unused/input.wav"))
        self.assertEqual(status, "translation_blocked")
        fake_translate.assert_called_once()
        namespace["run_one_tts_streaming"].assert_not_called()

    def test_calibration3_negative_sentences_keep_existing_nllb_path(self):
        unknown = {
            "zh": "自由翻译", "vi": "Bản dịch tự do", "checked": False,
            "all_safe": None, "blocked": False, "fallback_used": False,
        }
        for raw in ConstructionSttRecoveryTests.CALIBRATION3_NEGATIVE_CASES:
            with self.subTest(raw=raw):
                fake_translate = Mock(return_value=unknown)
                namespace = _compile_ui_process(fake_translate)
                namespace["transcribe_audio"].return_value = raw
                namespace["process_wav"](Path("/unused/input.wav"))
                fake_translate.assert_called_once()

    def test_corrupted_ppe_microphone_observation_remains_blocked(self):
        unknown = {
            "zh": "错误译文", "vi": "Bản dịch sai", "checked": False,
            "all_safe": None, "blocked": False, "fallback_used": False,
        }
        fake_translate = Mock(return_value=unknown)
        namespace = _compile_ui_process(fake_translate)
        namespace["transcribe_audio"].return_value = "팩매시랑 안전화 오고 촬영부터 해."
        self.assertEqual(
            namespace["process_wav"](Path("/unused/input.wav")),
            "translation_blocked",
        )
        fake_translate.assert_called_once()
        namespace["run_one_tts_streaming"].assert_not_called()

    def test_calibration3_p0_raw_cannot_reach_foreign_tts(self):
        unknown = {
            "zh": "错误译文", "vi": "Bản dịch sai", "checked": False,
            "all_safe": None, "blocked": False, "fallback_used": False,
        }
        for raw in (
            "순서 바뀌면 다시 뿌려야 해.",
            "그럼 금지니까 잘 되데들어오지 마.",
        ):
            with self.subTest(raw=raw):
                fake_translate = Mock(return_value=unknown)
                namespace = _compile_ui_process(fake_translate)
                namespace["transcribe_audio"].return_value = raw
                status = namespace["process_wav"](Path("/unused/input.wav"))
                self.assertEqual(status, "translation_blocked")
                fake_translate.assert_not_called()
                namespace["run_one_tts_streaming"].assert_not_called()

    def test_p0_assembly_variant_cannot_reach_tts_when_unverified(self):
        unknown = {
            "zh": "错误译文", "vi": "Bản dịch sai", "checked": False,
            "all_safe": None, "blocked": False, "fallback_used": False,
        }
        fake_translate = Mock(return_value=unknown)
        namespace = _compile_ui_process(fake_translate)
        namespace["transcribe_audio"].return_value = "이 순서받기면 다시 풀어야 해."
        with patch(
            "src.translation.verified_site_translations.get_guarded_verified_translation",
            return_value=None,
        ):
            status = namespace["process_wav"](Path("/unused/input.wav"))
        self.assertEqual(status, "translation_blocked")
        namespace["run_one_tts_streaming"].assert_not_called()
        labels = [call.args[0] for call in namespace["print"].call_args_list if call.args]
        self.assertIn("STT_RECOVERY:", labels)
        self.assertIn("RECOVERY_RULES:", labels)
        self.assertIn("CORRECTED :", labels)

    def test_ui_blocks_failed_recovered_field_translation_before_tts(self):
        namespace = _compile_ui_process(Mock(return_value={"checked": False, "all_safe": None}))
        namespace["transcribe_audio"].return_value = "해치는 위해서부터 순서 절대 바꾸지 마"
        canonical = match_verified_translation("해체는 위에서부터, 순서 절대 바꾸지 마")["canonical"]
        with patch.dict(VERIFIED_SITE_TRANSLATIONS, {canonical: {"zh": "错误", "vi": "Sai"}}):
            status = namespace["process_wav"](Path("/unused/input.wav"))
        self.assertEqual(status, "translation_blocked")
        namespace["run_one_tts_streaming"].assert_not_called()

    def test_ui_blocks_safe_none_for_recovery_candidate(self):
        unknown = {
            "zh": "错误译文", "vi": "Bản dịch sai", "checked": False,
            "all_safe": None, "blocked": False, "fallback_used": False,
        }
        namespace = _compile_ui_process(Mock(return_value=unknown))
        namespace["transcribe_audio"].return_value = "말비기 작업을 확인해"
        status = namespace["process_wav"](Path("/unused/input.wav"))
        self.assertEqual(status, "translation_blocked")
        namespace["run_one_tts_streaming"].assert_not_called()

    def test_ui_blocks_safe_none_for_general_free_speech(self):
        unknown = {
            "zh": "今天吃午饭了吗？", "vi": "Hôm nay bạn đã ăn trưa chưa?",
            "checked": False, "all_safe": None, "blocked": False,
            "fallback_used": False,
        }
        namespace = _compile_ui_process(Mock(return_value=unknown))
        namespace["transcribe_audio"].return_value = "오늘 점심 먹었어?"
        status = namespace["process_wav"](Path("/unused/input.wav"))
        self.assertEqual(status, "translation_blocked")
        namespace["run_one_tts_streaming"].assert_not_called()


if __name__ == "__main__":
    unittest.main()
