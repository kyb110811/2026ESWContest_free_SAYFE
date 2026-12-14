"""A new danger wakes the existing TCP heartbeat sender immediately."""
import json
from collections import deque
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from state import RuntimeState
from vision_heartbeat import VisionHeartbeatSender


class FakeConnection:
    def __init__(self):
        self.frames = []
        self.changed = threading.Condition()

    def settimeout(self, timeout):
        pass

    def sendall(self, data):
        with self.changed:
            self.frames.append((time.monotonic(), json.loads(data)))
            self.changed.notify_all()

    def shutdown(self, how):
        pass

    def close(self):
        pass

    def wait_for_frames(self, count, timeout):
        with self.changed:
            return self.changed.wait_for(lambda: len(self.frames) >= count, timeout)


class HeartbeatWakeupTests(unittest.TestCase):
    def test_new_explosion_sends_before_next_periodic_tick(self):
        connection = FakeConnection()
        state = RuntimeState.__new__(RuntimeState)
        state.lock = threading.RLock()
        state.audio_events = deque(maxlen=40)
        state.audio_event_ids = set()
        state.record_audio_explosion = lambda payload: True
        probe = SimpleNamespace(snapshot=lambda: {'camera_ok': True, 'inference_ok': True})
        sender = VisionHeartbeatSender(probe, interval_sec=2.0,
            telemetry_provider=lambda: {'audio_events': [event for event, _ in state.audio_events]})
        state.heartbeat_danger_notify = sender.notify_danger
        payload = {'event_id': 'explosion-1', 'camera_id': 'CAM2', 'zone': 'B',
                   'event': 'B_EXPLOSION', 'label': 'Explosion', 'score': .91,
                   'occurred_at': '2026-11-03T00:00:00+00:00'}
        with patch('vision_heartbeat.socket.create_connection', return_value=connection) as connect:
            try:
                sender.start()
                self.assertTrue(connection.wait_for_frames(1, 1.0))
                notified_at = time.monotonic()
                self.assertTrue(state.record_audio_event(payload))
                self.assertTrue(connection.wait_for_frames(2, 0.5))
                self.assertLess(connection.frames[1][0] - notified_at, 0.5)
                self.assertEqual(connection.frames[1][1]['vision']['audio_events'][0]['event_id'], 'explosion-1')
                self.assertFalse(state.record_audio_event(payload))
                self.assertFalse(connection.wait_for_frames(3, 0.1))
                self.assertEqual(connect.call_count, 1)
            finally:
                self.assertTrue(sender.stop())

    def test_new_danger_sends_before_next_periodic_tick_on_same_connection(self):
        connection = FakeConnection()
        probe = SimpleNamespace(snapshot=lambda: {'camera_ok': True, 'inference_ok': True})
        danger = {'event_id': None}
        sender = VisionHeartbeatSender(probe, interval_sec=2.0,
            telemetry_provider=lambda: {'final_risk': dict(danger)})
        with patch('vision_heartbeat.socket.create_connection', return_value=connection) as connect:
            try:
                sender.start()
                self.assertTrue(connection.wait_for_frames(1, 1.0))
                danger['event_id'] = 'danger-1'
                notified_at = time.monotonic()
                sender.notify_danger()
                self.assertTrue(connection.wait_for_frames(2, 0.5))
                self.assertLess(connection.frames[1][0] - notified_at, 0.5)
                self.assertEqual([frame['seq'] for _, frame in connection.frames[:2]], [1, 2])
                self.assertEqual(connection.frames[1][1]['vision']['final_risk']['event_id'], 'danger-1')
                self.assertEqual(connect.call_count, 1)
            finally:
                self.assertTrue(sender.stop())

    def test_periodic_heartbeat_continues_after_danger_wakeup(self):
        connection = FakeConnection()
        probe = SimpleNamespace(snapshot=lambda: {'camera_ok': True, 'inference_ok': True})
        sender = VisionHeartbeatSender(probe, interval_sec=0.2)
        with patch('vision_heartbeat.socket.create_connection', return_value=connection) as connect:
            try:
                sender.start()
                self.assertTrue(connection.wait_for_frames(1, 1.0))
                sender.notify_danger()
                self.assertTrue(connection.wait_for_frames(2, 0.1))
                self.assertTrue(connection.wait_for_frames(3, 0.5))
                self.assertEqual([frame['seq'] for _, frame in connection.frames[:3]], [1, 2, 3])
                self.assertEqual(connect.call_count, 1)
            finally:
                self.assertTrue(sender.stop())


if __name__ == '__main__':
    unittest.main()
