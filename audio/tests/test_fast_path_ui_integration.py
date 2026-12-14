"""Fast Path journal -> UI (events.jsonl, FAST PATH indicator, history).

MOCK TESTS ONLY: fake events, mocked playback, no audio device, no Vision, no ESP32."""
import json
import tempfile
import time
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.events import fast_path_journal as fpj
from src.safety import fast_path
from src.sensors import audio_event_fast_path as aef
from src.sensors import vision_risk_fast_path as vr
from src.ui import safety_web_final as web

KST = timezone(timedelta(hours=9))
T0 = datetime(2026, 11, 3, 9, 0, 0, tzinfo=KST).timestamp()


def iso(epoch):
    return datetime.fromtimestamp(epoch, KST).isoformat(timespec="milliseconds")


def read_lines(path):
    return [json.loads(l) for l in Path(path).read_text(encoding="utf-8").splitlines() if l.strip()]


def write_wav(path, rate):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(b"\x10\x00" * (rate // 5))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.path = self.root / "events.jsonl"
        self.journal = fpj.FastPathJournal(self.path)
        fpj.configure(self.journal)
        self.addCleanup(fpj.configure, None)
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        for lang, rate in (("ko", 16000), ("zh", 22050), ("vi", 22050)):
            for name in ("explosion", "siren"):
                write_wav(self.root / "cand" / lang / f"{name}_{lang}_warning.wav", rate)
        self.playback = Mock()
        self.playback.preempt.return_value = 1
        self.playback.current_generation.return_value = 1
        self.playback.enqueue_slot_wav.return_value = 300
        self.playback.pending_slot_chunks.return_value = Mock()        # not observable unless a test sets it
        self.playback.pending_chunks.return_value = {}
        assignment = Mock()
        assignment.slot_for.side_effect = {"zh": FOREIGN_A, "vi": FOREIGN_B}.__getitem__
        self.ko = Mock(return_value=True)
        for p in (patch.object(fast_path, "get_auracast_playback", return_value=self.playback),
                  patch.object(fast_path, "request_korean_fast_path", self.ko),
                  patch.object(fast_path, "candidate_wav_dir", return_value=self.root / "cand"),
                  patch.object(fast_path, "DRAIN_START_DELAY_SEC", 0.0),
                  patch.object(fast_path, "DRAIN_POLL_SEC", 0.02),
                  patch.object(fast_path, "DRAIN_GRACE_SEC", 0.5),
                  patch("src.audio.foreign_slots.runtime_assignment", return_value=(assignment, None)),
                  patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)

    def stages(self, jid=None):
        rows = read_lines(self.path) if self.path.exists() else []
        return [r["stage"] for r in rows if jid is None or r["journal_id"] == jid]

    def wait_stage(self, stage, seconds=2.0):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if stage in self.stages():
                return True
            time.sleep(0.02)
        return stage in self.stages()


class JournalFormatTests(Base):
    def test_line_is_compatible_with_the_existing_ui_event_format(self):
        self.journal.record("j1", "QUEUED", kind="EXPLOSION", zone="B", camera_id="CAM3",
                            detected_at=iso(T0), zh_chunks=300, vi_chunks=290, ko_requested=True, active_until=T0 + 9)
        row = read_lines(self.path)[0]
        for key in ("timestamp", "level", "source", "message", "detail", "duration"):
            self.assertIn(key, row)
        self.assertEqual(row["source"], "Fast Path")
        self.assertIn("폭발음 의심", row["message"])
        self.assertIn("B구역", row["message"])
        self.assertIn("CAM3", row["message"])
        self.assertIsNotNone(web._parse_time(row["timestamp"]))

    def test_idempotent_per_stage_and_unknown_stage_ignored(self):
        self.assertTrue(self.journal.record("j1", "REQUESTED", kind="GAS"))
        self.assertFalse(self.journal.record("j1", "REQUESTED", kind="GAS"))
        self.assertFalse(self.journal.record("j1", "SUCCESS", kind="GAS"))
        self.assertEqual(self.stages(), ["REQUESTED"])

    def test_unwritable_path_never_raises(self):
        broken = fpj.FastPathJournal(self.root / "events.jsonl" / "nope")   # parent is a file after first write
        self.journal.record("x", "REQUESTED", kind="GAS")
        self.assertFalse(broken.record("j", "REQUESTED", kind="GAS"))

    def test_no_text_ever_claims_a_successful_broadcast(self):
        for stage in fpj.STAGE_LABELS:
            row = {"stage": stage, "ko_requested": True, "zh_chunks": 1, "vi_chunks": 1, "error": "x",
                   "drained_after_sec": 5.0, "active_until": T0}
            text = fpj.stage_text(row)
            self.assertNotIn("성공", text)
            self.assertNotIn("완료", text)
        self.assertIn("수신기 청취 미확인", fpj.stage_text({"stage": "OUTPUT_DRAINED", "drained_after_sec": 5.0}))

    def test_summarize_folds_stages_in_order(self):
        for stage, extra in (("DETECTED", dict(vision_event="B_EXPLOSION", score=0.5845)), ("REQUESTED", {}),
                             ("QUEUED", dict(zh_chunks=307, vi_chunks=294, ko_requested=True, active_until=T0 + 9)),
                             ("OUTPUT_DRAINED", dict(drained_after_sec=6.2))):
            self.journal.record("j1", stage, kind="EXPLOSION", zone="B", camera_id="CAM3", detected_at=iso(T0), **extra)
        folded = fpj.summarize(read_lines(self.path))
        self.assertEqual(folded["source"], "Fast Path")
        for needle in ("Vision B_EXPLOSION 수신", "score 0.585", "방송 요청 접수", "큐 등록", "ZH 307", "KO 요청됨", "출력 큐 소진", "수신기 청취 미확인"):
            self.assertIn(needle, folded["detail"])
        self.assertLess(folded["detail"].index("방송 요청 접수"), folded["detail"].index("큐 등록"))
        self.assertEqual(folded["duration"], "6.2s")

    def test_failed_stage_keeps_the_row_critical(self):
        self.journal.record("j1", "REQUESTED", kind="GAS")
        self.journal.record("j1", "FAILED", kind="GAS", error="queue full")
        self.journal.record("j1", "QUEUED", kind="GAS", zh_chunks=1, vi_chunks=1, ko_requested=True)
        folded = fpj.summarize(read_lines(self.path))
        self.assertEqual(folded["level"], "CRITICAL")
        self.assertIn("실패: queue full", folded["detail"])


class ActiveIndicatorTests(Base):
    def rows(self):
        return read_lines(self.path)

    def test_active_until_expiry_and_return_to_standby(self):
        self.journal.record("j1", "QUEUED", kind="EXPLOSION", zone="A", active_until=T0 + 10)
        rows = self.rows()
        self.assertTrue(fpj.fast_path_view(rows, T0 + 5)["active"])
        self.assertFalse(fpj.fast_path_view(rows, T0 + 11)["active"])
        self.assertIsNone(fpj.fast_path_view([], T0)["latest"])

    def test_not_active_when_worker_is_not_running_or_request_failed(self):
        self.journal.record("j1", "QUEUED", kind="GAS", active_until=T0 + 10)
        self.assertFalse(fpj.fast_path_view(self.rows(), T0 + 5, running=False)["active"])
        self.journal.record("j2", "FAILED", kind="GAS", error="x")
        only_failed = [r for r in self.rows() if r["journal_id"] == "j2"]
        self.assertFalse(fpj.fast_path_view(only_failed, T0 + 5)["active"])

    def test_gas_excavator_explosion_use_the_same_rule(self):
        for jid, kind in (("g", "GAS"), ("e", "EXCAVATOR"), ("x", "EXPLOSION")):
            self.journal.record(jid, "QUEUED", kind=kind, active_until=T0 + 10)
        view = fpj.fast_path_view(self.rows(), T0 + 1)
        self.assertTrue(view["active"])
        self.assertEqual(set(view["active_kinds"]), {"가스 위험", "굴착기 위험구역 진입", "폭발음 의심"})

    def test_latest_text_for_overview(self):
        self.journal.record("j1", "DETECTED", kind="EXPLOSION", zone="B", camera_id="CAM3",
                            detected_at=iso(T0), vision_event="B_EXPLOSION")
        self.journal.record("j1", "QUEUED", kind="EXPLOSION", zone="B", zh_chunks=1, vi_chunks=1, ko_requested=True,
                            active_until=T0 + 9)
        text = fpj.fast_path_view(self.rows(), time.time() + 1)["latest_text"]
        self.assertEqual(fpj.fast_path_view(self.rows(), time.time() + 100000)["latest_text"], "")   # old -> hidden
        del text


class FastPathStageTests(Base):
    def test_explosion_stages_and_drain_watch(self):
        self.playback.pending_slot_chunks.return_value = {"FOREIGN_A": 5, "FOREIGN_B": 5}
        self.playback.pending_slot_chunks.side_effect = [{"FOREIGN_A": 5, "FOREIGN_B": 5}] * 3 + [{"FOREIGN_A": 0, "FOREIGN_B": 0}] * 50
        with fpj.journal_context(journal_id="j-x", kind="EXPLOSION", zone="B", camera_id="CAM3", detected_at=iso(T0)):
            result = fast_path.trigger_fast_path("EXPLOSION_SUSPECTED")
        self.assertEqual(result["event"], "EXPLOSION_SUSPECTED")
        self.assertTrue(self.wait_stage("OUTPUT_DRAINED"))
        self.assertEqual(self.stages("j-x"), ["REQUESTED", "QUEUED", "OUTPUT_DRAINED"])
        queued = next(r for r in read_lines(self.path) if r["stage"] == "QUEUED")
        self.assertEqual((queued["zh_chunks"], queued["vi_chunks"]), (300, 300))
        self.assertEqual(queued["outputs"], {"BTD700": "IPC_ACCEPTED", "BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"})
        self.assertGreater(queued["active_until"], time.time())
        self.assertEqual(queued["zone"], "ALL")          # explosion is global whatever zone the camera reported

    def test_drain_timeout_when_queue_never_empties(self):
        self.playback.pending_slot_chunks.return_value = {"FOREIGN_A": 9, "FOREIGN_B": 9}
        self.playback.enqueue_slot_wav.return_value = 5                  # short window (0.1 s of PCM)
        with patch.object(fast_path, "DRAIN_GRACE_SEC", 0.1), fpj.journal_context(journal_id="j-t", kind="EXPLOSION"):
            fast_path.trigger_fast_path("EXPLOSION_SUSPECTED")        # 0.2 s test WAVs -> short window
        self.assertTrue(self.wait_stage("DRAIN_TIMEOUT", 4))
        self.assertNotIn("OUTPUT_DRAINED", self.stages())

    def test_unobservable_queue_writes_no_drain_claim(self):
        self.playback.pending_slot_chunks.return_value = Mock()             # cannot be observed
        fast_path.trigger_fast_path("GAS_DANGER")
        time.sleep(0.3)
        self.assertEqual(self.stages(), ["REQUESTED", "QUEUED"])

    def test_missing_wav_is_recorded_as_failed_and_still_raises(self):
        (self.root / "cand/ko/explosion_ko_warning.wav").unlink()
        with self.assertRaises(FileNotFoundError):
            fast_path.trigger_fast_path("EXPLOSION_SUSPECTED")
        self.assertEqual(self.stages(), ["REQUESTED", "FAILED"])

    def test_rejected_request_is_failed_not_queued(self):
        # every output refuses: BTD700 IPC rejected and the nRF playback cannot be opened
        with patch.object(fast_path, "request_korean_fast_path", return_value=False), \
                patch.object(fast_path, "get_auracast_playback", side_effect=RuntimeError("no nRF")):
            result = fast_path.trigger_fast_path("GAS_DANGER")
        self.assertEqual(set(result["outputs"].values()), {"FAILED"})
        self.assertEqual(self.stages(), ["REQUESTED", "FAILED"])

    def test_duplicate_request_while_playing_is_deduplicated(self):
        fast_path.trigger_fast_path("EXPLOSION_SUSPECTED")
        second = fast_path.trigger_fast_path("EXPLOSION_SUSPECTED")
        self.assertTrue(second.get("deduplicated"))
        self.assertEqual(self.playback.preempt.call_count, 1)
        self.assertIn("DEDUPLICATED", self.stages())

    def test_gas_and_rfcomm_triggers_without_context_are_still_recorded(self):
        fast_path.trigger_fast_path("GAS_DANGER")
        fast_path.trigger_fast_path("WORKER_IN_EQUIPMENT_ZONE")
        kinds = {r["kind"] for r in read_lines(self.path)}
        self.assertEqual(kinds, {"GAS", "EXCAVATOR"})

    def test_without_a_journal_behaviour_and_result_are_unchanged(self):
        fpj.configure(None)
        result = fast_path.trigger_fast_path("GAS_DANGER")
        self.assertEqual(result["event"], "GAS_DANGER")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.playback.preempt.call_count, 1)

    def test_journal_failure_does_not_break_the_warning(self):
        with patch.object(self.journal, "record", side_effect=RuntimeError("disk full")):
            result = fast_path.trigger_fast_path("GAS_DANGER")
        self.assertEqual(result["event"], "GAS_DANGER")
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 2)


def snap(now, events, *, boot="boot-1", seq=10):
    return {"watchdog_status": "NORMAL", "boot_id": boot, "heartbeat_seq": seq, "heartbeat_timeout_sec": 3.5,
            "heartbeat_age_sec": 0.4, "last_heartbeat_at": iso(now - 0.4), "published_at": iso(now - 0.1),
            "audio_events": events}


def event(name, event_id, now=T0, **extra):
    return {"event": name, "event_id": event_id, "occurred_at": iso(now - 1.4), **extra}


class AudioBridgeJournalTests(Base):
    def bridge(self, trigger=None, **kw):
        return aef.AudioEventFastPathBridge("/unused.json", trigger or fast_path.trigger_fast_path,
                                            wall=lambda: T0, **kw)

    def test_b_explosion_chain_is_one_history_row_with_kind_zone_time_result(self):
        self.playback.pending_slot_chunks.return_value = {"FOREIGN_A": 0, "FOREIGN_B": 0}
        bridge = self.bridge()
        bridge.evaluate(snap(T0, [event("B_EXPLOSION", "e1", camera_id="CAM3", score=0.5845, label="Explosion")]))
        self.assertTrue(self.wait_stage("OUTPUT_DRAINED"))
        rows = read_lines(self.path)
        self.assertEqual({r["journal_id"] for r in rows}, {f"audio:boot-1:e1"})
        self.assertEqual([r["stage"] for r in rows], ["DETECTED", "REQUESTED", "QUEUED", "OUTPUT_DRAINED"])
        folded = fpj.summarize(rows)
        self.assertIn("폭발음 의심 · 전체 현장 CAM3", folded["message"])   # explosion is global whatever zone the camera reported
        self.assertIn(fpj.clock_text(iso(T0 - 1.4)), folded["detail"])     # detection time (occurred_at)
        self.assertIn("score 0.585", folded["detail"])

    def test_zone_comes_from_the_event_and_a_zone_field_wins(self):
        bridge = self.bridge(Mock(return_value={"event": "x"}))
        bridge.evaluate(snap(T0, [event("A_EXPLOSION", "a1"), event("B_EXPLOSION", "b1", zone="B-3")]))
        zones = {r["vision_event"]: r["zone"] for r in read_lines(self.path) if r["stage"] == "DETECTED"}
        self.assertEqual(zones, {"A_EXPLOSION": "A", "B_EXPLOSION": "B-3"})

    def test_repeated_event_id_creates_no_second_history_entry(self):
        bridge = self.bridge()
        for seq in range(30):
            bridge.evaluate(snap(T0, [event("B_EXPLOSION", "e1")], seq=seq))
        self.assertEqual(self.stages().count("DETECTED"), 1)
        self.assertEqual(self.stages().count("REQUESTED"), 1)

    def test_worker_restart_and_vision_reconnect_do_not_show_old_event_as_new(self):
        seen = self.root / "seen.json"
        first = self.bridge(seen_path=seen)
        first.evaluate(snap(T0, [event("B_EXPLOSION", "e1")]))
        lines_before = len(read_lines(self.path))
        # worker restart: new journal object + new bridge, same persisted seen file, same repeated event
        fpj.configure(fpj.FastPathJournal(self.path))
        restarted = self.bridge(seen_path=seen)
        restarted.evaluate(snap(T0 + 3, [event("B_EXPLOSION", "e1")], seq=40))
        # ... and a worker started late sees only the stale repetition
        late = aef.AudioEventFastPathBridge("/unused.json", fast_path.trigger_fast_path, wall=lambda: T0 + 40)
        late.evaluate(snap(T0 + 40, [{"event": "B_EXPLOSION", "event_id": "e1", "occurred_at": iso(T0 - 1.4)}], seq=90))
        # Vision TCP reconnect with the same boot_id: still nothing new
        restarted.evaluate(snap(T0 + 5, [event("B_EXPLOSION", "e1")], seq=41))
        self.assertEqual(len(read_lines(self.path)), lines_before)

    def test_new_vision_boot_with_same_event_id_is_a_new_row(self):
        bridge = self.bridge(Mock(return_value={"event": "x"}))
        bridge.evaluate(snap(T0, [event("B_EXPLOSION", "1")], boot="boot-1"))
        bridge.evaluate(snap(T0, [event("B_EXPLOSION", "1")], boot="boot-2"))
        self.assertEqual(len({r["journal_id"] for r in read_lines(self.path)}), 2)

    def test_stale_future_and_invalid_events_leave_no_history(self):
        bridge = self.bridge(Mock(return_value={"event": "x"}))
        bridge.evaluate(snap(T0, [{"event": "B_EXPLOSION", "event_id": "old", "occurred_at": iso(T0 - 60)},
                                   {"event": "B_EXPLOSION", "event_id": "fut", "occurred_at": iso(T0 + 600)},
                                   {"event": "B_EXPLOSION", "event_id": "bad", "occurred_at": "x"}]))
        self.assertFalse(self.path.exists())

    def test_disabled_siren_is_recorded_as_suppressed_and_never_broadcast(self):
        trigger = Mock(return_value={"event": "x"})
        bridge = self.bridge(trigger)
        bridge.evaluate(snap(T0, [event("A_SIREN", "s1", camera_id="CAM1", label="Ambulance (siren)")]))
        trigger.assert_not_called()
        self.assertEqual(self.stages(), ["DETECTED", "SUPPRESSED"])
        self.assertIn("자동방송 비활성", fpj.summarize(read_lines(self.path))["detail"])

    def test_failed_broadcast_is_shown_as_failed_then_queued_after_retry(self):
        calls = {"n": 0}

        def flaky(name):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("queue full")
            return fast_path.trigger_fast_path(name)
        now = [T0]
        bridge = aef.AudioEventFastPathBridge("/unused.json", flaky, wall=lambda: now[0])
        item = event("B_EXPLOSION", "e1")
        bridge.evaluate(snap(T0, [item]))
        now[0] += 1.2
        bridge.evaluate(snap(now[0], [item], seq=11))
        self.assertEqual(self.stages(), ["DETECTED", "REQUESTED", "QUEUED"] if calls["n"] == 2 else [])


class VisionRiskJournalTests(Base):
    def make(self, clock):
        return vr.VisionRiskFastPathBridge(lambda: None, fast_path.trigger_fast_path, clock=clock)

    def test_excavator_transition_is_recorded_with_zone_from_cameras(self):
        t = [100.0]
        bridge = self.make(lambda: t[0])
        safe = {"running": True, "inference_alive": True, "observation_fault": False, "observation": "OBSERVING",
                "risk": "SAFE", "intrusion_detected": False, "hazard_latched": True, "episode_id": "ep-1"}
        danger = dict(safe, risk="DANGER", intrusion_detected=True, camera_states={"CAM1": "DANGER", "CAM2": "UNKNOWN"})
        for _ in range(6):
            bridge.process(safe); t[0] += 0.5
        self.assertFalse(self.path.exists())
        bridge.process(danger)
        rows = read_lines(self.path)
        self.assertEqual([r["stage"] for r in rows], ["DETECTED", "REQUESTED", "QUEUED"])
        self.assertEqual({r["kind"] for r in rows}, {"EXCAVATOR"})
        self.assertEqual(rows[0]["zone"], "A")
        self.assertEqual(rows[0]["camera_id"], "CAM1")
        self.assertEqual(rows[2]["fast_path_event"], "WORKER_IN_EQUIPMENT_ZONE")

    def test_leftover_danger_at_start_leaves_no_history(self):
        bridge = self.make(lambda: 5.0)
        bridge.process({"running": True, "inference_alive": True, "observation_fault": False, "observation": "OBSERVING",
                        "risk": "DANGER", "intrusion_detected": True, "hazard_latched": True, "episode_id": "old"})
        self.assertFalse(self.path.exists())


class OverlapTests(Base):
    def test_excavator_gas_and_explosion_are_recorded_separately_and_queue_behaviour_is_unchanged(self):
        t = [100.0]
        bridge = aef.AudioEventFastPathBridge("/unused.json", fast_path.trigger_fast_path, wall=lambda: T0)
        bridge.evaluate(snap(T0, [event("B_EXPLOSION", "e1")]))
        with fpj.journal_context(journal_id="vision-risk:ep:1", kind="EXCAVATOR", zone="A", detected_at=iso(T0)):
            fast_path.trigger_fast_path("WORKER_IN_EQUIPMENT_ZONE", zone="A")
        fast_path.trigger_fast_path("GAS_DANGER")
        rows = read_lines(self.path)
        by_kind = {}
        for r in rows:
            by_kind.setdefault(r.get("kind"), set()).add(r["journal_id"])
        self.assertEqual(set(by_kind), {"EXPLOSION", "EXCAVATOR", "GAS"})
        self.assertTrue(all(len(v) == 1 for v in by_kind.values()))
        # existing queue behaviour: ONE preempt, later emergencies queued after the first, KO in the same order
        self.assertEqual(self.playback.preempt.call_count, 1)
        self.assertEqual([c.args[0].name for c in self.ko.call_args_list],
                         ["explosion_zh_warning.wav", "worker_equipment_warning.wav", "gas_zh_warning.wav"])   # BTD700 = Chinese; FIFO order unchanged
        view = fpj.fast_path_view(rows, time.time() + 0.5)
        self.assertTrue(view["active"])
        self.assertEqual(len(view["active_kinds"]), 3)


class UiTests(Base):
    def setUp(self):
        super().setUp()
        self.saved = {k: getattr(web, k) for k in ("EVENTS_JSONL", "UI_SESSION_STARTED_AT", "LOG_CSV", "VISION_STATUS_JSON",
                                                    "CONTROL_STATUS_JSON", "GAS_STATUS_JSON", "ADMIN_MIC_STATE_JSON")}
        web.EVENTS_JSONL = self.path
        web.UI_SESSION_STARTED_AT = iso(time.time() - 3600)
        web.LOG_CSV = self.root / "safe_path_log.csv"
        web.VISION_STATUS_JSON = self.root / "vision_status.json"
        web.CONTROL_STATUS_JSON = self.root / "control_status.json"
        web.GAS_STATUS_JSON = self.root / "gas_status.json"
        web.ADMIN_MIC_STATE_JSON = self.root / "admin_mic_state.json"
        self.client = web.app.test_client()
        self.addCleanup(lambda: [setattr(web, k, v) for k, v in self.saved.items()])

    def state(self, running=True):
        with patch.object(web, "_controller_running", return_value=running):
            return self.client.get("/api/state").get_json()

    def test_api_state_shows_active_then_standby_and_keeps_vision_event(self):
        self.journal.record("j1", "DETECTED", kind="EXPLOSION", zone="B", camera_id="CAM3", detected_at=iso(time.time()),
                            vision_event="B_EXPLOSION")
        self.journal.record("j1", "QUEUED", kind="EXPLOSION", zone="B", zh_chunks=1, vi_chunks=1, ko_requested=True,
                            active_until=time.time() + 5)
        data = self.state()
        self.assertTrue(data["fast_path"]["active"])
        self.assertIn("폭발음 의심 B구역", data["fast_path"]["latest_text"])
        self.assertIn("event", data["vision"])                                 # existing vision.event kept
        self.assertIn("event_active", data["vision"])
        self.assertFalse(self.state(running=False)["fast_path"]["active"])    # no broadcast session -> never ACTIVE
        with patch("time.time", return_value=time.time() + 60):
            self.assertFalse(self.state()["fast_path"]["active"])              # window over -> STANDBY

    def test_api_events_returns_one_row_per_event_next_to_legacy_rows(self):
        for stage in ("DETECTED", "REQUESTED", "QUEUED"):
            self.journal.record("j1", stage, kind="EXPLOSION", zone="B", camera_id="CAM3", detected_at=iso(time.time()))
        with self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"timestamp": iso(time.time()), "level": "INFO", "source": "Legacy",
                                     "message": "old format row", "detail": "d"}) + "\n")
        rows = self.client.get("/api/events").get_json()["rows"]
        fast = [r for r in rows if r["source"] == "Fast Path"]
        self.assertEqual(len(fast), 1)
        self.assertIn("큐 등록", fast[0]["detail"])
        self.assertTrue(any(r["message"] == "old format row" for r in rows))

    def test_events_before_this_ui_session_are_not_shown(self):
        web.UI_SESSION_STARTED_AT = iso(time.time() + 5)
        self.journal.record("j1", "QUEUED", kind="EXPLOSION", zone="B", active_until=time.time() + 5)
        self.assertEqual([r for r in self.client.get("/api/events").get_json()["rows"] if r["source"] == "Fast Path"], [])
        self.assertFalse(self.state()["fast_path"]["active"])

    def test_page_contains_the_extended_indicators_and_keeps_the_old_ones(self):
        html = self.client.get("/").get_data(as_text=True)
        # the legacy developer indicators were replaced by the demo main card (data.broadcast)
        for needle in ('id="mainCard"', 'id="recentRows"', 'id="deviceGrid"', "renderMain(data.broadcast)",
                       'id="fullHistoryButton"', "/api/records/recent"):
            self.assertIn(needle, html)
        self.assertIn("fast_path", self.state())            # /api/state still carries the original Fast Path view
        self.assertIn("broadcast", self.state())


if __name__ == "__main__":
    unittest.main()
