"""Static UI regressions; no Jetson hardware or local networking involved."""
import unittest
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / 'src/ui/safety_web_final.py'

class UiContractTests(unittest.TestCase):
    def test_important_element_bindings(self):
        content = UI.read_text()
        # Demo-screen contract: the Vision camera section / dev-only readouts were removed on purpose;
        # every control that still drives the system must keep its element id.
        for name in ('visionResetButton','visionResetPanel','startButton','micButton','micStatusText',
                     'lang-ko','lang-zh','lang-vi',
                     'langGrid','routeWarn',
                     'mainCard','mainTitle','deviceGrid','recentRows',
                     'fullHistoryButton','historyDialog','historyRows','historyDetail'):
            self.assertIn(f'id="{name}"', content, name)

    def test_on_demand_archive_and_no_direct_control(self):
        content = UI.read_text()
        self.assertIn('@app.get("/api/translation/history")', content)
        self.assertIn('read_translation_archive(LOG_CSV, limit=limit)', content)
        self.assertIn('@app.get("/api/records")', content)
        self.assertIn('"/api/records?"', content)
        self.assertIn('scope', content)
        self.assertIn('VISION_LATCH_ONLY', content)
        self.assertIn('SAYFE_VISION_RESET_PIN', content)
        self.assertIn('상태 확인 불가', content)

    def test_manual_mode_switch_is_gone_from_the_page_but_kept_in_the_backend(self):
        content = UI.read_text()
        # presentation UI: no manual 3-channel / SITE A/B switching, no language drop-down
        for gone in ('threeChannelModeButton', 'siteAbModeButton', 'siteModeLanguage', 'routeModeStatus',
                     'applyBroadcastMode', '기존 3언어 · 3채널</button>', '선택 언어 · SITE A/B</button>', '105동',
                     'planLine', 'planState', '송출 계획 ·', 'renderPlan'):
            self.assertNotIn(gone, content, gone)
        # backend + safety nets are preserved untouched
        self.assertIn('@app.post("/api/auracast/mode")', content)
        self.assertIn("configure_transmitter_names(config, abort_check=_fast_path_active)", content)
        self.assertIn("_fast_path_active()", content)
        self.assertIn("긴급(Fast Path) 방송 진행 중에는 방송 모드를 변경할 수 없습니다", content)
        self.assertIn("save_mode(config)", content)

    def test_removed_developer_texts_and_vision_section_are_gone_from_the_page(self):
        content = UI.read_text()
        for text in ('모두의 안전을, 각자의 언어로', '현장 통합 관제', '현장 안전 모니터링',
                     '실시간 비전 · 다국어 안내 · 장치 상태', '01 <span class="section-number">/</span> 비전 현장 상태',
                     'id="cam1Status"', 'id="cam2Status"', 'cam1Metrics', 'visionHttpDetail',
                     'KOREAN = BTD700', 'BTD700 · CHINESE', 'col-duration', '>DETAIL<', '>DURATION<'):
            self.assertNotIn(text, content, text)
        self.assertIn('SAY<span class="accent">FE</span>', content)
        self.assertIn('다국어 안전방송 시스템', content)

    def test_vision_events_watchdog_and_reset_backends_are_still_wired(self):
        content = UI.read_text()
        for needle in ('vision_http.snapshot()', 'vision_reset', '/api/vision/admin/reset', '"watchdog"',
                       'fast_path_view(', '/api/start', '/api/stop', '/api/mic/start'):
            self.assertIn(needle, content, needle)


    def test_presentation_layout_contract(self):
        content = UI.read_text()
        for needle in ('grid-template-columns: minmax(0, 65fr) minmax(0, 35fr)',     # 65:35 columns
                       'grid-template-rows: auto minmax(min-content, 1fr)',          # header auto; board can fill spare height without shrinking below content
                       'grid-template-rows: minmax(min-content, 1fr) auto',          # board keeps content minimum and an automatic controls row
                       'height: clamp(72px, 7vh, 80px)',                              # fixed-height buttons
                       'grid-template-columns: 1fr 1fr; grid-auto-rows',              # devices: 2 columns
                       '.main-band', '.sentence-area', 'id="statusBanner"', '.status-banner', '--fs-banner: calc(clamp(32px, 6.4vh, 76px) * var(--bs))', 'fitText', 'ResizeObserver',
                       '--fs-title: calc(clamp(38px, 6.8vh, 80px) * var(--bs))', '/api/records/recent?limit=3'):
            self.assertIn(needle, content, needle)
        self.assertNotIn('limit=5', content)
        self.assertNotIn('flex: 1; min-height: 0; display: grid; grid-template-columns: 1fr 1fr; gap: 12px;', content)   # buttons no longer stretch


if __name__ == '__main__': unittest.main()
