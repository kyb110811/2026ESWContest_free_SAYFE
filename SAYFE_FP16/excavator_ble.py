"""Isolated ESP32 transport. No import-time BLE activity; never sends reset.

GATT write completion is transport evidence only. No firmware ACK protocol or
physical feedback has been verified, so neither reads nor notifications are ACKs.
"""
import asyncio
from datetime import datetime, timezone

DEVICE_NAME = 'ESP32C3_EXCAVATOR'
DEVICE_ADDRESS = 'XX:XX:XX:XX:XX:XX'
SERVICE_UUID = '7f4a1001-8c21-4b7d-9a31-123456789001'
CHARACTERISTIC_UUID = '7f4a1002-8c21-4b7d-9a31-123456789002'
DANGER_COMMAND = b'excavator_danger'


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def received_data(source, data):
    raw = bytes(data)
    try:
        decoded = raw[:4096].decode('utf-8')
    except UnicodeDecodeError:
        decoded = None
    return {'source': source, 'received_at': utc_now(), 'hex': raw[:4096].hex(),
            'utf8': decoded, 'length': len(raw), 'truncated': len(raw) > 4096,
            'is_ack': False, 'format_verified': False}


class ExcavatorBLE:
    def __init__(self, dry_run=True, scanner=None, client_factory=None,
                 timeout=8.0, on_change=None):
        self.dry_run = dry_run
        self.scanner = scanner
        self.client_factory = client_factory
        self.timeout = timeout
        self.on_change = on_change or (lambda: None)
        self.client = None
        self.characteristic = None
        self._io_lock = asyncio.Lock()
        self.state = {
            'status': 'DISCONNECTED', 'connection_state': 'DISCONNECTED',
            'device_name': DEVICE_NAME, 'address': DEVICE_ADDRESS,
            'service_uuid': SERVICE_UUID, 'characteristic_uuid': CHARACTERISTIC_UUID,
            'properties': [], 'write_response': None, 'connection_generation': 0,
            'notify': 'NOT_SUBSCRIBED', 'notification_count': 0,
            'last_response': None, 'last_read': None, 'last_notification': None,
            'last_error': None, 'last_write_completed_at': None,
            'ack_verified': False, 'control_application': 'UNKNOWN',
            'restriction_release_verified': False, 'automatic_restart_authorized': False,
        }

    def _changed(self, **values):
        self.state.update(values)
        self.on_change()

    def _disconnected(self, client):
        # Ignore a delayed callback from an old connection.
        if client is self.client:
            self._changed(status='DISCONNECTED', connection_state='DISCONNECTED',
                          notify='NOT_SUBSCRIBED')

    def _notification(self, _characteristic, data):
        response = received_data('notify', data)
        self._changed(last_response=response, last_notification=response,
                      notification_count=self.state['notification_count'] + 1)

    @property
    def connected(self):
        return bool(self.client and self.client.is_connected
                    and self.state['connection_state'] == 'CONNECTED')

    async def connect_once(self, notifications=True):
        """Scan pinned MAC, validate service/characteristic, then read.

        notifications=False does not subscribe (CCCD subscription itself writes
        a descriptor). It is used for the strictly read-only hardware probe.
        """
        async with self._io_lock:
            await self._close()
            if self.scanner is None or self.client_factory is None:
                from bleak import BleakClient, BleakScanner
                self.scanner = self.scanner or BleakScanner
                self.client_factory = self.client_factory or BleakClient
            try:
                device = await asyncio.wait_for(
                    self.scanner.find_device_by_address(DEVICE_ADDRESS, timeout=self.timeout),
                    self.timeout + 1)
                if device is None:
                    raise ConnectionError('Pinned ESP32 was not found')
                if device.address.upper() != DEVICE_ADDRESS:
                    raise ConnectionError('Unexpected device address')
                if device.name and device.name != DEVICE_NAME:
                    raise ConnectionError('Unexpected device name: ' + device.name)
                self.client = self.client_factory(
                    device, disconnected_callback=self._disconnected, timeout=self.timeout)
                await asyncio.wait_for(self.client.connect(), self.timeout)
                if not self.client.is_connected:
                    raise ConnectionError('BLE connect returned without a connection')
                service = self.client.services.get_service(SERVICE_UUID)
                characteristic = service.get_characteristic(CHARACTERISTIC_UUID) if service else None
                if characteristic is None:
                    raise RuntimeError('Expected service/characteristic not found')
                properties = list(characteristic.properties)
                if not {'read', 'write'}.issubset(properties):
                    raise RuntimeError('Expected read + write (with response) properties')
                self.characteristic = characteristic
                self._changed(properties=properties, write_response=True,
                              connection_generation=self.state['connection_generation'] + 1,
                              last_error=None)
                await self._read()
                notify = 'UNSUPPORTED' if 'notify' not in properties else 'NOT_SUBSCRIBED'
                if notifications and 'notify' in properties:
                    try:
                        await asyncio.wait_for(self.client.start_notify(
                            characteristic, self._notification), self.timeout)
                        notify = 'SUBSCRIBED_UNVERIFIED'
                    except Exception as exc:
                        notify = 'SUBSCRIBE_FAILED'
                        self._changed(last_error='Notify: ' + str(exc))
                if not self.client.is_connected:
                    raise ConnectionError('Disconnected during GATT setup')
                self._changed(status='CONNECTED', connection_state='CONNECTED', notify=notify)
            except BaseException as exc:
                self._changed(last_error=type(exc).__name__ + ': ' + str(exc))
                await self._close()
                raise

    async def _read(self):
        value = await asyncio.wait_for(self.client.read_gatt_char(self.characteristic), self.timeout)
        response = received_data('read', value)
        self._changed(last_response=response, last_read=response)
        return response

    async def read(self):
        async with self._io_lock:
            if not self.connected:
                raise ConnectionError('ESP32 is disconnected')
            return await self._read()

    async def send_danger(self):
        """Only available control operation; no reset/release implementation."""
        async with self._io_lock:
            if self.dry_run:
                return 'DRY_RUN'
            if not self.connected:
                raise ConnectionError('ESP32 is disconnected')
            # Recheck the actual characteristic immediately before the write.
            if 'write' not in self.characteristic.properties:
                raise RuntimeError('Characteristic no longer advertises write')
            self._changed(status='CONNECTED')
            await asyncio.wait_for(self.client.write_gatt_char(
                self.characteristic, DANGER_COMMAND, response=True), self.timeout)
            completed = utc_now()
            self._changed(last_write_completed_at=completed)
            if self.connected:
                self._changed(status='SENT')
            # SENT means only that the GATT write call completed.
            return 'SENT'

    async def _close(self):
        client, self.client = self.client, None
        self.characteristic = None
        self._changed(status='DISCONNECTED', connection_state='DISCONNECTED',
                      notify='NOT_SUBSCRIBED')
        if client is not None:
            try:
                await asyncio.wait_for(client.disconnect(), self.timeout)
            except Exception as exc:
                self._changed(last_error='Disconnect: ' + str(exc))

    async def close(self):
        async with self._io_lock:
            await self._close()

    async def maintain_connection(self, stop, retry_seconds=3.0):
        """Reconnect transport only; never replay a command on reconnect."""
        try:
            while not stop.is_set():
                if not self.connected:
                    try:
                        await self.connect_once()
                    except Exception:
                        pass  # state exposes the error; retry is bounded below
                try:
                    await asyncio.wait_for(stop.wait(), .5 if self.connected else retry_seconds)
                except asyncio.TimeoutError:
                    pass
        finally:
            await self.close()
