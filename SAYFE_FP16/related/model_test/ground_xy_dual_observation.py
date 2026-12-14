"""관측 유효성 및 사용자가 선택한 동시 프레임의 좌표 비교. 위험 이벤트 없음."""
import math


def valid_anchor(obs):
    return (obs.get('xy') is not None and obs.get('transform') == 'ok'
            and not obs.get('outside') and obs.get('reliability') == 'contact unverified')


def observation_state(result, capture_error, now, stale_seconds):
    if capture_error:
        return dict(usable=False, reason=capture_error)
    if not result or now - result['timestamp'] > stale_seconds:
        return dict(usable=False, reason='관측 없음 또는 stale frame')
    if not result['calibrated']:
        return dict(usable=False, reason='보정 없음 또는 불일치')
    if not any(valid_anchor(o) for o in result['observations']):
        return dict(usable=False, reason='유효한 대상 anchor 없음')
    return dict(usable=True, reason='좌표 사용 가능, 실제 접지점은 미검증')


def system_state(health):
    count = sum(h['usable'] for h in health)
    return 'OBSERVATION FAULT' if count == 0 else 'DEGRADED' if count < len(health) else 'NORMAL'


def compare_selected(left, left_id, right, right_id, max_skew):
    if abs(left['timestamp'] - right['timestamp']) > max_skew:
        raise ValueError('관측 시각 차이가 허용값을 초과했습니다')
    a = next((o for o in left['observations'] if o['id'] == left_id), None)
    b = next((o for o in right['observations'] if o['id'] == right_id), None)
    if a is None or b is None or not valid_anchor(a) or not valid_anchor(b):
        raise ValueError('선택한 대상의 유효한 좌표가 없습니다')
    if a['class_id'] != b['class_id']:
        raise ValueError('같은 종류의 대상을 선택하세요')
    dx, dy = b['xy'][0]-a['xy'][0], b['xy'][1]-a['xy'][1]
    return dict(dx_m=dx, dy_m=dy, difference_m=math.hypot(dx, dy),
                skew_seconds=abs(left['timestamp']-right['timestamp']),
                note='동일 객체 여부는 사용자 확인, 접지점 미검증')
