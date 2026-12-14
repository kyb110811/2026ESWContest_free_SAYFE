"""Vision DANGER event_id -> excavator Fast Path (one broadcast per NEW event_id).

MOCK TESTS ONLY: fake heartbeat snapshots, a fake clock, a temporary status file, mocked
playback and KO IPC.  No Vision Jetson, no ESP32, no control command, no audio device."""
import json
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.events import fast_path_journal as fpj
from src.safety import fast_path
from src.sensors import vision_danger_event_fast_path as vd
from src.watchdog import vision_heartbeat as hb

KST = timezone(timedelta(hours=9))
EVENT = "WORKER_IN_EQUIPMENT_ZONE"


def iso(epoch):
    return datetime.fromtimestamp(epoch, KST).isoformat(timespec="milliseconds")


def risk(state="SAFE", event_id=None, episode=None, site=None, latched=None, zone=None):
    danger = str(state).strip().upper() == "DANGER"
    if danger and zone is None:
        zone = "A"      # building mode is the only mode: a DANGER without a zone broadcasts nothing (fail-closed)
    return {"state": state, "site_state": site or state, "hazard_latched": danger if latched is None else latched,
            "episode_id": episode if episode is not None else ("episode-A" if danger else None),
            "event": "DANGER" if danger else None, "event_id": event_id, "zone": zone}


SAFE = risk()
D1, D2, D3 = risk("DANGER", "danger-1"), risk("DANGER", "danger-2"), risk("DANGER", "danger-3")


class Base(unittest.TestCase):
    def setUp(self):
        self.now = [5000.0]
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.seen = Path(self.tmp.name) / "seen.json"
        self.events = Path(self.tmp.name) / "events.jsonl"
        fpj.configure(fpj.FastPathJournal(self.events))
        self.addCleanup(fpj.configure, None)
        self.trigger = Mock(return_value={"event": EVENT})
        self.bridge = self.make_bridge()
        self.seq = 9

    def make_bridge(self, trigger=None):
        return vd.VisionDangerEventBridge(
            Path(self.tmp.name) / "vision_status.json", trigger or self.trigger,
            seen_path=self.seen, wall=lambda: self.now[0])

    def snap(self, final_risk, *, boot="boot-1", status="NORMAL", seq=None, age=0.2, published_ago=0.1, **over):
        if seq is None:
            self.seq += 1
            seq = self.seq
        data = {"watchdog_status": status, "boot_id": boot, "heartbeat_seq": seq, "heartbeat_age_sec": age,
                "heartbeat_timeout_sec": 3.5, "published_at": iso(self.now[0] - published_ago),
                "last_heartbeat_at": iso(self.now[0] - age), "final_risk": final_risk}
        data.update(over)
        return data

    def feed(self, final_risk, **kw):
        return self.bridge.evaluate(self.snap(final_risk, **kw))

    def rows(self):
        if not self.events.exists():
            return []
        return [json.loads(line) for line in self.events.read_text(encoding="utf-8").splitlines() if line.strip()]


class EventIdSequenceTests(Base):
    def test_the_documented_sequence_broadcasts_each_new_event_id_once(self):
        self.assertEqual(self.feed(SAFE), "not_danger")              # seq 10: first SAFE
        self.assertEqual(self.feed(D1), "triggered")                 # seq 11: DANGER, new event_id
        self.assertEqual(self.feed(D1), "duplicate")                 # seq 12: DANGER kept, same event_id
        self.assertEqual(self.feed(SAFE), "not_danger")              # seq 13: SAFE again
        self.assertEqual(self.feed(D2), "triggered")                 # seq 14: DANGER again, NEW event_id
        self.assertEqual(self.trigger.call_count, 2)
        self.trigger.assert_called_with(EVENT, zone="A")

    def test_a_held_danger_is_never_repeated_by_this_bridge(self):
        self.feed(D1)
        for _ in range(500):
            self.feed(D1)
            self.now[0] += 0.1
        self.assertEqual(self.trigger.call_count, 1)

    def test_building_mode_forwards_final_risk_zone_to_fast_path(self):
        self.assertEqual(self.feed(risk("DANGER", "zone-a", zone="A")), "triggered")
        self.trigger.assert_called_once_with(EVENT, zone="A")

    def test_a_new_event_id_while_still_in_danger_is_a_new_danger(self):
        self.feed(D1)
        self.assertEqual(self.feed(D2), "triggered")
        self.assertEqual(self.feed(D3), "triggered")
        self.assertEqual(self.trigger.call_count, 3)

    def test_a_returning_old_event_id_is_not_announced_again(self):
        self.feed(D1)
        self.feed(SAFE)
        self.assertEqual(self.feed(D1), "duplicate")
        self.assertEqual(self.trigger.call_count, 1)

    def test_no_hysteresis_or_cooldown_two_entries_seconds_apart_both_announce(self):
        self.feed(D1)
        self.now[0] += 1.0
        self.feed(SAFE)
        self.now[0] += 0.2
        self.assertEqual(self.feed(D2), "triggered")                 # Vision decided: new event_id
        self.assertEqual(self.trigger.call_count, 2)

    def test_state_is_case_insensitive_and_site_state_must_agree(self):
        self.assertEqual(self.feed(risk("danger", "x1", site="DANGER")), "triggered")
        self.assertEqual(self.feed(risk("DANGER", "x2", site="SAFE")), "not_danger")
        self.assertEqual(self.trigger.call_count, 1)

    def test_hazard_latched_alone_is_never_a_trigger(self):
        self.assertEqual(self.feed(risk("SAFE", None, latched=True)), "not_danger")
        self.trigger.assert_not_called()

    def test_danger_without_a_usable_event_id_does_not_fire(self):
        for bad in (None, "", "   ", 5, True, ["a"], {"x": 1}):
            with self.subTest(event_id=bad):
                self.assertEqual(self.feed(risk("DANGER", bad)), "danger_without_event_id")
        self.trigger.assert_not_called()


class TrustTests(Base):
    def test_untrusted_heartbeats_never_fire(self):
        cases = {
            "COMM_LOST": self.snap(D1, status="COMM_LOST"),
            "DEVICE_FAULT": self.snap(D1, status="DEVICE_FAULT"),
            "ERROR": self.snap(D1, status="ERROR"),
            "STOPPED": self.snap(D1, status="STOPPED"),
            "WAITING": self.snap(D1, status="WAITING_FIRST_HEARTBEAT"),
            "old heartbeat": self.snap(D1, age=3.4, published_ago=0.5),
            "stale file": self.snap(D1, published_ago=4.0),
            "no boot_id": self.snap(D1, boot_id=None),
            "no published_at": self.snap(D1, published_at=None),
            "no age": self.snap(D1, heartbeat_age_sec=None),
        }
        for name, data in cases.items():
            with self.subTest(case=name):
                self.assertNotEqual(self.bridge.evaluate(data), "triggered")
        self.trigger.assert_not_called()
        for garbage in (None, [], "x", 5):
            self.assertEqual(self.bridge.evaluate(garbage), "invalid_payload")

    def test_missing_or_malformed_final_risk_is_ignored(self):
        self.assertEqual(self.bridge.evaluate(self.snap(None)), "no_final_risk")
        self.assertEqual(self.bridge.evaluate(self.snap("DANGER")), "no_final_risk")
        self.assertEqual(self.bridge.evaluate(self.snap([D1])), "no_final_risk")
        self.trigger.assert_not_called()

    def test_older_heartbeat_of_the_same_boot_is_ignored(self):
        self.feed(SAFE, seq=20)
        self.assertEqual(self.feed(D1, seq=19), "older_heartbeat")
        self.trigger.assert_not_called()
        self.assertEqual(self.feed(D1, seq=21), "triggered")

    def test_vision_reboot_starts_a_new_sequence_and_a_new_event_namespace(self):
        self.feed(D1, boot="boot-1", seq=500)
        self.assertEqual(self.feed(D1, boot="boot-2", seq=1), "triggered")   # different boot: not the same event
        self.assertEqual(self.trigger.call_count, 2)

    def test_worker_restart_does_not_replay_an_announced_danger(self):
        self.feed(D1)
        restarted = self.make_bridge(Mock(return_value={"event": EVENT}))
        self.assertEqual(restarted.evaluate(self.snap(D1)), "duplicate")
        restarted.trigger.assert_not_called()
        self.assertEqual(restarted.evaluate(self.snap(D2)), "triggered")      # a new one still works

    def test_unannounced_danger_that_is_still_active_is_announced_after_a_restart(self):
        restarted = self.make_bridge(Mock(return_value={"event": EVENT}))
        self.assertEqual(restarted.evaluate(self.snap(D1)), "triggered")

    def test_seen_set_is_bounded(self):
        with patch.object(vd, "SEEN_MAX_ENTRIES", 20):
            for n in range(70):
                self.now[0] += 0.01
                self.feed(risk("DANGER", f"id-{n}"))
        self.assertLessEqual(len(self.bridge._seen), 20)
        self.assertLessEqual(len(json.loads(self.seen.read_text(encoding="utf-8"))["seen"]), 20)


class FailureTests(Base):
    def test_refused_broadcast_is_retried_and_goes_out_once(self):
        self.trigger.side_effect = [RuntimeError("queue full"), {"event": EVENT}]
        self.assertEqual(self.feed(D1), "trigger_failed_retry")
        self.assertEqual(self.feed(D1), "retry_wait")
        self.now[0] += 0.6
        self.assertEqual(self.feed(D1), "triggered")
        self.assertEqual(self.trigger.call_count, 2)
        self.now[0] += 0.6
        self.assertEqual(self.feed(D1), "duplicate")
        self.assertEqual(self.trigger.call_count, 2)
        self.assertEqual(len([r for r in self.rows() if r["stage"] == "DETECTED"]), 1)   # one history row

    def test_persistent_failure_ends_with_one_final_failed_and_no_more_attempts(self):
        self.trigger.side_effect = RuntimeError("no wav")
        outcomes = []
        for _ in range(vd.MAX_ATTEMPTS + 3):
            outcomes.append(self.feed(D1))
            self.now[0] += 0.6
        self.assertEqual(outcomes[vd.MAX_ATTEMPTS - 1], "trigger_failed_final")
        self.assertEqual(self.trigger.call_count, vd.MAX_ATTEMPTS)
        finals = [r for r in self.rows() if r["stage"] == "FAILED" and r.get("final")]
        self.assertEqual(len(finals), 1)
        self.assertEqual(finals[0]["attempts"], vd.MAX_ATTEMPTS)
        self.assertEqual(finals[0]["level"], "CRITICAL")
        self.trigger.side_effect = None
        self.trigger.return_value = {"event": EVENT}
        self.assertEqual(self.feed(risk("DANGER", "danger-9")), "triggered")   # the next danger still works

    def test_error_result_without_event_counts_as_failure(self):
        self.trigger.return_value = {"status": "invalid_slot_assignment"}
        self.assertEqual(self.feed(D1), "trigger_failed_retry")

    def test_danger_ending_while_retrying_closes_the_history_line(self):
        self.trigger.side_effect = RuntimeError("queue full")
        self.feed(D1)
        self.now[0] += 0.1
        self.assertEqual(self.feed(SAFE), "not_danger")
        self.assertTrue([r for r in self.rows() if r["stage"] == "FAILED" and r.get("final")])
        self.trigger.side_effect = None
        self.assertEqual(self.feed(D1), "duplicate")                 # closed: never announced late


class JournalTests(Base):
    def test_history_row_has_kind_event_id_origin_and_no_success_wording(self):
        self.feed(D1)
        detected = [r for r in self.rows() if r["stage"] == "DETECTED"][0]
        self.assertEqual(detected["kind"], "EXCAVATOR")
        self.assertEqual(detected["vision_event_id"], "danger-1")
        self.assertIn("event_id", detected["origin"])
        self.assertTrue(detected["journal_id"].startswith("vision-event:boot-1:danger-1"))
        summary = fpj.summarize(fpj.group_by_journal(self.rows())[detected["journal_id"]])
        self.assertNotIn("성공", summary["detail"])
        self.assertNotIn("완료", summary["detail"])


class ReceiverPassthroughTests(unittest.TestCase):
    def test_final_risk_is_forwarded_with_fixed_keys_and_bounded_values(self):
        vision = {"final_risk": {"state": "DANGER", "site_state": "DANGER", "hazard_latched": True,
                                 "episode_id": "episode-A", "event": "DANGER", "event_id": "danger-1",
                                 "zone": "A", "secret": "x", "extra": {"a": 1}}}
        view = hb._final_risk_passthrough(vision)
        self.assertEqual(view, {"state": "DANGER", "site_state": "DANGER", "episode_id": "episode-A",
                                "event": "DANGER", "event_id": "danger-1", "zone": "A",
                                "hazard_latched": True})
        long = hb._final_risk_passthrough({"final_risk": {"event_id": "e" * 500}})
        self.assertEqual(len(long["event_id"]), 80)
        self.assertEqual(hb._final_risk_passthrough({"final_risk": {"state": 5, "hazard_latched": "yes"}}),
                         {"state": None, "site_state": None, "episode_id": None, "event": None,
                          "event_id": None, "zone": None, "hazard_latched": None})
        for missing in ({}, {"final_risk": None}, {"final_risk": "DANGER"}, {"final_risk": [1]}):
            self.assertIsNone(hb._final_risk_passthrough(missing))

    def test_status_snapshot_carries_final_risk_and_keeps_the_other_fields(self):
        clock = [100.0]
        status = hb.VisionHeartbeatStatus(3.5, mono=lambda: clock[0], wall=lambda: iso(1000.0))
        payload = {"protocol_version": 1, "type": "VISION_HEARTBEAT", "node_id": "v", "boot_id": "b", "seq": 11,
                   "sent_at": iso(1000.0), "health": {"camera_ok": True, "inference_ok": True},
                   "vision": {"status": "DANGER", "final_risk": risk("DANGER", "danger-1", zone="B")},
                   "control_command": None}
        status.on_heartbeat(payload, "192.168.100.1")
        snap = status.snapshot()
        self.assertEqual(snap["final_risk"]["event_id"], "danger-1")
        self.assertEqual(snap["final_risk"]["zone"], "B")
        self.assertEqual(snap["watchdog_status"], "NORMAL")
        self.assertIs(snap["control_reenable_allowed"], False)
        self.assertIsNone(snap["control_command"])
        self.assertIn("audio_events", snap)


class RealChainTests(unittest.TestCase):
    """Bridge feeding the REAL trigger_fast_path (mocked outputs)."""

    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        self.t = [0.0]
        self.now = [5000.0]
        self.playback = Mock()
        self.playback.preempt.return_value = 3
        self.playback.current_generation.return_value = 3
        self.playback.enqueue_slot_wav.return_value = 250
        self.playback.pending_chunks.return_value = {}
        assignment = Mock()
        assignment.slot_for.side_effect = {"zh": FOREIGN_A, "vi": FOREIGN_B}.__getitem__
        self.ko = Mock(return_value=True)
        for p in (
            patch.object(fast_path, "_monotonic", lambda: self.t[0]),
            patch.object(fast_path, "get_auracast_playback", return_value=self.playback),
            patch.object(fast_path, "request_korean_fast_path", self.ko),
            patch("src.audio.foreign_slots.runtime_assignment", return_value=(assignment, None)),
            patch("builtins.print"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.bridge = vd.VisionDangerEventBridge(Path("/x"), fast_path.trigger_fast_path, wall=lambda: self.now[0])

    def snap(self, final_risk, seq):
        return {"watchdog_status": "NORMAL", "boot_id": "b", "heartbeat_seq": seq, "heartbeat_age_sec": 0.1,
                "heartbeat_timeout_sec": 3.5, "published_at": iso(self.now[0] - 0.05), "final_risk": final_risk}

    def test_each_new_event_id_is_one_zone_a_warning_on_the_btd700_only(self):
        self.bridge.evaluate(self.snap(SAFE, 1))
        self.bridge.evaluate(self.snap(D1, 2))
        self.assertEqual(self.ko.call_count, 1)
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 0)   # zone A never touches the nRF
        self.assertEqual(self.playback.preempt.call_count, 0)
        self.assertEqual(self.ko.call_args.args[0].name, "worker_equipment_warning.wav")   # Chinese on BTD700
        for seq in range(3, 20):                                       # held danger, same event_id
            self.bridge.evaluate(self.snap(D1, seq))
            self.t[0] += 0.3
        self.assertEqual(self.ko.call_count, 1)
        self.t[0] += 10
        self.now[0] += 10
        self.bridge.evaluate(self.snap(SAFE, 30))
        self.bridge.evaluate(self.snap(D2, 31))                        # next danger after the first finished
        self.assertEqual(self.ko.call_count, 2)
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 0)

    def test_a_new_event_id_inside_the_playing_window_does_not_pile_up_in_the_queues(self):
        self.bridge.evaluate(self.snap(D1, 1))
        self.t[0] += 1.0
        self.bridge.evaluate(self.snap(D2, 2))                          # new id, previous warning still playing
        self.assertEqual(self.ko.call_count, 1)                         # zone A / BTD700: de-duplicated while playing
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 0)
        self.assertEqual(self.playback.preempt.call_count, 0)

    def test_gas_warning_in_progress_is_not_preempted_by_a_new_danger(self):
        fast_path.trigger_fast_path("GAS_DANGER")
        self.t[0] += 1.0
        self.bridge.evaluate(self.snap(D1, 1))
        self.assertEqual(self.playback.preempt.call_count, 1)           # only the gas warning preempted
        self.assertEqual(self.ko.call_count, 2)                         # gas then excavator, FIFO


class ThreadTests(unittest.TestCase):
    def test_file_change_is_picked_up_within_a_fraction_of_a_second(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "vision_status.json"

            def write(final_risk, seq):
                now = time.time()
                data = {"watchdog_status": "NORMAL", "boot_id": "b", "heartbeat_seq": seq,
                        "heartbeat_age_sec": 0.1, "heartbeat_timeout_sec": 3.5,
                        "published_at": iso(now), "final_risk": final_risk}
                temporary = path.with_name(".tmp")
                temporary.write_text(json.dumps(data), encoding="utf-8")
                temporary.replace(path)

            trigger = Mock(return_value={"event": EVENT})
            bridge = vd.VisionDangerEventBridge(path, trigger, seen_path=Path(tmp) / "seen.json")
            write(SAFE, 1)
            bridge.start()
            time.sleep(0.2)
            started = time.monotonic()
            write(D1, 2)
            while time.monotonic() - started < 3 and trigger.call_count == 0:
                time.sleep(0.01)
            latency = time.monotonic() - started
            write(D1, 3)
            time.sleep(0.3)
            write(D2, 4)
            time.sleep(0.4)
            bridge.stop()
            self.assertEqual(trigger.call_count, 2)
            self.assertLess(latency, 0.5)

    def test_disabled_by_default_and_worker_wiring(self):
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop("SAYFE_VISION_DANGER_EVENT_FASTPATH", None)
            self.assertIsNone(vd.start_vision_danger_event_fast_path(Mock()))
            self.assertFalse(vd.vision_danger_event_enabled())
        source = (Path(fast_path.PROJECT_ROOT) / "scripts" / "ui_gpu_worker.py").read_text(encoding="utf-8")
        self.assertIn("start_vision_danger_event_fast_path(trigger_audio_event_fast_path)", source)
        self.assertIn("vision_risk_bridge = None", source)            # one excavator source at a time
        self.assertIn("vision_danger_bridge.stop()", source)


if __name__ == "__main__":
    unittest.main()
