"""Heartbeat receiver: abnormal TCP endings and stale connections.

MOCK TESTS ONLY: a localhost sender stands in for the Vision Jetson.  Nothing here proves that
the real Vision Jetson, the LAN or any ESP32 works.  Timing is scaled (COMM_LOST 1.0 s, idle 2.0 s)."""
import json
import socket
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src.watchdog import vision_heartbeat as vh


def frame(seq, boot="bootA", camera_ok=True, inference_ok=True, vision=None):
    return (json.dumps({
        "protocol_version": 1, "type": "VISION_HEARTBEAT", "node_id": "MOCK_TEST", "boot_id": boot, "seq": seq,
        "sent_at": "2026-11-03T09:00:00+09:00", "health": {"camera_ok": camera_ok, "inference_ok": inference_ok},
        "vision": vision or {}, "control_command": None}) + "\n").encode()


class ReceiverBase(unittest.TestCase):
    TIMEOUT = 1.0

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.sockets = []
        self.start()

    def start(self, **kw):
        kw.setdefault("allowed_peer", "127.0.0.1")
        self.service = vh.VisionHeartbeatReceiverService(
            bind_host="127.0.0.1", port=0, timeout_sec=self.TIMEOUT,
            status_path=Path(self.tmp.name) / "vision_status.json", **kw)
        self.service.start()
        self.addCleanup(self.service.stop)
        self.assertTrue(self.service.ready_event.wait(3))

    def connect(self):
        sock = socket.create_connection(("127.0.0.1", self.service.bound_port), timeout=2)
        self.sockets.append(sock)
        self.addCleanup(sock.close)
        return sock

    def snap(self):
        return self.service.status.snapshot()

    def count(self):
        return self.snap()["heartbeat_count"]

    def wait_for(self, predicate, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.05)
        return predicate()


class IdleAndTimeoutTests(ReceiverBase):
    def test_default_idle_is_comm_lost_timeout_plus_one_second(self):
        default = vh.VisionHeartbeatReceiverService(status_path=Path(self.tmp.name) / "x.json")
        self.assertEqual(default.status.timeout_sec, 3.5)
        self.assertEqual(default.idle_timeout_sec, 4.5)

    def test_idle_timeout_is_never_shorter_than_comm_lost_and_bad_values_fall_back(self):
        def make(value):
            return vh.VisionHeartbeatReceiverService(
                timeout_sec=3.5, idle_timeout_sec=value, status_path=Path(self.tmp.name) / "x.json").idle_timeout_sec
        self.assertEqual(make(1.0), 3.5)
        self.assertEqual(make(None), 4.5)
        self.assertEqual(make(-2), 4.5)
        self.assertEqual(make("x"), 4.5)
        self.assertEqual(make(6.0), 6.0)

    def test_normal_heartbeats_then_comm_lost_before_the_idle_limit(self):
        sock = self.connect()
        for seq in range(1, 4):
            sock.sendall(frame(seq))
            time.sleep(0.25)
        self.assertEqual(self.snap()["watchdog_status"], "NORMAL")
        self.assertEqual(self.count(), 3)
        self.assertTrue(self.wait_for(lambda: self.snap()["watchdog_status"] == "COMM_LOST", 2.5))
        # COMM_LOST (1.0 s) is reported while the connection (idle limit 2.0 s) is still open
        sock.settimeout(0.2)
        with self.assertRaises(socket.timeout):
            sock.recv(1)
        self.assertEqual(self.snap()["fault_component"], "COMMUNICATION")

    def test_silent_connection_is_closed_after_idle_limit(self):
        sock = self.connect()
        sock.sendall(frame(1))
        time.sleep(0.3)
        started = time.monotonic()
        sock.settimeout(5)
        self.assertEqual(sock.recv(1), b"")             # server closed it (orderly FIN)
        elapsed = time.monotonic() - started
        self.assertGreater(elapsed, 1.0)                 # not before COMM_LOST window passed
        self.assertLess(elapsed, 3.5)
        self.assertTrue(self.service._server_thread.is_alive())

    def test_stuck_old_connection_does_not_block_a_new_one(self):
        old = self.connect()
        old.sendall(frame(1))
        time.sleep(0.3)
        new = self.connect()
        seq = 1
        started = time.monotonic()
        served = False
        while time.monotonic() - started < 6 and not served:
            seq += 1
            new.sendall(frame(seq))
            time.sleep(0.25)
            served = self.count() > 1
        self.assertTrue(served, "new connection was never served")
        self.assertLess(time.monotonic() - started, 4.0)
        self.assertEqual(self.snap()["watchdog_status"], "NORMAL")

    def test_healthy_stream_with_hiccup_shorter_than_idle_limit_is_never_dropped(self):
        accepted = []
        original = self.service._receive_client
        self.service._receive_client = lambda c, p: (accepted.append(p), original(c, p))[1]
        sock = self.connect()
        for seq in range(1, 17):
            sock.sendall(frame(seq))
            time.sleep(1.4 if seq == 8 else 0.25)       # one 1.4 s gap: COMM_LOST for a moment, still connected
        self.assertEqual(self.count(), 16)
        self.assertEqual(len(accepted), 1)

    def test_slow_trickle_resets_the_idle_timer(self):
        sock = self.connect()
        data = frame(1)
        for byte in data[:-1]:
            sock.sendall(bytes([byte]))
            time.sleep(3.2 / len(data))                  # one frame spread over ~3 s (> idle limit 2.0 s)
        sock.sendall(data[-1:])
        self.assertTrue(self.wait_for(lambda: self.count() == 1, 1.0))


class AbnormalEndingTests(ReceiverBase):
    def test_rst_from_peer_does_not_kill_the_receiver(self):
        sock = self.connect()
        sock.sendall(frame(1))
        time.sleep(0.3)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        sock.close()                                      # sends RST
        time.sleep(0.8)
        self.assertTrue(self.service._server_thread.is_alive())
        again = self.connect()
        for seq in range(2, 5):
            again.sendall(frame(seq))
            time.sleep(0.2)
        self.assertEqual(self.count(), 4)
        self.assertEqual(self.snap()["watchdog_status"], "NORMAL")
        self.assertIsNone(self.snap()["last_error"])

    def test_accept_time_connection_error_does_not_kill_the_receiver(self):
        real = socket.socket

        class Flaky(real):
            raised = False

            def accept(self):
                if not Flaky.raised:
                    Flaky.raised = True
                    raise ConnectionAbortedError(103, "Software caused connection abort")
                return super().accept()

        with patch.object(socket, "socket", Flaky):
            self.start()
            time.sleep(0.8)
            self.assertTrue(Flaky.raised)
            self.assertTrue(self.service._server_thread.is_alive())
            sock = self.connect()
            sock.sendall(frame(1))
            self.assertTrue(self.wait_for(lambda: self.count() == 1, 2))

    def test_invalid_json_and_stale_seq_still_end_only_that_connection(self):
        bad = self.connect()
        bad.sendall(b"not json\n")
        time.sleep(0.4)
        self.assertIn("invalid heartbeat JSON", self.snap()["last_error"])
        self.assertTrue(self.service._server_thread.is_alive())
        good = self.connect()
        good.sendall(frame(5))
        good.sendall(frame(5))                            # seq does not advance -> protocol error
        time.sleep(0.4)
        self.assertEqual(self.count(), 1)
        self.assertIn("seq did not advance", self.snap()["last_error"])
        again = self.connect()
        again.sendall(frame(6))
        self.assertTrue(self.wait_for(lambda: self.count() == 2, 2))

    def test_peer_filter_is_unchanged(self):
        self.service.stop()
        self.start(allowed_peer="10.9.9.9")
        rejected = self.connect()
        time.sleep(0.5)
        self.assertEqual(self.count(), 0)
        self.assertIn("peer rejected", self.snap()["last_error"])
        self.assertTrue(self.service._server_thread.is_alive())


class RecoveryStateTests(ReceiverBase):
    """The recovery semantics must be exactly the existing ones."""

    def silence_until_idle_close(self, sock):
        sock.settimeout(6)
        self.assertEqual(sock.recv(1), b"")

    def test_same_boot_reconnect_requires_manual_reset_and_never_reenables_control(self):
        first = self.connect()
        first.sendall(frame(1))
        self.silence_until_idle_close(first)
        self.assertEqual(self.snap()["watchdog_status"], "COMM_LOST")
        second = self.connect()
        second.sendall(frame(2))                          # seq continues on the same boot
        self.assertTrue(self.wait_for(lambda: self.count() == 2, 2))
        state = self.snap()
        self.assertEqual(state["watchdog_status"], "NORMAL")
        self.assertIs(state["manual_reset_required"], True)
        self.assertIs(state["recovery_pending"], True)
        self.assertIs(state["control_reenable_allowed"], False)
        self.assertIsNone(state["control_command"])

    def test_new_boot_id_after_reconnect_is_a_restart_requiring_manual_reset(self):
        first = self.connect()
        first.sendall(frame(1, boot="bootA"))
        time.sleep(0.3)
        second = self.connect()                           # Vision restarted while the old link was stuck
        second.sendall(frame(1, boot="bootB"))
        self.assertTrue(self.wait_for(lambda: self.snap()["boot_id"] == "bootB", 4))
        state = self.snap()
        self.assertIs(state["manual_reset_required"], True)
        self.assertIs(state["recovery_pending"], True)

    def test_camera_and_inference_faults_are_still_distinguished(self):
        sock = self.connect()
        sock.sendall(frame(1, camera_ok=False))
        self.assertTrue(self.wait_for(lambda: self.count() == 1, 2))
        state = self.snap()
        self.assertEqual((state["watchdog_status"], state["fault_component"]), ("DEVICE_FAULT", "CAMERA"))
        sock.sendall(frame(2, inference_ok=False))
        self.assertTrue(self.wait_for(lambda: self.count() == 2, 2))
        self.assertEqual(self.snap()["fault_component"], "INFERENCE")
        self.assertIs(self.snap()["manual_reset_required"], True)

    def test_json_lines_split_coalesced_and_continuous(self):
        sock = self.connect()
        stream = b"".join(frame(seq) for seq in range(1, 7))
        for i in range(0, len(stream), 29):               # arbitrary fragmentation + coalesced frames
            sock.sendall(stream[i:i + 29])
            time.sleep(0.003)
        self.assertTrue(self.wait_for(lambda: self.count() == 6, 3))
        self.assertEqual(self.snap()["heartbeat_seq"], 6)
        self.assertEqual(self.snap()["watchdog_status"], "NORMAL")


if __name__ == "__main__":
    unittest.main()
