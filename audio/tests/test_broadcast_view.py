"""Demo-screen view-models: honest delivery phases, location / sentence handling, device labels and the
read-only full-history store.  No hardware, network, model or running SAYFE process is involved."""
from __future__ import annotations

import csv
from copy import deepcopy
import hashlib
import json
import struct
import tempfile
import time
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from src.ui import broadcast_view as bv

KST = timezone(timedelta(hours=9))
NOW = 1_800_000_000.0


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, KST).isoformat(timespec="milliseconds")


def row(jid, stage, offset=0.0, **fields):
    base = {"timestamp": iso(NOW + offset), "journal_id": jid, "stage": stage, "kind": "EXCAVATOR", "zone": "A",
            "camera_id": "CAM1", "fast_path_event": "WORKER_IN_EQUIPMENT_ZONE", "detected_at": iso(NOW)}
    base.update(fields)
    return base


TEXTS = {
    "GAS": {"ko": None, "zh": None, "vi": None, "status": "missing", "source": "x"},
    "EXPLOSION": {"ko": "K", "zh": "Z", "vi": "V", "status": "draft", "source": "draft"},
    "EXCAVATOR": {"ko": "굴", "zh": "挖", "vi": "xúc", "status": "verified", "source": "t"},
}


def group(records, now=NOW + 1, evidence=None, site_map=None):
    return bv.describe_group(records, now=now, evidence=evidence, texts=TEXTS, site_map=site_map or {})


class PhaseTests(unittest.TestCase):
    def queued(self, jid="j", **kw):
        return [row(jid, "DETECTED"), row(jid, "REQUESTED", .01),
                row(jid, "QUEUED", .03, active_until=NOW + 6, zh_chunks=10, vi_chunks=10, ko_requested=True, **kw)]

    def test_queue_entry_alone_is_not_on_air(self):
        g = group(self.queued())
        self.assertEqual(g["phase"], "queued")
        view = bv.build_broadcast_view(now=NOW + 1, groups=[g], running=True, mic_status="ready", admin=None, problems=[])
        self.assertEqual(view["mode"], "emergency")
        self.assertFalse(view["pulse"])                           # no animation without a PCM-write record
        self.assertNotIn("송출 중", view["status_text"])
        self.assertIn("출력 확인 중", view["status_text"])

    def test_pcm_write_record_makes_it_on_air_until_drained(self):
        ev = {"j": {"foreign": NOW + 0.06}}
        g = group(self.queued(), evidence=ev)
        self.assertEqual(g["phase"], "playing")
        view = bv.build_broadcast_view(now=NOW + 1, groups=[g], running=True, mic_status="ready", admin=None, problems=[])
        self.assertTrue(view["pulse"])
        self.assertEqual(view["status_text"], "긴급방송 PCM 출력 중")
        self.assertIn("수신기 청취", view["basis"])                  # never claims the receiver heard it
        drained = self.queued() + [row("j", "OUTPUT_DRAINED", 5.3, drained_after_sec=5.3)]
        g2 = group(drained, now=NOW + 5.4, evidence=ev)
        self.assertEqual(g2["phase"], "drained")
        view2 = bv.build_broadcast_view(now=NOW + 5.4, groups=[g2], running=True, mic_status="ready", admin=None, problems=[])
        self.assertEqual(view2["mode"], "standby")                  # returns when finished
        self.assertFalse(view2["pulse"])

    def test_expected_end_passed_without_drain_is_not_reported_as_playing(self):
        g = group(self.queued(), now=NOW + 60, evidence={"j": {"foreign": NOW + 0.06}})
        self.assertEqual(g["phase"], "ended_unconfirmed")
        self.assertEqual(g["list_status"], "종료 미확인")

    def test_deduplicated_failed_and_timeout_are_never_shown_as_success(self):
        dedup = group([row("d", "DETECTED"), row("d", "REQUESTED", .01), row("d", "DEDUPLICATED", .02, active_until=NOW + 5)])
        self.assertEqual((dedup["phase"], dedup["list_status"]), ("deduplicated", "중복 무시"))
        failed = group([row("f", "DETECTED"), row("f", "FAILED", .02, error="queue full")])
        self.assertEqual(failed["phase"], "failed")
        timeout = group(self.queued("t") + [row("t", "DRAIN_TIMEOUT", 8)])
        self.assertEqual(timeout["phase"], "timeout")
        for g in (dedup, failed, timeout):
            self.assertNotEqual(g["list_status"], "출력 처리 완료")
            self.assertNotIn("송출 중", g["list_status"])
        self.assertIn("미확인", timeout["list_status"])
        # a duplicate must not take over the card from a warning that is really playing
        playing = group(self.queued("p"), evidence={"p": {"foreign": NOW + .05}})
        view = bv.build_broadcast_view(now=NOW + 1, groups=[dedup, playing], running=True, mic_status="ready",
                                       admin=None, problems=[])
        self.assertEqual(view["phase"], "playing")

    def test_newest_queued_event_wins_and_emergency_outranks_general(self):
        older = group(self.queued("a"), evidence={"a": {"foreign": NOW + .05}})
        newer_rows = [row("b", "DETECTED", .5, kind="GAS", fast_path_event="GAS_DANGER", zone=""),
                      row("b", "QUEUED", .6, kind="GAS", fast_path_event="GAS_DANGER", zone="", active_until=NOW + 6)]
        newer = group(newer_rows, evidence={"b": {"foreign": NOW + .65}})
        admin = {"phase": "playing_est", "time": "00:00:00", "ko": "안녕", "zh": "你好", "vi": "xin chào"}
        view = bv.build_broadcast_view(now=NOW + 1, groups=[older, newer], running=True, mic_status="processing",
                                       admin=admin, problems=[])
        self.assertEqual(view["kind"], "GAS")
        self.assertEqual(view["mode"], "emergency")

    def test_stale_request_without_queue_becomes_unconfirmed(self):
        g = group([row("s", "DETECTED"), row("s", "REQUESTED", .01)], now=NOW + 60)
        self.assertEqual(g["phase"], "unconfirmed")
        view = bv.build_broadcast_view(now=NOW + 60, groups=[g], running=True, mic_status="ready", admin=None, problems=[])
        self.assertEqual(view["mode"], "standby")

    def test_not_running_never_shows_emergency_on_air(self):
        g = group(self.queued(), evidence={"j": {"foreign": NOW + .05}})
        view = bv.build_broadcast_view(now=NOW + 1, groups=[g], running=False, mic_status="stopped", admin=None, problems=[])
        self.assertEqual(view["mode"], "standby")
        self.assertFalse(view["pulse"])


class LocationAndSentenceTests(unittest.TestCase):
    def test_zone_title_and_unknown_location_is_not_invented(self):
        g = group([row("a", "QUEUED", active_until=NOW + 5)])
        self.assertEqual(g["title"], "A구역 작업자 접근 위험")
        self.assertEqual(g["scope"], "A")
        self.assertEqual(g["subtitle"], "굴착기 작업구역 내 작업자 진입")
        gas = group([row("g", "QUEUED", kind="GAS", fast_path_event="GAS_DANGER", zone=None, camera_id=None,
                         active_until=NOW + 5)])
        self.assertEqual(gas["title"], "전체 현장 가스 위험 감지")
        self.assertEqual(gas["subtitle"], "가스 농도 위험 기준 초과")
        self.assertTrue(gas["location_known"])                 # whole-site emergency, location is the whole site

    def test_building_comes_only_from_the_event_or_the_site_mapping(self):
        mapped = group([row("m", "QUEUED", kind="GAS", fast_path_event="GAS_DANGER", zone="A", active_until=NOW + 5)],
                       site_map={"A": "104동"})
        self.assertEqual(mapped["title"], "전체 현장 가스 위험 감지")   # zone value does not narrow a global event
        own = group([row("o", "QUEUED", building="203동", active_until=NOW + 5)], site_map={"A": "104동"})
        self.assertEqual(own["building"], "203동")                 # the event's own data wins
        root = Path(__file__).resolve().parents[1]
        self.assertEqual(bv.load_site_locations(root), {"A": "208동", "B": "104동"})       # final demo site, no 105동
        plan = bv.load_site_plan(root)
        self.assertEqual(plan["sites"]["A"]["languages"], ["zh"])
        self.assertEqual(plan["sites"]["B"]["languages"], ["zh", "vi"])
        self.assertEqual(plan["event_sites"], {"GAS": "B"})                              # Gas ESP32 is installed in 104동 (B); gas is still a global emergency

    def test_explosion_location_and_title(self):
        g = group([row("e", "QUEUED", kind="EXPLOSION", fast_path_event="EXPLOSION_SUSPECTED", zone="B",
                       camera_id="CAM3", active_until=NOW + 5)])
        self.assertEqual(g["title"], "전체 현장 폭발 위험 감지")
        self.assertEqual(g["scope"], "ALL")
        self.assertIn("CAM3", g["camera"])

    def test_sentences_are_registry_only_and_missing_stays_missing(self):
        gas = group([row("g", "QUEUED", kind="GAS", fast_path_event="GAS_DANGER", active_until=NOW + 5)])
        self.assertEqual(gas["sentences"], {"ko": None, "zh": None, "vi": None})
        self.assertEqual(gas["sentence_status"], "missing")
        exp = group([row("e", "QUEUED", kind="EXPLOSION", fast_path_event="EXPLOSION_SUSPECTED", active_until=NOW + 5)])
        self.assertEqual(exp["sentences"]["zh"], "Z")
        self.assertEqual(exp["sentence_status"], "draft")

    def test_shipped_registry_has_the_team_fixed_korean_sentences_and_is_not_called_verified(self):
        root = Path(__file__).resolve().parents[1]
        texts = bv.load_fast_path_texts(root)
        fixed_ko = {
            "EXCAVATOR": "작업자 접근 감지, 장비 정지, 위험구역에서 즉시 벗어나세요.",
            "GAS": "긴급 상황! 가스 누출, 즉시 대피하십시오!",
            "EXPLOSION": "경고! 폭발로 의심되는 소리가 감지되었습니다. 즉시 작업을 중단하고 안전한 장소로 대피하십시오.",
        }
        for kind, ko in fixed_ko.items():
            self.assertEqual(texts[kind]["ko"], ko)
            self.assertTrue(texts[kind]["zh"] and texts[kind]["vi"], kind)
            self.assertEqual(texts[kind]["status"], "registered")        # never "verified": WAV match not reviewed
        self.assertEqual(texts["FALL"]["status"], "fixed_in_code")
        self.assertEqual(texts["SIREN"]["status"], "draft")              # still read from draft_texts.json

    def test_explosion_chinese_vietnamese_equal_the_text_the_wavs_were_synthesised_from(self):
        root = Path(__file__).resolve().parents[1]
        import json as _json
        draft = _json.loads((root / "assets/fast_path_candidates/text/draft_texts.json").read_text(encoding="utf-8"))
        texts = bv.load_fast_path_texts(root)
        for lang in ("ko", "zh", "vi"):
            self.assertEqual(texts["EXPLOSION"][lang], draft["EXPLOSION"][lang])


PLAN = {"sites": {"A": {"building": "208동", "languages": ["zh"]}, "B": {"building": "104동", "languages": ["zh", "vi"]}},
        "event_sites": {}}


def queued(jid, zone, ko, zh, vi, kind="EXCAVATOR", event="WORKER_IN_EQUIPMENT_ZONE"):
    return [row(jid, "DETECTED", zone=zone, kind=kind, fast_path_event=event),
            row(jid, "QUEUED", .05, zone=zone, kind=kind, fast_path_event=event, active_until=NOW + 6,
                ko_requested=ko, zh_chunks=zh, vi_chunks=vi)]


class BuildingRoutingViewTests(unittest.TestCase):
    def g(self, records, plan=PLAN, evidence=None, now=NOW + 1):
        return bv.describe_group(records, now=now, evidence=evidence, texts=TEXTS, plan=plan)

    def test_104_chinese_only_and_208_chinese_vietnamese_cards(self):
        a = self.g(queued("a", "A", False, 200, None), evidence={"a": {"foreign": NOW + .1}})
        self.assertEqual(a["title"], "208동 작업자 접근 위험")
        roles = {c["lang"]: c for c in a["cards"]}
        self.assertEqual((roles["ko"]["role"], roles["zh"]["role"], roles["vi"]["role"]), ("reference", "broadcast", "none"))
        self.assertIn("미송출", roles["ko"]["tag"])
        self.assertEqual(roles["zh"]["tag"], "PCM 출력 중")      # PCM written; ALSA/receiver not confirmed
        self.assertIsNone(roles["vi"]["text"])                    # a language that is not sent shows no sentence
        self.assertTrue(a["routing"]["match"])
        b = self.g(queued("b", "B", False, 200, 180, kind="GAS", event="GAS_DANGER"), evidence={"b": {"foreign": NOW + .1}})
        self.assertEqual(b["title"], "전체 현장 가스 위험 감지")   # gas = Global Emergency
        roles = {c["lang"]: c["role"] for c in b["cards"]}
        self.assertEqual(roles, {"ko": "reference", "zh": "broadcast", "vi": "broadcast"})
        self.assertTrue(b["routing"]["match"])

    def test_current_all_language_behaviour_is_reported_as_a_mismatch_not_hidden(self):
        g = self.g(queued("c", "A", True, 261, 223), evidence={"c": {"foreign": NOW + .1}})
        self.assertFalse(g["routing"]["match"])
        self.assertIn("건물별 라우팅 미적용", g["routing"]["note"])
        view = bv.build_broadcast_view(now=NOW + 1, groups=[g], running=True, mic_status="ready", admin=None, problems=[])
        self.assertFalse(view["routing"]["match"])
        self.assertEqual({c["lang"]: c["role"] for c in view["cards"]}["vi"], "broadcast")   # what is really queued is what is shown

    def test_before_queue_cards_are_only_planned_never_on_air(self):
        g = self.g([row("p", "DETECTED"), row("p", "REQUESTED", .01)])
        self.assertEqual(g["phase"], "requested")
        tags = {c["lang"]: c["tag"] for c in g["cards"]}
        self.assertIn("예정", tags["zh"])
        self.assertNotIn("송출 중", " ".join(tags.values()))
        self.assertIsNone(g["routing"]["match"])

    def test_queue_only_card_tag_is_not_on_air(self):
        g = self.g(queued("q", "B", False, 10, 10))
        self.assertEqual(g["phase"], "queued")
        self.assertTrue(all("송출 중" not in c["tag"] for c in g["cards"]))

    def test_zone_less_gas_uses_event_site_setting_only_when_configured(self):
        rec = [row("g", "QUEUED", kind="GAS", fast_path_event="GAS_DANGER", zone=None, camera_id=None, active_until=NOW + 5,
                   ko_requested=True, zh_chunks=1, vi_chunks=1)]
        self.assertTrue(self.g(rec)["location"].startswith("전체 현장 긴급"))     # gas is global, never a single zone
        configured = {**PLAN, "event_sites": {"GAS": "B"}}
        g = self.g(rec, plan=configured)
        self.assertEqual((g["title"], g["scope"]), ("전체 현장 가스 위험 감지", "ALL"))

    def test_unplanned_zone_has_no_routing_verdict(self):
        g = self.g(queued("u", "C", True, 1, 1))
        self.assertIsNone(g["routing"]["planned"])
        self.assertIsNone(g["routing"]["match"])


class DeviceTests(unittest.TestCase):
    def devices(self, vision, gas, control="ONLINE", running=True, on_air=False, usb=True):
        return {d["key"]: d for d in bv.build_devices(vision=vision, gas=gas, control_node_status=control,
                                                       running=running, on_air=on_air, nrf_usb_present=usb)}

    def test_nothing_unverified_is_reported_normal(self):
        d = self.devices({"link_status": "WAITING_FIRST_HEARTBEAT", "online": False},
                         {"link_status": "NO_FILE", "online": False}, control=None)
        self.assertEqual(d["vision"]["label"], "연결 확인 필요")
        self.assertEqual(d["gas"]["label"], "상태 확인 불가")
        self.assertEqual(d["control"]["label"], "상태 확인 불가")
        d = self.devices({"link_status": "COMM_LOST", "online": False}, {"link_status": "RX_TIMEOUT", "online": False},
                         control="TIMEOUT", usb=False)
        self.assertEqual([d[k]["label"] for k in ("vision", "gas", "control", "auracast")], ["장애"] * 4)

    def test_vision_recovery_history_does_not_hold_current_health_in_warning(self):
        gas = {"link_status": "NORMAL", "online": True}
        for flags in ({"manual_reset_required": True}, {"recovery_pending": True},
                      {"manual_reset_required": True, "recovery_pending": True}):
            with self.subTest(flags=flags):
                vision = {"link_status": "NORMAL", "online": True, **flags}
                before = deepcopy(vision)
                d = self.devices(vision, gas)
                self.assertEqual((d["vision"]["label"], d["vision"]["tone"]), ("정상", "ok"))
                self.assertEqual(d["vision"]["note"], "Heartbeat 수신 중")
                self.assertEqual(bv.detection_problems(vision, gas), [])
                self.assertEqual(vision, before)

    def test_vision_fault_recovery_and_recurrence_keep_views_in_sync(self):
        gas = {"link_status": "NORMAL", "online": True}
        for status, online, expected_label in (
            ("NORMAL", True, "정상"),
            ("DEVICE_FAULT", False, "장애"),
            ("NORMAL", True, "정상"),
            ("COMM_LOST", False, "장애"),
            ("NORMAL", True, "정상"),
        ):
            with self.subTest(status=status):
                vision = {"link_status": status, "online": online,
                          "manual_reset_required": True, "recovery_pending": True}
                devices = self.devices(vision, gas)
                problems = bv.detection_problems(vision, gas)
                self.assertEqual(devices["vision"]["label"], expected_label)
                self.assertEqual(problems, [] if online else ["Vision"])
                main = bv.build_broadcast_view(now=NOW, groups=[], running=True,
                                               mic_status="ready", admin=None, problems=problems)
                self.assertEqual(main["tone"], "idle" if online else "warn")
                self.assertEqual("위험 감지 정상" in main["subtitle"], online)

    def test_recovered_health_preserves_hazard_and_control_restriction(self):
        vision = {"link_status": "NORMAL", "online": True,
                  "manual_reset_required": True, "recovery_pending": True,
                  "hazard_latched": True, "episode_id": "unreleased-hazard",
                  "control_reenable_allowed": False}
        gas = {"link_status": "NORMAL", "online": True}
        before = deepcopy(vision)
        self.assertEqual(self.devices(vision, gas)["vision"]["label"], "정상")
        main = bv.build_broadcast_view(now=NOW, groups=[], running=True,
                                       mic_status="ready", admin=None,
                                       problems=bv.detection_problems(vision, gas),
                                       vision_danger=vision["hazard_latched"])
        self.assertEqual(main["tone"], "warn")
        self.assertIn("비전 위험 판정 중", main["subtitle"])
        self.assertNotIn("감지 정상", main["subtitle"])
        self.assertEqual(vision, before)

    def test_gas_and_control_current_health_recover_without_clearing_danger(self):
        vision = {"link_status": "NORMAL", "online": True}
        gas = {"link_status": "RX_TIMEOUT", "online": False, "state": "DANGER"}
        failed = self.devices(vision, gas, control="TIMEOUT")
        self.assertEqual((failed["gas"]["label"], failed["control"]["label"]), ("장애", "장애"))
        gas = {**gas, "link_status": "NORMAL", "online": True}
        before = deepcopy(gas)
        recovered = self.devices(vision, gas, control="ONLINE")
        self.assertEqual((recovered["gas"]["label"], recovered["control"]["label"]), ("정상", "정상"))
        self.assertEqual(bv.detection_problems(vision, gas), [])
        self.assertIn("장치 ACK는 별도 확인", recovered["control"]["note"])
        self.assertEqual(gas, before)

    def test_on_air_labels_and_allowed_vocabulary(self):
        ok = {"link_status": "NORMAL", "online": True}
        d = self.devices(ok, ok, on_air=True)
        self.assertEqual((d["audio"]["label"], d["auracast"]["label"]), ("송출 중", "송출 중"))
        d = self.devices(ok, ok, on_air=False)
        self.assertEqual((d["audio"]["label"], d["auracast"]["label"]), ("방송 대기", "방송 대기"))
        self.assertIn("수신기 청취 미확인", d["auracast"]["note"])
        for dev in d.values():
            self.assertIn(dev["label"], bv.DEVICE_LABELS)

    def test_standby_card_distinguishes_normal_from_unknown_detection(self):
        normal = bv.build_broadcast_view(now=NOW, groups=[], running=True, mic_status="ready", admin=None, problems=[])
        self.assertIn("위험 감지 정상", normal["subtitle"])
        bad = bv.build_broadcast_view(now=NOW, groups=[], running=True, mic_status="ready", admin=None, problems=["Vision"])
        self.assertNotIn("감지 정상", bad["subtitle"])
        self.assertEqual(bad["tone"], "warn")
        stopped = bv.build_broadcast_view(now=NOW, groups=[], running=False, mic_status="stopped", admin=None, problems=[])
        self.assertNotIn("감지 정상", stopped["subtitle"])


class AdminRowTests(unittest.TestCase):
    def make_wav(self, path: Path, seconds: float):
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes(struct.pack("<h", 0) * int(16000 * seconds))

    def test_ok_row_is_on_air_only_inside_its_tts_window_and_blocked_never(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            self.make_wav(tmp / "zh.wav", 4.0)
            r = {"timestamp": iso(NOW), "status": "ok", "stt_raw": "원문", "stt_corrected": "보정문", "zh": "中", "vi": "vi",
                 "zh_wav": str(tmp / "zh.wav"), "post_utterance_total_sec": "1.0"}
            inside = bv.describe_admin_row(r, now=NOW + 3, allowed_root=tmp)
            self.assertEqual(inside["phase"], "playing_est")
            self.assertIn("추정", inside["list_status"])
            self.assertEqual(bv.describe_admin_row(r, now=NOW + 60, allowed_root=tmp)["phase"], "done")
            outside = bv.describe_admin_row({**r, "zh_wav": "/etc/passwd"}, now=NOW + 3, allowed_root=tmp)
            self.assertEqual(outside["phase"], "done")             # wav outside the output root is not even opened
            blocked = bv.describe_admin_row({**r, "status": "translation_blocked"}, now=NOW + 3, allowed_root=tmp)
            self.assertEqual((blocked["phase"], blocked["level"]), ("blocked", "bad"))
            view = bv.build_broadcast_view(now=NOW + 3, groups=[], running=True, mic_status="ready", admin=inside, problems=[])
            self.assertEqual((view["title"], view["subtitle"], view["tone"]), ("일반방송 송출 중", "관리자 안전지시", "general"))
            self.assertEqual((view["sentences"]["ko"], view["sentences"]["zh"], view["sentences"]["vi"]), ("보정문", "中", "vi"))


class RecordStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.events = self.root / "events.jsonl"
        self.csv = self.root / "safe_path_log.csv"
        self.timing = self.root / "timing.jsonl"
        self.gas = self.root / "gas_ble_auto.log"
        lines = []
        for i in range(40):                                    # 40 emergencies -> more than the old 6-row limit
            jid = f"vision-risk:ep:{i}"
            at = iso(NOW - 4000 + i * 60)
            lines.append(row(jid, "DETECTED", -4000 + i * 60, detected_at=at))
            lines.append(row(jid, "QUEUED", -4000 + i * 60 + .1, detected_at=at, active_until=NOW - 3990 + i * 60))
            lines.append(row(jid, "OUTPUT_DRAINED", -4000 + i * 60 + 5, detected_at=at, drained_after_sec=5.0))
        lines.append({"timestamp": iso(NOW - 10), "level": "ERROR", "source": "System", "message": "nRF 연결 오류"})
        self.events.write_text("\n".join(json.dumps(x, ensure_ascii=False) for x in lines) + "\n", encoding="utf-8")
        fields = ["timestamp", "input_wav", "stt_raw", "stt_corrected", "en", "zh", "vi", "stt_sec", "translation_sec",
                  "tts_wall_sec", "post_utterance_total_sec", "fallback_used", "all_safe", "en_wav", "zh_wav", "vi_wav",
                  "status", "error"]
        with self.csv.open("w", encoding="utf-8-sig", newline="") as h:
            w = csv.DictWriter(h, fieldnames=fields); w.writeheader()
            w.writerow({"timestamp": iso(NOW - 100)[:-6], "stt_raw": "비계 점검", "stt_corrected": "비계 점검하세요",
                        "zh": "检查脚手架", "vi": "Kiểm tra giàn giáo", "status": "ok"})
            w.writerow({"timestamp": iso(NOW - 200)[:-6], "stt_raw": "나라시", "stt_corrected": "바닥 고르기", "status": "translation_blocked",
                        "error": json.dumps({"block_reasons": ["gold_near"], "raw_zh": "后补中文", "raw_vi": "ứng viên"}, ensure_ascii=False)})
        self.gas.write_text(json.dumps({"at": iso(NOW - 50), "stage": "link", "result": "not_found"}) + "\n", encoding="utf-8")
        self.store = bv.RecordStore(csv_path=self.csv, events_path=self.events, timing_path=self.timing, gas_logs=[self.gas],
                                    project_root=Path(__file__).resolve().parents[1], output_root=self.root)

    def snapshot(self):
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (self.events, self.csv, self.gas)}

    def test_queries_never_modify_stored_files(self):
        before = self.snapshot()
        for flt in bv.FILTERS:
            self.store.query(flt=flt, now=NOW)
        self.store.recent(now=NOW)
        self.assertEqual(before, self.snapshot())
        self.assertFalse(self.timing.exists())                # a missing optional log is not created

    def test_all_records_are_reachable_through_paging(self):
        first = self.store.query(flt="emergency", page=1, page_size=30, now=NOW)
        self.assertEqual(first["total"], 40)                  # not limited to 6
        self.assertEqual((first["pages"], len(first["rows"])), (2, 30))
        second = self.store.query(flt="emergency", page=2, page_size=30, now=NOW)
        self.assertEqual(len(second["rows"]), 10)
        ids = {r["id"] for r in first["rows"]} | {r["id"] for r in second["rows"]}
        self.assertEqual(len(ids), 40)
        self.assertEqual(self.store.query(page=999, now=NOW)["page"], self.store.query(now=NOW)["pages"])

    def test_filters_counts_and_categories(self):
        everything = self.store.query(now=NOW)
        c = everything["counts"]
        self.assertEqual(c["emergency"], 40)
        self.assertEqual(c["admin"], 2)
        self.assertEqual(c["system"], 2)                      # one events.jsonl line + one gas log line
        self.assertEqual(c["broadcast"], 41)                  # 40 emergencies + the one admin broadcast with status ok
        self.assertEqual(c["all"], 44)
        sys_rows = self.store.query(flt="system", now=NOW)["rows"]
        self.assertTrue(all(r["cat_label"] == "시스템" for r in sys_rows))

    def test_admin_record_shows_stt_normalisation_and_blocked_candidates_without_audio_paths(self):
        rows = self.store.query(flt="admin", sort="time_desc", now=NOW)["rows"]
        ok = next(r for r in rows if r["status"].startswith("처리"))
        self.assertEqual(ok["detail"]["stt_raw"], "비계 점검")
        self.assertEqual(ok["detail"]["stt_corrected"], "비계 점검하세요")
        self.assertEqual((ok["detail"]["zh"], ok["detail"]["vi"]), ("检查脚手架", "Kiểm tra giàn giáo"))
        blocked = next(r for r in rows if r["level"] == "bad")
        self.assertEqual(blocked["detail"]["blocked_zh"], "后补中文")
        self.assertEqual(blocked["detail"]["zh"], "")          # a blocked translation is not presented as broadcast
        self.assertNotIn("wav", json.dumps(rows))

    def test_search_date_and_sort(self):
        self.assertEqual(self.store.query(q="비계", now=NOW)["total"], 1)
        self.assertEqual(self.store.query(q="후보없는말", now=NOW)["total"], 0)
        day = bv.ymd(NOW - 100)
        self.assertGreaterEqual(self.store.query(date=day, now=NOW)["total"], 1)
        asc = self.store.query(sort="time_asc", page_size=100, now=NOW)["rows"]
        desc = self.store.query(sort="time_desc", page_size=100, now=NOW)["rows"]
        self.assertEqual(asc[0]["id"], desc[-1]["id"])
        by_type = self.store.query(sort="type", now=NOW)["rows"]
        self.assertEqual(by_type[0]["cat_label"], "긴급")

    def test_recent_rows_are_short_hhmmss_korea_time_and_session_scoped(self):
        recent = self.store.recent(limit=5, since_epoch=NOW - 150, now=NOW)
        self.assertLessEqual(len(recent), 5)
        for r in recent:
            self.assertRegex(r["time"], r"^\d\d:\d\d:\d\d$")
            self.assertEqual(set(r), {"id", "time", "category", "situation", "status", "level"})   # no DETAIL / DURATION
        self.assertEqual([r["category"] for r in recent], ["일반"])      # only rows newer than the session start
        self.assertEqual(bv.hms(NOW), datetime.fromtimestamp(NOW, KST).strftime("%H:%M:%S"))

    def test_repeat_events_are_labelled_and_pending_queue_is_not_success(self):
        extra = [row("vision-risk:ep:rep", "DETECTED", -5, repeat=3), row("vision-risk:ep:rep", "QUEUED", -4.9, repeat=3, active_until=NOW + 30)]
        with self.events.open("a", encoding="utf-8") as h:
            for x in extra:
                h.write(json.dumps(x, ensure_ascii=False) + "\n")
        rows = self.store.query(flt="emergency", page_size=100, now=NOW)["rows"]
        self.assertTrue(any(r["id"] == "vision-risk:ep:rep" for r in rows))   # the repeat event itself is still listed
        for r in rows:
            self.assertNotIn("회차", r["situation"])                  # but no "반복 경고 N회차" counter any more
        rec = next(r for r in rows if r["id"] == "vision-risk:ep:rep")
        self.assertNotIn("완료", rec["status"])


class ApiTests(unittest.TestCase):
    def setUp(self):
        from src.ui import safety_web_final as web
        self.web = web
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.saved = {k: getattr(web, k) for k in ("EVENTS_JSONL", "LOG_CSV", "UI_SESSION_STARTED_AT", "VISION_STATUS_JSON",
                                                    "CONTROL_STATUS_JSON", "GAS_STATUS_JSON", "ADMIN_MIC_STATE_JSON")}
        self.addCleanup(lambda: [setattr(web, k, v) for k, v in self.saved.items()])
        self.addCleanup(lambda: setattr(web, "_record_store_cache", None))
        web.EVENTS_JSONL = root / "events.jsonl"
        web.LOG_CSV = root / "safe_path_log.csv"
        web.VISION_STATUS_JSON = root / "v.json"
        web.CONTROL_STATUS_JSON = root / "c.json"
        web.GAS_STATUS_JSON = root / "g.json"
        web.ADMIN_MIC_STATE_JSON = root / "m.json"
        web.UI_SESSION_STARTED_AT = iso(time.time() - 3600)
        web._record_store_cache = None
        self.events = web.EVENTS_JSONL
        self.client = web.app.test_client()

    def write_events(self, rows):
        self.events.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    def state(self, running=True):
        with patch.object(self.web, "_controller_running", return_value=running):
            return self.client.get("/api/state").get_json()

    def test_state_has_new_fields_and_keeps_every_legacy_key(self):
        data = self.state(running=False)
        for key in ("running", "languages", "broadcast_mode", "latest", "audio", "mic", "system", "vision", "vision_observation",
                    "vision_reset", "control", "gas", "nodes", "watchdog", "fast_path", "telemetry", "broadcast", "devices", "channels"):
            self.assertIn(key, data, key)
        self.assertEqual(data["broadcast"]["mode"], "standby")
        self.assertEqual(len(data["devices"]), 5)
        self.assertTrue(all(d["label"] in bv.DEVICE_LABELS for d in data["devices"]))

    def test_live_emergency_flow_through_the_state_api(self):
        t = time.time()
        jid = "vision-risk:ep:live"
        rows = [row(jid, "DETECTED", 0), row(jid, "QUEUED", 0.05, active_until=t + 30)]
        for r, off in zip(rows, (0.0, 0.05)):
            r["timestamp"] = iso(t - 1 + off); r["detected_at"] = iso(t - 1)
            if r["stage"] == "QUEUED":
                r["active_until"] = t + 30
        self.write_events(rows)
        data = self.state()
        self.assertEqual(data["broadcast"]["title"], "208동 작업자 접근 위험")
        self.assertEqual(data["broadcast"]["scope"], "A")
        self.assertEqual([c["channel"] for c in data["channels"]], ["208 CHINA", "104 CHINA", "104 VIETNAM"])
        self.assertTrue(all(r["heard"] == "수신기 청취 미확인" for r in data["broadcast"]["outputs"]))
        self.assertEqual(data["broadcast"]["phase"], "queued")          # no PCM-write record -> not "송출 중"
        self.assertFalse(data["broadcast"]["pulse"])
        self.assertTrue(data["fast_path"]["active"])                     # original view untouched

    def test_records_endpoints_validate_input_and_are_get_only(self):
        self.write_events([row("j", "DETECTED", -5)])
        data = self.client.get("/api/records?filter=bogus&page=abc&page_size=-4&sort=x&date=2026/01/01").get_json()
        self.assertEqual((data["page"], data["total"]), (1, 1))
        self.assertEqual(self.client.post("/api/records").status_code, 405)
        self.assertEqual(self.client.post("/api/records/recent").status_code, 405)
        self.assertIn("rows", self.client.get("/api/records/recent?limit=999").get_json())

    def test_legacy_endpoints_are_unchanged(self):
        for path in ("/api/events", "/api/history", "/api/translation/history", "/api/state"):
            self.assertEqual(self.client.get(path).status_code, 200, path)


if __name__ == "__main__":
    unittest.main()


class OutputPanelTests(unittest.TestCase):
    PLAN2 = {"sites": {"A": {"building": "208동", "languages": ["zh"]}, "B": {"building": "104동", "languages": ["zh", "vi"]}}, "event_sites": {"GAS": "B"}}

    def g(self, rec, evidence=None):
        return bv.describe_group(rec, now=NOW + 1, evidence=evidence, texts={}, plan=self.PLAN2)

    def q(self, jid, zone, outputs, **kw):
        return [row(jid, "QUEUED", active_until=NOW + 5, zone=zone, outputs=outputs, building_mode=True, **kw)]

    def test_excavator_a_targets_only_btd700(self):
        g = self.g(self.q("a", "A", {"BTD700": "IPC_ACCEPTED"}))
        o = {r["key"]: r for r in g["outputs"]}
        self.assertEqual((g["scope"], g["is_global"]), ("A", False))
        self.assertTrue(o["BTD700"]["targeted"]); self.assertFalse(o["BIG0"]["targeted"]); self.assertFalse(o["BIG1"]["targeted"])
        self.assertEqual(o["BTD700"]["channel"], "208 CHINA")
        self.assertEqual(o["BIG0"]["state"], "이 이벤트 송출 없음")

    def test_excavator_b_targets_both_nrf_bigs(self):
        g = self.g(self.q("b", "B", {"BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"}))
        o = {r["key"]: r for r in g["outputs"]}
        self.assertFalse(o["BTD700"]["targeted"])
        self.assertEqual((o["BIG0"]["channel"], o["BIG1"]["channel"]), ("104 CHINA", "104 VIETNAM"))

    def test_explosion_and_gas_are_global_whatever_the_reported_zone(self):
        for event, kind, zone in (("EXPLOSION_SUSPECTED", "EXPLOSION", "A"), ("EXPLOSION_SUSPECTED", "EXPLOSION", "B"),
                                  ("GAS_DANGER", "GAS", None)):
            g = self.g(self.q(event + str(zone), "ALL", {"BTD700": "IPC_ACCEPTED", "BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"},
                              kind=kind, fast_path_event=event))
            self.assertEqual((g["scope"], g["is_global"]), ("ALL", True))
            self.assertTrue(all(r["targeted"] for r in g["outputs"]))
            self.assertTrue(g["routing"]["match"])                      # no false 'routing mismatch' warning for global events

    def test_partial_failure_shows_only_the_failed_output_as_failed(self):
        g = self.g(self.q("p", "ALL", {"BTD700": "IPC_ACCEPTED", "BIG0": "FAILED", "BIG1": "PCM_QUEUED"}, kind="GAS", fast_path_event="GAS_DANGER"))
        o = {r["key"]: r["tone"] for r in g["outputs"]}
        self.assertEqual(o, {"BTD700": "live", "BIG0": "bad", "BIG1": "live"})

    def test_never_claims_reception_and_channels_report_usb_honestly(self):
        g = self.g(self.q("n", "A", {"BTD700": "IPC_ACCEPTED"}))
        self.assertTrue(all(r["heard"] == "수신기 청취 미확인" for r in g["outputs"]))
        ch = {c["key"]: c for c in bv.build_channels(btd700_present=False, nrf_present=True)}
        self.assertFalse(ch["BTD700"]["usb_ok"]); self.assertTrue(ch["BIG1"]["usb_ok"])
        self.assertIn("미검증", ch["BIG0"]["name_note"])

    def test_before_queue_no_output_is_marked_delivered(self):
        g = self.g([row("r", "DETECTED"), row("r", "REQUESTED", .01)])
        self.assertTrue(all(r["tone"] in ("warn", "none") for r in g["outputs"]))
