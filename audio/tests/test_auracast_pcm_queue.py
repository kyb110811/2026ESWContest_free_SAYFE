import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave
from pathlib import Path

import numpy as np

from src.audio.auracast_output import AuracastPlaybackQueue, PCM_FRAMES_PER_CHUNK


def write_mono_wav(path: Path, value: int) -> None:
    samples = np.full(PCM_FRAMES_PER_CHUNK, value, dtype="<i2")
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        wav.writeframes(samples.tobytes())


class FakeStdin:
    def __init__(self) -> None:
        self.frames: list[tuple[float, bytes]] = []
        self.closed = False

    def write(self, data: bytes) -> None:
        self.frames.append((time.monotonic(), bytes(data)))

    def flush(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


class FakeAplay:
    def __init__(self) -> None:
        self.stdin = FakeStdin()
        self.terminated = False

    def poll(self):
        return 0 if self.terminated else None

    def wait(self, timeout=None):
        self.terminated = True
        return 0

    def terminate(self) -> None:
        self.terminated = True


class AuracastPcmQueueTest(unittest.TestCase):
    def setUp(self) -> None:
        self.frames: list[bytes] = []
        self.playback = AuracastPlaybackQueue(sink=self.frames.append)
        self.tmp = tempfile.TemporaryDirectory()
        self.zh_wav = Path(self.tmp.name) / "zh.wav"
        self.vi_wav = Path(self.tmp.name) / "vi.wav"
        write_mono_wav(self.zh_wav, 1000)
        write_mono_wav(self.vi_wav, 2000)

    def tearDown(self) -> None:
        self.playback.stop()
        self.tmp.cleanup()

    def wait_for_frame(self) -> np.ndarray:
        deadline = time.monotonic() + 1
        while not self.frames and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertTrue(self.frames, "PCM consumer did not output a frame")
        return np.frombuffer(self.frames[-1], dtype="<i2").reshape(-1, 2)

    def test_zh_starts_without_waiting_for_vi(self) -> None:
        self.playback.enqueue_wav("zh", self.zh_wav)
        stereo = self.wait_for_frame()
        self.assertTrue(np.all(stereo[:, 0] == 1000))
        self.assertTrue(np.all(stereo[:, 1] == 0))

    def test_vi_starts_without_waiting_for_zh(self) -> None:
        self.playback.enqueue_wav("vi", self.vi_wav)
        stereo = self.wait_for_frame()
        self.assertTrue(np.all(stereo[:, 0] == 0))
        self.assertTrue(np.all(stereo[:, 1] == 2000))

    def test_queues_are_independent_and_bounded(self) -> None:
        self.assertIsNot(self.playback.zh_pcm_queue, self.playback.vi_pcm_queue)
        limited = AuracastPlaybackQueue(max_queue_seconds=0.02, sink=lambda _: None)
        try:
            self.assertEqual(limited.zh_pcm_queue.maxsize, 1)
            self.assertEqual(limited.vi_pcm_queue.maxsize, 1)
        finally:
            limited.stop()


    def test_zh_first_pcm_reaches_consumer_before_vi_stream_finishes(self) -> None:
        gate = threading.Event()

        class SlowRaw:
            def __init__(self):
                self.calls = 0

            def read(self, _size):
                self.calls += 1
                if self.calls == 1:
                    return np.full(PCM_FRAMES_PER_CHUNK, 1111, dtype="<i2").tobytes()
                gate.wait(1)
                return b""

        producer = threading.Thread(
            target=self.playback.stream_raw_pcm,
            args=("zh", SlowRaw(), 48000),
        )
        producer.start()
        stereo = self.wait_for_frame()
        self.assertTrue(np.all(stereo[:, 0] == 1111))
        self.assertTrue(np.all(stereo[:, 1] == 0))
        self.assertTrue(producer.is_alive(), "consumer waited for full stream")
        gate.set()
        producer.join(1)
        self.assertFalse(producer.is_alive())

    def test_vi_first_pcm_reaches_consumer_before_zh_stream_finishes(self) -> None:
        gate = threading.Event()

        class SlowRaw:
            def __init__(self):
                self.calls = 0

            def read(self, _size):
                self.calls += 1
                if self.calls == 1:
                    return np.full(PCM_FRAMES_PER_CHUNK, 2222, dtype="<i2").tobytes()
                gate.wait(1)
                return b""

        producer = threading.Thread(
            target=self.playback.stream_raw_pcm,
            args=("vi", SlowRaw(), 48000),
        )
        producer.start()
        stereo = self.wait_for_frame()
        self.assertTrue(np.all(stereo[:, 0] == 0))
        self.assertTrue(np.all(stereo[:, 1] == 2222))
        self.assertTrue(producer.is_alive(), "consumer waited for full stream")
        gate.set()
        producer.join(1)

    def test_ten_streams_remain_bounded_without_deadlock(self) -> None:
        frames: list[bytes] = []
        limited = AuracastPlaybackQueue(max_queue_seconds=0.02, sink=frames.append)
        raw = np.full(PCM_FRAMES_PER_CHUNK, 3333, dtype="<i2").tobytes()
        try:
            for _ in range(10):
                producer = threading.Thread(
                    target=limited.stream_raw_pcm,
                    args=("zh", __import__("io").BytesIO(raw), 48000),
                )
                producer.start()
                producer.join(1)
                self.assertFalse(producer.is_alive(), "bounded queue producer deadlocked")
                self.assertLessEqual(limited.pending_chunks()["zh"], 1)
            deadline = time.monotonic() + 2
            while limited.pending_chunks()["zh"] and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(limited.pending_chunks()["zh"], 0)
        finally:
            limited.stop()


class ContinuousSilenceTest(unittest.TestCase):
    def wait_for_count(self, process: FakeAplay, count: int, timeout: float = 1.0) -> None:
        deadline = time.monotonic() + timeout
        while len(process.stdin.frames) < count and time.monotonic() < deadline:
            time.sleep(0.005)
        self.assertGreaterEqual(len(process.stdin.frames), count)

    def test_running_aplay_gets_cadenced_stereo_silence_and_resumes_without_loss(self):
        process = FakeAplay()
        with patch("src.audio.auracast_output.subprocess.Popen", return_value=process) as popen:
            playback = AuracastPlaybackQueue()
            first = np.full(PCM_FRAMES_PER_CHUNK, 1111, dtype="<i2").tobytes()
            second = np.full(PCM_FRAMES_PER_CHUNK, 2222, dtype="<i2").tobytes()
            try:
                playback._put_chunk("FOREIGN_A", first, block=False)
                self.wait_for_count(process, 5)
                idle_count = len(process.stdin.frames)
                playback._put_chunk("FOREIGN_B", second, block=False)
                self.wait_for_count(process, idle_count + 1)

                decoded = [np.frombuffer(frame, dtype="<i2").reshape(-1, 2)
                           for _, frame in process.stdin.frames]
                self.assertTrue(np.all(decoded[0][:, 0] == 1111))
                self.assertTrue(np.all(decoded[0][:, 1] == 0))
                self.assertTrue(all(np.all(frame == 0) for frame in decoded[1:idle_count]))
                self.assertTrue(np.all(decoded[idle_count][:, 0] == 0))
                self.assertTrue(np.all(decoded[idle_count][:, 1] == 2222))
                self.assertEqual(playback.pending_slot_chunks(),
                                 {"FOREIGN_A": 0, "FOREIGN_B": 0})
                popen.assert_called_once()
            finally:
                playback.stop()

    def test_idle_output_uses_20ms_cadence_and_stops_cleanly(self):
        process = FakeAplay()
        with patch("src.audio.auracast_output.subprocess.Popen", return_value=process):
            playback = AuracastPlaybackQueue()
            try:
                raw = np.full(PCM_FRAMES_PER_CHUNK, 3333, dtype="<i2").tobytes()
                playback._put_chunk("FOREIGN_A", raw, block=False)
                self.wait_for_count(process, 6)
                stamps = [stamp for stamp, _ in process.stdin.frames[:6]]
                intervals = [right - left for left, right in zip(stamps, stamps[1:])]
                self.assertTrue(all(interval >= 0.015 for interval in intervals), intervals)
                before_stop = len(process.stdin.frames)
            finally:
                playback.stop()
            time.sleep(0.06)
            self.assertEqual(len(process.stdin.frames), before_stop)
            self.assertTrue(process.stdin.closed)
            self.assertFalse(playback._thread.is_alive())


if __name__ == "__main__":
    unittest.main()
