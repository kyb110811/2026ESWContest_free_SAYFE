"""Phase 4B: verify continuous idle PCM on the existing nRF ALSA route."""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import time

import numpy as np

from scripts.test_ru_th_nrf_routing import (
    TESTS,
    TEXTS,
    discover_nrf_alsa,
    validate_channel_routing,
    wav_metadata,
)
from src.audio.auracast_output import AuracastPlaybackQueue, NRF_DEVICE, wav_to_pcm_chunks
from src.audio.foreign_slots import DEFAULT_FOREIGN_SLOTS, FOREIGN_A, FOREIGN_B, SLOT_OUTPUTS, runtime_assignment
from src.translation.language_support import get_language_capabilities
from src.tts.piper_wav import synthesize_wav
from src.tts.thai_persistent import ThaiPersistentTtsClient


IDLE_SECONDS = 2.5


def save(output_dir: Path, results: dict) -> None:
    (output_dir / "results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def read_state(status_path: Path) -> str | None:
    try:
        text = status_path.read_text()
    except OSError:
        return None
    return next((line.split(":", 1)[1].strip() for line in text.splitlines()
                 if line.startswith("state:")), "unknown")


class ObservedPlaybackQueue(AuracastPlaybackQueue):
    """Test-only observer; production mixing and ALSA write remain unchanged."""

    def __init__(self, **kwargs) -> None:
        self.observed_frames: list[tuple[bool, bool, bytes]] = []
        super().__init__(**kwargs)

    def _write(self, stereo: bytes, has_a: bool, has_b: bool) -> None:
        self.observed_frames.append((has_a, has_b, stereo))
        super()._write(stereo, has_a, has_b)


def first_real_channels(observed, start: int) -> dict:
    for has_a, has_b, stereo in observed[start:]:
        if has_a or has_b:
            samples = np.frombuffer(stereo, dtype="<i2").reshape(-1, 2)
            return {
                FOREIGN_A: samples[:, 0].astype("<i2", copy=False).tobytes(),
                FOREIGN_B: samples[:, 1].astype("<i2", copy=False).tobytes(),
            }
    return {}


def run_actual(slot_wavs: dict, status_path: Path, *, repeat_after_idle: bool) -> dict:
    logs = io.StringIO()
    playback = None
    states = []
    transitions = []
    last_state = None
    error = None
    queued = {}
    second_queued = {}
    max_pending = {FOREIGN_A: 0, FOREIGN_B: 0}
    first_write = {FOREIGN_A: False, FOREIGN_B: False}
    process_pid_before_idle = None
    process_pid_after_idle = None
    process_alive_before_stop = False
    pending_after = None
    queue_drained_at = None
    idle_wall = 0.0
    idle_cpu = 0.0
    second_marker = None
    second_first_real = {}
    started = time.monotonic()

    def observe() -> dict:
        nonlocal last_state
        pending = playback.pending_slot_chunks()
        for slot in max_pending:
            max_pending[slot] = max(max_pending[slot], pending[slot])
        state = read_state(status_path)
        if state is not None:
            states.append(state)
            if state != last_state:
                transitions.append({
                    "elapsed_sec": time.monotonic() - started,
                    "state": state,
                    "pending": dict(pending),
                })
                last_state = state
        return pending

    def wait_for_drain(timeout: float) -> dict:
        deadline = time.monotonic() + timeout
        pending = playback.pending_slot_chunks()
        while any(pending.values()) and time.monotonic() < deadline:
            time.sleep(0.01)
            pending = observe()
        return pending

    with redirect_stdout(logs):
        try:
            playback = ObservedPlaybackQueue(device=NRF_DEVICE)
            for slot in (FOREIGN_A, FOREIGN_B):
                queued[slot] = playback.enqueue_slot_wav(slot, slot_wavs[slot])
            longest = max(wav_metadata(path)["duration_sec"] for path in slot_wavs.values())
            pending_after_first = wait_for_drain(longest + 8)
            queue_drained_at = time.monotonic() - started
            if playback._process is not None:
                process_pid_before_idle = playback._process.pid

            idle_wall_start = time.monotonic()
            idle_cpu_start = time.process_time()
            idle_deadline = idle_wall_start + IDLE_SECONDS
            while time.monotonic() < idle_deadline:
                observe()
                time.sleep(0.01)
            idle_wall = time.monotonic() - idle_wall_start
            idle_cpu = time.process_time() - idle_cpu_start
            if playback._process is not None:
                process_pid_after_idle = playback._process.pid

            if repeat_after_idle:
                second_marker = len(playback.observed_frames)
                for slot in (FOREIGN_A, FOREIGN_B):
                    second_queued[slot] = playback.enqueue_slot_wav(slot, slot_wavs[slot])
                pending_after = wait_for_drain(longest + 8)
                deadline = time.monotonic() + 0.5
                while time.monotonic() < deadline:
                    observe()
                    time.sleep(0.01)
                second_first_real = first_real_channels(
                    playback.observed_frames, second_marker
                )
            else:
                pending_after = pending_after_first

            first_write = dict(playback._first_write)
            process_alive_before_stop = (
                playback._process is not None and playback._process.poll() is None
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            if playback is not None:
                playback.stop()

    expected = {slot: wav_to_pcm_chunks(slot_wavs[slot])[0]
                for slot in (FOREIGN_A, FOREIGN_B)}
    second_front_preserved = (
        not repeat_after_idle
        or all(second_first_real.get(slot) == expected[slot]
               for slot in (FOREIGN_A, FOREIGN_B))
    )
    log_text = logs.getvalue()
    xrun_count = states.count("XRUN")
    clean_shutdown = playback is not None and not playback._thread.is_alive()
    pid_preserved = process_pid_before_idle == process_pid_after_idle
    cpu_percent = 100.0 * idle_cpu / idle_wall if idle_wall else None
    passed = (
        error is None
        and pending_after == {FOREIGN_A: 0, FOREIGN_B: 0}
        and all(first_write.values())
        and process_alive_before_stop
        and xrun_count == 0
        and "Auracast playback error:" not in log_text
        and pid_preserved
        and second_front_preserved
        and clean_shutdown
    )
    return {
        "device": NRF_DEVICE,
        "queued_chunks": queued,
        "second_queued_chunks": second_queued,
        "max_pending_chunks": max_pending,
        "pending_after": pending_after,
        "queue_drained_at_sec": queue_drained_at,
        "idle_requested_sec": IDLE_SECONDS,
        "idle_measured_sec": idle_wall,
        "idle_process_cpu_sec": idle_cpu,
        "idle_process_cpu_percent_one_core": cpu_percent,
        "aplay_pid_before_idle": process_pid_before_idle,
        "aplay_pid_after_idle": process_pid_after_idle,
        "aplay_pid_preserved": pid_preserved,
        "aplay_alive_before_clean_stop": process_alive_before_stop,
        "foreign_a_first_write": first_write[FOREIGN_A],
        "foreign_b_first_write": first_write[FOREIGN_B],
        "alsa_states_observed": sorted(set(states)),
        "alsa_state_transitions": transitions,
        "xrun_count": xrun_count,
        "underrun_observed": xrun_count > 0,
        "overflow_observed": bool(error and "queue full" in error.lower()),
        "playback_error_observed": "Auracast playback error:" in log_text,
        "second_sentence_tested": repeat_after_idle,
        "second_sentence_first_frame_preserved": second_front_preserved,
        "clean_shutdown": clean_shutdown,
        "error": error,
        "logs": log_text,
        "passed": passed,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)

    assignment_before, assignment_error = runtime_assignment({})
    device = discover_nrf_alsa()
    results = {
        "phase": "4B",
        "scope": "nrf_terminal_xrun_continuous_silence_only",
        "device": device,
        "pcm": {"rate": 48000, "format": "S16_LE", "channels": 2,
                "chunk_ms": 20, "silence_left": 0, "silence_right": 0},
        "slot_outputs": SLOT_OUTPUTS,
        "default_assignment_before": assignment_before.as_dict(),
        "default_assignment_error_before": assignment_error,
        "capabilities_before": {
            language: get_language_capabilities(language) for language in ("ru", "th")
        },
    }
    save(args.output, results)
    if not device["found"]:
        raise RuntimeError(f"nRF ALSA device not uniquely found: {device}")

    wavs = {}
    synthesis = {}
    for language in ("ru", "zh", "vi"):
        path = args.output / f"{language}.wav"
        synthesis[language] = synthesize_wav(language, TEXTS[language], path)
        if not synthesis[language].get("ok"):
            raise RuntimeError(synthesis[language])
        synthesis[language]["wav_metadata"] = wav_metadata(path)
        wavs[language] = path

    thai = ThaiPersistentTtsClient(startup_timeout=20, synthesis_timeout=15)
    try:
        results["thai_worker_startup"] = thai.start()
        if not results["thai_worker_startup"].get("ok"):
            raise RuntimeError(results["thai_worker_startup"])
        path = args.output / "th.wav"
        synthesis["th"] = thai.synthesize_wav(TEXTS["th"], path)
        if not synthesis["th"].get("ok"):
            raise RuntimeError(synthesis["th"])
        synthesis["th"]["wav_metadata"] = wav_metadata(path)
        wavs["th"] = path
        results["synthesis"] = synthesis
        save(args.output, results)

        status_path = Path(device["matches"][0]["status_path"])
        test_results = {}
        for name, mapping in TESTS:
            slot_wavs = {slot: wavs[language] for slot, language in mapping.items()}
            preflight = validate_channel_routing(slot_wavs)
            actual = run_actual(slot_wavs, status_path, repeat_after_idle=(name == "C"))
            row = {
                "mapping": mapping,
                "expected_channels": {"LEFT": mapping[FOREIGN_A],
                                      "RIGHT": mapping[FOREIGN_B]},
                "byte_level_preflight": preflight,
                "actual_nrf_playback": actual,
                "passed": preflight["channel_separation_passed"] and actual["passed"],
            }
            test_results[name] = row
            results["tests"] = test_results
            save(args.output, results)
            print(json.dumps({"test": name, **row}, ensure_ascii=False), flush=True)
    finally:
        results["thai_worker_shutdown"] = thai.shutdown()

    assignment_after, assignment_after_error = runtime_assignment({})
    results["default_assignment_after"] = assignment_after.as_dict()
    results["default_assignment_error_after"] = assignment_after_error
    results["capabilities_after"] = {
        language: get_language_capabilities(language) for language in ("ru", "th")
    }
    results["manual_receiver_confirmation_required"] = [
        "Test A: LEFT Russian, RIGHT Vietnamese",
        "Test B: LEFT Chinese, RIGHT Thai",
        "Test C: LEFT Russian, RIGHT Thai; confirm both sentences across the idle gap",
        "Confirm language identity, channel separation, no clipped start, clicks, or dropouts.",
    ]
    results["passed"] = (
        all(row["passed"] for row in results.get("tests", {}).values())
        and results["default_assignment_after"] == DEFAULT_FOREIGN_SLOTS.as_dict()
        and all(not cap["broadcast_supported"]
                for cap in results["capabilities_after"].values())
        and results["thai_worker_shutdown"].get("ok")
    )
    save(args.output, results)
    print(json.dumps(results, ensure_ascii=False, indent=2), flush=True)
    return 0 if results["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
