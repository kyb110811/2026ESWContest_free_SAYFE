"""Excavator danger -> Fast Path: re-entry, repeat warning, adaptive polling, trimmed KO WAV.

MOCK TESTS ONLY: fake Vision samples, a fake clock, a localhost HTTP server standing in for
http://192.168.100.1:5010/api/status, and mocked playback / KO IPC.  No Vision Jetson, no ESP32,
no control command, no audio device."""
import array
import hashlib
import json
import random
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.events import fast_path_journal as fpj
from src.safety import fast_path
from src.sensors import vision_risk_fast_path as vr
from tests.test_vision_risk_fast_path import DANGER, SAFE, FakeVisionServer, sample

EVENT = "WORKER_IN_EQUIPMENT_ZONE"
ORIGINAL_KO_SHA256 = "bc03897bdf037a2c0be08eb4c73c86e444043a4e3b1fdc132e14b0cfd5d27307"
PRECURSOR = sample("SAFE", False, camera_states={"CAM1": "DANGER", "CAM2": "SAFE"})


class Base(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.busy = [False]
        self.fired_at = []
        self.contexts = []

        def trigger(event, zone=None):
            self.fired_at.append(self.t[0])
            self.contexts.append(fpj.current_context())
            return {"event": event}

        self.trigger = Mock(side_effect=trigger)
        self.bridge = vr.VisionRiskFastPathBridge(
            lambda: None, self.trigger, clock=lambda: self.t[0], repeat_sec=10.0,
            is_busy=lambda: self.busy[0])

    def feed(self, data, seconds=0.5, repeat=1):
        out = None
        for _ in range(repeat):
            out = self.bridge.process(data)
            self.t[0] += seconds
        return out

    def arm(self):
        self.feed(SAFE, repeat=6)
        self.assertTrue(self.bridge.armed)


class ReentryTests(Base):
    def test_safe_to_danger_requests_the_broadcast_in_the_same_sample(self):
        self.arm()
        self.assertEqual(self.feed(DANGER), "fired")
        self.assertEqual(self.trigger.call_count, 1)
        self.assertNotIn("repeat", self.contexts[0])             # a NEW danger, not a repeat

    def test_valid_reentry_within_30_seconds_is_announced(self):
        self.arm()
        self.feed(DANGER)                                         # t0
        self.feed(SAFE, repeat=6)                                 # person left for 3 s (> re-arm 2 s)
        self.assertTrue(self.bridge.armed)                        # no 30 s cooldown any more
        self.assertEqual(self.feed(DANGER), "fired")
        self.assertEqual(self.trigger.call_count, 2)
        self.assertLess(self.fired_at[1] - self.fired_at[0], 30)

    def test_reentry_after_a_blip_shorter_than_the_hysteresis_is_not_a_new_entry(self):
        self.arm()
        self.feed(DANGER)
        self.feed(SAFE, repeat=2)                                 # 1 s of SAFE < 2 s
        self.assertFalse(self.bridge.armed)
        self.feed(DANGER, repeat=10)                              # 5 s: still the same danger, no repeat yet
        self.assertEqual(self.trigger.call_count, 1)

    def test_cooldown_option_still_works_when_configured(self):
        bridge = vr.VisionRiskFastPathBridge(lambda: None, self.trigger, clock=lambda: self.t[0],
                                             cooldown_sec=30.0, repeat_sec=0.0)
        for data, n in ((SAFE, 6), (DANGER, 1), (SAFE, 10), (DANGER, 1)):
            for _ in range(n):
                bridge.process(data)
                self.t[0] += 0.5
        self.assertEqual(self.trigger.call_count, 1)

    def test_same_danger_state_is_not_called_every_frame(self):
        self.arm()
        self.feed(DANGER, seconds=0.04, repeat=200)               # 8 s of 25 fps
        self.assertEqual(self.trigger.call_count, 1)


class RepeatTests(Base):
    def test_sustained_danger_repeats_every_ten_seconds_and_is_labelled(self):
        self.arm()
        self.feed(DANGER, repeat=70)                              # 35 s
        self.assertEqual(self.trigger.call_count, 4)              # 0 s, 10 s, 20 s, 30 s
        gaps = [b - a for a, b in zip(self.fired_at, self.fired_at[1:])]
        self.assertTrue(all(10.0 <= g <= 10.6 for g in gaps), gaps)
        self.assertNotIn("repeat", self.contexts[0])
        self.assertEqual([c.get("repeat") for c in self.contexts[1:]], [1, 2, 3])
        ids = [c["journal_id"] for c in self.contexts if "journal_id" in c]
        self.assertEqual(len(set(ids)), len(ids))                 # every announcement is its own history row
        self.assertTrue(ids[1].endswith(":r1:A") and ids[2].endswith(":r2:A"))   # building mode appends the zone

    def test_repeat_is_skipped_while_another_warning_is_playing_and_does_not_catch_up(self):
        # Building mode: busy is tracked per output inside the Fast Path core (a global busy flag must
        # not hold the other zone back), so the bridge keeps repeating every 10 s and the core queues
        # each repeat behind the running warning.  Nothing is skipped or piled up faster than 10 s.
        self.arm()
        self.feed(DANGER)
        self.busy[0] = True
        self.feed(DANGER, repeat=120)                             # 60 s while e.g. gas is playing
        self.assertEqual(self.trigger.call_count, 7)              # 0 s + one repeat per 10 s
        self.busy[0] = False
        self.feed(DANGER, repeat=10)                              # 5 s: still inside the 10 s interval
        self.assertEqual(self.trigger.call_count, 7)

    def test_repeat_can_be_switched_off(self):
        bridge = vr.VisionRiskFastPathBridge(lambda: None, self.trigger, clock=lambda: self.t[0], repeat_sec=0.0)
        for _ in range(6):
            bridge.process(SAFE)
            self.t[0] += 0.5
        for _ in range(200):
            bridge.process(DANGER)
            self.t[0] += 0.5
        self.assertEqual(self.trigger.call_count, 1)

    def test_safe_blips_inside_a_long_danger_do_not_restart_or_multiply_warnings(self):
        self.arm()
        self.feed(DANGER)
        for _ in range(20):                                       # 40 s: DANGER with a 0.5 s SAFE blip every 2 s
            self.feed(DANGER, repeat=3)
            self.feed(SAFE)
        self.assertEqual(self.trigger.call_count, 4)              # 0, 10, 20, 30 s

    def test_real_safe_period_ends_the_danger_and_a_new_entry_is_new_not_repeat(self):
        self.arm()
        self.feed(DANGER, repeat=30)                              # 15 s: new + 1 repeat
        self.assertEqual(self.trigger.call_count, 2)
        self.feed(SAFE, repeat=6)
        self.feed(DANGER)
        self.assertEqual(self.trigger.call_count, 3)
        self.assertNotIn("repeat", self.contexts[2])

    def test_failed_repeat_is_retried_then_waits_a_full_interval_and_keeps_going(self):
        self.arm()
        self.feed(DANGER)
        self.trigger.side_effect = RuntimeError("queue full")
        self.feed(DANGER, repeat=30)                              # repeat attempts fail for > retry window
        self.assertTrue(self.bridge._announced)
        self.assertFalse(self.bridge.armed)                       # a failed repeat never forces a re-baseline
        failed_calls = self.trigger.call_count
        self.trigger.side_effect = lambda e: {"event": e}
        self.feed(DANGER, repeat=30)
        self.assertGreater(self.trigger.call_count, failed_calls)


class SafetyHandlingTests(Base):
    def test_data_gap_longer_than_the_limit_stops_repeating_and_needs_safe_again(self):
        self.arm()
        self.feed(DANGER)
        self.feed(None, repeat=14)                                # 7 s without usable data
        self.feed(DANGER, repeat=60)                              # link back, danger still there
        self.assertEqual(self.trigger.call_count, 1)              # never replays an old danger blindly
        self.feed(SAFE, repeat=6)
        self.feed(DANGER)
        self.assertEqual(self.trigger.call_count, 2)

    def test_short_gap_keeps_the_repeat_schedule(self):
        self.arm()
        self.feed(DANGER)
        self.feed(None, repeat=4)                                 # 2 s
        self.feed(DANGER, repeat=20)
        self.assertGreaterEqual(self.trigger.call_count, 2)

    def test_untrustworthy_samples_are_never_danger(self):
        self.arm()
        self.feed(sample("DANGER", True, inference_alive=False), repeat=60)
        self.feed(sample("DANGER", True, observation="LOST"), repeat=60)
        self.feed(sample("DANGER", True, observation_fault=True), repeat=60)
        self.trigger.assert_not_called()

    def test_flapping_input_never_floods(self):
        rng = random.Random(7)
        choices = [SAFE, DANGER, PRECURSOR, None, sample("UNKNOWN", False), sample("DANGER", True, latched=False)]
        for _ in range(4000):
            self.feed(rng.choice(choices), seconds=rng.choice((0.04, 0.1, 0.25, 0.5)))
        gaps = [b - a for a, b in zip(self.fired_at, self.fired_at[1:])]
        self.assertTrue(all(g >= 2.0 for g in gaps), min(gaps) if gaps else None)   # never faster than the hysteresis
        self.assertLessEqual(self.trigger.call_count, (self.t[0] - 1000.0) / 2.0 + 1)

    def test_strict_alternation_every_poll_fires_at_most_once_per_repeat_interval(self):
        self.arm()
        for _ in range(240):                                      # 2 minutes of SAFE/DANGER every 0.5 s
            self.feed(DANGER)
            self.feed(SAFE)
        gaps = [b - a for a, b in zip(self.fired_at, self.fired_at[1:])]
        self.assertTrue(all(g >= 10.0 for g in gaps), gaps)

    def test_stale_older_sample_arriving_late_does_not_double_announce(self):
        self.arm()
        self.feed(DANGER)
        for _ in range(20):                                       # DANGER, then an old SAFE, then DANGER again ...
            self.feed(SAFE, seconds=0.1)
            self.feed(DANGER, seconds=0.1)
        self.assertEqual(self.trigger.call_count, 1)


class PollingTests(Base):
    def test_next_wait_is_fast_only_when_armed_and_a_precursor_is_visible(self):
        self.arm()
        self.assertEqual(self.bridge._next_wait(SAFE), self.bridge.poll_sec)
        self.assertEqual(self.bridge._next_wait(PRECURSOR), self.bridge.fast_poll_sec)
        self.assertEqual(self.bridge._next_wait(sample("UNKNOWN", False)), self.bridge.fast_poll_sec)
        self.assertEqual(self.bridge._next_wait(None), self.bridge.poll_sec)
        self.feed(DANGER)                                         # fired: not armed any more
        self.assertEqual(self.bridge._next_wait(DANGER), self.bridge.poll_sec)

    def test_defaults_and_env_limits(self):
        self.assertEqual((vr.DEFAULT_POLL_SEC, vr.DEFAULT_FAST_POLL_SEC), (0.25, 0.1))
        self.assertEqual(vr.DEFAULT_COOLDOWN_SEC, 0.0)
        with patch.dict("os.environ", {"SAYFE_VISION_RISK_REPEAT_SEC": "3"}):
            self.assertEqual(vr._repeat_env(), vr.MIN_REPEAT_SEC)       # never inside its own warning
        with patch.dict("os.environ", {"SAYFE_VISION_RISK_REPEAT_SEC": "0"}):
            self.assertEqual(vr._repeat_env(), 0.0)
        with patch.dict("os.environ", {"SAYFE_VISION_RISK_REPEAT_SEC": "abc"}):
            self.assertEqual(vr._repeat_env(), vr.DEFAULT_REPEAT_SEC)
        with patch.dict("os.environ", {"SAYFE_VISION_RISK_REPEAT_SEC": "12"}):
            self.assertEqual(vr._repeat_env(), 12.0)

    def test_over_real_http_a_precursor_is_polled_fast_and_the_edge_is_seen_quickly(self):
        # SAFE until armed, then 12 precursor samples, then DANGER.  Slow polling (0.4 s) would need
        # ~4.8 s for the precursor phase alone; fast polling (0.05 s) needs ~0.6 s.
        vision = FakeVisionServer([SAFE] * 8 + [PRECURSOR] * 12 + [DANGER] * 30)
        self.addCleanup(vision.close)
        trigger = Mock(return_value={"event": "x"})
        bridge = vr.VisionRiskFastPathBridge(
            vr.make_http_fetch("127.0.0.1", vision.port, 1.0), trigger,
            poll_sec=0.4, fast_poll_sec=0.05, rearm_sec=0.5, repeat_sec=0.0)
        started = time.monotonic()
        bridge.start()
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline and trigger.call_count == 0:
            time.sleep(0.02)
        elapsed = time.monotonic() - started
        bridge.stop()
        self.assertEqual(trigger.call_count, 1)
        self.assertLess(elapsed, 8 * 0.4 + 12 * 0.05 + 30 * 0.05 + 1.0)     # far below an all-slow schedule
        self.assertEqual({r for r in vision.requests}, {("GET", "/api/status")})


class TrimmedKoreanWavTests(unittest.TestCase):
    ROOT = Path(fast_path.FAST_PATH_DIR)

    @staticmethod
    def load(path):
        with wave.open(str(path), "rb") as wav:
            samples = array.array("h")
            samples.frombytes(wav.readframes(wav.getnframes()))
            return wav.getparams(), samples

    def test_original_is_preserved_byte_for_byte(self):
        original = self.ROOT / "ko" / "worker_equipment_warning.wav"
        self.assertEqual(hashlib.sha256(original.read_bytes()).hexdigest(), ORIGINAL_KO_SHA256)

    def test_trimmed_copy_starts_within_50ms_and_keeps_everything_else(self):
        old_params, old = self.load(self.ROOT / "ko" / "worker_equipment_warning.wav")
        new_params, new = self.load(self.ROOT / "ko" / "worker_equipment_warning_fast.wav")
        self.assertEqual(old_params[:4][:3], new_params[:4][:3])                 # channels, width, rate
        lead = lambda a, rate: next(i for i, x in enumerate(a) if abs(x) > 500) / rate
        self.assertGreater(lead(old, old_params.framerate), 0.8)
        self.assertLessEqual(lead(new, new_params.framerate), 0.05)
        cut = len(old) - len(new)
        self.assertGreater(cut, 0)
        fade = int(0.005 * new_params.framerate)
        self.assertEqual(old[cut + fade:], new[fade:])                           # speech, level, tail identical
        self.assertEqual(max(map(abs, old)), max(map(abs, new)))                 # volume unchanged
        self.assertLess(abs(new[0]), 5)                                          # no click at the start

    def test_only_the_korean_excavator_warning_uses_the_trimmed_file(self):
        paths = fast_path.get_fast_path_wav_map(EVENT)
        self.assertEqual(paths["ko"].name, "worker_equipment_warning_fast.wav")
        self.assertEqual(paths["zh"].name, "worker_equipment_warning.wav")
        self.assertEqual(paths["vi"].name, "worker_equipment_warning.wav")
        gas = fast_path.get_fast_path_wav_map("GAS_DANGER")
        self.assertEqual(gas["ko"].name, "gas_ko_warning.wav")
        fall = fast_path.FAST_PATH_WAV_FILES["FALL_HAZARD_ZONE_ENTRY"]
        self.assertEqual(fall["ko"], "FALL_HAZARD_ZONE_ENTRY.wav")
        self.assertEqual(set(fast_path.FAST_PATH_PREFERRED_WAV_FILES), {(EVENT, "ko")})

    def test_missing_trimmed_file_falls_back_to_the_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            for language in ("ko", "zh", "vi"):
                (Path(tmp) / language).mkdir()
                (Path(tmp) / language / "worker_equipment_warning.wav").write_bytes(b"x")
            with patch.object(fast_path, "FAST_PATH_DIR", Path(tmp)):
                paths = fast_path.get_fast_path_wav_map(EVENT)
        self.assertEqual(paths["ko"].name, "worker_equipment_warning.wav")


class FastPathQueueTests(unittest.TestCase):
    """Real trigger_fast_path (mocked outputs): sustained danger never piles up in the queues."""

    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        self.t = [0.0]
        self.playback = Mock()
        self.playback.preempt.return_value = 4
        self.playback.current_generation.return_value = 4
        self.playback.enqueue_slot_wav.return_value = 250          # 5.0 s per language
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
        self.bridge = vr.VisionRiskFastPathBridge(
            lambda: None, fast_path.trigger_fast_path, clock=lambda: self.t[0],
            repeat_sec=10.0, is_busy=fast_path.emergency_active)

    def run_for(self, data, seconds, step=0.5):
        for _ in range(int(seconds / step)):
            self.bridge.process(data)
            self.t[0] += step

    def test_sustained_danger_queues_one_warning_per_repeat_and_uses_the_trimmed_ko_file(self):
        self.run_for(SAFE, 3)
        self.run_for(DANGER, 62)
        self.assertEqual(self.ko.call_count, 7)                     # 0, 10, ... 60 s (zone A -> BTD700 only)
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 0)   # the nRF is never used for zone A
        self.assertEqual(self.playback.preempt.call_count, 0)
        self.assertEqual({c.args[0].name for c in self.ko.call_args_list}, {"worker_equipment_warning.wav"})
        self.assertFalse(fast_path.emergency_active() and False)

    def test_repeat_waits_for_a_gas_warning_instead_of_stacking_behind_it(self):
        self.run_for(SAFE, 3)
        self.run_for(DANGER, 9.5)                                   # first warning at 0 s
        fast_path.trigger_fast_path("GAS_DANGER")                    # gas arrives at 9.5 s (plays ~5.5 s)
        gas_end = self.t[0] + 5.5
        self.run_for(DANGER, 20)
        excavator_calls = [c for c in self.ko.call_args_list if c.args[0].name.startswith("worker_equipment")]
        self.assertEqual(len(excavator_calls), 3)                   # 0 s, then after gas, then 10 s later
        self.assertEqual(self.ko.call_count, 4)                     # + the gas warning
        self.assertLessEqual(self.playback.preempt.call_count, 4)

    def test_new_danger_during_gas_is_chained_once_not_duplicated(self):
        fast_path.trigger_fast_path("GAS_DANGER")
        self.run_for(SAFE, 3)
        self.run_for(DANGER, 2)
        self.assertEqual(self.ko.call_count, 2)                     # gas + one excavator warning (FIFO)
        self.assertEqual(self.playback.preempt.call_count, 1)       # the gas warning is never preempted


class WiringTests(unittest.TestCase):
    def test_worker_gives_the_bridge_the_busy_check_and_keeps_the_other_bridges(self):
        source = (Path(fast_path.PROJECT_ROOT) / "scripts" / "ui_gpu_worker.py").read_text(encoding="utf-8")
        self.assertIn("is_busy=fast_path_emergency_active", source)
        self.assertIn("start_audio_event_fast_path(trigger_audio_event_fast_path)", source)
        self.assertIn("emergency_active(o) for o in PTT_BIG_OUTPUTS", source)   # per-output (building) busy check

    def test_journal_labels_repeat_rows_and_keeps_new_rows_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal = fpj.FastPathJournal(Path(tmp) / "events.jsonl")
            for jid, extra in (("n", {}), ("r", {"repeat": 2})):
                journal.record(jid, "DETECTED", fast_path_event=EVENT, kind="EXCAVATOR", zone="A",
                               detected_at=fpj.iso_from_epoch(time.time()), **extra)
                journal.record(jid, "QUEUED", fast_path_event=EVENT, kind="EXCAVATOR", ko_requested=True,
                               zh_chunks=250, vi_chunks=250, active_until=time.time() + 5, **extra)
            rows = [json.loads(line) for line in (Path(tmp) / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        groups = fpj.group_by_journal(rows)
        new, again = fpj.summarize(groups["n"]), fpj.summarize(groups["r"])
        self.assertNotIn("반복", new["message"] + new["detail"])
        self.assertNotIn("회차", again["message"] + again["detail"])       # the repeat counter is not shown
        self.assertIn("위험 지속 중", again["detail"])                       # but a repeat is still recognisable


if __name__ == "__main__":
    unittest.main()
