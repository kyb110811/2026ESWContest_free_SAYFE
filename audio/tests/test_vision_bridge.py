"""Hardware-free regression checks for the read-only SAYFE Vision bridge."""
import json
import unittest
from urllib.error import URLError

from src.ui.vision_bridge import VisionStatusBridge, VisionMJPEGRelay, summarize_vision_status


class FakeClock:
    now = 0.0

    def __call__(self):
        return self.now


class TestReadOnlyVisionMapping(unittest.TestCase):
    def test_fused_site_and_camera_danger_are_distinct(self):
        raw = {
            'site_state': 'SAFE', 'risk': 'DANGER', 'hazard_latched': True,
            'reset_allowed': False, 'running': True, 'observation': 'OBSERVING',
            'cameras': [
                {'id': 'CAM1', 'risk': 'DANGER', 'observation_valid': True, 'inference_fps': 12.5},
                {'id': 'CAM2', 'risk': 'UNKNOWN', 'observation_valid': False, 'inference_fps': 5.2},
            ],
            'persons': [{'person_id': 'person12', 'state': 'SAFE', 'judged': True,
                         'camera_states': {'CAM1': 'DANGER', 'CAM2': 'SAFE'}}],
        }
        result = summarize_vision_status(raw)
        self.assertEqual('SAFE', result['site_state'])
        self.assertEqual('DANGER', result['risk'])
        self.assertTrue(result['hazard_latched'])
        self.assertEqual('DANGER', result['cameras']['CAM1']['risk'])
        self.assertEqual('SAFE', result['persons'][0]['state'])
        self.assertNotIn('control_command', result)

    def test_unknown_not_safe_when_no_judged_person(self):
        result = summarize_vision_status({'site_state': None, 'risk': None, 'cameras': []})
        self.assertEqual('UNKNOWN', result['risk'])
        self.assertEqual('UNKNOWN', result['site_state'])
        self.assertFalse(result['cameras']['CAM1']['observation_valid'])
        self.assertFalse(result['cameras']['CAM2']['observation_valid'])

    def test_fresh_stale_and_failed_poll(self):
        clock = FakeClock()
        readings = [
            {'risk': 'SAFE', 'site_state': 'SAFE', 'cameras': []},
            URLError('offline'),
        ]
        def fetch():
            value = readings.pop(0)
            if isinstance(value, Exception):
                raise value
            return value
        bridge = VisionStatusBridge(fetch=fetch, mono=clock, stale_sec=5)
        self.assertTrue(bridge.poll_once())
        self.assertTrue(bridge.snapshot()['available'])
        clock.now = 1.0
        self.assertFalse(bridge.poll_once())
        self.assertTrue(bridge.snapshot()['available'])  # last success fresh, error transient
        clock.now = 6.0
        stale = bridge.snapshot()
        self.assertFalse(stale['available'])
        self.assertEqual('UNKNOWN', stale['risk'])
        self.assertEqual('SAFE', stale['last_known_risk'])

    def test_status_http_uses_fixed_path_and_bounded_reply(self):
        class FakeResponse:
            def __enter__(self): return self
            def __exit__(self,*a): pass
            def read(self,n): return json.dumps({'risk':'SAFE'}).encode('utf8')
        class FakeOpener:
            def __init__(self): self.calls=[]
            def open(self,req,timeout):
                self.calls.append((req.full_url,timeout)); return FakeResponse()
        from src.ui import vision_bridge
        old = vision_bridge._OPENER
        fake = FakeOpener()
        try:
            vision_bridge._OPENER = fake
            bridge = VisionStatusBridge(host='192.168.100.1',port=5010)
            self.assertEqual('SAFE', bridge._http_fetch()['risk'])
            self.assertEqual('http://192.168.100.1:5010/api/status',fake.calls[0][0])
        finally:
            vision_bridge._OPENER = old

    def test_stream_rejects_bad_camera_id(self):
        relay = VisionMJPEGRelay()
        with self.assertRaises(ValueError):
            next(relay.frames('http://evil.com'))

    def test_shared_relay_extracts_jpeg_and_uses_allowlisted_upstream(self):
        class FakeResponse:
            def __init__(self):
                self.chunks = [b'--frame\r\nContent-Type: image/jpeg\r\n\r\n\xff\xd8a',
                               b'bc\xff\xd9\r\n']
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def read1(self, n):
                return self.chunks.pop(0) if self.chunks else b''
        class FakeOpener:
            def __init__(self): self.urls=[]
            def open(self, req, timeout):
                self.urls.append(req.full_url)
                return FakeResponse()
        opener = FakeOpener()
        relay = VisionMJPEGRelay(opener=opener)
        frames = relay.frames('CAM1')
        result = next(frames)
        self.assertIn(b'\xff\xd8abc\xff\xd9', result)
        self.assertEqual('http://192.168.100.1:5010/video_feed/CAM1', opener.urls[0])
        frames.close()
        relay.stop()


if __name__ == '__main__':
    unittest.main()
