"""The yellow "비전 통신 복구 · 관리자 수동 확인 필요" banner never appears; the safety data behind it is untouched."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REAL = ROOT / "src/ui/safety_web_final.py"


class NoManualBannerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.src = REAL.read_text(encoding="utf-8")

    def test_banner_element_is_empty_and_hidden_and_js_never_shows_it(self):
        self.assertIn('<div class="vision-manual-alert" id="visionManualAlert" hidden></div>', self.src)
        self.assertIn('$("visionManualAlert").hidden = true;', self.src)
        self.assertNotRegex(self.src, r'visionManualAlert"\)\.hidden = !')
        # the sentence is not part of any rendered markup/string any more (only a source comment mentions it)
        for line in self.src.splitlines():
            if "비전 통신 복구 · 관리자 수동 확인 필요" in line:
                self.assertTrue(line.strip().startswith("//"), line)

    def test_watchdog_flags_reset_backend_and_state_api_are_untouched(self):
        for needle in ('"manual_reset_required": vision.get("manual_reset_required")',
                       '"recovery_pending": vision.get("recovery_pending")',
                       '@app.post("/api/vision/admin/reset")', "reset_vision_latch(",
                       'id="visionResetPanel"', "renderVisionReset(", "submitVisionReset"):
            self.assertIn(needle, self.src, needle)

    def test_recovered_vision_card_uses_current_health_and_preserves_history(self):
        from src.ui import broadcast_view as bv
        vision = {"online": True, "link_status": "NORMAL", "manual_reset_required": True,
                  "recovery_pending": True, "control_reenable_allowed": False}
        dev = bv.vision_device(vision)
        self.assertEqual((dev["label"], dev["tone"]), ("정상", "ok"))
        self.assertEqual(dev["note"], "Heartbeat 수신 중")
        self.assertTrue(vision["manual_reset_required"])
        self.assertTrue(vision["recovery_pending"])
        self.assertFalse(vision["control_reenable_allowed"])
        # A new fault still produces an actionable device warning.
        failed = bv.vision_device({**vision, "online": False, "link_status": "DEVICE_FAULT"})
        self.assertEqual((failed["label"], failed["tone"]), ("장애", "bad"))
        self.assertRegex(self.src, r'\.dev \.note \{')
        self.assertIn('["warn", "bad", "unknown"].includes(d.tone)', self.src)


if __name__ == "__main__":
    unittest.main()
