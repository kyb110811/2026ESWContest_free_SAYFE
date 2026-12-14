"""Danger occurrence IDs are separate from the reset-controlled latch episode."""
from collections import deque
from threading import RLock
from types import SimpleNamespace
import unittest

from risk import RiskEngine, assess_camera, expanded_excavator_boxes
from state import RuntimeState
from vision_heartbeat import VisionHeartbeatSender


BOXES = expanded_excavator_boxes(
    [{'class_name': 'excavator', 'bbox': [200, 100, 300, 300]}], (640, 480))


def views(danger, seq):
    result = {}
    for cid in ('CAM1', 'CAM2'):
        bbox = [220, 150, 240, 220] if danger else [20, 150, 40, 220]
        ground = {'camera_id': cid, 'frame_seq': seq, 'capture_ns': seq * 1_000_000_000,
                  'valid': True, 'calibration': {'revision': 1, 'calibration_id': cid},
                  'persons': [{'observation_id': f'{cid}:{seq}:0', 'kind': 'person',
                               'bbox': bbox, 'confidence': .9, 'anchor': [230, 220],
                               'xy': [.4, .3], 'eligible': True, 'reliability': 'PROVISIONAL',
                               'reasons': [], 'warnings': []}]}
        assessment = assess_camera(ground, BOXES)
        assessment['persons'][0]['person_id'] = 'person1'
        result[cid] = {'frame_seq': seq, 'capture_ns': ground['capture_ns'],
                       'valid': True, 'state': assessment['state'],
                       'reasons': assessment['reasons'], 'assessment': assessment}
    return result


class DangerEventIdTests(unittest.TestCase):
    def test_safe_then_danger_gets_new_id_before_latch_reset(self):
        engine = RiskEngine(['CAM1', 'CAM2'], confirm_frames=1)
        first, first_events = engine.update(views(True, 1), 1_000_000_000)
        first_id = first['danger_event_id']
        episode_id = first['episode_id']
        self.assertTrue(first_id)
        self.assertNotEqual(first_id, episode_id)
        self.assertEqual(next(e for e in first_events if e['kind'] == 'vision_risk_changed')['event_id'], first_id)

        same, _ = engine.update(views(True, 2), 2_000_000_000)
        self.assertEqual(same['danger_event_id'], first_id)

        safe_views = views(False, 3)
        safe, _ = engine.update(safe_views, 3_000_000_000)
        self.assertEqual(safe['risk'], 'SAFE')
        self.assertIsNone(safe['danger_event_id'])
        self.assertEqual(safe['episode_id'], episode_id)

        second_views = views(True, 4)
        second, second_events = engine.update(second_views, 4_000_000_000)
        self.assertEqual(second['episode_id'], episode_id)
        self.assertNotEqual(second['danger_event_id'], first_id)
        self.assertEqual(next(e for e in second_events if e['kind'] == 'vision_risk_changed')['event_id'],
                         second['danger_event_id'])

        state = RuntimeState.__new__(RuntimeState)
        state.lock = RLock()
        state.risk_engine = engine
        state.audio_events = deque()
        ble_status = {'connected': True, 'heartbeat_status': 'ONLINE', 'online': True}
        state.excavator_ble = SimpleNamespace(snapshot=lambda: ble_status)
        state._risk_views = lambda now: second_views
        sender = VisionHeartbeatSender(SimpleNamespace(snapshot=lambda: {}),
                                       telemetry_provider=state.heartbeat_telemetry)
        vision = sender._payload()['vision']
        heartbeat = vision['final_risk']
        self.assertEqual(vision['excavator_ble'], ble_status)
        self.assertEqual(heartbeat['event_id'], second['danger_event_id'])
        self.assertEqual(heartbeat['episode_id'], episode_id)

        engine.update(views(False, 5), 5_000_000_000)
        state._risk_views = lambda now: views(False, 5)
        self.assertIsNone(sender._payload()['vision']['final_risk']['event_id'])

    def test_ble_keeps_latch_episode_as_its_control_key(self):
        state = RuntimeState.__new__(RuntimeState)
        sent = []
        state.excavator_ble = SimpleNamespace(submit=lambda command, key: sent.append((command, key)))
        state.reset_pending_episode = None
        state.recorder = SimpleNamespace(event=lambda kind, **fields: {'kind': kind, **fields})
        state.lock = RLock()
        state.recent = deque(maxlen=30)
        state.event('vision_risk_changed', risk='DANGER', event_id='danger-2', episode_id='episode-1')
        self.assertEqual(sent, [('DANGER', 'episode-1')])

    def test_only_new_danger_id_notifies_heartbeat_sender(self):
        state = RuntimeState.__new__(RuntimeState)
        state.lock = RLock()
        state.results = {}
        state.frame_observations = {}
        state._risk_views = lambda now: {}
        state.event = lambda kind, **fields: None
        notified = []
        state.heartbeat_danger_notify = lambda: notified.append(True)
        state._last_notified_danger_event_id = None
        decisions = iter(['danger-1', 'danger-1', None, 'danger-2'])
        state.risk_engine = SimpleNamespace(
            tracker=SimpleNamespace(prune=lambda now: None),
            update=lambda views, now: ({'danger_event_id': next(decisions)}, []),
            last_update_ns=None)

        for _ in range(4):
            state.refresh_risk()
        self.assertEqual(notified, [True, True])


if __name__ == '__main__':
    unittest.main()
