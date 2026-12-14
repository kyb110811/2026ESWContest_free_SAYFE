"""Model-free Phase 4A routing harness safety contracts."""

import ast
from pathlib import Path
import unittest

from src.audio.auracast_output import NRF_DEVICE
from src.audio.foreign_slots import DEFAULT_FOREIGN_SLOTS, FOREIGN_A, FOREIGN_B, SLOT_OUTPUTS
from src.translation.language_support import get_language_capabilities


ROOT = Path(__file__).resolve().parents[1]
BACKUP = ROOT / "backup/ru_th_nrf_test_before_20261001_161958"
HARNESS = ROOT / "scripts/test_ru_th_nrf_routing.py"
PHASE4B_HARNESS = ROOT / "scripts/test_nrf_continuous_silence.py"


class RuThNrfRoutingContracts(unittest.TestCase):
    def test_stable_alsa_device_is_preserved(self):
        self.assertEqual(NRF_DEVICE, "plughw:CARD=Audio,DEV=0")

    def test_physical_slot_mapping_is_preserved(self):
        self.assertEqual(SLOT_OUTPUTS[FOREIGN_A], "LEFT")
        self.assertEqual(SLOT_OUTPUTS[FOREIGN_B], "RIGHT")

    def test_default_assignment_is_preserved(self):
        self.assertEqual(DEFAULT_FOREIGN_SLOTS.as_dict(), {FOREIGN_A: "zh", FOREIGN_B: "vi"})

    def test_ru_th_remain_broadcast_disabled(self):
        for language in ("ru", "th"):
            capability = get_language_capabilities(language)
            self.assertTrue(capability["translation_supported"])
            self.assertTrue(capability["tts_supported"])
            self.assertFalse(capability["broadcast_supported"])

    def test_active_audio_and_capability_sources_are_unchanged(self):
        for relative in (
            "src/audio/foreign_slots.py",
            "src/audio/korean_auracast_output.py",
            "src/translation/language_support.py",
        ):
            self.assertEqual((ROOT / relative).read_bytes(), (BACKUP / relative).read_bytes())

    def test_existing_piper_paths_are_unchanged(self):
        for relative in (
            "src/tts/piper_wav.py",
            "src/tts/piper_th_wav.py",
            "src/tts/thai_persistent.py",
            "src/tts/thai_persistent_worker.py",
        ):
            self.assertEqual((ROOT / relative).read_bytes(), (BACKUP / relative).read_bytes())

    def test_harness_uses_slot_api_and_existing_queue(self):
        source = HARNESS.read_text()
        self.assertIn("AuracastPlaybackQueue", source)
        self.assertIn("enqueue_slot_wav", source)
        self.assertIn("wav_to_pcm_chunks", source)

    def test_harness_does_not_reconfigure_device_or_capability(self):
        source = HARNESS.read_text()
        for forbidden in (
            "setup_auracast_zh_vi", "nac ", "serial.Serial", "BROADCAST_DISABLED_LANGUAGES =",
            "ForeignSlotAssignment(\"ru\"", "SAYFE_FOREIGN_A", "SAYFE_FOREIGN_B",
        ):
            self.assertNotIn(forbidden, source)

    def test_harness_has_no_firmware_or_fast_path_action(self):
        source = HARNESS.read_text().lower()
        for forbidden in ("west build", "west flash", "nrfjprog", "fast_path.py", "verified_site"):
            self.assertNotIn(forbidden, source)

    def test_harness_test_matrix_is_exact(self):
        tree = ast.parse(HARNESS.read_text())
        assignment = next(node for node in tree.body if isinstance(node, ast.Assign)
                          and any(isinstance(target, ast.Name) and target.id == "TESTS"
                                  for target in node.targets))
        text = ast.unparse(assignment.value)
        self.assertIn("'ru'", text)
        self.assertIn("'vi'", text)
        self.assertIn("'zh'", text)
        self.assertIn("'th'", text)

    def test_phase4b_harness_preserves_device_and_uses_existing_pipeline(self):
        source = PHASE4B_HARNESS.read_text()
        self.assertIn("AuracastPlaybackQueue", source)
        self.assertIn("NRF_DEVICE", source)
        self.assertIn("enqueue_slot_wav", source)
        self.assertNotIn("setup_auracast_zh_vi", source)
        self.assertNotIn("broadcast_supported=True", source)

    def test_phase4b_harness_has_no_firmware_or_safety_path_action(self):
        source = PHASE4B_HARNESS.read_text().lower()
        for forbidden in ("west build", "west flash", "nrfjprog", "fast_path.py",
                          "verified_site", "serial.serial"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
