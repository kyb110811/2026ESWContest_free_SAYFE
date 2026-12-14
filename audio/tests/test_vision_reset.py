import io
import json
import unittest
from urllib.error import HTTPError, URLError
from src.ui.vision_reset import reset_vision_latch

PIN = 'test-admin-pin-0000'
EPISODE = 'e' * 32


def status(**kw):
    d = dict(episode_id=EPISODE, hazard_latched=True,
             reset_allowed=True, site_state='SAFE', observation='OBSERVING',
             observation_fault=False, inference_alive=True, running=True,
             cameras=[{'id': 'CAM1', 'observation_valid': True},
                      {'id': 'CAM2', 'observation_valid': True}])
    d.update(kw)
    return d


class JsonResponse:
    def __init__(self, data):
        self.data = json.dumps(data).encode()
    def __enter__(self): return self
    def __exit__(self, *_): pass
    def read(self, n): return self.data[:n]


class FakeOpener:
    def __init__(self, get=None, post=None):
        self.get = status() if get is None else get
        self.post = {'hazard_latched': False, 'site_state': 'SAFE'} if post is None else post
        self.calls = []
    def open(self, request, timeout=0):
        self.calls.append((request.get_method(), request.full_url, request.data, timeout))
        return JsonResponse(self.get if request.get_method() == 'GET' else self.post)


def run(opener, **opts):
    kw = dict(host='192.168.100.1', port=5010, pin=PIN,
              expected_pin=PIN, episode_id=EPISODE, confirmed=True, opener=opener)
    kw.update(opts)
    return reset_vision_latch(**kw)


class VisionResetSafetyTests(unittest.TestCase):
    def test_happy_path_checks_and_forwards_only_allowlisted_api(self):
        fake = FakeOpener()
        code, result = run(fake)
        self.assertEqual(code, 200)
        self.assertTrue(result['ok'])
        self.assertFalse(result['hardware_control_reset'])
        self.assertFalse(result['watchdog_reset'])
        self.assertEqual([x[0] for x in fake.calls], ['GET', 'POST'])
        self.assertEqual([x[1].split('5010')[-1] for x in fake.calls],
                         ['/api/status', '/api/admin/reset'])
        sent = json.loads(fake.calls[1][2])
        self.assertEqual(sent, {'episode_id': EPISODE, 'confirm_all_workers_safe': True})
        self.assertNotIn(PIN, str(sent))

    def test_wrong_pin_never_connects(self):
        fake = FakeOpener()
        code, _ = run(fake, pin='badpin')
        self.assertEqual(code, 403)
        self.assertEqual(fake.calls, [])

    def test_missing_pin_disables_reset(self):
        fake = FakeOpener()
        code, _ = run(fake, expected_pin='')
        self.assertEqual(code, 503)
        self.assertEqual(fake.calls, [])

    def test_unconfirmed_never_connects(self):
        fake = FakeOpener()
        code, _ = run(fake, confirmed=False)
        self.assertEqual(code, 400)
        self.assertEqual(fake.calls, [])

    def test_all_uncertainties_block_post(self):
        for changes in (
            {'episode_id': 'new-event'}, {'hazard_latched': False},
            {'reset_allowed': False}, {'site_state': 'DANGER'},
            {'site_state': 'UNKNOWN'}, {'observation': 'DEGRADED'},
            {'observation_fault': True}, {'inference_alive': False},
            {'running': False},
            {'cameras': [{'id': 'CAM1', 'observation_valid': True},
                         {'id': 'CAM2', 'observation_valid': False}]},
            {'cameras': []},
        ):
            with self.subTest(changes=changes):
                fake = FakeOpener(get=status(**changes))
                code, result = run(fake)
                self.assertEqual(code, 409)
                self.assertEqual([m for m,*_ in fake.calls], ['GET'])

    def test_remote_refusal_propagates_reject(self):
        class Reject(FakeOpener):
            def open(self, request, timeout=0):
                if request.get_method() == 'POST':
                    raise HTTPError(request.full_url, 409, 'Conflict', {}, io.BytesIO(b'{"error":"not safe"}'))
                return super().open(request, timeout)
        code, result = run(Reject())
        self.assertEqual(code, 409)
        self.assertFalse(result['ok'])

    def test_connection_failure_is_not_success(self):
        class Offline(FakeOpener):
            def open(self, request, timeout=0): raise URLError('offline')
        code, result = run(Offline())
        self.assertEqual(code, 502)
        self.assertFalse(result['ok'])

    def test_http_200_without_cleared_latch_is_not_success(self):
        fake = FakeOpener(post={'hazard_latched': True})
        code, result = run(fake)
        self.assertEqual(code, 502)
        self.assertFalse(result['ok'])

    def test_disabled_never_connects(self):
        fake = FakeOpener()
        code, _ = run(fake, enabled=False)
        self.assertEqual(code, 503)
        self.assertEqual(fake.calls, [])


if __name__ == '__main__': unittest.main()
