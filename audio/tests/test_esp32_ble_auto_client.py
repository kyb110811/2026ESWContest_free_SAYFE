import asyncio
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.sensors.esp32_ble_auto_client import (
    Esp32BleAutoClient,
    GasTelemetryStreamDecoder,
    choose_discovered_device,
    parse_gas_telemetry,
)


class GasTelemetryParserTests(unittest.TestCase):
    def test_parses_observed_payload(self):
        reading = parse_gas_telemetry(b"STATUS=NORMAL,MQ=284,MOTOR=0\r\n")
        self.assertIsNotNone(reading)
        self.assertEqual((reading.status, reading.mq, reading.motor), ("NORMAL", 284, 0))

    def test_does_not_invent_missing_fields(self):
        self.assertIsNone(parse_gas_telemetry("STATUS=NORMAL,MQ=284"))
        self.assertIsNone(parse_gas_telemetry("MQ=284,MOTOR=0"))

    def test_accepts_whitespace_and_signed_integer(self):
        reading = parse_gas_telemetry(" STATUS = SENSOR_STATE , MQ = -1 , MOTOR = 1 ")
        self.assertEqual(
            (reading.status, reading.mq, reading.motor),
            ("SENSOR_STATE", -1, 1),
        )


class StreamDecoderTests(unittest.TestCase):
    def test_reassembles_fragmented_notification(self):
        decoder = GasTelemetryStreamDecoder()
        self.assertEqual(decoder.feed(b"STATUS=NORMAL,MQ="), [])
        readings = decoder.feed(b"283,MOTOR=0")
        self.assertEqual(len(readings), 1)
        self.assertEqual((readings[0].mq, readings[0].motor), (283, 0))

    def test_splits_multiple_frames(self):
        decoder = GasTelemetryStreamDecoder()
        readings = decoder.feed(
            "STATUS=NORMAL,MQ=284,MOTOR=0\n"
            "STATUS=NORMAL,MQ=283,MOTOR=0\n"
        )
        self.assertEqual([reading.mq for reading in readings], [284, 283])


class DeviceSelectionTests(unittest.TestCase):
    @staticmethod
    def _entry(address, name, service_uuids=()):
        device = SimpleNamespace(address=address, name=name)
        advertisement = SimpleNamespace(
            local_name=name,
            service_uuids=list(service_uuids),
        )
        return device, advertisement

    def test_exact_mac_wins(self):
        entries = {
            "name": self._entry(
                "AA:AA:AA:AA:AA:AA",
                "ESP32C3_MQ",
                ["4fafc201-1fb5-459e-8fcc-c5c9c331914b"],
            ),
            "mac": self._entry("AA:BB:CC:DD:EE:02", "other"),
        }
        device, matched_by = choose_discovered_device(
            entries,
            "AA:BB:CC:DD:EE:02",
            "ESP32C3_MQ",
            "4fafc201-1fb5-459e-8fcc-c5c9c331914b",
        )
        self.assertEqual(device.address, "AA:BB:CC:DD:EE:02")
        self.assertEqual(matched_by, "mac")

    def test_name_and_service_fallback(self):
        entries = {
            "device": self._entry(
                "11:22:33:44:55:66",
                "ESP32C3_MQ",
                ["4fafc201-1fb5-459e-8fcc-c5c9c331914b"],
            )
        }
        device, matched_by = choose_discovered_device(
            entries,
            "AA:BB:CC:DD:EE:02",
            "ESP32C3_MQ",
            "4fafc201-1fb5-459e-8fcc-c5c9c331914b",
        )
        self.assertEqual(device.address, "11:22:33:44:55:66")
        self.assertEqual(matched_by, "name+service")


class AutoReconnectTests(unittest.IsolatedAsyncioTestCase):
    def _fake_bleak(self, scan_results):
        state = SimpleNamespace(scans=0, connections=0, writes=0)
        characteristic = SimpleNamespace(properties=["read", "notify"])

        class FakeService:
            def get_characteristic(self, _uuid):
                return characteristic

        class FakeServices:
            def get_service(self, _uuid):
                return FakeService()

        class FakeScanner:
            @classmethod
            async def discover(cls, timeout, return_adv):
                self.assertTrue(return_adv)
                index = min(state.scans, len(scan_results) - 1)
                state.scans += 1
                return scan_results[index]

        class FakeClient:
            def __init__(self, device, disconnected_callback, timeout):
                self.address = device.address
                self.disconnected_callback = disconnected_callback
                self.is_connected = False
                self.services = FakeServices()

            async def __aenter__(self):
                state.connections += 1
                self.is_connected = True
                return self

            async def __aexit__(self, *_args):
                self.is_connected = False

            async def start_notify(self, _uuid, handler):
                handler(None, bytearray(b"STATUS=NORMAL,MQ=284,MOTOR=0"))
                self.is_connected = False
                self.disconnected_callback(self)

            async def stop_notify(self, _uuid):
                pass

            async def write_gatt_char(self, *_args, **_kwargs):
                state.writes += 1
                raise AssertionError("receive-only client must never write")

        module = types.ModuleType("bleak")
        module.BleakClient = FakeClient
        module.BleakScanner = FakeScanner
        return module, state

    @staticmethod
    def _discovered():
        device = SimpleNamespace(
            address="AA:BB:CC:DD:EE:02",
            name="ESP32C3_MQ",
        )
        advertisement = SimpleNamespace(
            local_name="ESP32C3_MQ",
            service_uuids=["4fafc201-1fb5-459e-8fcc-c5c9c331914b"],
        )
        return {device.address: (device, advertisement)}

    async def test_device_appearing_after_first_scan_is_recovered(self):
        module, state = self._fake_bleak([{}, self._discovered()])
        readings = []
        client = Esp32BleAutoClient(
            lambda reading: (readings.append(reading), client.request_stop()),
            scan_seconds=0.01,
            retry_seconds=0,
        )
        with patch.dict(sys.modules, {"bleak": module}):
            await asyncio.wait_for(client.run_forever(), timeout=1)
        self.assertGreaterEqual(state.scans, 2)
        self.assertEqual(len(readings), 1)
        self.assertEqual(state.writes, 0)

    async def test_disconnect_causes_rescan_and_reconnect(self):
        module, state = self._fake_bleak([self._discovered()])
        readings = []

        def receive(reading):
            readings.append(reading)
            if len(readings) == 2:
                client.request_stop()

        client = Esp32BleAutoClient(
            receive,
            scan_seconds=0.01,
            retry_seconds=0,
        )
        with patch.dict(sys.modules, {"bleak": module}):
            await asyncio.wait_for(client.run_forever(), timeout=1)
        self.assertEqual(state.connections, 2)
        self.assertGreaterEqual(state.scans, 2)
        self.assertEqual([reading.mq for reading in readings], [284, 284])
        self.assertEqual(state.writes, 0)


if __name__ == "__main__":
    unittest.main()
