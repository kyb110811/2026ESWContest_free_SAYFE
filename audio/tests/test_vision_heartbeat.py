import json
import tempfile
import time
import unittest
from pathlib import Path

from src.watchdog.vision_heartbeat import (
    COMM_LOST,
    DEVICE_FAULT,
    NORMAL,
    NewlineJsonDecoder,
    VisionHealthProbe,
    VisionHeartbeatReceiverService,
    VisionHeartbeatSender,
    VisionHeartbeatStatus,
)


class FakeClock:
    def __init__(self):
        self.value = 100.0

    def __call__(self):
        return self.value


def payload(seq=1, *, camera=True, inference=True, boot_id="boot-a"):
    return {
        "protocol_version": 1,
        "type": "VISION_HEARTBEAT",
        "node_id": "vision-jetson",
        "boot_id": boot_id,
        "seq": seq,
        "sent_at": "2026-10-31T15:00:00+09:00",
        "health": {
            "camera_ok": camera,
            "inference_ok": inference,
            "camera_age_sec": 0.1,
            "inference_age_sec": 0.1,
            "frame_seq": seq * 10,
            "fps": 20.0,
            "inference_ms": 30.0,
        },
        "vision": {"status": "SAFE"},
        "control_command": None,
    }


class DecoderTests(unittest.TestCase):
    def test_split_and_coalesced_frames(self):
        decoder = NewlineJsonDecoder()
        first = (json.dumps(payload()) + "\n").encode()
        second = (json.dumps(payload(2)) + "\n").encode()
        self.assertEqual(decoder.feed(first[:12]), [])
        messages = decoder.feed(first[12:] + second)
        self.assertEqual([message["seq"] for message in messages], [1, 2])


class VisionHeartbeatStatusTests(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.status = VisionHeartbeatStatus(
            timeout_sec=3.5,
            mono=self.clock,
            wall=lambda: "WALL",
        )

    def test_normal_heartbeat_is_monitoring_only(self):
        self.status.on_heartbeat(payload(), "192.168.100.1")
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["watchdog_status"], NORMAL)
        self.assertTrue(snapshot["online"])
        self.assertFalse(snapshot["control_reenable_allowed"])
        self.assertIsNone(snapshot["control_command"])

    def test_camera_and_inference_faults_are_distinguished(self):
        self.status.on_heartbeat(payload(camera=False), "192.168.100.1")
        camera = self.status.snapshot()
        self.assertEqual(camera["watchdog_status"], DEVICE_FAULT)
        self.assertEqual(camera["fault_component"], "CAMERA")
        self.status.on_heartbeat(payload(2, inference=False), "192.168.100.1")
        inference = self.status.snapshot()
        self.assertEqual(inference["watchdog_status"], DEVICE_FAULT)
        self.assertEqual(inference["fault_component"], "INFERENCE")

    def test_timeout_is_comm_lost_not_normal(self):
        self.status.on_heartbeat(payload(), "192.168.100.1")
        self.clock.value += 3.6
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["watchdog_status"], COMM_LOST)
        self.assertFalse(snapshot["online"])
        self.assertEqual(snapshot["fault_component"], "COMMUNICATION")

    def test_missing_initial_heartbeat_becomes_comm_lost(self):
        self.clock.value += 3.6
        snapshot = self.status.snapshot()
        self.assertEqual(snapshot["watchdog_status"], COMM_LOST)
        self.assertFalse(snapshot["online"])
        self.assertEqual(snapshot["fault_component"], "COMMUNICATION")
        self.assertEqual(
            self.status.snapshot()["fault_component"], "COMMUNICATION"
        )

    def test_recovery_does_not_authorize_control(self):
        self.status.on_heartbeat(payload(), "192.168.100.1")
        self.clock.value += 4.0
        self.assertEqual(self.status.snapshot()["watchdog_status"], COMM_LOST)
        self.status.on_heartbeat(payload(2), "192.168.100.1")
        recovered = self.status.snapshot()
        self.assertEqual(recovered["watchdog_status"], NORMAL)
        self.assertTrue(recovered["recovery_pending"])
        self.assertTrue(recovered["manual_reset_required"])
        self.assertFalse(recovered["control_reenable_allowed"])
        self.assertIn("MANUAL RESET REQUIRED", recovered["detail"])

    def test_duplicate_sequence_is_rejected(self):
        self.status.on_heartbeat(payload(), "192.168.100.1")
        with self.assertRaises(ValueError):
            self.status.on_heartbeat(payload(), "192.168.100.1")

    def test_restart_preserves_manual_reset_latch(self):
        restarted = VisionHeartbeatStatus(
            timeout_sec=3.5,
            mono=self.clock,
            wall=lambda: "WALL",
            initial_snapshot={
                "boot_id": "boot-a",
                "manual_reset_required": True,
                "recovery_pending": True,
            },
        )
        restarted.on_heartbeat(payload(100, boot_id="boot-a"), "192.168.100.1")
        snapshot = restarted.snapshot()
        self.assertTrue(snapshot["manual_reset_required"])
        self.assertTrue(snapshot["recovery_pending"])
        self.assertFalse(snapshot["control_reenable_allowed"])

    def test_restart_does_not_invent_manual_reset_latch(self):
        restarted = VisionHeartbeatStatus(
            timeout_sec=3.5,
            mono=self.clock,
            wall=lambda: "WALL",
            initial_snapshot={"manual_reset_required": False, "recovery_pending": False},
        )
        restarted.on_heartbeat(payload(), "192.168.100.1")
        snapshot = restarted.snapshot()
        self.assertFalse(snapshot["manual_reset_required"])
        self.assertFalse(snapshot["recovery_pending"])


class VisionHeartbeatPersistenceTests(unittest.TestCase):
    def test_receiver_loads_only_true_latch_fields_from_previous_status(self):
        with tempfile.TemporaryDirectory() as temporary:
            status_path = Path(temporary) / "vision_status.json"
            status_path.write_text(json.dumps({
                "boot_id": "boot-a",
                "manual_reset_required": True,
                "recovery_pending": True,
                "control_reenable_allowed": True,
            }), encoding="utf-8")
            receiver = VisionHeartbeatReceiverService(
                bind_host="127.0.0.1",
                port=0,
                allowed_peer="127.0.0.1",
                status_path=status_path,
            )
            snapshot = receiver.status.snapshot()
            self.assertTrue(snapshot["manual_reset_required"])
            self.assertTrue(snapshot["recovery_pending"])
            self.assertFalse(snapshot["control_reenable_allowed"])


class ProbeTests(unittest.TestCase):
    def test_inference_stall_is_detected_while_process_can_keep_running(self):
        clock = FakeClock()
        probe = VisionHealthProbe(component_timeout_sec=2.5, mono=clock)
        probe.mark_camera_frame()
        probe.mark_inference_complete(fps=20.0, inference_ms=30.0)
        self.assertTrue(probe.snapshot()["inference_ok"])
        clock.value += 2.6
        probe.mark_camera_frame()
        snapshot = probe.snapshot()
        self.assertTrue(snapshot["camera_ok"])
        self.assertFalse(snapshot["inference_ok"])


class SenderReceiverIntegrationTests(unittest.TestCase):
    def test_sender_receiver_normal_then_comm_lost(self):
        with tempfile.TemporaryDirectory() as temporary:
            status_path = Path(temporary) / "vision_status.json"
            receiver = VisionHeartbeatReceiverService(
                bind_host="127.0.0.1",
                port=0,
                allowed_peer="127.0.0.1",
                timeout_sec=0.35,
                status_path=status_path,
            )
            receiver.start()
            self.assertTrue(receiver.ready_event.wait(1.0))
            if receiver.bound_port is None:
                error = receiver.status.snapshot().get("last_error") or ""
                if "Operation not permitted" in str(error):
                    receiver.stop()
                    self.skipTest("sandbox does not permit TCP sockets")
            self.assertIsNotNone(receiver.bound_port)

            probe = VisionHealthProbe(component_timeout_sec=2.0)
            probe.mark_camera_frame()
            probe.mark_inference_complete(fps=20.0, inference_ms=30.0)
            sender = VisionHeartbeatSender(
                probe,
                target_host="127.0.0.1",
                target_port=receiver.bound_port,
                interval_sec=0.05,
            )
            try:
                sender.start()
                deadline = time.monotonic() + 1.0
                while time.monotonic() < deadline:
                    if receiver.status.snapshot()["watchdog_status"] == NORMAL:
                        break
                    time.sleep(0.02)
                self.assertEqual(
                    receiver.status.snapshot()["watchdog_status"], NORMAL
                )
                sender.stop()
                time.sleep(0.4)
                lost = receiver.status.snapshot()
                self.assertEqual(lost["watchdog_status"], COMM_LOST)
                self.assertFalse(lost["control_reenable_allowed"])
            finally:
                sender.stop()
                receiver.stop()


if __name__ == "__main__":
    unittest.main()
