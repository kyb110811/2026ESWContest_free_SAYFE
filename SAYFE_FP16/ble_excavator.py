"""Nonblocking excavator BLE transport; direct execution opens the manual menu."""
import asyncio
import fcntl
import math
import threading
from pathlib import Path

from excavator_heartbeat import HeartbeatState


DEVICE_NAME = "ESP32C3_EXCAVATOR"
DEVICE_ADDRESS = "XX:XX:XX:XX:XX:XX"
CHARACTERISTIC_UUID = "7f4a1002-8c21-4b7d-9a31-123456789002"
DEVICE_LOCK = Path(__file__).resolve().parent / '.locks' / 'excavator-xxxxxxxxxxxx.lock'


def validate_settings(settings):
    defaults = dict(enabled=False, device_name=DEVICE_NAME,
                    characteristic_uuid=CHARACTERISTIC_UUID,
                    danger_message='excavator_danger',
                    scan_timeout_sec=5., io_timeout_sec=10., retry_interval_sec=2.)
    if not isinstance(settings, dict) or set(settings) - set(defaults):
        raise ValueError('알 수 없는 excavator_ble 설정입니다')
    values = {**defaults, **settings}
    if not isinstance(values['enabled'], bool):
        raise ValueError('excavator_ble.enabled는 true/false여야 합니다')
    for key in ('device_name', 'characteristic_uuid', 'danger_message'):
        if not isinstance(values[key], str) or not values[key].strip():
            raise ValueError('excavator_ble.' + key + '에 문자열이 필요합니다')
    for key in ('scan_timeout_sec', 'io_timeout_sec', 'retry_interval_sec'):
        value = values[key]
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not math.isfinite(value) or value <= 0):
            raise ValueError('excavator_ble.' + key + '는 유한한 양수여야 합니다')
    return values


class ExcavatorBLE:
    def __init__(self, settings, recorder):
        self.settings = validate_settings(settings)
        self.recorder = recorder
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._desired = None
        self._version = self._sent_version = 0
        self._connected = False
        self._error = None
        self._last_sent = None
        self._heartbeat = HeartbeatState()
        self._connection_token = None
        self.reset_guard = None
        self.reset_result = None

    def _abort_reset(self, episode_id, reason):
        with self._lock:
            if self._desired == ('RESET', episode_id):
                self._desired = None
                self._version += 1
                self._sent_version = self._version
        if self.reset_result:
            self.reset_result(episode_id, False, reason)

    def submit(self, command, episode_id):
        """Queue the latest approved control command for this episode."""
        if command not in ('DANGER', 'RESET'):
            raise ValueError('Unsupported excavator command')
        with self._lock:
            desired = (command, episode_id)
            if self._desired != desired:
                self._desired = desired
                self._version += 1

    def clear(self, episode_id):
        """Discard a queued danger assertion when its Vision latch is cleared."""
        with self._lock:
            if self._desired and self._desired[1] == episode_id:
                self._desired = None
                self._version += 1
                self._sent_version = self._version
                self._last_sent = None

    def snapshot(self):
        with self._lock:
            pending = self._version > self._sent_version
            heartbeat = self._heartbeat.snapshot()
            return dict(enabled=self.settings['enabled'], connected=self._connected,
                        pending=pending, command=self._desired[0] if self._desired else None,
                        episode_id=self._desired[1] if self._desired else None,
                        last_sent=self._last_sent, last_error=self._error,
                        status='ERROR' if self._error else heartbeat['heartbeat_status']
                               if self._connected else 'DISCONNECTED', **heartbeat)

    def _notification(self, token, _sender, data):
        with self._lock:
            if token is not self._connection_token:
                return
            accepted = self._heartbeat.on_notification(data)
        if accepted:
            print('[BLE] 굴착기 ESP32 Heartbeat 수신', flush=True)

    async def _serve(self, scanner, client_type):
        while not self._stop.is_set():
            try:
                devices = await scanner.discover(timeout=self.settings['scan_timeout_sec'])
                device = next((d for d in devices if d.name == self.settings['device_name']
                               and getattr(d, 'address', '').upper() == DEVICE_ADDRESS), None)
                if device is None:
                    raise RuntimeError('지정된 굴착기 ESP32 MAC/이름을 찾을 수 없습니다')
                timeout = self.settings['io_timeout_sec']
                async with client_type(device, timeout=timeout) as client:
                    token = object()
                    with self._lock:
                        self._connected, self._error = True, None
                        self._connection_token = token
                        self._heartbeat.on_connected()
                        self._heartbeat.on_subscribed()
                    try:
                        await asyncio.wait_for(client.start_notify(
                            self.settings['characteristic_uuid'],
                            lambda sender, data, token=token: self._notification(token, sender, data)), timeout=timeout)
                    except Exception as exc:
                        with self._lock:
                            self._heartbeat.on_notify_error(exc)
                        raise
                    print('[BLE] 굴착기 연결 완료', flush=True)
                    # Reassert DANGER on reconnect; RESET is a one-time command.
                    reconnected = True
                    while not self._stop.is_set():
                        if not client.is_connected:
                            raise ConnectionError('굴착기 BLE 연결 끊김')
                        with self._lock:
                            desired, version = self._desired, self._version
                            pending = version > self._sent_version
                        if desired and (pending or (reconnected and desired[0] == 'DANGER')):
                            command, episode_id = desired
                            if command == 'RESET':
                                if not self.reset_guard or not self.reset_guard(episode_id):
                                    self._abort_reset(episode_id, 'SAFETY_CHANGED')
                                    reconnected = False
                                    continue
                            payload = self.settings['danger_message'] if command == 'DANGER' else 'reset'
                            try:
                                await asyncio.wait_for(client.write_gatt_char(
                                    self.settings['characteristic_uuid'], payload.encode('utf-8'),
                                    response=command == 'RESET'), timeout=timeout)
                            except Exception:
                                if command == 'RESET':
                                    self._abort_reset(episode_id, 'BLE_WRITE_FAILED')
                                raise
                            with self._lock:
                                current = self._version == version and self._desired == desired
                                if current:
                                    self._sent_version = version
                                self._last_sent = command
                                if command == 'RESET' and current:
                                    self._desired = None
                            self.recorder.event('excavator_ble_sent', command=command,
                                                payload=payload, episode_id=episode_id,
                                                device_ack='UNVERIFIED', control_applied='UNVERIFIED')
                            if command == 'RESET' and self.reset_result:
                                self.reset_result(episode_id, current,
                                                  'GATT_WRITE_COMPLETED' if current else 'SUPERSEDED_BY_DANGER')
                            print(f'[BLE TX] {command}: {payload}', flush=True)
                        reconnected = False
                        await asyncio.sleep(.05)
            except Exception as exc:
                error = str(exc) or type(exc).__name__
                with self._lock:
                    changed = error != self._error
                    self._error = error
                if changed:
                    self.recorder.event('excavator_ble_failed', error=error)
                    print('[BLE] ' + error + ' · 재연결 대기', flush=True)
            finally:
                with self._lock:
                    abandoned = self._desired[1] if self._desired and self._desired[0] == 'RESET' else None
                if abandoned is not None:
                    self._abort_reset(abandoned, 'BLE_DISCONNECTED')
                with self._lock:
                    self._connected = False
                    self._connection_token = None
                    self._heartbeat.on_disconnected()
            await asyncio.sleep(self.settings['retry_interval_sec'])

    async def _run(self):
        task = None
        try:
            try:
                from bleak import BleakClient, BleakScanner
            except ImportError:
                error = 'bleak 패키지가 없습니다. SAYFE 실행 환경에 bleak 설치가 필요합니다.'
                with self._lock:
                    self._error = error
                self.recorder.event('excavator_ble_failed', error=error)
                print('[BLE] ' + error, flush=True)
                return
            DEVICE_LOCK.parent.mkdir(exist_ok=True)
            with DEVICE_LOCK.open('a') as device_lock:
                try:
                    fcntl.flock(device_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    error = '굴착기 ESP32 BLE 연결을 다른 프로세스가 사용 중입니다'
                    with self._lock:
                        self._error = error
                    self.recorder.event('excavator_ble_failed', error=error)
                    return
                task = asyncio.create_task(self._serve(BleakScanner, BleakClient))
                try:
                    while not self._stop.is_set() and not task.done():
                        await asyncio.sleep(.05)
                    if task.done():
                        task.result()
                finally:
                    task.cancel()
                    try:
                        await task
                    except asyncio.CancelledError:
                        pass
                    task = None
        finally:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            with self._lock:
                self._connected = False

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=lambda: asyncio.run(self._run()),
                                        name='excavator-ble', daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self.settings['io_timeout_sec'] + 1)
        return not bool(self._thread and self._thread.is_alive())


def make_sender(settings, recorder):
    settings = validate_settings(settings)
    return ExcavatorBLE(settings, recorder) if settings['enabled'] else None


if __name__ == '__main__':
    from excavator_ble_manual import main
    asyncio.run(main())
