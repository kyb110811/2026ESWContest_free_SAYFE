"""Model-free regression tests. No model, device, TTS or environment writes."""
from __future__ import annotations

import importlib
import ast
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import re
import sys
import time
import types
import unittest
from unittest.mock import Mock, patch

from src.safety.construction_rules import normalize_construction_korean
from src.translation.safety_preprocessor import preprocess_for_translation
from src.translation.safety_guard import validate_translation
from src.translation.safety_fallback import apply_safety_fallback
from src.translation.verified_site_translations import (
    VERIFIED_SITE_TRANSLATIONS, STT_ALIASES, get_verified_translation,
    get_guarded_verified_translation, match_verified_translation,
)


def model_free_engine():
    # Only the external backend imports are substituted. Real pipeline code,
    # preprocessing, lookup, Guard and fallback run unchanged. Model calls below
    # are explicit test doubles and must never initialize a CUDA/model runtime.
    ct2 = types.ModuleType("ctranslate2")
    transformers = types.ModuleType("transformers")
    transformers.AutoTokenizer = None
    with patch.dict(sys.modules, {"ctranslate2": ct2, "transformers": transformers}):
        engine = importlib.import_module("src.translation.nllb_engine")
    sys.modules["src.translation.nllb_engine"] = engine
    return engine


ENGINE = model_free_engine()
ROOT = Path(__file__).resolve().parents[1]
SECTION = (ROOT / "docs/SAYFE_field_glossary_goldset.md").read_text().split("## 3.")[1].split("## 4.")[0]
GOLD = re.findall(r"^\d+\. (.+)$", SECTION, re.M)

# Baseline aliases are frozen independently of the production lookup table.
BASELINE_ALIASES = [
    ("여긴 접근근지니까 절대 들어오지 마", 13),
    ("헬멧이랑 안전화, 보호구부터 착용해.", 14),
    ("헬멧이랑 안전화, 보호구 부터 착용해.", 14),
    ("용답 들어가면 수정 안 돼 취부 다시 확인해", 18),
    ("용답 들어가면 수정 안 돼 부재 위치 맞춤 및 고정 다시 확인해", 18),
    ("양종 추리니가 아리전부 피워", 20),
    ("양정 중이니까 안의 전복이오", 20),
    ("배면 흔한 발견주의 주변 여기 화기 엉덩이니까 불사용금지야", 17),
    ("나라기까기 덜 됐어 다시 한 번 밀어", 2),
    ("나라시가 기별됐어 다시 한 번 밀어", 2),
    ("바닥 고르기가 기별됐어 다시 한 번 밀어", 2),
    ("양종 중이니까 아래 전부 비워", 20),
    ("위험하니까 전부 작업중지에", 12),
    ("위험하니까 전부 작업 중지에", 12),
    ("나라시 깍이 덜 됐어 다시 한 번 밀어", 2),
    ("바닥 고르기 깍이 덜 됐어 다시 한 번 밀어", 2),
    ("나라시각이 발됐어 다시 한 번 밀어", 2),
    ("바닥 고르기각이 발됐어 다시 한 번 밀어", 2),
    ("오늘 공구리 찌니까 간을 먼저 잡아라", 1),
    ("오늘 콘크리트 찌니까 간을 먼저 잡아라", 1),
    ("오늘 공구리치니까 갈래 먼저 잡아라", 1),
    ("오늘 콘크리트치니까 갈래 먼저 잡아라", 1),
    ("오늘 공구리치니까 간에 먼저 잡아라", 1),
    ("오늘 콘크리트치니까 간에 먼저 잡아라", 1),
    ("여기 초락주의니까 난간 잡고 이동해", 15),
    ("된고로 조금만 들어서 맞춰봐", 6),
    ("판넬 순서 잘못 올라갔어 다시 내려", 11),
    ("일 빨리 끝나고 야리끼리 하자", 3),
    ("일 빨리 끝나고 야리끼리 하죠", 3),
]

SOURCE_ATTACKS = [
    "아시바 먼저 놓고 밑에서 작업해.",
    "아시바 먼저 놓고 아래에서 작업해.",
    "아시바 먼저 놓고 위에서 작업하지 마.",
    "아시바 먼저 놓고 위에서 작업하면 안 돼.",
    "아시바 나중에 놓고 위에서 작업해.",
    "아시바 놓기 전에 위에서 작업해.",
    "아시바 먼저 놓지 말고 위에서 작업해.",
    "양중 중이니까 위 전부 비워.",
    "양중 중이니까 아래 전부 비우지 마.",
    "양중 중이지만 아래에 있어도 돼.",
    "해체는 밑에서부터, 순서 절대 바꾸지 마.",
    "해체는 아래에서부터, 순서 절대 바꾸지 마.",
    "해체는 위에서부터, 순서 절대 바꿔.",
    "해체는 위에서부터, 순서 바꿔도 돼.",
    "용접 들어가면 수정 돼, 취부 다시 확인해.",
    "용접 들어가도 수정할 수 있어, 확인 안 해도 돼.",
    "여긴 발 디딜 데 없어. 달비계 아니어도 작업 된다.",
    "여긴 발 디딜 데 없어. 달비계 아니면 작업 가능하다.",
    "이 높이는 말비계면 충분해, 괜히 달아.",
    "이 높이는 말비계면 충분하지 않아, 괜히 달지마.",
    "판넬 순서 잘못 올라갔어, 다시 올려.",
    "판넬 순서 잘못 올라갔어, 다시 내리지 마.",
    "지금 타설 들어가면 되돌릴 수 있어, 준비 끝났어?",
    "지금 타설 들어가면 되돌릴 수 없어, 준비 안 끝났어.",
    "전원 죽어 있어, 감전에 주의해.",
    "위험하니까 전부 작업중지하지 마.",
    "헬멧이랑 안전화, 보호구 착용하지 마.",
    "벽린제 치기 전에 외벽 작업 들어가.",
    "벽린제 나중에 치고 외벽 작업 들어가.",
    "여긴 접근금지니까 절대 들어와.",
    "여긴 접근 가능하니까 들어와.",
    "여긴 접근금지니까 들어가도 돼.",
    "여기 화기엄금이니까 불 사용 허용이야.",
    "여기 화기엄금이니까 불 사용해도 돼.",
    "여기 화기 엉덩이니까 불 사용해도 돼.",
    "여기 불사용금지라는 말은 잘못됐어.",
    "오늘 공구리 치니까 가네 나중에 잡아라.",
    "조립 순서 바뀌면 다시 안 풀어도 돼.",
    "조립 순서 안 바뀌면 다시 풀어야 돼.",
    "아시바 먼저 놓고 위에서 작업해. 아니, 작업하지 마.",
]

# Independent deletion/reversal mutations of object, action, polarity, location,
# sequence or condition. Each pair is tested separately in each language.
TARGET_MUTATIONS = {
    1: (("先", "最后"), ("trước tiên", "sau cùng")),
    2: (("还没做好", "已经做好"), ("vẫn chưa", "đã")),
    3: (("收尾处理", "收工"), ("hoàn thiện cuối", "kết thúc công việc")),
    4: (("大锤", "小锤"), ("búa tạ", "búa nhỏ")),
    5: (("上面", "下面"), ("phía trên", "phía dưới")),
    6: (("撬棍", "吊车"), ("xà beng", "cần cẩu")),
    7: (("不准确", "准确"), ("không chính xác", "chính xác")),
    8: (("移动式脚手架", "低型作业脚手架"), ("giàn giáo di động", "giàn giáo thấp")),
    9: (("不能", "可以"), ("không được", "được")),
    10: (("外墙防护网", "准备工作"), ("lưới an toàn tường", "công tác chuẩn bị")),
    11: (("放下来", "升上去"), ("hạ xuống", "nâng lên")),
    12: (("停止", "不要停止"), ("phải dừng", "không được dừng")),
    13: (("绝对不要", "可以"), ("tuyệt đối không được", "được phép")),
    14: (("先佩戴", "不要佩戴"), ("phải đội", "không được đội")),
    15: (("抓稳护栏", "不要抓护栏"), ("bám chắc", "buông")),
    16: (("仍然带电", "已经断电"), ("vẫn đang có điện", "đã ngắt điện")),
    17: (("禁止使用", "允许使用"), ("không được sử dụng", "được phép sử dụng")),
    18: (("不能再修改", "可以再修改"), ("không thể sửa lại", "có thể sửa lại")),
    19: (("无法返工", "可以返工"), ("không thể làm lại", "có thể làm lại")),
    20: (("下面", "上面"), ("phía dưới", "phía trên")),
    21: (("如果", "即使没有"), ("nếu thay đổi", "nếu không thay đổi")),
    22: (("从上往下", "从下往上"), ("từ trên xuống dưới", "từ dưới lên trên")),
}


class GoldTests(unittest.TestCase):
    pass


class CanonicalBaselineTests(unittest.TestCase):
    pass


class AliasBaselineTests(unittest.TestCase):
    pass


class AdversarialTests(unittest.TestCase):
    pass


class FallbackTests(unittest.TestCase):
    pass


def gold_test(index):
    def test(self):
        source = GOLD[index - 1]
        with patch.object(ENGINE, "translate_dual_batch", side_effect=AssertionError("Verified must not call NLLB")):
            for value in (source, normalize_construction_korean(source)["normalized"],
                          preprocess_for_translation(source)["processed"]):
                result = ENGINE.translate_dual_safe(value)
                self.assertIs(result["all_safe"], True)
                self.assertFalse(result["blocked"])
                checked = validate_translation(value, result["zh"], result["vi"])
                self.assertTrue(checked["details"][0]["zh_roles"])
                self.assertTrue(checked["details"][0]["vi_roles"])
    return test


def canonical_test(index):
    def test(self):
        result = match_verified_translation(GOLD[index - 1])
        self.assertEqual(result["match_type"], "exact")
        self.assertEqual(get_verified_translation(GOLD[index - 1]), result["translation"])
        self.assertTrue(get_guarded_verified_translation(GOLD[index - 1])["all_safe"])
    return test


def alias_test(alias, index):
    def test(self):
        self.assertIn(alias, STT_ALIASES)
        self.assertEqual(get_verified_translation(alias), get_verified_translation(GOLD[index - 1]))
        result = get_guarded_verified_translation(alias)
        self.assertIn(result["match_type"], ("alias", "exact"))
        self.assertIs(result["all_safe"], True)
    return test


def source_attack_test(source):
    def test(self):
        for value in (source, normalize_construction_korean(source)["normalized"],
                      preprocess_for_translation(source)["processed"]):
            self.assertIsNone(get_verified_translation(value), value)
        wrong = {"zh": "可以作业。", "vi": "Được phép làm việc.", "translation_time": 0.0}
        with patch.object(ENGINE, "translate_dual_batch", return_value=wrong):
            result = ENGINE.translate_dual_safe(source)
        self.assertIsNot(result["all_safe"], True)
        self.assertFalse(result["zh"])
        self.assertFalse(result["vi"])
    return test


def target_attack_test(index, language, append=False):
    def test(self):
        source = GOLD[index - 1]
        candidate = get_verified_translation(source)
        original = candidate[language]
        if append:
            candidate[language] += "允许进入。" if language == "zh" else " Được phép đi vào."
        else:
            old, new = TARGET_MUTATIONS[index][0 if language == "zh" else 1]
            self.assertIn(old, original.lower())
            candidate[language] = original.lower().replace(old, new)
        checked = validate_translation(source, candidate["zh"], candidate["vi"])
        self.assertIs(checked[language + "_safe"], False)
        other = "vi" if language == "zh" else "zh"
        self.assertIs(checked[other + "_safe"], True)
    return test


def fallback_test(index):
    def test(self):
        source = GOLD[index - 1]
        expected = get_verified_translation(source)
        checked = validate_translation(source, "x", expected["vi"])
        result = apply_safety_fallback("x", expected["vi"], checked["zh_missing"], [], source_text=source)
        self.assertEqual(result["zh"], expected["zh"])
        self.assertEqual(result["vi"], expected["vi"])
        self.assertEqual(result["vi_added"], [])
        self.assertTrue(validate_translation(source, result["zh"], result["vi"])["all_safe"])
        no_source = apply_safety_fallback("x", "y", checked["zh_missing"], [])
        self.assertFalse(no_source["fallback_used"])
    return test


for n in range(1, 23):
    setattr(GoldTests, f"test_gold_{n:02}", gold_test(n))
    if n != 21:
        setattr(CanonicalBaselineTests, f"test_canonical_{n:02}", canonical_test(n))
    setattr(FallbackTests, f"test_complete_source_{n:02}", fallback_test(n))
    for lang in ("zh", "vi"):
        setattr(AdversarialTests, f"test_target_reversal_{n:02}_{lang}", target_attack_test(n, lang))
        setattr(AdversarialTests, f"test_target_extra_clause_{n:02}_{lang}", target_attack_test(n, lang, True))
for n, (alias, index) in enumerate(BASELINE_ALIASES, 1):
    setattr(AliasBaselineTests, f"test_alias_{n:02}", alias_test(alias, index))
for n, source in enumerate(SOURCE_ATTACKS, 1):
    setattr(AdversarialTests, f"test_source_{n:02}", source_attack_test(source))


class IntegrationTests(unittest.TestCase):
    def test_equivalent_target_roles_are_accepted(self):
        for number, language, old, new in [
            (5, "zh", "上面", "上方"), (5, "vi", "phía trên", "bên trên"),
            (6, "zh", "抬起", "撬起"), (20, "zh", "下面区域", "下方区域"),
            (20, "vi", "phía dưới", "bên dưới"), (21, "zh", "如果", "若"),
            (21, "vi", "trình tự", "thứ tự"), (22, "zh", "从上往下", "自上而下"),
        ]:
            source = GOLD[number - 1]
            candidate = get_verified_translation(source)
            candidate[language] = candidate[language].replace(old, new)
            self.assertTrue(validate_translation(source, candidate["zh"], candidate["vi"])["all_safe"])

    def test_safe_fuzzy_equipment_variant_is_still_guarded(self):
        result = get_guarded_verified_translation("양정 중이니까 아래 전부 비워.")
        self.assertEqual(result["match_type"], "fuzzy")
        self.assertTrue(result["all_safe"])
        self.assertIn("吊装", result["zh"])

    def test_ui_gate_before_tts(self):
        # Compile the actual worker function, excluding all hardware startup
        # code. Every external effect is mocked, including its CSV finally.
        from src.safety.normalizer import normalize_text
        tree = ast.parse((ROOT / "scripts/ui_gpu_worker.py").read_text())
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                        and node.name == "process_wav")
        namespace = {
            "Path": Path, "time": time, "datetime": datetime,
            "TTS_ROOT": Path("/unused"), "OUTPUT_LANGUAGES": ("zh", "vi"),
            "PTT_OUTPUTS": ("BIG0", "BIG1"), "PTT_BIG_OUTPUTS": ("BIG0", "BIG1"),   # BIG0 = zh, BIG1 = vi (no BTD700 speech)
            "run_one_tts": Mock(return_value=0.0), "send_general_to_btd700": Mock(return_value=True),
           
            "normalize_text": normalize_text,
            "normalize_construction_korean": normalize_construction_korean,
            "translate_dual_safe": ENGINE.translate_dual_safe,
            "ThreadPoolExecutor": ThreadPoolExecutor, "as_completed": as_completed,
            "get_auracast_playback": Mock(), "run_one_tts_streaming": Mock(return_value=0.0),
            "append_csv": Mock(), "print": Mock(), "transcribe_audio": Mock(),
        }
        exec(compile(ast.Module(body=[function], type_ignores=[]), "ui_gpu_worker.py", "exec"), namespace)
        namespace["transcribe_audio"].return_value = GOLD[5]
        self.assertEqual(namespace["process_wav"](Path("/unused/input.wav")), "ok")
        self.assertEqual(namespace["run_one_tts_streaming"].call_count, 2)
        namespace["run_one_tts_streaming"].reset_mock()
        canonical = match_verified_translation(GOLD[5])["canonical"]
        with patch.dict(VERIFIED_SITE_TRANSLATIONS, {canonical: {"zh": "错误", "vi": "Sai"}}):
            self.assertEqual(namespace["process_wav"](Path("/unused/input.wav")), "translation_blocked")
        namespace["run_one_tts_streaming"].assert_not_called()
        namespace["transcribe_audio"].return_value = SOURCE_ATTACKS[2]
        with patch.object(ENGINE, "translate_dual_batch", return_value={
            "zh": "请作业。", "vi": "Hãy làm việc.", "translation_time": 0.0,
        }):
            self.assertEqual(namespace["process_wav"](Path("/unused/input.wav")), "translation_blocked")
        namespace["run_one_tts_streaming"].assert_not_called()

    def test_lifting_evacuation_verified_skips_nllb_and_reaches_tts(self):
        from src.safety.normalizer import normalize_text
        tree = ast.parse((ROOT / "scripts/ui_gpu_worker.py").read_text())
        function = next(node for node in tree.body if isinstance(node, ast.FunctionDef)
                        and node.name == "process_wav")
        nllb = Mock(side_effect=AssertionError("Verified must not call NLLB"))
        tts = Mock(return_value=0.0)
        namespace = {
            "Path": Path, "time": time, "datetime": datetime,
            "TTS_ROOT": Path("/unused"), "OUTPUT_LANGUAGES": ("zh", "vi"),
            "PTT_OUTPUTS": ("BIG0", "BIG1"), "PTT_BIG_OUTPUTS": ("BIG0", "BIG1"),   # BIG0 = zh, BIG1 = vi (no BTD700 speech)
            "run_one_tts": Mock(return_value=0.0), "send_general_to_btd700": Mock(return_value=True),
           
            "normalize_text": normalize_text,
            "normalize_construction_korean": normalize_construction_korean,
            "translate_dual_safe": nllb,
            "ThreadPoolExecutor": ThreadPoolExecutor, "as_completed": as_completed,
            "get_auracast_playback": Mock(), "run_one_tts_streaming": tts,
            "append_csv": Mock(), "print": Mock(), "transcribe_audio": Mock(),
        }
        exec(compile(ast.Module(body=[function], type_ignores=[]), "ui_gpu_worker.py", "exec"), namespace)
        source = "지금 양중 작업중입니다. 아래 위험구역에서 모두 대피하세요."
        namespace["transcribe_audio"].return_value = source

        self.assertEqual(namespace["process_wav"](Path("/unused/input.wav")), "ok")
        nllb.assert_not_called()
        self.assertEqual(tts.call_count, 2)
        spoken = {call.args[0]: call.args[1] for call in tts.call_args_list}
        self.assertEqual(spoken, VERIFIED_SITE_TRANSLATIONS[source])

    def test_fixture_sizes(self):
        self.assertEqual(len(GOLD), 22)
        self.assertEqual(len(VERIFIED_SITE_TRANSLATIONS), 23)
        self.assertEqual(len(STT_ALIASES), 29)
        self.assertEqual(len(BASELINE_ALIASES), 29)

    def test_glossary_anchors(self):
        for number, zh, vi in [(2, "表面找平", "làm phẳng"),
                               (3, "收尾处理", "hoàn thiện cuối"), (6, "撬棍", "xà beng"),
                               (8, "移动式脚手架", "giàn giáo di động"),
                               (10, "外墙防护网", "lưới an toàn tường"),
                               (20, "吊装", "nâng hạ"), (21, "组装", "lắp ráp")]:
            candidate = get_verified_translation(GOLD[number - 1])
            self.assertIn(zh, candidate["zh"])
            self.assertIn(vi, candidate["vi"].lower())

    def test_guard_rejects_review_counterexamples(self):
        for number, zh, vi in [
            (1, "不要浇筑混凝土。", "Không được đổ bê tông."),
            (16, "电源已经断开，没有触电危险。", "Nguồn điện đã ngắt, không có nguy cơ điện giật."),
            (19, "浇筑混凝土。", "Đổ bê tông."),
        ]:
            result = validate_translation(GOLD[number - 1], zh, vi)
            self.assertFalse(result["zh_safe"])
            self.assertFalse(result["vi_safe"])

    def test_corrupted_verified_is_blocked_before_return(self):
        source = match_verified_translation(GOLD[5])["canonical"]
        with patch.dict(VERIFIED_SITE_TRANSLATIONS, {source: {"zh": "稍微吊起一点，对准位置。", "vi": "Nâng lên một chút."}}):
            for result in (get_guarded_verified_translation(source), ENGINE.translate_dual_safe(source)):
                self.assertTrue(result["blocked"])
                self.assertFalse(result["zh"])
                self.assertFalse(result["vi"])
                self.assertFalse(result["all_safe"])

    def test_no_invented_moving_state(self):
        result = apply_safety_fallback("", "", ["excavator_moving_keep_out"],
                                       ["excavator_moving_keep_out"],
                                       source_text="굴착기 후방에 접근하지 마십시오.")
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["zh"], "")
        self.assertEqual(result["vi"], "")

    def test_no_unrelated_cross_language_compound(self):
        result = apply_safety_fallback("", "", ["excavator_rear_keep_out"], ["gas_oxygen_measurement"])
        self.assertFalse(result["fallback_used"])
        self.assertEqual(result["zh"], "")
        self.assertEqual(result["vi"], "")

    def test_triple_join_recovers_complete_field_meaning(self):
        with patch.object(ENGINE, "translate_triple_batch", return_value={
            "en": "Unverified English.", "zh": "x", "vi": "y", "translation_time": 0.0,
        }):
            for source in GOLD:
                result = ENGINE.translate_triple_safe(source)
                expected = get_verified_translation(source)
                self.assertEqual(result["zh"], expected["zh"])
                self.assertEqual(result["vi"], expected["vi"])
                self.assertTrue(result["zh_safe"])
                self.assertTrue(result["vi_safe"])
                self.assertIsNone(result["en_safe"])
                self.assertIsNone(result["all_safe"])


if __name__ == "__main__":
    unittest.main()
