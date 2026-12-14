"""Explicit, opt-in administrative proxy for the existing Vision LATCH reset.

This command only operates Vision's risk-history latch. It never sends
physical equipment commands, audio events, or watchdog reset commands.
"""
from __future__ import annotations

import hmac
import json
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

_MAX_JSON = 1024 * 1024
_DIRECT_LAN = build_opener(ProxyHandler({}))


def _receive_json(response):
    data = response.read(_MAX_JSON + 1)
    if len(data) > _MAX_JSON:
        raise ValueError('Vision 응답 크기 제한 초과')
    obj = json.loads(data.decode('utf-8'))
    if not isinstance(obj, dict):
        raise ValueError('Vision JSON 응답 형식 오류')
    return obj


def reset_vision_latch(*, host, port, pin, expected_pin, episode_id, confirmed,
                       enabled=True, opener=None):
    """Return (HTTP status, dict) and fail closed on uncertainty.

    Always GET current Vision state just before submitting POST; remote Vision
    atomically validates the episode and SAFE criterion again during the POST.
    """
    if not enabled:
        return 503, {'ok': False, 'error': 'Vision HTTP 연결이 비활성화되어 있습니다.'}
    if not isinstance(expected_pin, str) or len(expected_pin) < 6:
        return 503, {'ok': False, 'error': '관리자 RESET PIN이 설정되지 않았습니다. (최소 6자)'}
    if not isinstance(pin, str) or not hmac.compare_digest(pin, expected_pin):
        return 403, {'ok': False, 'error': '관리자 PIN이 일치하지 않습니다.'}
    if (confirmed is not True or not isinstance(episode_id, str) or
            not 1 <= len(episode_id) <= 80):
        return 400, {'ok': False, 'error': '위험 이력과 작업자 이탈 확인이 필요합니다.'}

    direct = opener or _DIRECT_LAN
    base = f'http://{host}:{int(port)}'
    try:
        with direct.open(Request(base + '/api/status', headers={'Accept': 'application/json'}),
                         timeout=2.0) as response:
            current = _receive_json(response)
    except (HTTPError, URLError, TimeoutError, OSError, ValueError, UnicodeError, json.JSONDecodeError) as exc:
        return 502, {'ok': False, 'error': f'비전 최신 상태 조회 실패: {type(exc).__name__}'}

    # This is an intentionally *stricter* precondition than the existing Vision
    # reset route, not a replacement for Vision's authoritative safe check.
    cameras = current.get('cameras')
    healthy_views = (isinstance(cameras, list) and len(cameras) >= 2 and
                     all(isinstance(v, dict) and v.get('observation_valid') is True
                         for v in cameras))
    safe = (
        current.get('episode_id') == episode_id and
        current.get('hazard_latched') is True and
        current.get('reset_allowed') is True and
        current.get('site_state') == 'SAFE' and
        current.get('observation') == 'OBSERVING' and
        current.get('observation_fault') is False and
        current.get('inference_alive') is True and
        current.get('running') is True and
        healthy_views
    )
    if not safe:
        return 409, {'ok': False, 'error': '비전에서 최신 SAFE·양쪽 카메라 관측·현재 위험 이력 확인이 완료되지 않았습니다. RESET을 거부합니다.'}

    body = json.dumps({'episode_id': episode_id,
                       'confirm_all_workers_safe': True}).encode('utf-8')
    try:
        with direct.open(Request(base + '/api/admin/reset', data=body,
                                 headers={'Content-Type': 'application/json',
                                          'Accept': 'application/json'}, method='POST'),
                         timeout=2.0) as response:
            updated = _receive_json(response)
    except HTTPError as exc:
        try:
            message = _receive_json(exc).get('error', 'Vision RESET 거부')
        except (OSError, ValueError, UnicodeError):
            message = 'Vision RESET 거부'
        return 409 if exc.code in (400, 409) else 502, {'ok': False, 'error': str(message)[:240]}
    except (URLError, TimeoutError, OSError, ValueError, UnicodeError) as exc:
        return 502, {'ok': False, 'error': f'비전 RESET 결과 확인 실패: {type(exc).__name__} (현재 상태를 다시 확인하세요)'}

    # Confirmation comes from Vision's returned post-reset state, not only HTTP 200.
    if updated.get('hazard_latched') is not False:
        return 502, {'ok': False, 'error': '비전이 LATCH 해제를 확정하지 않았습니다. 최신 상태를 확인하세요.'}
    return 200, {
        'ok': True,
        'message': '비전 위험 LATCH 해제 확인. 음성 워치독과 실제 굴착기 조작 제한은 별도 절차입니다.',
        'scope': 'VISION_LATCH_ONLY',
        'hardware_control_reset': False,
        'watchdog_reset': False,
        'site_state': updated.get('site_state'),
        'hazard_latched': updated.get('hazard_latched'),
    }
