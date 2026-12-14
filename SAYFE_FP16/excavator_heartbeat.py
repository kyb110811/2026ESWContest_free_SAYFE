"""Pure heartbeat state for one ESP32 BLE connection; performs no BLE I/O."""

import time
from datetime import datetime, timezone


HEARTBEAT_MESSAGE = b'ESP32C3_EXCAVATOR alive'
HEARTBEAT_TIMEOUT_SEC = 3.0


class HeartbeatState:
    def __init__(self, timeout_sec=HEARTBEAT_TIMEOUT_SEC, clock=time.monotonic):
        self.timeout_sec = timeout_sec
        self.clock = clock
        self.connected = False
        self.subscribed = False
        self.connected_at = None
        self.last_heartbeat_at = None
        self.last_heartbeat_monotonic = None
        self.notification_count = 0
        self.status = 'DISCONNECTED'
        self.last_error = None

    def on_connected(self):
        self.connected = True
        self.subscribed = False
        self.connected_at = self.clock()
        self.last_heartbeat_monotonic = None
        self.status = 'WAITING_HEARTBEAT'
        self.last_error = None

    def on_subscribed(self):
        self.subscribed = True

    def on_notification(self, data):
        # A notification is evidence of liveness only when its payload matches.
        if not self.connected or not self.subscribed or bytes(data).strip() != HEARTBEAT_MESSAGE:
            return False
        self.last_heartbeat_monotonic = self.clock()
        self.last_heartbeat_at = datetime.now(timezone.utc).isoformat()
        self.notification_count += 1
        self.status = 'ONLINE'
        self.last_error = None
        return True

    def on_disconnected(self, error=None):
        self.connected = False
        self.subscribed = False
        self.connected_at = None
        self.last_heartbeat_monotonic = None
        self.status = 'DISCONNECTED'
        self.last_error = error

    def on_notify_error(self, error):
        self.subscribed = False
        self.status = 'NOTIFY_ERROR'
        self.last_error = str(error)

    def snapshot(self):
        now = self.clock()
        if self.connected and self.subscribed:
            start = self.last_heartbeat_monotonic
            if start is None and self.connected_at is not None and now - self.connected_at > self.timeout_sec:
                self.status = 'TIMEOUT'
            elif start is not None and now - start >= self.timeout_sec:
                self.status = 'HEARTBEAT_LOST'
        age = None if self.last_heartbeat_monotonic is None else max(0., now - self.last_heartbeat_monotonic)
        return {
            'connection_state': 'CONNECTED' if self.connected else 'DISCONNECTED',
            'heartbeat_status': self.status,
            'online': self.status == 'ONLINE',
            'fault': self.status in ('DISCONNECTED', 'NOTIFY_ERROR', 'TIMEOUT', 'HEARTBEAT_LOST'),
            'last_heartbeat_at': self.last_heartbeat_at,
            'heartbeat_age_sec': age,
            'heartbeat_count': self.notification_count,
            'heartbeat_timeout_sec': self.timeout_sec,
            'last_heartbeat_error': self.last_error,
            'ack_verified': False,
        }
