"""Development-only path checks. Run through RUN_ISOLATED.sh."""

import os
from pathlib import Path
import unittest
from unittest.mock import patch

from src import runtime_paths


class DevelopmentPathTests(unittest.TestCase):
    def test_project_and_writable_paths_are_isolated(self):
        self.assertEqual(runtime_paths.PROJECT_ROOT, Path("/work/source"))
        self.assertEqual(runtime_paths.OUTPUT_ROOT, Path("/work/scratch/output"))
        self.assertEqual(runtime_paths.CACHE_ROOT, Path("/work/scratch/cache"))
        self.assertFalse(runtime_paths.hardware_enabled())
        self.assertFalse(Path("/home/user/construction_safety").exists())
        self.assertFalse(Path("/dev/snd").exists())

    def test_output_override_outside_workspace_is_rejected(self):
        with patch.dict(os.environ, {"SAYFE_OUTPUT_ROOT": "/home/user/construction_safety/output"}):
            with self.assertRaises(RuntimeError):
                runtime_paths._workspace_path("SAYFE_OUTPUT_ROOT", "output")

    def test_service_defaults_use_development_paths_and_port(self):
        from src.stt import whisper_engine
        from src.sensors import esp32_ble_receiver
        from src.watchdog import vision_heartbeat

        self.assertEqual(whisper_engine.WHISPER_PORT, 18080)
        self.assertEqual(whisper_engine.WHISPER_MODEL,
                         Path("/work/source/models/ggml-small.bin"))
        self.assertEqual(esp32_ble_receiver.DEFAULT_STATUS_PATH,
                         Path("/work/scratch/output/final_ui/gas_status.json"))
        self.assertEqual(vision_heartbeat.DEFAULT_STATUS_PATH,
                         Path("/work/scratch/output/final_ui/vision_status.json"))

    def test_source_is_read_only(self):
        probe = runtime_paths.PROJECT_ROOT / ".isolation_write_probe"
        with self.assertRaises(OSError):
            probe.write_text("unexpected write")
        self.assertFalse(probe.exists())


if __name__ == "__main__":
    unittest.main()
