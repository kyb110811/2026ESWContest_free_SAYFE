import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from AudioDetection.zone_web import make_app, vision_summary


class ExpandedResetTests(unittest.TestCase):
    def setUp(self):
        self.vision = SimpleNamespace(reset_hazard=Mock(return_value={'admin_reset_status': 'WRITE_PENDING'}))
        self.audio = SimpleNamespace()
        self.camera3 = SimpleNamespace()

    def test_5014_has_reset_controls_and_uses_existing_safety_gate(self):
        client = make_app(self.audio, self.vision, self.camera3, expanded=True).test_client()
        html = client.get('/').get_data(as_text=True)
        self.assertIn('id="reset-confirm"', html)
        self.assertIn('id="reset-button"', html)
        self.assertEqual(client.post('/api/admin/reset', json={}).status_code, 400)
        body = {'episode_id': 'episode-1', 'confirm_all_workers_safe': True}
        self.assertEqual(client.post('/api/admin/reset', json=body).status_code, 200)
        self.vision.reset_hazard.assert_called_once_with('episode-1', True)
        self.vision.reset_hazard.side_effect = ValueError('안전 조건 미충족')
        self.assertEqual(client.post('/api/admin/reset', json=body).status_code, 409)

    def test_5012_has_no_reset_endpoint(self):
        client = make_app(self.audio, self.vision, self.camera3).test_client()
        self.assertEqual(client.post('/api/admin/reset', json={}).status_code, 404)

    def test_status_exposes_current_reset_conditions(self):
        self.vision.snapshot = lambda: {
            'running': True, 'inference_alive': True, 'pipeline_error': None,
            'risk': 'SAFE', 'site_state': 'SAFE', 'hazard_latched': True,
            'episode_id': 'episode-1', 'reset_allowed': True,
            'reset_block_reason': None, 'admin_reset_status': None, 'cameras': [],
        }
        summary = vision_summary(self.vision)
        self.assertEqual(summary['episode_id'], 'episode-1')
        self.assertTrue(summary['reset_allowed'])


if __name__ == '__main__':
    unittest.main()
