from collections import deque
from copy import deepcopy
import threading
import uuid

from metrics import wall_time


EVENT_TYPES = {
    'EXCAVATOR_PROXIMITY': '굴착기 근접위험',
    'GAS_DANGER': '가스 위험',
    'EMERGENCY_BROADCAST_REQUEST': '긴급경고 방송 요청',
}
TARGETS = {
    'AUDIO_JETSON': '음성 Jetson',
    'EXCAVATOR_ESP32': '굴착기 ESP32',
    'SENSOR_ESP32': '센서 ESP32',
}


class MockRecipient:
    def __init__(self, target):
        self.target = target
        self.inbox = deque(maxlen=100)

    def accept(self, envelope):
        if envelope['mode'] != 'MOCK' or envelope['target'] != self.target:
            raise ValueError('Mock recipient mismatch')
        receipt = {'receipt_id': uuid.uuid4().hex, 'received_at': wall_time(),
                   'event_id': envelope['event_id'], 'target': self.target}
        self.inbox.append({'envelope': deepcopy(envelope), 'receipt': receipt})
        return deepcopy(receipt)


class ManualEvents:
    def __init__(self, recorder):
        self.recorder = recorder
        self.lock = threading.Lock()
        self.history = deque(maxlen=100)
        self.recipients = {target: MockRecipient(target) for target in TARGETS}

    def snapshot(self):
        with self.lock:
            return deepcopy({'mode': 'MOCK', 'types': EVENT_TYPES, 'targets': TARGETS,
                             'events': list(self.history),
                             'inbox_counts': {key: len(recipient.inbox)
                                              for key, recipient in self.recipients.items()}})

    def send(self, body):
        if not isinstance(body, dict) or set(body) - {'type', 'target', 'mode', 'request_id'}:
            raise ValueError('Invalid test event fields')
        kind, target = body.get('type'), body.get('target')
        if not isinstance(kind, str) or kind not in EVENT_TYPES:
            raise ValueError('Unknown test event type')
        if not isinstance(target, str) or target not in TARGETS:
            raise ValueError('Unknown Mock target')
        if body.get('mode') != 'MOCK':
            raise ValueError('Only MOCK transport is available')
        request_id = body.get('request_id')
        try:
            request_id = str(uuid.UUID(request_id))
        except (ValueError, TypeError, AttributeError):
            raise ValueError('A UUID request_id is required') from None
        with self.lock:
            for previous in self.history:
                if previous['request_id'] == request_id:
                    if previous['type'] != kind or previous['target'] != target:
                        raise ValueError('request_id already used for another event')
                    return deepcopy(previous)
            envelope = {'schema_version': 1, 'event_id': uuid.uuid4().hex,
                        'request_id': request_id, 'occurred_at': wall_time(),
                        'source': 'MANUAL_TEST', 'mode': 'MOCK', 'type': kind,
                        'target': target, 'payload': {'test_only': True}}
            result = {**envelope, 'send_status': 'FAILED', 'mock_receipt': None,
                      'device_ack': 'UNVERIFIED', 'control_applied': 'UNVERIFIED'}
            try:
                result['mock_receipt'] = self.recipients[target].accept(envelope)
                result['send_status'] = 'SENT'
            except TimeoutError:
                result['send_status'] = 'TIMEOUT'
            except Exception as exc:
                result['error'] = str(exc)[:256]
            result['completed_at'] = wall_time()
            try:
                self.recorder.event('manual_test_event', **result)
                result['recording_status'] = ('DEGRADED' if self.recorder.health().get('degraded')
                                              else 'QUEUED')
            except Exception:
                result['recording_status'] = 'FAILED'
            self.history.append(result)
            return deepcopy(result)
