import tempfile
from collections import deque
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
import unittest

from AudioDetection.vision_bridge import audio_event_payload
from state import RuntimeState
from zone_settings import ZoneSettings


class EventZoneTests(unittest.TestCase):
    def test_settings_persist_and_reject_partial_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'zones.json'
            settings = ZoneSettings(path)
            selected = {'excavator': 'B', 'CAM1': 'B', 'CAM2': 'A', 'CAM3': 'A'}
            self.assertEqual(settings.update(selected), selected)
            self.assertEqual(ZoneSettings(path).snapshot(), selected)
            with self.assertRaises(ValueError):
                settings.update({'CAM1': 'B'})
            self.assertEqual(ZoneSettings(path).snapshot(), selected)

    def test_excavator_zone_stays_with_danger_id(self):
        with tempfile.TemporaryDirectory() as directory:
            state = RuntimeState.__new__(RuntimeState)
            state.zone_settings = ZoneSettings(Path(directory) / 'zones.json')
            state._danger_zone_event_id = None
            state._danger_zone = None
            state._capture_danger_zone('danger-1')
            self.assertEqual(state._danger_zone, 'A')
            state.zone_settings.update({'excavator': 'B', 'CAM1': 'A', 'CAM2': 'A', 'CAM3': 'B'})
            state._capture_danger_zone('danger-1')
            self.assertEqual(state._danger_zone, 'A')
            state._capture_danger_zone('danger-2')
            self.assertEqual(state._danger_zone, 'B')

    def test_audio_event_uses_zone_at_onset(self):
        event = {'kind': 'audio_danger_started', 'event_id': 'sound-1',
                 'camera_id': 'CAM2', 'zone': 'B', 'label': 'Explosion',
                 'score': .91, 'time': '2026-11-03T00:00:00+00:00'}
        self.assertEqual(audio_event_payload(event)['event'], 'B_EXPLOSION')
        self.assertEqual(audio_event_payload(event)['zone'], 'B')

    def test_heartbeat_contains_both_selected_zones(self):
        with tempfile.TemporaryDirectory() as directory:
            state = RuntimeState.__new__(RuntimeState)
            state.lock = RLock()
            state.zone_settings = ZoneSettings(Path(directory) / 'zones.json')
            state.zone_settings.update({'excavator': 'B', 'CAM1': 'A', 'CAM2': 'B', 'CAM3': 'A'})
            state._danger_zone_event_id = None
            state._danger_zone = None
            state.risk_engine = SimpleNamespace(project=lambda views, now: {
                'risk': 'DANGER', 'site_state': 'DANGER', 'hazard_latched': True,
                'episode_id': 'episode-1', 'reasons': [], 'danger_event_id': 'danger-1'})
            state._risk_views = lambda now: {}
            payload = audio_event_payload({'kind': 'audio_danger_started', 'event_id': 'sound-1',
                'camera_id': 'CAM2', 'zone': 'B', 'label': 'Explosion', 'score': .91,
                'time': '2026-11-03T00:00:00+00:00'})
            import time
            state.audio_events = deque([(payload, time.monotonic_ns())])
            telemetry = state.heartbeat_telemetry()
            self.assertEqual(telemetry['final_risk']['zone'], 'B')
            self.assertEqual(telemetry['audio_events'][0]['event'], 'B_EXPLOSION')


if __name__ == '__main__':
    unittest.main()
