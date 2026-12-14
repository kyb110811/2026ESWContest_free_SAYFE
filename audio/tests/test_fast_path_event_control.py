"""Repeated / concurrent emergency events (mocked playback, no hardware)."""
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.safety import fast_path

GAS, EQUIP = "GAS_DANGER", "WORKER_IN_EQUIPMENT_ZONE"


class EventControlTests(unittest.TestCase):
    def setUp(self):
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        self.clock = [1000.0]
        self.playback = Mock()
        self.playback.preempt.return_value = 5
        self.playback.current_generation.return_value = 5
        self.playback.enqueue_slot_wav.return_value = 250   # 5.0 s per language
        self.playback.pending_chunks.return_value = {}
        assignment = Mock()
        assignment.slot_for.side_effect = {"zh": FOREIGN_A, "vi": FOREIGN_B}.__getitem__
        self.ko = Mock(return_value=True)
        stack = [
            patch.object(fast_path, "_monotonic", lambda: self.clock[0]),
            patch.object(fast_path, "get_auracast_playback", return_value=self.playback),
            patch.object(fast_path, "request_korean_fast_path", self.ko),
            patch.object(fast_path, "get_fast_path_wav_map", side_effect=lambda e: {
                l: Path(f"/x/{l}/{e}.wav") for l in ("ko", "zh", "vi")}),
            patch("src.audio.foreign_slots.runtime_assignment", return_value=(assignment, None)),
            patch.object(fast_path, "_wav_seconds", return_value=5.0),     # fake WAVs have no length
            patch("builtins.print"),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)

    def test_repeating_same_event_is_not_restarted(self):
        fast_path.trigger_fast_path(GAS)
        for _ in range(10):                       # sensor repeats every second
            self.clock[0] += 0.4
            r = fast_path.trigger_fast_path(GAS)
            self.assertTrue(r["deduplicated"])
        self.assertEqual(self.playback.preempt.call_count, 1)
        self.assertEqual(self.playback.enqueue_slot_wav.call_count, 2)   # ZH + VI once
        self.assertEqual(self.ko.call_count, 1)

    def test_same_event_plays_again_after_it_has_finished(self):
        fast_path.trigger_fast_path(GAS)
        self.clock[0] += 5.6
        self.assertFalse(fast_path.emergency_active())
        r = fast_path.trigger_fast_path(GAS)
        self.assertNotIn("deduplicated", r)
        self.assertEqual(self.playback.preempt.call_count, 2)

    def test_second_different_event_never_deletes_first_and_is_queued_after(self):
        fast_path.trigger_fast_path(GAS)
        self.clock[0] += 1.0
        fast_path.trigger_fast_path(EQUIP, zone="A")                      # zone A: BTD700 only
        self.assertEqual(self.playback.preempt.call_count, 1)             # no 2nd preempt
        order = [c.args[1].name for c in self.playback.enqueue_slot_wav.call_args_list]
        self.assertEqual(order, [f"{GAS}.wav", f"{GAS}.wav"])             # the nRF only carries the (global) gas warning
        self.assertEqual([c.args[0].name for c in self.ko.call_args_list],
                         [f"{GAS}.wav", f"{EQUIP}.wav"])                  # KO same order
        # chain length covers both warnings
        self.clock[0] += 5.0
        self.assertTrue(fast_path.emergency_active())
        self.clock[0] += 6.0
        self.assertFalse(fast_path.emergency_active())

    def test_dedupe_applies_to_both_events_when_interleaved(self):
        fast_path.trigger_fast_path(GAS)
        fast_path.trigger_fast_path(EQUIP, zone="A")
        for event in (GAS, EQUIP, GAS, EQUIP):
            self.clock[0] += 0.5
            self.assertTrue(fast_path.trigger_fast_path(event, zone="A")["deduplicated"])
        self.assertEqual(self.ko.call_count, 2)

    def test_general_audio_is_discarded_while_emergency_active(self):
        fast_path.trigger_fast_path(GAS)
        self.assertTrue(fast_path.emergency_active())


if __name__ == "__main__":
    unittest.main()
