"""No adapters or network: exercise the real monitor with injected BLE objects."""
import asyncio
import json
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.sensors.control_ble_service import (
    CHARACTERISTIC_UUID, DEVICE_NAME, HEARTBEAT_MESSAGE, SERVICE_UUID,
    BoundedScanner, ControlBleService, ControlBleStatus, start_control_ble_service_from_env,
)


class Clock:
    value = 0.0

    def __call__(self):
        return self.value


class ControlStatusTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.status = ControlBleStatus(mono=self.clock, wall=lambda: "2026-11-06T00:00:00+00:00")
        self.generation = self.status.begin_connection("00:01")
        self.status.subscribed(self.generation)

    def notify(self, payload=None, generation=None):
        return self.status.notification(self.generation if generation is None else generation,
            HEARTBEAT_MESSAGE.encode() if payload is None else payload)

    def test_connection_without_heartbeat_is_never_online(self):
        self.assertEqual(self.status.snapshot()["state"], "WAITING_HEARTBEAT")
        self.assertFalse(self.status.snapshot()["online"])
        self.clock.value = 3.001
        self.assertEqual(self.status.snapshot()["state"], "HEARTBEAT_TIMEOUT")

    def test_exact_alive_at_monotonic_zero_is_valid(self):
        self.assertTrue(self.notify(b" ESP32C3_EXCAVATOR alive\r\n"))
        self.assertTrue(self.status.snapshot()["online"])
        self.assertEqual(self.status.snapshot()["heartbeat_age_sec"], 0)

    def test_timeout_boundary_and_automatic_recovery(self):
        self.notify()
        self.clock.value = 3.0
        self.assertTrue(self.status.snapshot()["online"])
        self.clock.value = 3.00001
        self.assertFalse(self.status.snapshot()["online"])
        self.assertEqual(self.status.snapshot()["state"], "HEARTBEAT_TIMEOUT")
        self.notify()
        self.assertEqual(self.status.snapshot()["state"], "ONLINE")
        self.assertEqual(self.status.snapshot()["heartbeat_age_sec"], 0)

    def test_invalid_messages_do_not_keep_old_heartbeat_alive(self):
        self.notify()
        self.clock.value = 4
        for message in (b"alive", b"ESP32C3_MQ alive", b"ESP32C3_EXCAVATOR alive\xff",
                        b"ESP32C3_EXCAVATOR alive EXTRA", b"X" * 257, b"", "ESP32C3_EXCAVATOR alive"):
            self.assertFalse(self.notify(message))
            self.assertFalse(self.status.snapshot()["online"])
        self.assertEqual(self.status.snapshot()["valid_heartbeat_count"], 1)

    def test_disconnect_immediately_invalidates_callbacks(self):
        self.notify()
        self.status.disconnected(self.generation)
        self.assertFalse(self.notify())
        current = self.status.snapshot()
        self.assertFalse(current["online"])
        self.assertFalse(current["connected"])
        self.assertIsNone(current["heartbeat_at"])

    def test_reconnect_needs_new_data_and_old_disconnect_is_ignored(self):
        self.notify()
        old = self.generation
        self.status.disconnected(old)
        self.generation = self.status.begin_connection("00:01")
        self.status.subscribed(self.generation)
        self.assertFalse(self.notify(generation=old))
        self.status.disconnected(old)
        self.assertFalse(self.status.snapshot()["online"])
        self.assertTrue(self.notify())
        self.assertTrue(self.status.snapshot()["online"])

    def test_stopped_cannot_be_revived_by_late_connection_or_notification(self):
        self.notify()
        self.status.transition("STOPPED")
        self.status.transition("SCANNING")
        generation = self.status.begin_connection("00:01")
        self.assertFalse(self.status.subscribed(generation))
        self.assertFalse(self.notify(generation=generation))
        self.assertEqual(self.status.snapshot()["state"], "STOPPED")
        self.status.restart()
        self.assertEqual(self.status.snapshot()["state"], "SCANNING")

    def test_error_cleared_only_after_valid_heartbeat(self):
        self.status.transition("ERROR", "adapter unavailable")
        self.generation = self.status.begin_connection("00:01")
        self.status.subscribed(self.generation)
        self.assertEqual(self.status.snapshot()["last_error"], "adapter unavailable")
        self.notify()
        self.assertIsNone(self.status.snapshot()["last_error"])

    def test_no_control_permission_or_ack_from_alive(self):
        self.notify()
        state = self.status.snapshot()
        self.assertFalse(state["ack_verified"])
        self.assertFalse(state["write_operations_enabled"])
        self.assertEqual(state["control_permission"], "UNKNOWN")
        self.assertEqual(state["source"], "control_ble")


class FakeScanner:
    calls = []

    @classmethod
    async def find_device_by_filter(cls, predicate, **kwargs):
        cls.calls.append(kwargs)
        device = SimpleNamespace(address="01:02:03:04:05:06", name=DEVICE_NAME)
        return device if predicate(device, SimpleNamespace(local_name=DEVICE_NAME,
                                                            service_uuids=[SERVICE_UUID])) else None


class FakeClient:
    instances = []

    def __init__(self, device, disconnected_callback, **kwargs):
        self.__class__.instances.append(self)
        self.kwargs = kwargs
        self.disconnected_callback = disconnected_callback
        self.is_connected = False
        self.callback = None
        self.disconnect_calls = 0
        self.characteristic = SimpleNamespace(uuid=CHARACTERISTIC_UUID, properties=["notify"])
        self.service = SimpleNamespace(get_characteristic=lambda uuid: self.characteristic if uuid == CHARACTERISTIC_UUID else None)
        self.services = SimpleNamespace(get_service=lambda uuid: self.service if uuid == SERVICE_UUID else None)

    async def connect(self):
        self.is_connected = True

    async def start_notify(self, characteristic, callback):
        assert characteristic is self.characteristic
        self.callback = callback
        callback(characteristic, bytearray(HEARTBEAT_MESSAGE.encode()))

    async def disconnect(self):
        self.disconnect_calls += 1
        self.is_connected = False
        self.disconnected_callback(self)


class BoundedScannerTests(unittest.IsolatedAsyncioTestCase):
    def scanner_factory(self, *, start_delay=0, stop_delay=0, advertise=False):
        self.instance = None
        owner = self

        class Scanner:
            def __init__(self, detection_callback, **kwargs):
                owner.instance = self
                self.callback = detection_callback
                self.kwargs = kwargs
                self.start_cancelled = False
                self.stop_cancelled = False
                self.stopped = False

            async def start(self):
                try:
                    await asyncio.sleep(start_delay)
                except asyncio.CancelledError:
                    self.start_cancelled = True
                    raise
                if advertise:
                    self.callback(SimpleNamespace(address="AA:BB", name=None),
                                  SimpleNamespace(service_uuids=[SERVICE_UUID]))

            async def stop(self):
                self.stopped = True
                try:
                    await asyncio.sleep(stop_delay)
                except asyncio.CancelledError:
                    self.stop_cancelled = True
                    raise

        return Scanner

    async def test_start_hang_has_own_timeout_and_stop_is_attempted(self):
        scanner = BoundedScanner(self.scanner_factory(start_delay=30), phase_timeout_sec=0.03)
        with self.assertRaisesRegex(TimeoutError, "scan_start timeout"):
            await scanner.find_device_by_filter(lambda device, adv: True, timeout=0.1)
        self.assertTrue(self.instance.start_cancelled)
        self.assertTrue(self.instance.stopped)

    async def test_stop_hang_has_own_timeout_after_device_found(self):
        scanner = BoundedScanner(self.scanner_factory(stop_delay=30, advertise=True), phase_timeout_sec=0.03)
        with self.assertRaisesRegex(TimeoutError, "scan_stop timeout"):
            await scanner.find_device_by_filter(lambda device, adv: True, timeout=0.1)
        self.assertTrue(self.instance.stop_cancelled)

    async def test_advertisement_timeout_is_not_start_or_stop_failure(self):
        scanner = BoundedScanner(self.scanner_factory(), phase_timeout_sec=0.03)
        self.assertIsNone(await scanner.find_device_by_filter(lambda device, adv: True, timeout=0.02))
        self.assertTrue(self.instance.stopped)

    async def test_filtered_scan_returns_device_and_cleans_up(self):
        scanner = BoundedScanner(self.scanner_factory(advertise=True), phase_timeout_sec=0.03)
        device = await scanner.find_device_by_filter(lambda device, adv: SERVICE_UUID in adv.service_uuids,
                                                     timeout=0.1, service_uuids=[SERVICE_UUID], adapter="hci1")
        self.assertEqual(device.address, "AA:BB")
        self.assertEqual(self.instance.kwargs, {"service_uuids": [SERVICE_UUID], "adapter": "hci1"})
        self.assertTrue(self.instance.stopped)


class ControlServiceAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.path = Path(self.temporary.name) / "control_status.json"
        FakeScanner.calls.clear()
        FakeClient.instances.clear()
        self.service = ControlBleService(status_path=self.path, scanner=FakeScanner,
                                        client_factory=FakeClient, retry_seconds=0.01)

    async def asyncTearDown(self):
        self.temporary.cleanup()

    async def wait_until(self, predicate):
        for _ in range(100):
            if predicate():
                return
            await asyncio.sleep(0.01)
        self.fail("Fake BLE operation did not complete")

    async def stop_task(self, task):
        # The public stop() contract sets this event before cancellation. On
        # Python 3.10 wait_for may swallow cancel when its child just completed.
        self.service._stop_event.set()
        task.cancel()
        await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), timeout=2)
        self.assertFalse(self.service.status.snapshot()["online"])

    async def test_receive_only_connect_subscribe_cancel(self):
        task = asyncio.create_task(self.service._attempt())
        await self.wait_until(lambda: self.service.status.snapshot()["online"])
        client = FakeClient.instances[0]
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(client.disconnect_calls, 1)
        self.assertFalse(self.service.status.snapshot()["online"])
        client.callback(None, HEARTBEAT_MESSAGE.encode())
        self.assertFalse(self.service.status.snapshot()["online"])
        self.assertFalse(hasattr(client, "write_gatt_char"))

    async def test_not_found_is_reported(self):
        self.service.address = "FF:FF:FF:FF:FF:FF"
        await self.service._attempt()
        snapshot = json.loads(self.path.read_text())
        self.assertEqual(snapshot["state"], "DISCONNECTED")
        self.assertIn("Service not found", snapshot["last_error"])
        self.assertIn(SERVICE_UUID, snapshot["last_error"])
        self.assertEqual(FakeClient.instances, [])

    async def test_adapter_forwarded_to_scan_and_client(self):
        self.service.adapter = "hci1"
        task = asyncio.create_task(self.service._attempt())
        await self.wait_until(lambda: self.service.status.snapshot()["online"])
        self.assertEqual(FakeScanner.calls[0]["adapter"], "hci1")
        self.assertEqual(FakeScanner.calls[0]["service_uuids"], [SERVICE_UUID])
        self.assertEqual(FakeClient.instances[0].kwargs["adapter"], "hci1")
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_hanging_scan_deadline_reports_error_then_retries(self):
        class HangingFirstScanner:
            count = 0
            cancelled = False

            @classmethod
            async def find_device_by_filter(cls, *args, **kwargs):
                cls.count += 1
                if cls.count == 1:
                    try:
                        await asyncio.sleep(30)
                    finally:
                        cls.cancelled = True
                return await FakeScanner.find_device_by_filter(*args, **kwargs)

        self.service._scanner = HangingFirstScanner
        self.service.scan_timeout_sec = 0.03
        self.service.retry_seconds = 0.1
        task = asyncio.create_task(self.service.run())
        await self.wait_until(lambda: self.service.status.snapshot()["state"] == "ERROR")
        self.assertIn("start/scan/stop exceeded", self.service.status.snapshot()["last_error"])
        self.assertFalse(self.service.status.snapshot()["online"])
        self.assertTrue(HangingFirstScanner.cancelled)
        await self.wait_until(lambda: self.service.status.snapshot()["online"])
        self.assertGreaterEqual(HangingFirstScanner.count, 2)
        await self.stop_task(task)

    async def test_periodic_publication_continues_during_blocked_scan(self):
        class SlowScanner:
            @staticmethod
            async def find_device_by_filter(*args, **kwargs):
                await asyncio.sleep(30)

        self.service._scanner = SlowScanner
        task = asyncio.create_task(self.service.run())
        await self.wait_until(self.path.exists)
        first = json.loads(self.path.read_text())["timestamp"]
        await asyncio.sleep(0.55)
        second = json.loads(self.path.read_text())
        self.assertNotEqual(first, second["timestamp"])
        self.assertEqual(second["state"], "SCANNING")
        self.assertFalse(second["online"])
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_scan_error_retries_without_adapter_reset(self):
        class BusyScanner:
            count = 0

            @classmethod
            async def find_device_by_filter(cls, *args, **kwargs):
                cls.count += 1
                if cls.count == 1:
                    raise RuntimeError("org.bluez.Error.InProgress")
                return await FakeScanner.find_device_by_filter(*args, **kwargs)

        self.service._scanner = BusyScanner
        task = asyncio.create_task(self.service.run())
        await self.wait_until(lambda: self.service.status.snapshot()["online"])
        self.assertGreaterEqual(BusyScanner.count, 2)
        await self.stop_task(task)

    async def test_disconnect_during_connect_never_accepts_notification(self):
        class DisconnectingClient(FakeClient):
            async def connect(self):
                self.is_connected = True
                self.disconnected_callback(self)
                self.is_connected = False

        self.service._client_factory = DisconnectingClient
        await self.service._attempt()
        self.assertFalse(self.service.status.snapshot()["online"])
        self.assertIsNone(DisconnectingClient.instances[-1].callback)

    async def test_disconnect_during_subscribe_invalidates_late_alive(self):
        class DisconnectingClient(FakeClient):
            async def start_notify(self, characteristic, callback):
                self.callback = callback
                self.is_connected = False
                self.disconnected_callback(self)
                callback(characteristic, HEARTBEAT_MESSAGE.encode())

        self.service._client_factory = DisconnectingClient
        await self.service._attempt()
        self.assertFalse(self.service.status.snapshot()["online"])
        self.assertEqual(self.service.status.snapshot()["valid_heartbeat_count"], 0)

    async def test_cancellation_during_connect_cleans_up_client(self):
        class SlowClient(FakeClient):
            async def connect(self):
                await asyncio.sleep(30)

        self.service._client_factory = SlowClient
        task = asyncio.create_task(self.service._attempt())
        await self.wait_until(lambda: bool(SlowClient.instances))
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(SlowClient.instances[-1].disconnect_calls, 1)
        self.assertFalse(self.service.status.snapshot()["online"])

    async def test_gatt_error_is_reported_then_valid_connection_recovers(self):
        class WrongServiceClient(FakeClient):
            count = 0

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                type(self).count += 1
                if type(self).count == 1:
                    self.services.get_service = lambda uuid: None

        self.service._client_factory = WrongServiceClient
        self.service.retry_seconds = 0.1
        task = asyncio.create_task(self.service.run())
        await self.wait_until(lambda: self.service.status.snapshot()["state"] == "ERROR")
        self.assertIn("service not found", self.service.status.snapshot()["last_error"])
        await self.wait_until(lambda: self.service.status.snapshot()["online"])
        self.assertIsNone(self.service.status.snapshot()["last_error"])
        await self.stop_task(task)


class ControlServiceSyncTests(unittest.TestCase):
    def test_gatt_validation_requires_service_characteristic_and_notify(self):
        client = FakeClient(None, lambda client: None)
        self.assertIs(ControlBleService._characteristic(client), client.characteristic)
        client.characteristic.properties = ["read", "write"]
        with self.assertRaisesRegex(ValueError, "notifications"):
            ControlBleService._characteristic(client)
        client.services.get_service = lambda uuid: None
        with self.assertRaisesRegex(ValueError, "service not found"):
            ControlBleService._characteristic(client)
        client.services.get_service = lambda uuid: SimpleNamespace(get_characteristic=lambda uuid: None)
        with self.assertRaisesRegex(ValueError, "not found in excavator service"):
            ControlBleService._characteristic(client)

    def test_address_selection_does_not_fall_back_to_wrong_same_name(self):
        service = ControlBleService(status_path="unused", address="AA:BB")
        advertisement = SimpleNamespace(local_name=DEVICE_NAME, service_uuids=[SERVICE_UUID])
        self.assertFalse(service._match_device(SimpleNamespace(address="CC:DD"), advertisement))
        self.assertTrue(service._match_device(SimpleNamespace(address="aa:bb"), advertisement))
        self.assertFalse(service._match_device(SimpleNamespace(address="AA:BB"),
            SimpleNamespace(local_name=DEVICE_NAME, service_uuids=[])))

    def test_advertised_uuid_matches_without_name_or_with_different_name(self):
        service = ControlBleService(status_path="unused")
        for name in (None, "DIFFERENT_NAME"):
            self.assertTrue(service._match_device(SimpleNamespace(name=name),
                SimpleNamespace(local_name=name, service_uuids=[SERVICE_UUID.upper()])))

    def test_exact_name_cannot_replace_missing_or_wrong_service_uuid(self):
        service = ControlBleService(status_path="unused")
        for uuids in (None, [], [CHARACTERISTIC_UUID]):
            self.assertFalse(service._match_device(SimpleNamespace(name=DEVICE_NAME),
                SimpleNamespace(local_name=DEVICE_NAME, service_uuids=uuids)))

    def test_discovery_deadline_includes_scanner_start_and_stop_allowance(self):
        service = ControlBleService(status_path="unused", scan_seconds=10)
        self.assertEqual(service.scan_timeout_sec, 17)

    def test_default_disabled_does_not_create_any_files(self):
        with tempfile.TemporaryDirectory() as temporary, patch.dict("os.environ", {}, clear=True):
            path = Path(temporary) / "control_status.json"
            self.assertIsNone(start_control_ble_service_from_env(path))
            self.assertEqual(list(path.parent.iterdir()), [])

    def test_nonfinite_timeouts_fall_back_to_defaults(self):
        for invalid in ("NaN", "inf", "-inf", "-1", "0", "bad"):
            service = ControlBleService(status_path="unused", heartbeat_timeout_sec=invalid,
                                        scan_seconds=invalid, retry_seconds=invalid)
            self.assertEqual(service.status.timeout, 3)
            self.assertEqual(service.scan_seconds, 10)
            self.assertEqual(service.retry_seconds, 3)

    def test_duplicate_owner_rejected_stop_published_and_restart_possible(self):
        class SlowScanner:
            @staticmethod
            async def find_device_by_filter(*args, **kwargs):
                await asyncio.sleep(30)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "control_status.json"
            first = ControlBleService(status_path=path, scanner=SlowScanner, client_factory=FakeClient)
            second = ControlBleService(status_path=path, scanner=SlowScanner, client_factory=FakeClient)
            try:
                first.start()
                thread = first._thread
                first.start()
                self.assertIs(first._thread, thread)
                with self.assertRaisesRegex(RuntimeError, "Another CONTROL"):
                    second.start()
                first.stop()
                self.assertFalse(thread.is_alive())
                self.assertEqual(json.loads(path.read_text())["state"], "STOPPED")
                second.start()
                self.assertTrue(second._thread.is_alive())
                second.stop()
                first.start()
                self.assertTrue(first._thread.is_alive())
            finally:
                first.stop()
                second.stop()
            self.assertFalse(json.loads(path.read_text())["online"])
            self.assertFalse(list(path.parent.glob("*.tmp")))


if __name__ == "__main__":
    unittest.main()
