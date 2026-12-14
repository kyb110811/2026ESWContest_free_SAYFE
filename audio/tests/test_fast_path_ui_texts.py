"""Fast Path UI: team-fixed sentences, BTD700 PCM-write evidence, honest output states, no repeat counter."""
import json
import tempfile
import time
import unittest
from pathlib import Path

from src.ui import broadcast_view as bv
from tests.test_broadcast_view import NOW, row

ROOT = Path(__file__).resolve().parents[1]
PLAN = {"sites": {"A": {"building": "208동", "languages": ["zh"]}, "B": {"building": "104동", "languages": ["zh", "vi"]}},
        "event_sites": {"GAS": "B"}}
ALL = {"BTD700": "IPC_ACCEPTED", "BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"}
TEXTS = bv.load_fast_path_texts(ROOT)


def group(jid, zone, outputs, kind, event, evidence=None, extra=()):
    rows = [row(jid, "QUEUED", active_until=NOW + 8, zone=zone, outputs=outputs, building_mode=True,
                kind=kind, fast_path_event=event), *extra]
    return bv.describe_group(rows, now=NOW + 1, evidence=evidence, texts=TEXTS, plan=PLAN)


class EvidenceParserTests(unittest.TestCase):
    def read(self, *records):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fast_path_timing.jsonl"
            path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")
            return bv.read_write_evidence(path, tail_bytes=None)

    def test_btd700_pcm_write_is_recognised_as_the_btd700_slot(self):
        ev = self.read({"journal_id": "j1", "stage": "BTD700_PCM_WRITE", "ts": 1000.5, "channel": "BTD700"})
        self.assertEqual(ev, {"j1": {"ko": 1000.5}})

    def test_failed_write_never_counts_as_a_write(self):
        ev = self.read({"journal_id": "j1", "stage": "BTD700_PCM_WRITE_FAILED", "ts": 1000.5})
        self.assertEqual(ev, {})

    def test_nrf_and_legacy_stages_are_unchanged(self):
        ev = self.read({"journal_id": "j", "stage": "FOREIGN_FIRST_WRITE", "ts": 5.0},
                       {"journal_id": "j", "stage": "KO_FIRST_WRITE", "ts": 6.0},
                       {"journal_id": "j", "stage": "TRIGGER_START", "ts": 1.0})
        self.assertEqual(ev, {"j": {"foreign": 5.0, "ko": 6.0}})


class OutputStateWordingTests(unittest.TestCase):
    def outs(self, g):
        return {o["key"]: o for o in g["outputs"]}

    def test_queue_only_has_no_write_claim(self):
        g = group("a", "A", {"BTD700": "IPC_ACCEPTED"}, "EXCAVATOR", "WORKER_IN_EQUIPMENT_ZONE")
        self.assertEqual(g["phase"], "queued")
        self.assertEqual(self.outs(g)["BTD700"]["write"], "PCM 파이프 쓰기 기록 없음")
        self.assertEqual(g["card_status"], "긴급방송 큐 등록 · 출력 확인 중")

    def test_btd700_write_is_a_pipe_write_not_playback_or_reception(self):
        g = group("a", "A", {"BTD700": "IPC_ACCEPTED"}, "EXCAVATOR", "WORKER_IN_EQUIPMENT_ZONE",
                  evidence={"a": {"ko": NOW + 0.011}})
        o = self.outs(g)
        self.assertEqual(g["phase"], "playing")
        self.assertIn("PCM 파이프 쓰기", o["BTD700"]["write"])
        self.assertIn("ALSA 출력·수신기 청취 미확인", o["BTD700"]["write"])
        self.assertEqual(o["BTD700"]["heard"], "수신기 청취 미확인")
        self.assertNotIn("송출 완료", g["card_status"] + g["list_status"])
        self.assertNotIn("완료", g["card_status"])
        self.assertEqual(g["card_status"], "긴급방송 PCM 출력 중")
        for stage in g["stages"]:
            if stage["stage"] == "KO_FIRST_WRITE":
                self.assertIn("ALSA 출력·수신기 재생 아님", stage["label"])
                self.assertIn("BTD700", stage["label"])

    def test_global_event_shows_a_write_only_on_the_output_that_wrote(self):
        g = group("g", "ALL", ALL, "GAS", "GAS_DANGER", evidence={"g": {"ko": NOW + 0.01}})
        o = self.outs(g)
        self.assertIn("PCM 파이프 쓰기", o["BTD700"]["write"])
        self.assertEqual(o["BIG0"]["write"], "PCM 파이프 쓰기 기록 없음")      # nRF has not written (yet)
        self.assertEqual(o["BIG1"]["write"], "PCM 파이프 쓰기 기록 없음")

    def test_drained_is_the_only_completion_state(self):
        drained = [row("d", "OUTPUT_DRAINED", 4.5, drained_after_sec=4.5)]
        g = bv.describe_group([row("d", "QUEUED", active_until=NOW + 8, zone="ALL", outputs=ALL, building_mode=True,
                                   kind="GAS", fast_path_event="GAS_DANGER"), *drained],
                              now=NOW + 5, evidence={"d": {"ko": NOW + .01}}, texts=TEXTS, plan=PLAN)
        self.assertEqual(g["phase"], "drained")
        self.assertEqual(g["card_status"], "출력 처리 완료")
        self.assertTrue(all(o["heard"] == "수신기 청취 미확인" for o in g["outputs"]))


class TeamSentenceDisplayTests(unittest.TestCase):
    def cards(self, g):
        return {c["lang"]: c for c in g["cards"]}

    def test_excavator_zone_a_shows_korean_reference_and_chinese_only(self):
        g = group("a", "A", {"BTD700": "IPC_ACCEPTED"}, "EXCAVATOR", "WORKER_IN_EQUIPMENT_ZONE")
        c = self.cards(g)
        self.assertEqual(c["ko"]["text"], "작업자 접근 감지, 장비 정지, 위험구역에서 즉시 벗어나세요.")
        self.assertEqual(c["zh"]["text"], TEXTS["EXCAVATOR"]["zh"])
        self.assertEqual((c["ko"]["role"], c["zh"]["role"], c["vi"]["role"]), ("reference", "broadcast", "none"))
        self.assertIsNone(c["vi"]["text"])                    # not sent to 208동 -> no Vietnamese sentence
        self.assertEqual(g["sentence_status"], "registered")
        self.assertNotIn("미등록", json.dumps(g, ensure_ascii=False))

    def test_excavator_zone_b_shows_chinese_and_vietnamese(self):
        g = group("b", "B", {"BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"}, "EXCAVATOR", "WORKER_IN_EQUIPMENT_ZONE")
        c = self.cards(g)
        self.assertEqual((c["zh"]["role"], c["vi"]["role"]), ("broadcast", "broadcast"))
        self.assertEqual(c["vi"]["text"], TEXTS["EXCAVATOR"]["vi"])

    def test_gas_and_explosion_show_all_three_sentences(self):
        for kind, event, ko in (("GAS", "GAS_DANGER", "긴급 상황! 가스 누출, 즉시 대피하십시오!"),
                                ("EXPLOSION", "EXPLOSION_SUSPECTED",
                                 "경고! 폭발로 의심되는 소리가 감지되었습니다. 즉시 작업을 중단하고 안전한 장소로 대피하십시오.")):
            g = group(kind, "ALL", ALL, kind, event)
            c = self.cards(g)
            self.assertEqual(c["ko"]["text"], ko)
            self.assertTrue(c["zh"]["text"] and c["vi"]["text"], kind)
            self.assertEqual((c["zh"]["role"], c["vi"]["role"]), ("broadcast", "broadcast"))
            self.assertTrue(g["is_global"])
            self.assertNotIn("미등록", json.dumps(g, ensure_ascii=False))


class NoRepeatCounterTests(unittest.TestCase):
    def test_ui_and_journal_text_have_no_repeat_counter(self):
        from src.events import fast_path_journal as fpj
        rows = [row("r", "DETECTED", 0, repeat=152, kind="EXCAVATOR", zone="A", camera_id="CAM1,CAM2",
                    detected_at=fpj.iso_from_epoch(NOW)),
                row("r", "QUEUED", 0.1, repeat=152, kind="EXCAVATOR", zone="A", active_until=NOW + 5)]
        folded = fpj.summarize(rows)
        text = folded["message"] + " " + folded["detail"]
        self.assertNotIn("회차", text)
        self.assertNotIn("152", text)
        for name in ("src/ui/safety_web_final.py", "src/ui/broadcast_view.py"):
            source = (ROOT / name).read_text(encoding="utf-8")
            self.assertNotIn("반복 경고", source, name)


if __name__ == "__main__":
    unittest.main()


class SentenceLayoutRuleTests(unittest.TestCase):
    """CSS/JS rules that guarantee emergency sentences are never cut (verified by real WebKit rendering)."""

    @classmethod
    def setUpClass(cls):
        cls.src = (ROOT / "src" / "ui" / "safety_web_final.py").read_text(encoding="utf-8")

    def rule(self, selector):
        import re
        m = re.search(r"^" + re.escape(selector) + r" \{([^}]*)\}", self.src, re.M)
        self.assertIsNotNone(m, selector)
        return m.group(1)

    def test_red_panel_does_not_clip(self):
        self.assertNotIn("overflow: hidden", self.rule(".main-card"))

    def test_page_and_sentence_area_grow_with_content(self):
        self.assertIn("min-height: 100vh", self.rule(".app"))
        # Preserve the existing content minimum while allowing the board and
        # colour band to fill spare height; sentences retain their natural size.
        self.assertIn("grid-template-rows: auto minmax(min-content, 1fr)", self.rule(".app"))
        self.assertIn("grid-template-rows: minmax(min-content, 1fr) auto", self.rule(".board"))
        self.assertIn("display: flex", self.rule(".main-card"))
        self.assertIn("flex-direction: column", self.rule(".main-card"))
        self.assertIn("overflow: visible", self.rule(".main-card"))
        self.assertIn("flex: 1 1 auto", self.rule(".main-band"))
        self.assertNotRegex(self.rule(".app"), r"(?<!min-)height: 100vh")
        self.assertNotIn("36%", self.rule(".sentence-area"))
        self.assertIn("flex: 0 0 auto", self.rule(".sentence-area"))

    def test_sentences_are_not_scrolled_or_hidden(self):
        rule = self.rule(".lang-text")
        for bad in ("overflow-y: auto", "overflow-x: hidden", "min-height: 0", "text-overflow"):
            self.assertNotIn(bad, rule)
        self.assertIn("overflow: visible", rule)
        self.assertNotIn("min-height: 0", self.rule(".lang-card"))

    def test_font_is_moderate_and_script_never_shrinks_or_pins_a_ratio(self):
        self.assertIn("--fs-text: clamp(16px, min(2.7vh, 1.55vw), 32px)", self.src)
        self.assertNotIn("area.style.flexBasis = pct", self.src)
        self.assertNotIn("size > 16", self.src)
