"""Timing log, silent-nRF fast failure and gas delivery retry (mocked, no hardware)."""
import json
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio import broadcast_mode as bm
from src.audio.auracast_output import AuracastPlaybackQueue
from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.events import fast_path_timing
from src.runtime_paths import WORKSPACE_ROOT
from src.safety import fast_path
from src.sensors import gas_status_fast_path as gsf

T0 = datetime(2026, 11, 4, 9, 0, 0, tzinfo=timezone(timedelta(hours=9)))


def _iso(offset=0.0):
    return (T0 + timedelta(seconds=offset)).isoformat(timespec="milliseconds")


def _payload(mq=1200, count=5, rx_at=0.0, published=0.1):
    return {
        "watchdog_status": "NORMAL", "ble_connected": True, "mq": mq, "valid_count": count,
        "last_valid_rx_at": _iso(rx_at), "published_at": _iso(published),
        "seconds_since_valid_rx": 0.1, "rx_timeout_sec": 3.0, "pid": 42,
    }


class _TempDir(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(dir=str(WORKSPACE_ROOT), prefix=".sayfe_test_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.timing = self.tmp / "timing.jsonl"
        patcher = patch.dict("os.environ", {
            "SAYFE_FAST_PATH_TIMING": "1",
            "SAYFE_FAST_PATH_TIMING_JSONL": str(self.timing),
            "SAYFE_NRF_STATE_JSON": str(self.tmp / "nrf_state.json"),
            "SAYFE_AURACAST_MODE_JSON": str(self.tmp / "no_mode.json"),
        })
        patcher.start()
        self.addCleanup(patcher.stop)

    def lines(self):
        return [json.loads(x) for x in self.timing.read_text(encoding="utf-8").splitlines()] if self.timing.exists() else []


class SilentNrfShellTests(_TempDir):
    class _Dead:
        """A shell that never prints a byte (not even the command echo)."""
        def __init__(self):
            self.reads = 0
            self.commands = []
            self.timeout = 1
        def __enter__(self): return self
        def __exit__(self, *_a): return False
        def reset_input_buffer(self): pass
        def write(self, value): self.commands.append(value.decode().strip())
        def flush(self): pass
        def read(self, _n=1):
            self.reads += 1
            return b""

    def test_dead_shell_fails_fast_and_does_not_retry_for_minutes(self):
        dead = self._Dead()
        with patch.dict("os.environ", {"SAYFE_DEV_ENABLE_HARDWARE": "1"}), patch("builtins.print"):
            with self.assertRaises(bm.TransmitterStateError) as caught:
                bm.configure_transmitter_names(
                    bm.BroadcastMode(), serial_factory=lambda *a, **k: dead, wait=lambda _s: None)
        self.assertIn("무응답", str(caught.exception))
        # one `nac stop` + a few `nac show`; no 10 + 16 verification rounds of 12 s each
        self.assertLessEqual(len(dead.commands), 6, dead.commands)
        self.assertLessEqual(dead.reads, 80)

    def test_state_file_is_not_written_for_injected_fake_serial(self):
        dead = self._Dead()
        with patch.dict("os.environ", {"SAYFE_DEV_ENABLE_HARDWARE": "1"}), patch("builtins.print"):
            with self.assertRaises(bm.TransmitterStateError):
                bm.configure_transmitter_names(
                    bm.BroadcastMode(), serial_factory=lambda *a, **k: dead, wait=lambda _s: None)
        self.assertIsNone(bm.read_nrf_state())

    def test_state_roundtrip(self):
        bm.write_nrf_state("unresponsive", "boom")
        state = bm.read_nrf_state()
        self.assertEqual((state["state"], state["error"]), ("unresponsive", "boom"))


class TimingLogTests(_TempDir):
    def test_record_appends_json_line_and_never_raises(self):
        self.assertTrue(fast_path_timing.record("j1", "RECEIVED", mq=1200, drop=None))
        row = self.lines()[0]
        self.assertEqual((row["journal_id"], row["stage"], row["mq"]), ("j1", "RECEIVED", 1200))
        self.assertNotIn("drop", row)
        with patch.dict("os.environ", {"SAYFE_FAST_PATH_TIMING": "0"}):
            self.assertFalse(fast_path_timing.record("j2", "RECEIVED"))
        self.assertEqual(len(self.lines()), 1)


class FastPathTimingTests(_TempDir):
    def setUp(self):
        super().setUp()
        fast_path._reset_event_state_for_tests()
        self.addCleanup(fast_path._reset_event_state_for_tests)
        self.sink = []
        self.playback = AuracastPlaybackQueue(sink=self.sink.append, max_queue_seconds=30.0)
        self.addCleanup(self.playback.stop)
        assignment = Mock()
        assignment.slot_for.side_effect = {"zh": FOREIGN_A, "vi": FOREIGN_B}.__getitem__
        wav = Path(__file__).resolve().parents[1] / "assets" / "fast_path" / "zh" / "gas_zh_warning.wav"
        self.ko = Mock(return_value=True)
        stack = [
            patch.object(fast_path, "get_auracast_playback", return_value=self.playback),
            patch.object(fast_path, "request_korean_fast_path", self.ko),
            patch.object(fast_path, "get_fast_path_wav_map",
                         side_effect=lambda e: {l: wav for l in ("ko", "zh", "vi")}),
            patch("src.audio.foreign_slots.runtime_assignment", return_value=(assignment, None)),
            patch("builtins.print"),
        ]
        for p in stack:
            p.start()
            self.addCleanup(p.stop)

    def test_trigger_logs_start_queued_and_first_nrf_write(self):
        import time
        fast_path.trigger_fast_path("GAS_DANGER")
        for _ in range(100):                      # the playback thread writes the first PCM within ~20 ms
            if any(r["stage"] == "FOREIGN_FIRST_WRITE" for r in self.lines()):
                break
            time.sleep(0.02)
        stages = [r["stage"] for r in self.lines()]
        self.assertEqual(stages[:2], ["TRIGGER_START", "QUEUED"])
        self.assertIn("FOREIGN_FIRST_WRITE", stages)
        queued = next(r for r in self.lines() if r["stage"] == "QUEUED")
        self.assertEqual(queued["outputs"]["BTD700"], "IPC_ACCEPTED")        # building: BTD700 request is per output
        self.assertIn("수신기 재생", queued["note"])
        self.assertEqual(len({r["journal_id"] for r in self.lines()}), 1)   # one id joins all stages

    def test_ko_ipc_failure_is_visible_not_reported_as_delivered(self):
        self.ko.return_value = False
        fast_path.trigger_fast_path("GAS_DANGER")
        queued = next(r for r in self.lines() if r["stage"] == "QUEUED")
        self.assertIs(queued["ko_requested"], False)

    def test_nrf_not_ready_is_reported(self):
        bm.write_nrf_state("unresponsive", "무응답")
        result = fast_path.trigger_fast_path("GAS_DANGER")
        self.assertEqual(result["nrf_config_state"], "unresponsive")
        queued = next(r for r in self.lines() if r["stage"] == "QUEUED")
        self.assertEqual(queued["nrf_config_state"], "unresponsive")


class GasDeliveryTests(_TempDir):
    def bridge(self, on_danger):
        self.now = [T0.timestamp() + 0.2]
        return gsf.GasStatusFastPathBridge("/unused.json", on_danger, wall=lambda: self.now[0])

    def feed(self, bridge, i):
        self.now[0] = T0.timestamp() + 0.2 + i
        return bridge.evaluate(_payload(1500, count=5 + i, rx_at=i, published=i + 0.1))

    def test_failed_delivery_is_retried_by_next_reading_then_stops(self):
        calls = []
        outcomes = [{"status": "invalid_slot_assignment"}, {"event": "GAS_DANGER"}]
        def on_danger(mq):
            calls.append(mq)
            return outcomes[len(calls) - 1] if len(calls) <= 2 else {"event": "GAS_DANGER"}
        bridge = self.bridge(on_danger)
        with patch("builtins.print"):
            for i in range(5):
                self.feed(bridge, i)
        self.assertEqual(len(calls), 2)           # failed once, retried once, then latched
        stages = [r["stage"] for r in self.lines()]
        self.assertEqual(stages.count("RECEIVED"), 2)
        self.assertEqual(stages.count("FAILED"), 1)

    def test_exception_is_retried_and_does_not_kill_the_bridge(self):
        calls = []
        def on_danger(mq):
            calls.append(mq)
            if len(calls) == 1:
                raise RuntimeError("KO WAV missing")
            return {"event": "GAS_DANGER"}
        bridge = self.bridge(on_danger)
        with patch("builtins.print"):
            for i in range(3):
                self.feed(bridge, i)
        self.assertEqual(len(calls), 2)

    def test_gives_up_after_max_attempts(self):
        calls = []
        def on_danger(mq):
            calls.append(mq)
            return {"status": "invalid_slot_assignment"}
        bridge = self.bridge(on_danger)
        with patch("builtins.print"):
            for i in range(gsf.MAX_DELIVERY_ATTEMPTS + 4):
                self.feed(bridge, i)
        self.assertEqual(len(calls), gsf.MAX_DELIVERY_ATTEMPTS)

    def test_received_line_carries_sensor_and_bridge_times(self):
        bridge = self.bridge(lambda mq: {"event": "GAS_DANGER"})
        self.feed(bridge, 0)
        row = next(r for r in self.lines() if r["stage"] == "RECEIVED")
        self.assertEqual(row["mq"], 1500)
        self.assertIn("sensor_rx_at", row)
        self.assertIn("bridge_seen_at", row)
        self.assertGreaterEqual(row["sensor_to_bridge_ms"], 0)


if __name__ == "__main__":
    unittest.main()


class KoFirstWriteTests(_TempDir):
    def test_ko_first_emergency_chunk_is_logged_once_per_wav(self):
        import time
        import wave
        from src.audio import korean_auracast_output as ko
        from tests.test_korean_auracast_preempt import _FakeProc

        wav = self.tmp / "e.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(ko.TARGET_RATE)
            w.writeframes((1000).to_bytes(2, "little", signed=True) * int(ko.TARGET_RATE * 0.2))
        with patch.object(ko.subprocess, "Popen", _FakeProc), patch("builtins.print"):
            playback = ko.KoreanAuracastPlayback()
            self.addCleanup(playback.stop)
            playback.enqueue_wav(wav, emergency=True)
            for _ in range(100):
                if self.lines():
                    break
                time.sleep(0.02)
            time.sleep(0.3)                      # the remaining chunks must not add more lines
        rows = [r for r in self.lines() if r["stage"] == "KO_FIRST_WRITE"]
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["wav"], "e.wav")
        self.assertFalse(rows[0]["behind_other_emergency"])
