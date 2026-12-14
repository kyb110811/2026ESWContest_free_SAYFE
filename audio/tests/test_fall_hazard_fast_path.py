from pathlib import Path
import unittest
from unittest.mock import Mock, call, patch

from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.safety import fast_path


EVENT = "FALL_HAZARD_ZONE_ENTRY"
PLANNED_PATHS = {
    language: fast_path.FAST_PATH_DIR / language / f"{EVENT}.wav"
    for language in ("ko", "zh", "vi")
}


class FallHazardFastPathTests(unittest.TestCase):
    def test_event_selects_planned_paths_without_real_wavs(self):
        # WAV creation is intentionally deferred. Mock only the existence guard
        # to verify the production path calculation without audio I/O.
        with patch.object(Path, "exists", return_value=True):
            self.assertEqual(fast_path.get_fast_path_wav_map(EVENT), PLANNED_PATHS)

        self.assertIn(EVENT, fast_path.SUPPORTED_EVENTS)

    def test_existing_fast_path_mappings_are_unchanged(self):
        self.assertEqual(
            fast_path.FAST_PATH_WAV_FILES["GAS_DANGER"],
            {
                "ko": "gas_ko_warning.wav",
                "zh": "gas_zh_warning.wav",
                "vi": "gas_vi_warning.wav",
            },
        )
        self.assertEqual(
            fast_path.FAST_PATH_WAV_FILES["WORKER_IN_EQUIPMENT_ZONE"],
            {
                "ko": "worker_equipment_warning.wav",
                "zh": "worker_equipment_warning.wav",
                "vi": "worker_equipment_warning.wav",
            },
        )

    def test_trigger_keeps_preemption_with_mocked_audio(self):
        playback = Mock()
        playback.preempt.return_value = 23
        playback.enqueue_slot_wav.side_effect = [2, 3]
        playback.pending_chunks.return_value = {"zh": 2, "vi": 3}

        assignment = Mock()
        assignment.slot_for.side_effect = {
            "zh": FOREIGN_A,
            "vi": FOREIGN_B,
        }.__getitem__

        with (
            patch.object(
                fast_path,
                "get_fast_path_wav_map",
                return_value=PLANNED_PATHS,
            ),
            patch.object(
                fast_path,
                "get_auracast_playback",
                return_value=playback,
            ),
            patch.object(
                fast_path,
                "request_korean_fast_path",
                return_value=True,
            ) as ko_request,
            patch(
                "src.audio.foreign_slots.runtime_assignment",
                return_value=(assignment, None),
            ),
            patch("builtins.print"),
        ):
            result = fast_path.trigger_fast_path(EVENT, zone="B")   # zone event: B = 104동 (nRF BIG 0/1)

        self.assertEqual(
            playback.method_calls[:3],
            [
                call.preempt(),
                call.enqueue_slot_wav(FOREIGN_A, PLANNED_PATHS["zh"]),
                call.enqueue_slot_wav(FOREIGN_B, PLANNED_PATHS["vi"]),
            ],
        )
        ko_request.assert_not_called()                      # zone B never touches the BTD700
        self.assertEqual(result["event"], EVENT)
        self.assertEqual(result["zone"], "B")
        self.assertEqual(result["outputs"], {"BIG0": "PCM_QUEUED", "BIG1": "PCM_QUEUED"})


if __name__ == "__main__":
    unittest.main()
