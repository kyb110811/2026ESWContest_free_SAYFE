"""Explosion / siren events from vision.audio_events -> Fast Path.  No hardware: fake clock,
localhost TCP sender for the real heartbeat receiver, mocked playback.  Everything here is a
TEST injection, not a real Vision detection."""
import json
import socket
import tempfile
import time
import unittest
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.safety import fast_path
from src.sensors import audio_event_fast_path as aef
from src.watchdog import vision_heartbeat as vh

KST = timezone(timedelta(hours=9))
T0 = datetime(2026, 11, 3, 9, 0, 0, tzinfo=KST).timestamp()


def iso(epoch):
    return datetime.fromtimestamp(epoch, KST).isoformat(timespec="milliseconds")


def snap(now, events, *, status="NORMAL", boot="boot-1", seq=10, sent_ago=0.4, age=0.4, published_ago=0.1):
    return {"watchdog_status": status, "boot_id": boot, "heartbeat_seq": seq,
            "heartbeat_timeout_sec": 3.5, "heartbeat_age_sec": age,
            "last_heartbeat_at": iso(now - sent_ago), "published_at": iso(now - published_ago),
            "audio_events": events}


def ev(event, event_id, occurred_ago=1.0, now=T0, **extra):
    return {"event": event, "event_id": event_id, "occurred_at": iso(now - 0.4 - occurred_ago), **extra}


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.now = [T0]
        self.trigger = Mock(return_value={"event": "x"})
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.seen = Path(self.tmp.name) / "seen.json"
        self.bridge = self.make()

    def make(self, **kw):
        kw.setdefault("seen_path", self.seen)
        return aef.AudioEventFastPathBridge("/unused.json", self.trigger, wall=lambda: self.now[0], **kw)

    def run_snapshot(self, events, bridge=None, **kw):
        return (bridge or self.bridge).evaluate(snap(self.now[0], events, **kw))

    # ---- defaults / mapping --------------------------------------------------
    def test_disabled_by_default_starts_nothing(self):
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop("SAYFE_AUDIO_EVENT_FASTPATH", None)
            self.assertIsNone(aef.start_audio_event_fast_path(self.trigger))
        self.trigger.assert_not_called()

    def test_a_and_b_explosions_use_one_explosion_event(self):
        self.run_snapshot([ev("A_EXPLOSION", "a1"), ev("B_EXPLOSION", "b1")])
        self.assertEqual([c.args[0] for c in self.trigger.call_args_list], ["EXPLOSION_SUSPECTED"] * 2)

    def test_siren_is_off_unless_separately_enabled(self):
        outcome = self.run_snapshot([ev("A_SIREN", "s1"), ev("B_SIREN", "s2")])
        self.trigger.assert_not_called()
        self.assertTrue(all("siren_auto_broadcast_disabled" in item for item in outcome["ignored"]))
        enabled = self.make(siren_enabled=True, seen_path=None)
        enabled.evaluate(snap(self.now[0], [ev("A_SIREN", "s1"), ev("B_SIREN", "s2")]))
        self.assertEqual([c.args[0] for c in self.trigger.call_args_list], ["SITE_SIREN_DETECTED"] * 2)

    def test_event_field_decides_not_label(self):
        self.run_snapshot([ev("A_SIREN", "s1", label="Ambulance (siren)"),
                           ev("OTHER_NOISE", "o1", label="Explosion"),
                           ev("A_EXPLOSION", "e1", label="Siren")])
        self.assertEqual([c.args[0] for c in self.trigger.call_args_list], ["EXPLOSION_SUSPECTED"])

    # ---- duplicates / restart --------------------------------------------------
    def test_sixty_seconds_of_repetition_triggers_once(self):
        for second in range(60):
            self.now[0] = T0 + second
            # the same event keeps being carried; occurred_at stays at T0 - 1.4
            self.bridge.evaluate(snap(self.now[0], [{"event": "A_EXPLOSION", "event_id": "e1",
                                                      "occurred_at": iso(T0 - 1.4)}], seq=10 + second))
        self.assertEqual(self.trigger.call_count, 1)

    def test_same_event_id_on_new_boot_is_a_new_event(self):
        self.run_snapshot([ev("A_EXPLOSION", "7")], boot="boot-1")
        self.run_snapshot([ev("A_EXPLOSION", "7")], boot="boot-1")
        self.run_snapshot([ev("A_EXPLOSION", "7")], boot="boot-2")
        self.assertEqual(self.trigger.call_count, 2)

    def test_worker_restart_does_not_rebroadcast(self):
        self.run_snapshot([ev("A_EXPLOSION", "e1")])
        self.now[0] += 5
        restarted = self.make()                     # new worker, same persisted seen file
        restarted.evaluate(snap(self.now[0], [{"event": "A_EXPLOSION", "event_id": "e1",
                                               "occurred_at": iso(T0 - 1.4)}]))
        self.assertEqual(self.trigger.call_count, 1)

    def test_worker_started_late_ignores_old_repetitions_even_without_seen_file(self):
        fresh = self.make(seen_path=None)
        self.now[0] = T0 + 30
        fresh.evaluate(snap(self.now[0], [{"event": "A_EXPLOSION", "event_id": "e1",
                                           "occurred_at": iso(T0 - 1.4)}]))
        self.trigger.assert_not_called()

    def test_corrupt_seen_file_is_ignored(self):
        self.seen.write_text("{not json")
        self.make().evaluate(snap(self.now[0], [ev("A_EXPLOSION", "e1")]))
        self.assertEqual(self.trigger.call_count, 1)

    # ---- occurred_at ------------------------------------------------------------
    def test_occurred_at_validation(self):
        cases = {
            "stale": {"event": "A_EXPLOSION", "event_id": "1", "occurred_at": iso(T0 - 40)},
            "future": {"event": "A_EXPLOSION", "event_id": "2", "occurred_at": iso(T0 + 60)},
            "missing": {"event": "A_EXPLOSION", "event_id": "3"},
            "garbage": {"event": "A_EXPLOSION", "event_id": "4", "occurred_at": "yesterday"},
            "no id": {"event": "A_EXPLOSION", "occurred_at": iso(T0 - 1)},
            "bool id": {"event": "A_EXPLOSION", "event_id": True, "occurred_at": iso(T0 - 1)},
        }
        for name, item in cases.items():
            with self.subTest(name):
                self.bridge.evaluate(snap(self.now[0], [item]))
        self.trigger.assert_not_called()

    def test_accepted_time_formats(self):
        sent = T0 - 0.4
        items = [
            {"event": "A_EXPLOSION", "event_id": "iso", "occurred_at": iso(sent - 1)},
            {"event": "A_EXPLOSION", "event_id": "ms", "occurred_at": int((sent - 1) * 1000)},
            {"event": "A_EXPLOSION", "event_id": "sec", "occurred_at": sent - 1},
            {"event": "A_EXPLOSION", "event_id": "naive", "occurred_at": datetime.fromtimestamp(sent - 1, KST).replace(tzinfo=None).isoformat()},
        ]
        self.bridge.evaluate(snap(self.now[0], items))
        self.assertEqual(self.trigger.call_count, 4)

    def test_event_age_uses_vision_clock_only(self):
        # The audio Jetson's clock is 2 hours off: still valid, because the age is
        # measured between occurred_at and the carrying heartbeat's sent_at.
        skew = 7200.0
        data = snap(self.now[0], [])
        data["last_heartbeat_at"] = iso(self.now[0] + skew)
        data["audio_events"] = [{"event": "A_EXPLOSION", "event_id": "e1", "occurred_at": iso(self.now[0] + skew - 1)}]
        self.bridge.evaluate(data)
        self.assertEqual(self.trigger.call_count, 1)

    # ---- heartbeat health ------------------------------------------------------------
    def test_untrusted_heartbeats_never_fire(self):
        base = [ev("A_EXPLOSION", "e1")]
        for name, kw in {
            "COMM_LOST": {"status": "COMM_LOST", "age": 4.0},
            "ERROR": {"status": "ERROR"}, "STOPPED": {"status": "STOPPED"},
            "WAITING": {"status": "WAITING_FIRST_HEARTBEAT"},
            "age>timeout": {"age": 3.6},
            "published stale": {"published_ago": 5.0},
        }.items():
            with self.subTest(name):
                self.assertNotEqual(self.run_snapshot(base, **kw)["gate"], "ok")
        self.trigger.assert_not_called()

    def test_camera_or_inference_fault_with_fresh_heartbeat_still_delivers_audio_event(self):
        self.run_snapshot([ev("A_EXPLOSION", "e1")], status="DEVICE_FAULT")
        self.assertEqual(self.trigger.call_count, 1)

    def test_garbage_payloads(self):
        for data in (None, "x", [], {}, {"watchdog_status": "NORMAL"},
                     {**snap(T0, []), "audio_events": "nope"}, {**snap(T0, []), "boot_id": ""}):
            with self.subTest(data=str(data)[:30]):
                self.bridge.evaluate(data)
        self.trigger.assert_not_called()

    # ---- what must NOT trigger -------------------------------------------------------------
    def test_repeating_danger_and_audio_explosions_field_do_not_fire(self):
        for i in range(100):
            data = snap(T0, [], seq=i)
            data.update({"hazard_latched": True, "event": "WORKER_NEAR_MOVING_EXCAVATOR",
                         "audio_explosions": [{"event_id": "x", "occurred_at": iso(T0 - 1)}],
                         "final_risk": {"event": "DANGER"}})
            self.bridge.evaluate(data)
        self.trigger.assert_not_called()

    # ---- failures / known limitation ------------------------------------------------------
    def test_failed_trigger_is_retried_and_then_fires_once(self):
        self.trigger.side_effect = [RuntimeError("queue full"), {"event": "x"}]
        item = {"event": "A_EXPLOSION", "event_id": "e1", "occurred_at": iso(T0 - 1.4)}
        self.bridge.evaluate(snap(self.now[0], [item]))
        self.bridge.evaluate(snap(self.now[0], [item]))                 # inside retry wait
        self.assertEqual(self.trigger.call_count, 1)
        self.now[0] += 1.1
        self.bridge.evaluate(snap(self.now[0], [item]))
        self.bridge.evaluate(snap(self.now[0], [item]))
        self.assertEqual(self.trigger.call_count, 2)

    def test_error_result_without_event_counts_as_failure(self):
        self.trigger.return_value = {"status": "invalid_slot_assignment"}
        self.run_snapshot([ev("A_EXPLOSION", "e1")])
        self.now[0] += 1.1
        self.trigger.return_value = {"event": "x"}
        self.run_snapshot([ev("A_EXPLOSION", "e1")])
        self.assertEqual(self.trigger.call_count, 2)

    def test_KNOWN_LIMITATION_event_carried_by_only_one_heartbeat_can_be_lost(self):
        # vision_status.json holds only the LAST heartbeat.  Vision repeats an event for up to
        # 60 s, so a loss needs a single-shot event AND a bridge that did not read the file
        # between two heartbeats.  This documents (does not fix) that window.
        first = snap(self.now[0], [ev("A_EXPLOSION", "lost")], seq=1)     # only heartbeat carrying it
        second = snap(self.now[0] + 1, [], seq=2)                         # overwrites the file
        missed = self.make(seen_path=None)                                # bridge that skipped seq=1
        missed.evaluate(second)
        self.trigger.assert_not_called()
        self.assertEqual(first["audio_events"][0]["event_id"], "lost")


def write_wav(path, rate):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x10\x00" * (rate // 5))


class FastPathRegistrationTests(unittest.TestCase):
    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        for lang, rate in (("ko", 16000), ("zh", 22050), ("vi", 22050)):
            for name in ("explosion", "siren"):
                write_wav(self.base / lang / f"{name}_{lang}_warning.wav", rate)
        patcher = patch.object(fast_path, "candidate_wav_dir", return_value=self.base)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_candidate_events_resolve_to_candidate_files_only(self):
        paths = fast_path.get_fast_path_wav_map("EXPLOSION_SUSPECTED")
        self.assertEqual(paths["zh"], self.base / "zh/explosion_zh_warning.wav")
        self.assertEqual(fast_path.get_fast_path_wav_map("SITE_SIREN_DETECTED")["vi"],
                         self.base / "vi/siren_vi_warning.wav")
        self.assertNotIn("EXPLOSION_SUSPECTED", fast_path.SUPPORTED_EVENTS)   # assets/fast_path untouched

    def test_missing_candidate_wav_raises_before_any_preemption(self):
        (self.base / "ko/explosion_ko_warning.wav").unlink()
        with self.assertRaises(FileNotFoundError):
            fast_path.get_fast_path_wav_map("EXPLOSION_SUSPECTED")

    def test_existing_events_keep_their_original_files(self):
        self.assertEqual(fast_path.FAST_PATH_WAV_FILES["GAS_DANGER"],
                         {"ko": "gas_ko_warning.wav", "zh": "gas_zh_warning.wav", "vi": "gas_vi_warning.wav"})
        self.assertEqual(fast_path.FAST_PATH_WAV_FILES["WORKER_IN_EQUIPMENT_ZONE"]["zh"], "worker_equipment_warning.wav")
        self.assertEqual(fast_path.get_fast_path_wav_map("GAS_DANGER")["ko"].parent.name, "ko")
        self.assertNotEqual(fast_path.get_fast_path_wav_map("GAS_DANGER")["ko"].parent.parent, self.base)

    def test_bridge_to_real_trigger_fast_path_with_fake_audio(self):
        playback = Mock()
        playback.preempt.return_value = 3
        playback.current_generation.return_value = 3
        playback.enqueue_slot_wav.return_value = 250
        playback.pending_chunks.return_value = {}
        assignment = Mock()
        assignment.slot_for.side_effect = {"zh": FOREIGN_A, "vi": FOREIGN_B}.__getitem__
        ko_request = Mock(return_value=True)
        with patch.object(fast_path, "get_auracast_playback", return_value=playback), \
                patch.object(fast_path, "request_korean_fast_path", ko_request), \
                patch("src.audio.foreign_slots.runtime_assignment", return_value=(assignment, None)), \
                patch("builtins.print"):
            bridge = aef.AudioEventFastPathBridge("/unused.json", fast_path.trigger_fast_path, siren_enabled=True,
                                                  wall=lambda: T0)
            bridge.evaluate(snap(T0, [ev("A_EXPLOSION", "a1"), ev("B_EXPLOSION", "b1")]))   # A and B together
            bridge.evaluate(snap(T0, [ev("A_EXPLOSION", "a1"), ev("B_EXPLOSION", "b1")], seq=11))  # repeats
        self.assertEqual(playback.preempt.call_count, 1)                  # one emergency, not restarted
        self.assertEqual(ko_request.call_count, 1)
        self.assertEqual([c.args[1].name for c in playback.enqueue_slot_wav.call_args_list],
                         ["explosion_zh_warning.wav", "explosion_vi_warning.wav"])
        self.assertEqual(ko_request.call_args.args[0].name, "explosion_zh_warning.wav")   # BTD700 plays Chinese (208 CHINA)


class RealReceiverTests(unittest.TestCase):
    """Real VisionHeartbeatReceiverService over localhost TCP; the sender is a test script."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.status = Path(self.tmp.name) / "vision_status.json"
        self.service = vh.VisionHeartbeatReceiverService(
            bind_host="127.0.0.1", port=0, allowed_peer="127.0.0.1", timeout_sec=0.8, status_path=self.status)
        self.service.start()
        self.addCleanup(self.service.stop)
        self.assertTrue(self.service.ready_event.wait(3))
        self.trigger = Mock(return_value={"event": "x"})
        self.bridge = aef.AudioEventFastPathBridge(self.status, self.trigger,
                                                   seen_path=Path(self.tmp.name) / "seen.json")
        self.seq = 0
        self.boot = "bootA"

    def connect(self):
        return socket.create_connection(("127.0.0.1", self.service.bound_port), timeout=2)

    def frame(self, vision, boot=None):
        self.seq += 1
        now = datetime.now(KST).isoformat(timespec="milliseconds")
        return (json.dumps({"protocol_version": 1, "type": "VISION_HEARTBEAT", "node_id": "TEST_INJECTION",
                            "boot_id": boot or self.boot, "seq": self.seq, "sent_at": now,
                            "health": {"camera_ok": True, "inference_ok": True}, "vision": vision,
                            "control_command": None}, ensure_ascii=False) + "\n").encode("utf-8")

    def settle(self):
        time.sleep(0.25)
        return json.loads(self.status.read_text(encoding="utf-8"))

    def explosion(self, event_id, event="A_EXPLOSION"):
        return {"event": event, "event_id": event_id, "label": "Explosion",
                "occurred_at": datetime.now(KST).isoformat(timespec="milliseconds")}

    def test_split_and_coalesced_json_lines_reach_the_bridge_once(self):
        sock = self.connect()
        data = self.frame({"audio_events": [self.explosion("e1")]}) + self.frame({"audio_events": [self.explosion("e1")]})
        for i in range(0, len(data), 37):                 # arbitrary fragmentation
            sock.sendall(data[i:i + 37])
            time.sleep(0.002)
        published = self.settle()
        self.assertEqual(published["audio_events"][0]["event_id"], "e1")
        self.bridge.evaluate(published)
        self.bridge.evaluate(published)
        self.assertEqual(self.trigger.call_count, 1)
        sock.close()

    def test_tcp_reconnect_same_boot_does_not_repeat_and_new_boot_does(self):
        sock = self.connect(); sock.sendall(self.frame({"audio_events": [self.explosion("e1")]})); self.bridge.evaluate(self.settle()); sock.close()
        sock = self.connect(); sock.sendall(self.frame({"audio_events": [self.explosion("e1")]})); self.bridge.evaluate(self.settle())
        self.assertEqual(self.trigger.call_count, 1)
        sock.sendall(self.frame({"audio_events": [self.explosion("e1")]}, boot="bootB")); self.bridge.evaluate(self.settle())
        self.assertEqual(self.trigger.call_count, 2)       # Vision restarted: new boot_id
        sock.close()

    def test_repeating_danger_heartbeats_do_not_fire(self):
        sock = self.connect()
        for _ in range(6):
            sock.sendall(self.frame({"status": "DANGER", "event": "WORKER_NEAR_MOVING_EXCAVATOR",
                                     "final_risk": {"event": "DANGER"}, "audio_explosions": [self.explosion("z")],
                                     "last_event": {"event": "WORKER_NEAR_MOVING_EXCAVATOR"}}))
            self.bridge.evaluate(self.settle())
        self.trigger.assert_not_called()
        sock.close()

    def test_comm_lost_blocks_events_and_existing_health_state_is_unchanged(self):
        sock = self.connect()
        sock.sendall(self.frame({"audio_events": [self.explosion("late")]}))
        time.sleep(1.4)                                    # > 0.8 s timeout: COMM_LOST, nothing polled yet
        published = self.settle()
        self.assertEqual(published["watchdog_status"], "COMM_LOST")
        self.assertEqual(self.bridge.evaluate(published)["gate"], "heartbeat_state_COMM_LOST")
        self.trigger.assert_not_called()
        sock.close()

    def test_health_fields_are_unchanged_by_the_passthrough(self):
        sock = self.connect()
        sock.sendall(self.frame({"fps": 40.0, "person_detected": True, "audio_events": [self.explosion("e")]}))
        published = self.settle()
        for key in ("watchdog_status", "online", "heartbeat_timeout_sec", "camera_ok", "inference_ok",
                    "manual_reset_required", "control_reenable_allowed", "control_command", "event",
                    "hazard_latched", "fps", "person_detected"):
            self.assertIn(key, published)
        self.assertEqual(published["watchdog_status"], "NORMAL")
        self.assertIs(published["control_reenable_allowed"], False)
        sock.close()

    def test_audio_events_are_bounded_and_object_only(self):
        sock = self.connect()
        sock.sendall(self.frame({"audio_events": [self.explosion(str(i)) for i in range(50)] + ["x", 3, None]}))
        published = self.settle()
        self.assertEqual(len(published["audio_events"]), vh.MAX_AUDIO_EVENTS)
        self.assertTrue(all(isinstance(item, dict) for item in published["audio_events"]))
        sock.close()

    def test_threaded_bridge_picks_up_event_from_file(self):
        bridge = aef.AudioEventFastPathBridge(self.status, self.trigger, seen_path=Path(self.tmp.name) / "seen2.json")
        with patch.object(aef, "POLL_SECONDS", 0.02):
            bridge.start()
            sock = self.connect()
            for _ in range(4):
                sock.sendall(self.frame({"audio_events": [self.explosion("thr")]}))
                time.sleep(0.2)
            bridge.stop()
            sock.close()
        self.assertEqual(self.trigger.call_count, 1)


if __name__ == "__main__":
    unittest.main()
