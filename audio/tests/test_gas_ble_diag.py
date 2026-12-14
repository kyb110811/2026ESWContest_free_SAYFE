import asyncio
import json
import sys
import tempfile
import threading
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from src.sensors.esp32_ble_receiver import (
    BleDiagLog,
    Esp32BleGasReceiver,
    describe_error,
)


class DescribeErrorTests(unittest.TestCase):
    def test_empty_message_still_has_type_and_repr(self):
        d = describe_error(asyncio.TimeoutError())
        self.assertEqual(d["type"], "TimeoutError")
        self.assertIn("Error()", d["repr"])
        self.assertEqual(d["message"], "")
        self.assertEqual(d["kind"], "TIMEOUT")

    def test_att_error(self):
        d = describe_error(Exception(
            "org.bluez.Error.Failed: Operation failed with ATT error: 0x0e (Unlikely Error)"))
        self.assertEqual((d["kind"], d["att_code"], d["hci_code"]), ("ATT", "0x0e", None))
        self.assertEqual(d["bluez_error"], "org.bluez.Error.Failed")

    def test_hci_error(self):
        d = describe_error(Exception("Connection failed with HCI status 0x3e"))
        self.assertEqual((d["kind"], d["hci_code"], d["att_code"]), ("HCI", "0x3e", None))

    def test_unknown_is_other_not_a_claim(self):
        self.assertEqual(describe_error(ValueError("x"))["kind"], "OTHER")


class DiagLogTests(unittest.TestCase):
    def test_writes_json_lines(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "gas_ble.log"
            BleDiagLog(path).event("connect", "ok", mac="m")
            row = json.loads(path.read_text().splitlines()[0])
            self.assertEqual((row["stage"], row["result"], row["mac"]), ("connect", "ok", "m"))

    def test_unwritable_path_never_raises(self):
        log = BleDiagLog("/proc/nope/gas_ble.log")
        log.event("connect", "ok")
        BleDiagLog(None).event("connect", "ok")


def install_fake_bleak(behavior):
    class FakeClient:
        def __init__(self, mac, disconnected_callback=None, timeout=None):
            self.cb = disconnected_callback
            self.is_connected = False

        async def __aenter__(self):
            if behavior == "connect_timeout":
                raise asyncio.TimeoutError()
            self.is_connected = True
            return self

        async def __aexit__(self, *a):
            self.is_connected = False

        async def start_notify(self, uuid, handler):
            if behavior == "notify_att":
                raise Exception("Operation failed with ATT error: 0x0e (Unlikely Error)")
            handler(None, bytearray(b"STATUS=OK,MQ=281"))
            self.is_connected = False  # link drops right after one notify
            self.cb(self)

        async def stop_notify(self, uuid):
            pass

    module = types.ModuleType("bleak")
    module.BleakClient = FakeClient
    return patch.dict(sys.modules, {"bleak": module})


def run_receiver(behavior):
    tmp = tempfile.TemporaryDirectory()
    status = Path(tmp.name) / "gas_status.json"
    calls = []
    r = Esp32BleGasReceiver(calls.append, status_path=status, retry_seconds=0.1)

    async def go():
        task = asyncio.create_task(r._run())
        await asyncio.sleep(0.4)
        r._stop_event.set()
        await task

    with install_fake_bleak(behavior):
        asyncio.run(go())
    rows = [json.loads(l) for l in (Path(tmp.name) / "gas_ble.log").read_text().splitlines()]
    return tmp, r, rows


class StageTests(unittest.TestCase):
    def test_connect_failure_with_empty_message(self):
        tmp, r, rows = run_receiver("connect_timeout")
        with tmp:
            fails = [x for x in rows if x["result"] == "fail"]
            self.assertTrue(fails)
            self.assertEqual(fails[0]["stage"], "connect")
            self.assertEqual(fails[0]["type"], "TimeoutError")
            snap = r.monitor.snapshot()
            self.assertEqual(snap["last_error_stage"], "connect")
            self.assertEqual(snap["last_error_type"], "TimeoutError")
            self.assertTrue(snap["last_error"].startswith("connect: TimeoutError:"))
            self.assertEqual(snap["watchdog_status"], "ERROR")

    def test_start_notify_failure_is_distinguished(self):
        tmp, r, rows = run_receiver("notify_att")
        with tmp:
            self.assertIn(("connect", "ok"), [(x["stage"], x["result"]) for x in rows])
            fail = [x for x in rows if x["result"] == "fail"][0]
            self.assertEqual((fail["stage"], fail["kind"], fail["att_code"]),
                             ("start_notify", "ATT", "0x0e"))
            self.assertEqual(r.monitor.snapshot()["last_error_att_code"], "0x0e")

    def test_link_drop_after_notify_recorded_as_facts(self):
        tmp, r, rows = run_receiver("drop_after_notify")
        with tmp:
            ended = [x for x in rows if x["stage"] == "wait" and x["result"] == "ended"][0]
            self.assertTrue(ended["disconnected_callback"])
            self.assertEqual(ended["notifications"], 1)
            self.assertNotIn("peer", json.dumps(ended))  # no initiator claim
            self.assertEqual(r.monitor.snapshot()["valid_count"] >= 1, True)


if __name__ == "__main__":
    unittest.main()
