"""KO Fast Path preemption, with a fake aplay (no audio device, no hardware)."""
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from src.audio import korean_auracast_output as ko


class _FakeStdin:
    def __init__(self):
        self.writes = []
        self.release = None  # optional gate to hold the consumer

    def write(self, data):
        if self.release is not None:
            self.release.wait(5)
        self.writes.append(data)

    def flush(self):
        pass

    def close(self):
        pass


class _FakeProc:
    def __init__(self, *a, **k):
        self.stdin = _FakeStdin()

    def poll(self):
        return None

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


def _wav(directory, name, seconds, value):
    path = Path(directory) / name
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(ko.TARGET_RATE)
        w.writeframes(int(value).to_bytes(2, "little", signed=True) * int(ko.TARGET_RATE * seconds))
    return path


class KoreanPreemptTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        import threading
        with patch.object(ko.subprocess, "Popen", _FakeProc):
            self.pb = ko.KoreanAuracastPlayback()
        self.addCleanup(self.pb.stop)
        self.gate = threading.Event()
        self.pb._process.stdin.release = self.gate  # hold consumer: deterministic queue
        self.addCleanup(self.gate.set)  # runs before pb.stop()

    def test_emergency_discards_general_and_is_not_queued_behind_it(self):
        general = _wav(self.tmp.name, "general.wav", 2.0, 1000)
        alert = _wav(self.tmp.name, "gas.wav", 0.5, 2000)
        self.pb.enqueue_wav(general)
        time.sleep(0.05)
        general_before = self.pb._queue.qsize()
        self.assertGreater(general_before, 150)
        n = self.pb.enqueue_wav(alert, emergency=True)
        self.assertEqual(n, 50)
        self.assertEqual(self.pb._queue.qsize(), 0)          # general gone
        self.assertEqual(len(self.pb._emergency), 50)
        self.gate.set()
        time.sleep(0.4)
        out = self.pb._process.stdin.writes
        # first non-silent chunk after the (at most one in-flight) general chunk
        # must be the alert, and no general chunk may follow it.
        values = [c[:2] for c in out]
        first_alert = values.index((2000).to_bytes(2, "little", signed=True))
        self.assertNotIn((1000).to_bytes(2, "little", signed=True), values[first_alert:])

    def test_second_emergency_does_not_delete_first(self):
        a = _wav(self.tmp.name, "gas.wav", 0.5, 2000)
        b = _wav(self.tmp.name, "equip.wav", 0.5, 3000)
        self.pb.enqueue_wav(a, emergency=True)
        self.pb.enqueue_wav(b, emergency=True)
        self.assertEqual(len(self.pb._emergency), 100)

    def test_same_emergency_repeat_is_ignored_while_pending(self):
        a = _wav(self.tmp.name, "gas.wav", 0.5, 2000)
        self.assertEqual(self.pb.enqueue_wav(a, emergency=True), 50)
        self.assertEqual(self.pb.enqueue_wav(a, emergency=True), 0)
        self.assertEqual(len(self.pb._emergency), 50)

    def test_general_after_emergency_still_plays_after_it(self):
        a = _wav(self.tmp.name, "gas.wav", 0.3, 2000)
        g = _wav(self.tmp.name, "next.wav", 0.3, 1000)
        self.pb.enqueue_wav(a, emergency=True)
        self.pb.enqueue_wav(g)                      # new normal speech
        self.assertGreaterEqual(self.pb._queue.qsize(), 29)  # one chunk may be in flight
        self.gate.set()
        time.sleep(0.5)
        values = [c[:2] for c in self.pb._process.stdin.writes]
        a_v, g_v = (2000).to_bytes(2, "little", signed=True), (1000).to_bytes(2, "little", signed=True)
        values = values[1:]  # consumer may already hold one 10 ms chunk (get() timeout)
        self.assertLess(values.index(a_v), values.index(g_v))

    def test_emergency_active_window(self):
        self.assertFalse(self.pb.emergency_active())
        a = _wav(self.tmp.name, "gas.wav", 0.3, 2000)
        self.pb.enqueue_wav(a, emergency=True)
        self.assertTrue(self.pb.emergency_active())
        self.gate.set()
        time.sleep(0.8)
        self.assertFalse(self.pb.emergency_active())

    def test_default_enqueue_unchanged(self):
        g = _wav(self.tmp.name, "g.wav", 0.2, 1000)
        self.assertEqual(self.pb.enqueue_wav(g), 20)
        self.assertEqual(len(self.pb._emergency), 0)


if __name__ == "__main__":
    unittest.main()
