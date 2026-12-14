"""CONTROL reports carried by the existing Vision TCP heartbeat receiver."""
from copy import deepcopy
import json
from pathlib import Path
import socket
import tempfile
import time
import unittest

from src.watchdog.vision_heartbeat import (
    COMM_LOST, DEVICE_FAULT, NORMAL, STOPPED,
    VisionHeartbeatReceiverService, VisionHeartbeatStatus,
)


def report():
    return {
        "excavator_ble": {
            "enabled": True, "connected": True, "connection_state": "CONNECTED",
            "heartbeat_status": "ONLINE", "online": True, "fault": False,
            "last_heartbeat_at": "2026-11-06T03:00:00+00:00", "heartbeat_age_sec": 0.4,
            "heartbeat_count": 120, "heartbeat_timeout_sec": 3.0,
            "last_heartbeat_error": None, "status": "ONLINE", "pending": False,
            "command": "DANGER", "episode_id": "예시-에피소드-ID", "last_sent": "DANGER",
            "last_error": None, "ack_verified": False,
        },
        "control_connected": True, "control_status": "ONLINE",
        "hazard_latched": True, "restriction_required": True,
    }


def frame(seq=1, *, camera=True, boot_id="boot-a", vision=None):
    return {
        "protocol_version": 1, "type": "VISION_HEARTBEAT", "seq": seq,
        "boot_id": boot_id, "sent_at": "2026-11-06T03:00:00+00:00",
        "health": {"camera_ok": camera, "inference_ok": True},
        "vision": report() if vision is None else vision,
        "control_command": "ALLOW",  # Never becomes a receiver command.
    }


class ControlHeartbeatReceiverTests(unittest.TestCase):
    def setUp(self):
        self.clock = [100.0]
        self.status = VisionHeartbeatStatus(
            mono=lambda: self.clock[0], wall=lambda: "2026-11-06T03:00:00+00:00")

    def accept(self, payload):
        self.status.on_heartbeat(payload, "192.168.100.1")
        return self.status.snapshot()

    def test_accepted_control_report_is_preserved_without_control_permission(self):
        original = frame()
        before = deepcopy(original)
        snap = self.accept(original)
        self.assertEqual(snap["vision"], report())
        self.assertEqual(original, before)
        self.assertEqual(snap["watchdog_status"], NORMAL)
        self.assertEqual(snap["vision"]["excavator_ble"]["command"], "DANGER")
        self.assertFalse(snap["vision"]["excavator_ble"]["ack_verified"])
        self.assertFalse(snap["control_reenable_allowed"])
        self.assertIsNone(snap["control_command"])
        # The additional CONTROL evidence does not overwrite the existing
        # watchdog's hazard/event interpretation or invent an emergency.
        self.assertFalse(snap["hazard_latched"])
        self.assertEqual(snap["event"], "NONE")

    def test_snapshot_and_input_mutations_cannot_change_accepted_evidence(self):
        original = frame()
        snap = self.accept(original)
        original["vision"]["excavator_ble"]["connected"] = False
        original["vision"]["hazard_latched"] = False
        snap["vision"]["excavator_ble"]["command"] = "ALLOW"
        snap["vision"]["restriction_required"] = False
        unchanged = self.status.snapshot()["vision"]
        self.assertEqual(unchanged, report())

    def test_only_controller_keys_are_copied(self):
        original = report()
        original.update(status="DANGER", event="EXCAVATOR_DANGER", reset_allowed=True,
                        private_field="not part of the CONTROL report", control_command="ALLOW")
        snap = self.accept(frame(vision=original))
        self.assertEqual(snap["vision"], report())
        self.assertTrue(snap["hazard_latched"])
        self.assertIsNone(snap["control_command"])
        self.assertFalse(snap["control_reenable_allowed"])

    def test_new_frame_without_control_discards_previous_report(self):
        self.accept(frame())
        snap = self.accept(frame(2, vision={"status": "SAFE"}))
        self.assertEqual(snap["vision"], {})
        self.assertEqual(snap["heartbeat_seq"], 2)
        self.assertEqual(snap["watchdog_status"], NORMAL)

    def test_partial_new_report_does_not_merge_old_healthy_fields(self):
        self.accept(frame())
        snap = self.accept(frame(2, vision={"excavator_ble": {"connected": False}}))
        self.assertEqual(snap["vision"], {"excavator_ble": {"connected": False}})
        self.assertNotIn("control_connected", snap["vision"])

    def test_malformed_report_is_preserved_for_consumer_validation(self):
        for index, malformed in enumerate((None, [], "ONLINE", 1), start=1):
            with self.subTest(value=malformed):
                value = {"excavator_ble": malformed, "control_connected": "true"}
                snap = self.accept(frame(index, vision=value))
                self.assertEqual(snap["vision"], value)
                self.assertEqual(snap["watchdog_status"], NORMAL)

    def test_replay_and_protocol_errors_cannot_refresh_or_replace_control(self):
        self.accept(frame())
        self.clock[0] += 1.5
        wrong = frame(vision={"excavator_ble": {"connected": False}})
        for invalid in (wrong, {**frame(2), "protocol_version": 99}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError) as raised:
                    self.status.on_heartbeat(invalid, "192.168.100.1")
                self.status.on_protocol_error(raised.exception)
                snap = self.status.snapshot()
                self.assertEqual(snap["vision"], report())
                self.assertEqual(snap["heartbeat_seq"], 1)
                self.assertEqual(snap["heartbeat_count"], 1)
                self.assertEqual(snap["heartbeat_age_sec"], 1.5)

    def test_camera_fault_preserves_controller_report_and_history(self):
        snap = self.accept(frame(camera=False))
        self.assertEqual(snap["watchdog_status"], DEVICE_FAULT)
        self.assertEqual(snap["vision"], report())
        self.assertTrue(snap["manual_reset_required"])
        recovered = self.accept(frame(2))
        self.assertEqual(recovered["watchdog_status"], NORMAL)
        self.assertTrue(recovered["manual_reset_required"])
        self.assertTrue(recovered["recovery_pending"])
        self.assertFalse(recovered["control_reenable_allowed"])

    def test_retained_report_does_not_refresh_receiver_age_after_loss_or_stop(self):
        self.accept(frame())
        self.clock[0] += 4.0
        lost = self.status.snapshot()
        self.assertEqual(lost["watchdog_status"], COMM_LOST)
        self.assertEqual(lost["heartbeat_age_sec"], 4.0)
        self.assertEqual(lost["vision"]["excavator_ble"]["heartbeat_age_sec"], 0.4)
        self.status.on_stopped()
        stopped = self.status.snapshot()
        self.assertEqual(stopped["watchdog_status"], STOPPED)
        self.assertEqual(stopped["vision"], report())
        self.assertFalse(stopped["online"])

    def test_restart_never_reuses_previous_controller_status(self):
        previous = self.accept(frame(camera=False))
        restarted = VisionHeartbeatStatus(initial_snapshot=previous)
        snap = restarted.snapshot()
        self.assertEqual(snap["vision"], {})
        self.assertTrue(snap["manual_reset_required"])
        self.assertFalse(snap["control_reenable_allowed"])


class ControlHeartbeatTransportTests(unittest.TestCase):
    def test_real_local_tcp_frame_reaches_atomic_status_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            status_path = Path(temporary) / "vision_status.json"
            receiver = VisionHeartbeatReceiverService(
                bind_host="127.0.0.1", port=0, allowed_peer="127.0.0.1",
                status_path=status_path)
            try:
                receiver.start()
                self.assertTrue(receiver.ready_event.wait(1))
                self.assertIsNotNone(receiver.bound_port)
                with socket.create_connection(("127.0.0.1", receiver.bound_port), timeout=1) as client:
                    client.sendall((json.dumps(frame()) + "\n").encode())
                    deadline = time.monotonic() + 2
                    snap = {}
                    while time.monotonic() < deadline:
                        if status_path.exists():
                            snap = json.loads(status_path.read_text())
                            if snap.get("heartbeat_seq") == 1:
                                break
                        time.sleep(.01)
                    self.assertEqual(snap["heartbeat_seq"], 1)
                    self.assertEqual(snap["vision"], report())
                    self.assertIsNone(snap["control_command"])
                    self.assertFalse(snap["control_reenable_allowed"])
            finally:
                receiver.stop()


if __name__ == "__main__":
    unittest.main()
