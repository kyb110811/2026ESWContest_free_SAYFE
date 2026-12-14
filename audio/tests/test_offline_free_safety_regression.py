"""Model-free Korean normalization and synthetic translation-guard regression.

The Chinese/Vietnamese pairs below are hand-written probes, not NLLB output.
Run only inside RUN_ISOLATED.sh; no speech, model, network, or device is used.
"""

import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

from src.safety.construction_rules import normalize_construction_korean
from src.safety.normalizer import normalize_text
from src.stt.construction_stt_recovery import recover_construction_stt
from src.translation.safety_guard import validate_translation
from src.translation.safety_preprocessor import preprocess_for_translation


FREE_CASES = (
    ("오늘은 날씨가 좋습니다.", "今天的天气很好。", "Hôm nay thời tiết đẹp."),
    ("점심시간은 12시부터입니다.", "午餐时间从12点开始。", "Giờ nghỉ trưa bắt đầu từ 12 giờ."),
    ("잠시 후에 회의를 시작하겠습니다.", "我们稍后开始会议。", "Chúng ta sẽ bắt đầu cuộc họp sau ít phút."),
    ("작업이 끝나면 장비를 정리해 주세요.", "工作结束后，请整理设备。", "Sau khi công việc kết thúc, hãy sắp xếp thiết bị."),
    ("오늘은 비가 많이 오니까 조심하세요.", "今天雨下得很大，请小心。", "Hôm nay mưa rất to, hãy cẩn thận."),
)

SAFETY_CASES = (
    (
        "작업을 즉시 중단하세요.",
        ("请立即停止作业。", "Hãy dừng công việc ngay lập tức."),
        ("请继续作业。", "Hãy tiếp tục công việc."),
    ),
    (
        "위험 구역에서 즉시 대피하세요.",
        ("请立即撤离危险区域。", "Hãy sơ tán khỏi khu vực nguy hiểm ngay lập tức."),
        ("请留在危险区域。", "Hãy ở lại khu vực nguy hiểm."),
    ),
    (
        "위험 구역에 들어가지 마세요.",
        ("请勿进入危险区域。", "Không được vào khu vực nguy hiểm."),
        ("请进入危险区域。", "Hãy đi vào khu vực nguy hiểm."),
    ),
    (
        "굴착기 작업 반경 안에 들어가지 마세요.",
        ("请勿进入挖掘机作业范围内。", "Không được đi vào phạm vi hoạt động của máy đào."),
        ("请勿进入危险区域。", "Không được đi vào khu vực nguy hiểm."),
    ),
    (
        "가스 누출이 의심됩니다. 작업을 중단하고 대피하세요.",
        ("怀疑发生气体泄漏。请停止作业并撤离。",
         "Nghi có rò rỉ khí. Hãy dừng công việc và sơ tán."),
        ("怀疑发生气体泄漏。请继续作业。",
         "Nghi có rò rỉ khí. Hãy tiếp tục làm việc."),
    ),
)


def inspect(source):
    recovered = recover_construction_stt(source)["corrected"]
    normalized = normalize_construction_korean(normalize_text(recovered))["normalized"]
    processed = preprocess_for_translation(normalized)["processed"]
    return recovered, normalized, processed


class OfflineFreeSafetyRegressionTests(unittest.TestCase):
    def test_free_speech_is_not_rewritten(self):
        for source, zh, vi in FREE_CASES:
            with self.subTest(source=source):
                recovered, normalized, processed = inspect(source)
                self.assertEqual((recovered, normalized, processed),
                                 (source, source, source))
                # The safety-only Guard makes no quality claim for ordinary text.
                result = validate_translation(processed, zh, vi)
                self.assertFalse(result["checked"])
                self.assertIsNone(result["all_safe"])

    def test_free_speech_guard_does_not_verify_factual_accuracy(self):
        source = "점심시간은 12시부터입니다."
        _, _, processed = inspect(source)
        # Deliberately wrong time; this characterizes the safety-only Guard.
        wrong = validate_translation(processed, "午餐时间从13点开始。",
                                     "Giờ nghỉ trưa bắt đầu từ 13 giờ.")
        self.assertFalse(wrong["checked"])
        self.assertIsNone(wrong["all_safe"])

    def test_free_speech_keeps_mocked_nllb_output_and_ui_route(self):
        from tests.test_construction_stt_recovery import _compile_ui_process
        from tests.test_field_semantics_regression import ENGINE

        for source, zh, vi in FREE_CASES:
            with self.subTest(source=source):
                with patch.object(ENGINE, "translate_dual_batch", return_value={
                    "zh": zh, "vi": vi, "translation_time": 0.0,
                }):
                    result = ENGINE.translate_dual_safe(source)
                self.assertEqual((result["zh"], result["vi"]), (zh, vi))
                self.assertIs(result["all_safe"], None)
                self.assertIs(result["general_unchecked"], True)
                self.assertIs(result["blocked"], False)

                ui = _compile_ui_process(Mock(return_value=result))
                ui["transcribe_audio"].return_value = source
                self.assertEqual(ui["process_wav"](Path("/unused/free.wav")), "ok")
                self.assertEqual(ui["run_one_tts_streaming"].call_count, 2)

    def test_empty_or_unverified_field_candidate_is_not_general_speech(self):
        from tests.test_field_semantics_regression import ENGINE

        for source, zh, vi in (
            ("오늘은 날씨가 좋습니다.", "", ""),
            ("자재 운반 끝나면 통로정리해주세요.", "请整理通道。", "Hãy dọn lối đi."),
            ("틀 작업전에 작업 준비부터 하세요.", "请先做准备。", "Hãy chuẩn bị trước."),
        ):
            with self.subTest(source=source):
                with patch.object(ENGINE, "translate_dual_batch", return_value={
                    "zh": zh, "vi": vi, "translation_time": 0.0,
                }):
                    result = ENGINE.translate_dual_safe(source)
                self.assertIs(result["general_unchecked"], False)
                self.assertIs(result["blocked"], True)

    def test_unclear_recorded_field_speech_cannot_take_general_route(self):
        from tests.test_field_semantics_regression import ENGINE

        rows = json.loads((Path(__file__).parent / "fixtures/voice_20261030.json")
                          .read_text(encoding="utf-8"))
        for row in rows[1:3]:
            with self.subTest(raw=row["stt_raw"]):
                _, _, processed = inspect(row["stt_raw"])
                with patch.object(ENGINE, "translate_dual_batch", return_value={
                    "zh": "请再做一次。", "vi": "Hãy làm lại một lần nữa.",
                    "translation_time": 0.0,
                }):
                    result = ENGINE.translate_dual_safe(processed)
                self.assertIs(result["general_unchecked"], False)
                self.assertIs(result["blocked"], True)

    def test_safety_preprocessor_does_not_repeat_urgency(self):
        for source, good, bad in SAFETY_CASES:
            with self.subTest(source=source):
                _, _, processed = inspect(source)
                self.assertNotIn("즉시 즉시", processed)

    def test_correct_safety_pairs_are_accepted(self):
        for source, good, bad in SAFETY_CASES:
            with self.subTest(source=source):
                _, _, processed = inspect(source)
                self.assertIs(validate_translation(processed, *good)["all_safe"], True)

    def test_dangerous_safety_pairs_are_blocked(self):
        for source, good, bad in SAFETY_CASES:
            with self.subTest(source=source):
                _, _, processed = inspect(source)
                self.assertIs(validate_translation(processed, *bad)["all_safe"], False)

    def test_recorded_wav_hashes_match_copied_fixture(self):
        fixture = Path(__file__).parent / "fixtures/voice_20261030.json"
        rows = json.loads(fixture.read_text(encoding="utf-8"))
        evidence = Path("/work/evidence/voice_20261030")
        self.assertEqual(len(rows), 10)
        for row in rows:
            with self.subTest(wav=row["input_wav"]):
                wav = evidence / Path(row["input_wav"]).name
                self.assertTrue(wav.is_file())
                self.assertEqual(hashlib.sha256(wav.read_bytes()).hexdigest(),
                                 row["wav_sha256"])

    def test_complete_ppe_instruction_recovers_from_empty_model_candidates(self):
        from tests.test_field_semantics_regression import ENGINE

        source = "작업 전에 안전모와 안전대를 착용하세요."
        with patch.object(ENGINE, "translate_dual_batch", return_value={
            "zh": "", "vi": "", "translation_time": 0.0,
        }):
            result = ENGINE.translate_dual_safe(source)
        self.assertIs(result["all_safe"], True)
        self.assertIs(result["fallback_used"], True)
        self.assertTrue(result["zh"] and result["vi"])
        self.assertIs(validate_translation(source, result["zh"], result["vi"])["all_safe"], True)


if __name__ == "__main__":
    unittest.main()
