"""Vision excavator risk -> WORKER_IN_EQUIPMENT_ZONE Fast Path.

MOCK TESTS ONLY: fake Vision samples with a fake clock, a localhost HTTP server standing in for
http://192.168.100.1:5010/api/status, and a mocked playback.  No Vision Jetson, no ESP32, no
control command and no audio device is involved."""
import http.server
import json
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.safety import fast_path
from src.sensors import vision_risk_fast_path as vr


def sample(risk="SAFE", intrusion=False, latched=True, episode="ep-1", **over):
    data = {"running": True, "inference_alive": True, "observation_fault": False, "observation": "OBSERVING",
            "risk": risk, "intrusion_detected": intrusion, "hazard_latched": latched, "episode_id": episode,
            "restriction_required": False, "control_status": "ERROR", "control_connected": False}
    if risk == "DANGER":
        # Building mode is the only mode: a DANGER with no DANGER camera has no zone and (fail-closed)
        # broadcasts nothing, so the generic fixture names CAM1 (= zone A, 208동).
        data["camera_states"] = {"CAM1": "DANGER", "CAM2": "SAFE"}
    data.update(over)
    return data


SAFE, DANGER = sample(), sample("DANGER", True)


class Base(unittest.TestCase):
    def setUp(self):
        self.t = [1000.0]
        self.trigger = Mock(return_value={"event": "x"})
        # repeat_sec=0: these tests cover the rising-edge logic; repeat warnings are tested in
        # test_excavator_fast_response.py
        self.bridge = vr.VisionRiskFastPathBridge(lambda: None, self.trigger, clock=lambda: self.t[0],
                                                  repeat_sec=0.0)

    def feed(self, data, seconds=0.5, repeat=1):
        out = None
        for _ in range(repeat):
            out = self.bridge.process(data)
            self.t[0] += seconds
        return out

    def arm(self):
        self.feed(SAFE, repeat=6)              # 3 s of SAFE > re-arm 2 s
        self.assertTrue(self.bridge.armed)


class DefaultsTests(unittest.TestCase):
    def test_disabled_by_default(self):
        with patch.dict("os.environ", {}, clear=False) as env:
            env.pop("SAYFE_VISION_RISK_FASTPATH", None)
            self.assertIsNone(vr.start_vision_risk_fast_path(Mock()))

    def test_event_is_the_existing_excavator_event_and_has_wavs(self):
        self.assertEqual(vr.FAST_PATH_EVENT, "WORKER_IN_EQUIPMENT_ZONE")
        self.assertIn(vr.FAST_PATH_EVENT, fast_path.FAST_PATH_WAV_FILES)


class TransitionTests(Base):
    def test_safe_to_danger_with_intrusion_fires_once(self):
        self.arm()
        self.assertEqual(self.feed(DANGER), "fired")
        self.trigger.assert_called_once_with("WORKER_IN_EQUIPMENT_ZONE", zone="A")

    def test_danger_held_for_a_minute_fires_once(self):
        self.arm()
        self.feed(DANGER, repeat=120)
        self.assertEqual(self.trigger.call_count, 1)

    def test_hazard_latched_alone_never_fires(self):
        self.arm()
        self.feed(sample("SAFE", False, latched=True), repeat=200)
        self.feed(sample("UNKNOWN", False, latched=True), repeat=20)
        self.trigger.assert_not_called()

    def test_danger_without_intrusion_or_intrusion_without_danger_does_not_fire(self):
        self.arm()
        self.feed(sample("DANGER", False))
        self.feed(sample("SAFE", True))
        self.feed(sample("UNKNOWN", True))
        self.trigger.assert_not_called()

    def test_type_strictness(self):
        self.arm()
        self.feed(sample("DANGER", "true"))
        self.feed(sample("DANGER", 1))
        self.feed(sample("DANGER", None))
        self.trigger.assert_not_called()

    def test_risk_text_is_normalized_but_unknown_values_do_not_fire(self):
        self.arm()
        self.feed(sample("danger ", True, camera_states={"CAM1": "DANGER"}))
        self.assertEqual(self.trigger.call_count, 1)


class StartupAndRepeatTests(Base):
    def test_leftover_danger_at_start_is_not_announced(self):
        self.assertEqual(self.feed(DANGER), "danger_ignored")
        self.feed(DANGER, repeat=50)
        self.trigger.assert_not_called()

    def test_leftover_danger_is_ignored_even_after_it_clears_briefly(self):
        self.feed(DANGER, repeat=4)
        self.feed(SAFE, repeat=2)                  # only 1 s of SAFE: not re-armed yet
        self.feed(DANGER)
        self.trigger.assert_not_called()

    def test_new_danger_after_a_real_safe_period_fires(self):
        self.feed(DANGER, repeat=4)                # leftover
        self.feed(SAFE, repeat=6)
        self.feed(DANGER)
        self.assertEqual(self.trigger.call_count, 1)

    def test_flicker_after_announcement_does_not_repeat(self):
        self.arm()
        self.feed(DANGER)
        for _ in range(10):                        # SAFE/DANGER flicker every poll
            self.feed(SAFE)
            self.feed(DANGER)
        self.assertEqual(self.trigger.call_count, 1)

    def test_second_event_needs_a_real_safe_period_but_no_cooldown(self):
        self.arm()
        self.feed(DANGER)                          # fired at t0
        self.feed(SAFE, repeat=2)                  # 1 s SAFE (< re-arm 2 s): hysteresis, not re-armed
        self.assertFalse(self.bridge.armed)
        self.feed(DANGER)
        self.assertEqual(self.trigger.call_count, 1)
        self.feed(SAFE, repeat=10)                 # 5 s SAFE (> re-arm): a genuine new entry, no 30 s wait
        self.assertTrue(self.bridge.armed)
        self.feed(DANGER)
        self.assertEqual(self.trigger.call_count, 2)

    def test_same_episode_id_does_not_block_a_genuinely_new_danger(self):
        self.arm()
        self.feed(sample("DANGER", True, episode="ep-9"))
        self.feed(SAFE, repeat=70)
        self.feed(sample("DANGER", True, episode="ep-9"))
        self.assertEqual(self.trigger.call_count, 2)   # re-announced: a new rising edge after >= cooldown


class CommunicationTests(Base):
    def test_short_gap_while_armed_keeps_armed_and_still_detects_danger(self):
        self.arm()
        self.feed(None, repeat=6)                  # 3 s without data (< 5 s)
        self.feed(DANGER)
        self.assertEqual(self.trigger.call_count, 1)

    def test_long_gap_then_danger_on_recovery_is_not_announced(self):
        self.arm()
        self.feed(None, repeat=20)                 # 10 s of errors
        self.feed(DANGER)                          # state on recovery: unknown history
        self.feed(DANGER, repeat=10)
        self.trigger.assert_not_called()
        self.assertFalse(self.bridge.armed)

    def test_after_announcement_a_gap_and_recovery_with_danger_does_not_repeat(self):
        self.arm()
        self.feed(DANGER)
        self.feed(None, repeat=30)
        self.feed(DANGER, repeat=10)
        self.assertEqual(self.trigger.call_count, 1)

    def test_recovery_then_safe_then_danger_works_again(self):
        self.arm()
        self.feed(None, repeat=20)
        self.feed(SAFE, repeat=6)
        self.feed(DANGER)
        self.assertEqual(self.trigger.call_count, 1)

    def test_untrustworthy_observations_are_a_gap_not_safe_or_danger(self):
        self.arm()
        for bad in (dict(running=False), dict(inference_alive=False), dict(observation_fault=True),
                    dict(observation="STALE"), dict(intrusion_detected="no")):
            with self.subTest(bad=bad):
                self.assertTrue(self.feed(sample("DANGER", True, **bad)).startswith("gap:"))
        self.trigger.assert_not_called()

    def test_garbage_payloads(self):
        for bad in ("x", 3, [], {}, {"risk": "DANGER"}):
            with self.subTest(bad=str(bad)):
                self.assertTrue(self.feed(bad).startswith("gap:"))
        self.trigger.assert_not_called()


class FailureTests(Base):
    def test_failed_broadcast_is_retried_then_fires_once(self):
        self.trigger.side_effect = [RuntimeError("queue full"), {"event": "x"}]
        self.arm()
        self.assertEqual(self.feed(DANGER, seconds=0.5), "trigger_failed")
        self.assertEqual(self.feed(DANGER, seconds=0.5), "retry_wait")
        self.feed(DANGER, seconds=0.5)
        self.assertEqual(self.trigger.call_count, 2)
        self.feed(DANGER, repeat=20)
        self.assertEqual(self.trigger.call_count, 2)

    def test_error_result_without_event_counts_as_failure(self):
        self.trigger.return_value = {"status": "invalid_slot_assignment"}
        self.arm()
        self.assertEqual(self.feed(DANGER), "trigger_failed")

    def test_gives_up_after_retry_window_and_needs_safe_again(self):
        self.trigger.side_effect = RuntimeError("no wav")
        self.arm()
        self.feed(DANGER, seconds=0.5, repeat=20)
        self.assertFalse(self.bridge.armed)
        calls = self.trigger.call_count
        self.feed(DANGER, repeat=20)
        self.assertEqual(self.trigger.call_count, calls)

    def test_stale_retry_state_does_not_leak_into_next_danger(self):
        self.trigger.side_effect = [RuntimeError("x"), {"event": "x"}]
        self.arm()
        self.feed(DANGER)                          # fails once
        self.feed(SAFE, repeat=40)                 # danger ended during the retry
        self.feed(DANGER)                          # new danger: must be tried, not "gave up"
        self.assertEqual(self.trigger.call_count, 2)


class FastPathIntegrationTests(unittest.TestCase):
    """The bridge feeding the REAL trigger_fast_path with mocked playback."""

    def test_one_emergency_with_the_existing_equipment_wavs(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        playback = Mock()
        playback.preempt.return_value = 4
        playback.current_generation.return_value = 4
        playback.enqueue_slot_wav.return_value = 250
        playback.pending_chunks.return_value = {}
        assignment = Mock()
        assignment.slot_for.side_effect = {"zh": FOREIGN_A, "vi": FOREIGN_B}.__getitem__
        ko_request = Mock(return_value=True)
        t = [0.0]
        with patch.object(fast_path, "get_auracast_playback", return_value=playback), \
                patch.object(fast_path, "request_korean_fast_path", ko_request), \
                patch("src.audio.foreign_slots.runtime_assignment", return_value=(assignment, None)), \
                patch("builtins.print"):
            bridge = vr.VisionRiskFastPathBridge(lambda: None, fast_path.trigger_fast_path, clock=lambda: t[0],
                                                 repeat_sec=0.0)
            for data, n in ((SAFE, 8), (DANGER, 30)):          # SAFE -> DANGER held 15 s
                for _ in range(n):
                    bridge.process(data)
                    t[0] += 0.5
        # Building mode, zone A (CAM1 = 208동): ONLY the BTD700 gets the Chinese warning; the nRF
        # (BIG 0/1) is neither preempted nor queued.
        self.assertEqual(playback.preempt.call_count, 0)
        self.assertEqual(ko_request.call_count, 1)
        self.assertEqual(ko_request.call_args.kwargs.get("language"), "zh")
        self.assertEqual(playback.enqueue_slot_wav.call_count, 0)
        # BTD700 plays the Chinese equipment warning (zh file)
        self.assertEqual(ko_request.call_args.args[0].name, "worker_equipment_warning.wav")
        self.assertEqual(ko_request.call_args.args[0].parent.name, "zh")


class FakeVisionServer:
    """Stands in for http://192.168.100.1:5010 on localhost."""

    def __init__(self, sequence):
        self.sequence = list(sequence)
        self.requests = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.requests.append(("GET", self.path))
                body = json.dumps(outer.sequence[min(len(outer.requests) - 1, len(outer.sequence) - 1)]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                outer.requests.append(("POST", self.path))
                self.send_response(405)
                self.end_headers()

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class RealHttpTests(unittest.TestCase):
    def test_real_fetch_code_only_issues_get_api_status_and_detects_the_transition(self):
        vision = FakeVisionServer([SAFE] * 20 + [DANGER] * 10)      # 1 s of SAFE (> re-arm 0.5 s), then DANGER
        self.addCleanup(vision.close)
        trigger = Mock(return_value={"event": "x"})
        bridge = vr.VisionRiskFastPathBridge(vr.make_http_fetch("127.0.0.1", vision.port, 1.0), trigger,
                                             poll_sec=0.05, rearm_sec=0.5, cooldown_sec=0.0)
        bridge.start()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and trigger.call_count == 0:
            time.sleep(0.05)
        time.sleep(0.4)
        bridge.stop()
        self.assertEqual(trigger.call_count, 1)
        self.assertEqual({r for r in vision.requests}, {("GET", "/api/status")})

    def test_too_short_safe_period_over_real_http_never_arms(self):
        vision = FakeVisionServer([SAFE] * 4 + [DANGER] * 10)         # 0.2 s of SAFE < re-arm 0.5 s
        self.addCleanup(vision.close)
        trigger = Mock(return_value={"event": "x"})
        bridge = vr.VisionRiskFastPathBridge(vr.make_http_fetch("127.0.0.1", vision.port, 1.0), trigger,
                                             poll_sec=0.05, rearm_sec=0.5, cooldown_sec=0.0)
        bridge.start()
        time.sleep(1.2)
        bridge.stop()
        trigger.assert_not_called()

    def test_unreachable_vision_is_a_gap(self):
        fetch = vr.make_http_fetch("127.0.0.1", 9, 0.3)
        with self.assertRaises(Exception):
            fetch()
        bridge = vr.VisionRiskFastPathBridge(fetch, Mock(), poll_sec=0.05)
        bridge.start()
        time.sleep(0.3)
        bridge.stop()
        self.assertFalse(bridge.armed)

    def test_host_validation(self):
        for bad in ("", "a b", "x/../y", "http://evil", "1.2.3.4:80/"):
            with self.subTest(host=bad):
                with self.assertRaises(ValueError):
                    vr.make_http_fetch(bad, 5010)


if __name__ == "__main__":
    unittest.main()
