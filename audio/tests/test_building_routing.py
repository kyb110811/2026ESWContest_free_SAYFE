"""Device-free contract tests for isolated building routing."""
import json
import unittest
from unittest.mock import Mock, patch

from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.safety import fast_path


class BuildingRoutingTests(unittest.TestCase):
    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)   # leave no busy state for other tests
        self.clock = [100.0]
        self.monotonic = patch.object(fast_path, "_monotonic", side_effect=lambda: self.clock[0])
        self.monotonic.start()
        self.addCleanup(self.monotonic.stop)
        self.playback = Mock()
        self.playback.enqueue_slot_wav.side_effect = [50, 60]
        self.playback.pending_slot_chunks.return_value = {FOREIGN_A: 50, FOREIGN_B: 60}
        self.mode = patch.object(fast_path, "building_mode_enabled", return_value=True)
        self.mode.start()
        self.addCleanup(self.mode.stop)
        self.wavs = patch.object(fast_path, "get_fast_path_wav_map", return_value={
            "ko": "/mock/ko.wav", "zh": "/mock/zh.wav", "vi": "/mock/vi.wav",
        })
        self.wavs.start()
        self.addCleanup(self.wavs.stop)
        self.duration = patch.object(fast_path, "_wav_seconds", return_value=2.0)
        self.duration.start()
        self.addCleanup(self.duration.stop)

    def fire(self, zone, event="WORKER_IN_EQUIPMENT_ZONE"):
        return fast_path._trigger_building_fast_path_core(event, zone)

    def test_a_routes_chinese_only_to_btd700(self):
        with patch.object(fast_path, "request_korean_fast_path", return_value=True) as btd, \
             patch.object(fast_path, "get_auracast_playback") as nrf:
            result = self.fire("A")
        btd.assert_called_once()
        self.assertEqual(btd.call_args.kwargs["language"], "zh")
        self.assertEqual(btd.call_args.kwargs["zone"], "A")
        nrf.assert_not_called()
        self.assertEqual(result["output_targets"], ["BTD700"])

    def test_b_routes_only_to_big0_and_big1(self):
        with patch.object(fast_path, "request_korean_fast_path") as btd, \
             patch.object(fast_path, "get_auracast_playback", return_value=self.playback):
            result = self.fire("B")
        btd.assert_not_called()
        self.assertEqual([call.args[0] for call in self.playback.enqueue_slot_wav.call_args_list],
                         [FOREIGN_A, FOREIGN_B])
        self.assertEqual([call.args[1] for call in self.playback.enqueue_slot_wav.call_args_list],
                         ["/mock/zh.wav", "/mock/vi.wav"])
        self.assertEqual(result["output_targets"], ["BIG0", "BIG1"])

    def test_a_and_b_same_time_are_independent(self):
        with patch.object(fast_path, "request_korean_fast_path", return_value=True) as btd, \
             patch.object(fast_path, "get_auracast_playback", return_value=self.playback):
            a = self.fire("A", "SAME_EVENT")
            b = self.fire("B", "SAME_EVENT")
        self.assertEqual(a["output_targets"], ["BTD700"])
        self.assertEqual(b["output_targets"], ["BIG0", "BIG1"])
        btd.assert_called_once()
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 2)

    def test_same_zone_duplicate_suppressed_but_other_zone_not(self):
        with patch.object(fast_path, "request_korean_fast_path", return_value=True) as btd, \
             patch.object(fast_path, "get_auracast_playback", return_value=self.playback):
            first = self.fire("A", "SAME_EVENT")
            duplicate = self.fire("A", "SAME_EVENT")
            other = self.fire("B", "SAME_EVENT")
        self.assertTrue(duplicate["deduplicated"])
        self.assertNotIn("deduplicated", first)
        self.assertNotIn("deduplicated", other)
        btd.assert_called_once()
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 2)

    def test_missing_or_invalid_zone_fails_closed(self):
        for zone in (None, "", "A/B", "C"):
            with self.subTest(zone=zone), \
                 patch.object(fast_path, "request_korean_fast_path") as btd, \
                 patch.object(fast_path, "get_auracast_playback") as nrf:
                result = self.fire(zone)
                self.assertTrue(result["zone_error"])
                self.assertNotIn("event", result)
                btd.assert_not_called()
                nrf.assert_not_called()

    def test_a_does_not_touch_nrf_queue_and_b_does_not_touch_btd(self):
        with patch.object(fast_path, "request_korean_fast_path", return_value=True) as btd, \
             patch.object(fast_path, "get_auracast_playback", return_value=self.playback):
            self.fire("A", "A_ONLY")
            btd_count_after_a = btd.call_count
            nrf_count_after_a = self.playback.enqueue_slot_wav.call_count
            self.fire("B", "B_ONLY")
        self.assertEqual(btd_count_after_a, 1)
        self.assertEqual(nrf_count_after_a, 0)
        self.assertEqual(btd.call_count, 1)
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 2)


class Btd700IpcTests(unittest.TestCase):
    def test_json_chinese_request_uses_existing_pcm_queue(self):
        from src.audio.btd700_ipc import handle_fast_path_request_line

        playback = Mock()
        playback.enqueue_wav.return_value = 12
        payload = json.dumps({"wav_path": "/mock/zh.wav", "language": "zh",
                              "zone": "A", "request_id": "r-1"})
        with patch("src.events.fast_path_timing.record") as record:
            result = handle_fast_path_request_line(payload, playback)
        playback.enqueue_wav.assert_called_once_with(
            unittest.mock.ANY, emergency=True, request_id="r-1", language="zh", zone="A")
        self.assertEqual(result["status"], "queued")
        self.assertEqual(result["language"], "zh")
        stages = [call.args[1] for call in record.call_args_list]
        self.assertEqual(stages, ["BTD700_IPC_RECEIVED", "BTD700_QUEUE_ACCEPTED"])

    def test_legacy_korean_request_and_queue_failure_are_distinguished(self):
        from src.audio.btd700_ipc import handle_fast_path_request_line

        playback = Mock()
        playback.enqueue_wav.return_value = 8
        with patch("src.events.fast_path_timing.record") as record:
            result = handle_fast_path_request_line("/mock/ko.wav", playback)
        self.assertEqual(result["language"], "ko")
        self.assertEqual(playback.enqueue_wav.call_args.kwargs["language"], "ko")
        failing = Mock()
        failing.enqueue_wav.side_effect = OSError("mock pcm pipe failure")
        with patch("src.events.fast_path_timing.record") as record:
            with self.assertRaises(OSError):
                handle_fast_path_request_line('/mock/zh.wav', failing)
        self.assertIn("BTD700_QUEUE_FAILED", [call.args[1] for call in record.call_args_list])


class ExistingModeRegressionTests(unittest.TestCase):
    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)   # leave no busy state for other tests
        self.playback = Mock()
        self.playback.enqueue_slot_wav.return_value = 30
        self.playback.pending_chunks.return_value = 30
        self.playback.current_generation.return_value = 4

    def test_chinese_emergency_uses_priority_queue_contract(self):
        from src.audio.korean_auracast_output import KoreanAuracastPlayback

        playback = object.__new__(KoreanAuracastPlayback)
        from collections import deque
        import queue
        import threading
        playback._queue = queue.Queue(maxsize=10)
        playback._queue.put(b"general")
        playback._emergency = deque()
        playback._emergency_lock = threading.Lock()
        playback._max_emergency_chunks = 10
        playback._last_emergency = None
        playback._first_write_marks = deque()
        playback._emergency_pushed = 0
        playback.preempt = Mock(return_value=1)
        with patch("src.audio.korean_auracast_output.wave.open") as open_wav:
            wave_obj = Mock()
            wave_obj.__enter__ = Mock(return_value=wave_obj)
            wave_obj.__exit__ = Mock(return_value=False)
            wave_obj.getnchannels.return_value = 1
            wave_obj.getsampwidth.return_value = 2
            wave_obj.getframerate.return_value = 48000
            wave_obj.getnframes.return_value = 1
            wave_obj.readframes.return_value = b"\x01\x00"
            open_wav.return_value = wave_obj
            count = playback.enqueue_wav("/mock/zh.wav", emergency=True,
                                         language="zh", zone="A", request_id="r-zh")
        self.assertEqual(count, 1)
        playback.preempt.assert_called_once_with()
        self.assertEqual(playback._queue.qsize(), 1)  # mock preempt did not mutate storage
        self.assertEqual(len(playback._emergency), 1)
        self.assertEqual(playback._first_write_marks[0][5:], ("zh", "A"))


class BuildingStateTests(unittest.TestCase):
    """Per-zone / per-output busy state, partial failure and the A/B-at-once Vision paths."""

    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)   # leave no busy state for other tests
        self.clock = [100.0]
        for target in (
            patch.object(fast_path, "_monotonic", side_effect=lambda: self.clock[0]),
            patch.object(fast_path, "building_mode_enabled", return_value=True),
            patch.object(fast_path, "get_fast_path_wav_map", return_value={
                "ko": "/mock/ko.wav", "zh": "/mock/zh.wav", "vi": "/mock/vi.wav"}),
            patch.object(fast_path, "_wav_seconds", return_value=2.0),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.playback = Mock()
        self.playback.enqueue_slot_wav.return_value = 50       # 50 x 20 ms = 1 s
        self.playback.pending_slot_chunks.return_value = {FOREIGN_A: 50, FOREIGN_B: 50}

    def fire(self, zone, event="WORKER_IN_EQUIPMENT_ZONE", btd=True):
        with patch.object(fast_path, "request_korean_fast_path", return_value=btd) as ipc, \
             patch.object(fast_path, "get_auracast_playback", return_value=self.playback):
            return fast_path._trigger_building_fast_path_core(event, zone), ipc

    def test_a_emergency_does_not_block_b(self):
        self.fire("A")
        self.assertTrue(fast_path.emergency_active("BTD700"))
        self.assertFalse(fast_path.emergency_active("foreign"))
        self.assertFalse(fast_path.emergency_active("BIG0"))
        result, _ = self.fire("B")
        self.assertEqual(result["outputs"], {"BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"})
        self.playback.preempt.assert_called_once_with()

    def test_b_emergency_does_not_block_a_and_does_not_preempt_nrf(self):
        self.fire("B")
        self.playback.preempt.reset_mock()
        result, ipc = self.fire("A")
        ipc.assert_called_once()
        self.assertEqual(result["outputs"], {"BTD700": "IPC_ACCEPTED"})
        self.playback.preempt.assert_not_called()

    def test_b_emergency_marks_foreign_channel_busy_for_general_pcm_until_it_ends(self):
        # ui_gpu_worker discards general ZH/VI speech while emergency_active("foreign").
        self.assertFalse(fast_path.emergency_active("foreign"))
        self.fire("B")
        self.assertTrue(fast_path.emergency_active("foreign"))
        self.assertTrue(fast_path.emergency_active())            # legacy "any emergency"
        self.assertFalse(fast_path.emergency_active("ko"))
        self.clock[0] += 10.0                                    # warning (1 s + margin) is over
        self.assertFalse(fast_path.emergency_active("foreign"))
        self.assertFalse(fast_path.emergency_active())

    def test_second_b_event_queues_behind_first_without_clearing_it(self):
        self.fire("B", "EVENT_1")
        self.playback.preempt.reset_mock()
        self.fire("B", "EVENT_2")
        self.playback.preempt.assert_not_called()               # earlier B PCM is never deleted

    def test_big0_ok_big1_fails_then_only_big1_is_retried(self):
        self.playback.enqueue_slot_wav.side_effect = [50, OSError("BIG1 queue full")]
        first, _ = self.fire("B")
        self.assertEqual(first["outputs"], {"BIG0": "PCM_QUEUED", "BIG1": "FAILED"})
        self.assertEqual(list(first["failed"]), ["BIG1"])
        self.assertEqual(first["queued"], ["zh"])
        self.assertNotIn("deduplicated", first)
        self.playback.enqueue_slot_wav.reset_mock()
        self.playback.enqueue_slot_wav.side_effect = [60]
        self.playback.preempt.reset_mock()
        retry, _ = self.fire("B")
        self.assertEqual(retry["outputs"], {"BIG0": "ALREADY_DELIVERED", "BIG1": "PCM_QUEUED"})
        self.assertEqual(retry["failed"], {})
        self.assertEqual([c.args[0] for c in self.playback.enqueue_slot_wav.call_args_list], [FOREIGN_B])
        self.playback.preempt.assert_not_called()               # BIG0's warning must survive the retry
        again, _ = self.fire("B")
        self.assertTrue(again["deduplicated"])                  # now everything is delivered

    def test_btd700_failure_is_retryable_and_never_touches_nrf(self):
        failed, _ = self.fire("A", btd=False)
        self.assertEqual(failed["outputs"], {"BTD700": "FAILED"})
        self.assertIn("BTD700", failed["failed"])
        self.assertEqual(failed["queued"], [])
        retry, ipc = self.fire("A", btd=True)
        self.assertEqual(retry["outputs"], {"BTD700": "IPC_ACCEPTED"})
        self.playback.enqueue_slot_wav.assert_not_called()

    def test_nrf_unavailable_fails_b_outputs_without_raising(self):
        with patch.object(fast_path, "request_korean_fast_path", return_value=True), \
             patch.object(fast_path, "get_auracast_playback", side_effect=RuntimeError("no nRF")):
            result = fast_path._trigger_building_fast_path_core("WORKER_IN_EQUIPMENT_ZONE", "B")
        self.assertEqual(result["outputs"], {"BIG0": "FAILED", "BIG1": "FAILED"})

    def test_unclear_zone_through_public_entry_point_broadcasts_nothing(self):
        with patch.object(fast_path, "request_korean_fast_path") as ipc, \
             patch.object(fast_path, "get_auracast_playback", return_value=self.playback):
            for zone in (None, "A/B", "", "CAM1"):
                result = fast_path._trigger_fast_path_core("WORKER_IN_EQUIPMENT_ZONE", zone)
                self.assertTrue(result["zone_error"])
        ipc.assert_not_called()
        self.playback.enqueue_slot_wav.assert_not_called()


class VisionBuildingPathTests(unittest.TestCase):
    def setUp(self):
        from src.audio.broadcast_mode import BroadcastMode
        self.triggered = []
        self.fail_zones = set()

        def trigger(event, zone=None):
            self.triggered.append(zone)
            if zone in self.fail_zones:
                raise RuntimeError(f"zone {zone} output down")
            return {"event": event, "zone": zone, "building_mode": True, "failed": {}}

        self.trigger = trigger
        self.mode = BroadcastMode(mode="building", language="ko")

    def risk_bridge(self, cameras):
        from src.sensors import vision_risk_fast_path as vr
        from tests.test_vision_risk_fast_path import sample
        clock = [1000.0]
        bridge = vr.VisionRiskFastPathBridge(lambda: None, self.trigger, clock=lambda: clock[0],
                                             repeat_sec=0.0)
        safe = sample()
        for _ in range(6):
            bridge.process(safe)
            clock[0] += 0.5
        danger = sample("DANGER", True, camera_states={c: "DANGER" for c in cameras})
        return bridge, danger, clock

    def test_cam1_and_cam3_danger_register_both_zones(self):
        from src.sensors import vision_risk_fast_path as vr
        bridge, danger, _ = self.risk_bridge(["CAM1", "CAM3"])
        with patch.object(vr, "load_mode", return_value=(self.mode, True)):
            self.assertEqual(bridge.process(danger), "fired")
        self.assertEqual(sorted(self.triggered), ["A", "B"])

    def test_cam1_cam2_is_zone_a_only_and_cam3_is_zone_b_only(self):
        from src.sensors import vision_risk_fast_path as vr
        for cameras, expected in ((["CAM1", "CAM2"], ["A"]), (["CAM3"], ["B"])):
            self.triggered.clear()
            bridge, danger, _ = self.risk_bridge(cameras)
            with patch.object(vr, "load_mode", return_value=(self.mode, True)):
                bridge.process(danger)
            self.assertEqual(self.triggered, expected)

    def test_failed_zone_does_not_block_the_other_and_is_retried_alone_after_dedup(self):
        from src.sensors import vision_risk_fast_path as vr
        self.fail_zones = {"A"}
        bridge, danger, clock = self.risk_bridge(["CAM1", "CAM3"])
        with patch.object(vr, "load_mode", return_value=(self.mode, True)):
            self.assertEqual(bridge.process(danger), "trigger_failed")
        self.assertEqual(sorted(self.triggered), ["A", "B"])        # B was still attempted
        self.assertTrue(bridge.armed)                                # not treated as delivered

    def test_unknown_camera_is_never_assigned_to_a_zone(self):
        from src.events.fast_path_journal import building_zones_of_cameras, building_zones_from_label
        self.assertEqual(building_zones_of_cameras(["CAM1", "CAM9"]), [])
        self.assertEqual(building_zones_of_cameras([]), [])
        self.assertEqual(building_zones_of_cameras(["CAM1", "CAM3"]), ["A", "B"])
        for label in (None, "", "C", "A/C", "A/A", "AB", 3):
            self.assertEqual(building_zones_from_label(label), [], label)
        self.assertEqual(building_zones_from_label("A/B"), ["A", "B"])
        from src.sensors import vision_risk_fast_path as vr
        bridge, danger, _ = self.risk_bridge(["CAM1", "CAM9"])
        with patch.object(vr, "load_mode", return_value=(self.mode, True)):
            bridge.process(danger)
        self.assertEqual(self.triggered, [])

    def test_vision_event_bridge_splits_a_b_label_and_blocks_unclear_label(self):
        from src.sensors import vision_danger_event_fast_path as vd
        bridge = object.__new__(vd.VisionDangerEventBridge)
        bridge.trigger = self.trigger
        bridge._wall = lambda: 1000.0
        bridge._attempts, bridge._retry_after, bridge._seen = {}, {}, {}
        bridge._remember = lambda *a, **k: None
        with patch.object(vd, "load_mode", return_value=(self.mode, True)):
            self.assertEqual(bridge._announce("b|1", "b", "1", {"zone": "A/B"}, 1000.0), "triggered")
            self.assertEqual(sorted(self.triggered), ["A", "B"])
            self.triggered.clear()
            self.assertEqual(bridge._announce("b|2", "b", "2", {"zone": "X"}, 1000.0), "trigger_failed_retry")
            self.assertEqual(self.triggered, [])
            self.assertEqual(bridge._announce("b|3", "b", "3", {}, 1000.0), "trigger_failed_retry")
            self.assertEqual(self.triggered, [])


class Btd700IpcContractTests(unittest.TestCase):
    def test_parser_accepts_both_formats_and_rejects_bad_requests(self):
        from pathlib import Path
        from src.audio.btd700_ipc import parse_fast_path_request_line as parse
        self.assertIsNone(parse("   \n"))
        legacy = parse("/mock/ko.wav\n")
        self.assertEqual((legacy.wav_path, legacy.language, legacy.zone, legacy.request_id),
                         (Path("/mock/ko.wav"), "ko", "", ""))
        zh = parse('{"wav_path":"/mock/zh.wav","language":"zh","zone":"a","request_id":"r"}')
        self.assertEqual((zh.language, zh.zone, zh.request_id), ("zh", "A", "r"))
        for bad in ('{"wav_path":"/x.wav","language":"vi"}', '{"wav_path":"/x.wav","zone":"C"}',
                    '{"language":"zh"}', '{not json', '{"wav_path":""}', '{"wav_path":5}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse(bad)

    def test_ipc_module_has_no_heavy_dependencies(self):
        import sys
        import src.audio.btd700_ipc  # noqa: F401
        for heavy in ("torch", "sounddevice", "src.stt.vad_engine", "scripts.ui_mic_controller"):
            self.assertNotIn(heavy, sys.modules)

    def test_unsupported_language_never_reaches_playback(self):
        from src.audio.btd700_ipc import handle_fast_path_request_line
        playback = Mock()
        with self.assertRaises(ValueError):
            handle_fast_path_request_line('{"wav_path":"/x.wav","language":"vi","zone":"B"}', playback)
        playback.enqueue_wav.assert_not_called()


class GlobalEmergencyPolicyTests(unittest.TestCase):
    """Final policy: excavator = zone only; explosion and gas = all three outputs."""
    EXC = "WORKER_IN_EQUIPMENT_ZONE"
    ALL = ["BTD700", "BIG0", "BIG1"]

    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        self.clock = [100.0]
        for target in (
            patch.object(fast_path, "_monotonic", side_effect=lambda: self.clock[0]),
            patch.object(fast_path, "building_mode_enabled", return_value=True),
            patch.object(fast_path, "get_fast_path_wav_map", return_value={
                "ko": "/mock/ko.wav", "zh": "/mock/zh.wav", "vi": "/mock/vi.wav"}),
            patch.object(fast_path, "_wav_seconds", return_value=2.0),
        ):
            target.start()
            self.addCleanup(target.stop)
        self.playback = Mock()
        self.playback.enqueue_slot_wav.return_value = 50
        self.playback.pending_slot_chunks.return_value = {FOREIGN_A: 50, FOREIGN_B: 50}

    def fire(self, event, zone=None, btd=True):
        with patch.object(fast_path, "request_korean_fast_path", return_value=btd) as ipc, \
             patch.object(fast_path, "get_auracast_playback", return_value=self.playback):
            return fast_path._trigger_building_fast_path_core(event, zone), ipc

    def assert_all_three(self, result, ipc, zh="/mock/zh.wav", vi="/mock/vi.wav"):
        self.assertEqual(result["output_targets"], self.ALL)
        self.assertEqual(result["outputs"], {"BTD700": "IPC_ACCEPTED", "BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"})
        self.assertEqual(ipc.call_args.kwargs["language"], "zh")
        self.assertEqual([c.args[1] for c in self.playback.enqueue_slot_wav.call_args_list], [zh, vi])

    def test_explosion_is_global_for_zone_a_zone_b_and_no_zone(self):
        for zone in ("A", "B", None, "", "garbage"):
            fast_path._reset_event_state_for_tests()
            self.playback.reset_mock()
            result, ipc = self.fire("EXPLOSION_SUSPECTED", zone)
            with self.subTest(zone=zone):
                self.assert_all_three(result, ipc)

    def test_gas_is_global_for_zone_b_and_no_zone(self):
        for zone in ("B", None, "A"):
            fast_path._reset_event_state_for_tests()
            self.playback.reset_mock()
            result, ipc = self.fire("GAS_DANGER", zone)
            with self.subTest(zone=zone):
                self.assert_all_three(result, ipc)

    def test_event_name_is_normalised_but_other_events_are_never_global(self):
        result, ipc = self.fire(" gas_danger ", None)
        self.assertEqual(result["output_targets"], self.ALL)
        for event in ("SITE_SIREN_DETECTED", self.EXC, "EXPLOSION", "EXPLOSION_SUSPECTED_X", "A_EXPLOSION"):
            self.playback.reset_mock()
            result, ipc = self.fire(event, None)
            with self.subTest(event=event):
                self.assertTrue(result["zone_error"])
                ipc.assert_not_called()
                self.playback.enqueue_slot_wav.assert_not_called()
        result, _ = self.fire(self.EXC, "ALL")        # "ALL" is not a valid zone for a zone event
        self.assertTrue(result["zone_error"])

    def test_excavator_a_and_b_simultaneous_use_all_three_outputs_independently(self):
        a, ipc_a = self.fire(self.EXC, "A")
        b, ipc_b = self.fire(self.EXC, "B")
        self.assertEqual(a["output_targets"], ["BTD700"])
        self.assertEqual(b["output_targets"], ["BIG0", "BIG1"])
        ipc_a.assert_called_once()
        ipc_b.assert_not_called()
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 2)

    def test_explosion_during_a_excavator_btd700_queues_behind_and_nrf_gets_it_at_once(self):
        self.fire(self.EXC, "A")
        result, ipc = self.fire("EXPLOSION_SUSPECTED", "A")
        self.assert_all_three(result, ipc)
        self.playback.preempt.assert_called_once_with()     # nRF idle: general PCM discarded

    def test_gas_during_b_excavator_never_deletes_the_running_warning(self):
        self.fire(self.EXC, "B")
        self.playback.preempt.reset_mock()
        result, ipc = self.fire("GAS_DANGER", None)
        self.assertEqual(result["outputs"]["BTD700"], "IPC_ACCEPTED")
        self.assertEqual(result["outputs"]["BIG0"], "PCM_QUEUED")
        self.playback.preempt.assert_not_called()           # queued behind (FIFO), not deleted

    def test_explosion_and_gas_together_are_both_delivered_in_fifo_order(self):
        first, _ = self.fire("EXPLOSION_SUSPECTED", "A")
        self.playback.preempt.reset_mock()
        second, ipc = self.fire("GAS_DANGER", None)
        self.playback.preempt.assert_not_called()
        self.assertEqual(second["outputs"], {"BTD700": "IPC_ACCEPTED", "BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"})
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 4)

    def test_repeated_explosion_from_a_and_b_is_deduplicated_once(self):
        first, ipc = self.fire("EXPLOSION_SUSPECTED", "A")
        again_b, _ = self.fire("EXPLOSION_SUSPECTED", "B")
        again_none, _ = self.fire("EXPLOSION_SUSPECTED", None)
        self.assertNotIn("deduplicated", first)
        self.assertTrue(again_b["deduplicated"])
        self.assertTrue(again_none["deduplicated"])
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 2)
        self.clock[0] += 30.0                                # window over: a NEW explosion is broadcast
        later, _ = self.fire("EXPLOSION_SUSPECTED", "A")
        self.assertNotIn("deduplicated", later)

    def test_explosion_and_gas_do_not_deduplicate_each_other_or_the_excavator(self):
        self.fire(self.EXC, "A")
        for event in ("EXPLOSION_SUSPECTED", "GAS_DANGER"):
            result, _ = self.fire(event, None)
            self.assertNotIn("deduplicated", result, event)

    def test_global_partial_failure_retries_only_the_failed_output(self):
        self.playback.enqueue_slot_wav.side_effect = [50, OSError("BIG1 full")]
        first, _ = self.fire("GAS_DANGER", None)
        self.assertEqual(first["outputs"], {"BTD700": "IPC_ACCEPTED", "BIG0": "PCM_QUEUED", "BIG1": "FAILED"})
        self.playback.enqueue_slot_wav.reset_mock(side_effect=True)
        self.playback.enqueue_slot_wav.return_value = 50
        retry, ipc = self.fire("GAS_DANGER", None)
        self.assertEqual(retry["outputs"], {"BTD700": "ALREADY_DELIVERED", "BIG0": "ALREADY_DELIVERED", "BIG1": "PCM_QUEUED"})
        ipc.assert_not_called()
        self.assertEqual([c.args[0] for c in self.playback.enqueue_slot_wav.call_args_list], [FOREIGN_B])

    def test_btd700_failure_does_not_stop_the_nrf_outputs_of_a_global_emergency(self):
        result, _ = self.fire("EXPLOSION_SUSPECTED", "B", btd=False)
        self.assertEqual(result["outputs"], {"BTD700": "FAILED", "BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"})
        self.assertEqual(list(result["failed"]), ["BTD700"])

    def test_global_emergency_blocks_general_pcm_on_all_outputs_then_resumes(self):
        self.assertFalse(fast_path.emergency_active())
        self.fire("GAS_DANGER", None)
        self.assertTrue(fast_path.emergency_active("foreign"))       # worker discards general ZH/VI
        self.assertTrue(fast_path.emergency_active("BTD700"))
        self.clock[0] += 60.0
        self.assertFalse(fast_path.emergency_active("foreign"))      # Safe Path may resume
        self.assertFalse(fast_path.emergency_active())

    def test_unclear_zone_excavator_is_refused_with_error_and_no_output(self):
        for zone in (None, "", "C", "A/B"):
            result, ipc = self.fire(self.EXC, zone)
            self.assertTrue(result["zone_error"])
            self.assertIn("error", result)
            ipc.assert_not_called()
        self.playback.enqueue_slot_wav.assert_not_called()


class FinalLayoutConfigTests(unittest.TestCase):
    def test_receiver_names_and_physical_mapping(self):
        from src.audio.broadcast_mode import (
            BTD700_BUILDING_NAME, BUILDING, BroadcastMode,
            configuration_commands, transmitter_names)
        names = transmitter_names(BroadcastMode(mode=BUILDING))
        self.assertEqual([n.rstrip() for n in names], ["104 CHINA", "104 VIETNAM"])
        self.assertEqual(BTD700_BUILDING_NAME, "208 CHINA")
        commands = configuration_commands(names)
        for expected in ('nac broadcast_name "104 CHINA' , 'nac broadcast_name "104 VIETNAM',
                         'nac adv_name "104 CHINA" 0', 'nac adv_name "104 VIETNAM" 1',
                         'nac program_info "104 CHINA" 0 0', 'nac program_info "104 VIETNAM" 1 0'):
            self.assertTrue(any(c.startswith(expected) for c in commands), expected)
        self.assertFalse(any("208" in c for c in commands))          # BTD700's name is not an nRF command
        # the removed three-channel / site A-B modes can no longer be selected
        with self.assertRaises(ValueError):
            BroadcastMode(mode="three_channel").validate()
        with self.assertRaises(ValueError):
            BroadcastMode(mode="site_ab", language="zh").validate()

    def test_output_mapping_and_slots(self):
        self.assertEqual(fast_path.BUILDING_ROUTE_TABLE["A"], (("BTD700", "zh"),))
        self.assertEqual(fast_path.BUILDING_ROUTE_TABLE["B"], (("BIG0", "zh"), ("BIG1", "vi")))
        self.assertEqual(fast_path.GLOBAL_EMERGENCY_EVENTS, frozenset({"EXPLOSION_SUSPECTED", "GAS_DANGER"}))
        from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B   # LEFT/RIGHT mapping untouched
        self.assertEqual((FOREIGN_A, FOREIGN_B), ("FOREIGN_A", "FOREIGN_B"))

    def test_site_plan_uses_final_buildings(self):
        import json
        from pathlib import Path
        plan = json.loads((Path(fast_path.PROJECT_ROOT) / "src/ui/site_locations.json").read_text(encoding="utf-8"))
        self.assertEqual((plan["A"]["building"], plan["B"]["building"]), ("208동", "104동"))
        self.assertEqual(plan["event_sites"]["GAS"], "B")

    def test_camera_zone_table_is_the_observed_one(self):
        from src.events.fast_path_journal import ZONE_OF_CAMERA
        self.assertEqual(ZONE_OF_CAMERA, {"CAM1": "A", "CAM2": "A", "CAM3": "B"})


class VisionPayloadCompatibilityTests(unittest.TestCase):
    """Payload shapes copied from the recorded runtime log (~/output/final_ui/events.jsonl)."""

    def setUp(self):
        from src.audio.broadcast_mode import BroadcastMode
        self.mode = BroadcastMode(mode="building", language="ko")
        self.calls = []

    def trigger(self, event, zone=None):
        self.calls.append((event, zone))
        return {"event": event, "failed": {}}

    def heartbeat_bridge(self):
        from src.sensors.audio_event_fast_path import AudioEventFastPathBridge
        return AudioEventFastPathBridge("/nonexistent", self.trigger, wall=lambda: 1_000.0)

    def item(self, name, zone=None, camera=None, eid="e1"):
        data = {"event": name, "event_id": eid, "occurred_at": "2026-11-04T13:45:25.182+09:00",
                "score": 0.49}
        if zone is not None:
            data["zone"] = zone
        if camera is not None:
            data["camera_id"] = camera
        return data

    def run_item(self, item):
        from datetime import datetime, timezone, timedelta
        from src.sensors import audio_event_fast_path as ae
        bridge = self.heartbeat_bridge()
        sent = datetime(2026, 11, 4, 13, 45, 26, tzinfo=timezone(timedelta(hours=9))).timestamp()
        bridge._wall = lambda: sent
        tz = timezone(timedelta(hours=9))
        with patch.object(ae, "load_mode", return_value=(self.mode, True)):
            return bridge._handle_item(item, "boot", sent, tz, sent)

    def test_recorded_explosion_payloads_are_global_whatever_the_zone(self):
        for name, zone, camera in (("A_EXPLOSION", "A", "CAM2"), ("A_EXPLOSION", "A", "CAM1"),
                                   ("B_EXPLOSION", "B", "CAM3"), ("B_EXPLOSION", None, None),
                                   ("A_EXPLOSION", "B", "CAM2")):      # contradictory: still global
            self.calls.clear()
            with self.subTest(name=name, zone=zone, camera=camera):
                verdict = self.run_item(self.item(name, zone, camera, eid=f"{name}{zone}{camera}"))
                self.assertTrue(verdict.startswith("triggered"), verdict)
                self.assertEqual(self.calls, [("EXPLOSION_SUSPECTED", None)])

    def test_unknown_event_names_are_never_classified_as_explosion(self):
        for name in ("C_EXPLOSION", "EXPLOSION", "A_EXPLOSION_TEST", "a_explosion", None, 5):
            self.calls.clear()
            verdict = self.run_item(self.item(name))
            self.assertEqual(self.calls, [], name)
            self.assertTrue(verdict.startswith("unknown_event"), verdict)

    def test_recorded_excavator_camera_lists_map_to_zone_a(self):
        from src.events.fast_path_journal import building_zones_of_cameras
        for cameras in (["CAM1"], ["CAM2"], ["CAM1", "CAM2"]):
            self.assertEqual(building_zones_of_cameras(cameras), ["A"])
        self.assertEqual(building_zones_of_cameras(["CAM3"]), ["B"])


if __name__ == "__main__":
    unittest.main()
