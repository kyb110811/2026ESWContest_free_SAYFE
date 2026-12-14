"""Phase 4A RU/TH transport test through existing nRF foreign-slot audio path.

This is an explicit technical test harness. It never changes language capability,
UI selection, nRF configuration, firmware, Verified text, or Fast Path assets.
"""

from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import time
import wave

import numpy as np

from src.audio.auracast_output import (
    AuracastPlaybackQueue,
    NRF_DEVICE,
    PCM_CHUNK_MS,
    SILENCE_MONO,
    wav_to_pcm_chunks,
)
from src.audio.foreign_slots import (
    DEFAULT_FOREIGN_SLOTS,
    FOREIGN_A,
    FOREIGN_B,
    SLOT_OUTPUTS,
    runtime_assignment,
)
from src.translation.language_support import get_language_capabilities
from src.tts.piper_wav import synthesize_wav
from src.tts.thai_persistent import ThaiPersistentTtsClient


TEXTS = {
    # General synthesis fixtures only; none is a Verified or Fast Path sentence.
    "ru": "Встреча начинается в три часа дня.",
    "th": "การประชุมเริ่มเวลา บ่ายสามโมง",
    "zh": "会议下午三点开始。",
    "vi": "Cuộc họp bắt đầu lúc ba giờ chiều.",
}

TESTS = (
    ("A", {FOREIGN_A: "ru", FOREIGN_B: "vi"}),
    ("B", {FOREIGN_A: "zh", FOREIGN_B: "th"}),
    ("C", {FOREIGN_A: "ru", FOREIGN_B: "th"}),
)


def save(output_dir: Path, results: dict) -> None:
    (output_dir / "results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def wav_metadata(path: Path) -> dict:
    with wave.open(str(path), "rb") as wav_file:
        rate = wav_file.getframerate()
        frames = wav_file.getnframes()
        channels = wav_file.getnchannels()
        width = wav_file.getsampwidth()
    return {
        "sample_rate": rate,
        "duration_sec": frames / rate,
        "file_size": path.stat().st_size,
        "channels": channels,
        "sample_width": width,
        "valid_mono_pcm16": frames > 0 and channels == 1 and width == 2,
    }


def discover_nrf_alsa() -> dict:
    candidates = []
    for card_dir in sorted(Path("/proc/asound").glob("card[0-9]*")):
        try:
            card_id = (card_dir / "id").read_text().strip()
            stream = (card_dir / "stream0").read_text()
        except OSError:
            continue
        if card_id == "Audio" and "nRF5340 USB Audio" in stream:
            card_number = int(card_dir.name.removeprefix("card"))
            candidates.append({
                "card_number_for_diagnostics_only": card_number,
                "card_id": card_id,
                "stream": stream.splitlines()[0],
                "status_path": str(card_dir / "pcm0p/sub0/status"),
            })
    return {
        "stable_device": NRF_DEVICE,
        "matches": candidates,
        "found": len(candidates) == 1,
    }


def _non_silent(chunks):
    return [chunk for chunk in chunks if chunk != SILENCE_MONO]


def validate_channel_routing(slot_wavs: dict) -> dict:
    """Exercise the existing queue/mixer with a memory sink before real ALSA."""
    captured = []
    playback = AuracastPlaybackQueue(sink=captured.append)
    try:
        queued = {
            slot: playback.enqueue_slot_wav(slot, slot_wavs[slot])
            for slot in (FOREIGN_A, FOREIGN_B)
        }
        deadline = time.monotonic() + 10
        while any(playback.pending_slot_chunks().values()) and time.monotonic() < deadline:
            time.sleep(PCM_CHUNK_MS / 2000)
        time.sleep(PCM_CHUNK_MS / 1000 * 2)
        pending = playback.pending_slot_chunks()
    finally:
        playback.stop()

    left_chunks = []
    right_chunks = []
    for stereo in captured:
        samples = np.frombuffer(stereo, dtype="<i2").reshape(-1, 2)
        left_chunks.append(samples[:, 0].astype("<i2", copy=False).tobytes())
        right_chunks.append(samples[:, 1].astype("<i2", copy=False).tobytes())
    expected_left = wav_to_pcm_chunks(slot_wavs[FOREIGN_A])
    expected_right = wav_to_pcm_chunks(slot_wavs[FOREIGN_B])
    left_match = _non_silent(left_chunks) == _non_silent(expected_left)
    right_match = _non_silent(right_chunks) == _non_silent(expected_right)
    return {
        "queued_chunks": queued,
        "captured_stereo_frames": len(captured),
        "pending_after": pending,
        "left_matches_foreign_a": left_match,
        "right_matches_foreign_b": right_match,
        "channel_separation_passed": left_match and right_match,
    }


def _read_alsa_status(status_path: Path):
    try:
        text = status_path.read_text()
    except OSError:
        return None
    state = next((line.split(":", 1)[1].strip() for line in text.splitlines()
                  if line.startswith("state:")), "unknown")
    return {"state": state, "raw": text}


def run_actual_playback(slot_wavs: dict, status_path: Path | None) -> dict:
    """Use the production queue and stable ALSA name; never alter slot assignment."""
    logs = io.StringIO()
    playback = None
    error = None
    queued = {}
    max_pending = {FOREIGN_A: 0, FOREIGN_B: 0}
    states = []
    state_transitions = []
    last_state = None
    process_pid = None
    process_alive_before_stop = False
    first_write = {FOREIGN_A: False, FOREIGN_B: False}
    pending_after = None
    started = time.monotonic()
    with redirect_stdout(logs):
        try:
            playback = AuracastPlaybackQueue(device=NRF_DEVICE)
            queued[FOREIGN_A] = playback.enqueue_slot_wav(FOREIGN_A, slot_wavs[FOREIGN_A])
            queued[FOREIGN_B] = playback.enqueue_slot_wav(FOREIGN_B, slot_wavs[FOREIGN_B])
            deadline = started + max(wav_metadata(path)["duration_sec"]
                                     for path in slot_wavs.values()) + 8
            empty_since = None
            while time.monotonic() < deadline:
                pending = playback.pending_slot_chunks()
                for slot in max_pending:
                    max_pending[slot] = max(max_pending[slot], pending[slot])
                if playback._process is not None:
                    process_pid = playback._process.pid
                if status_path is not None:
                    status = _read_alsa_status(status_path)
                    if status is not None:
                        states.append(status["state"])
                        if status["state"] != last_state:
                            state_transitions.append({
                                "elapsed_sec": time.monotonic() - started,
                                "state": status["state"],
                                "pending": dict(pending),
                            })
                            last_state = status["state"]
                if not any(pending.values()):
                    if empty_since is None:
                        empty_since = time.monotonic()
                    if time.monotonic() - empty_since >= 0.5:
                        break
                else:
                    empty_since = None
                time.sleep(0.02)
            pending_after = playback.pending_slot_chunks()
            first_write = dict(playback._first_write)
            process_alive_before_stop = (
                playback._process is not None and playback._process.poll() is None
            )
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        finally:
            if playback is not None:
                playback.stop()

    log_text = logs.getvalue()
    playback_error = "Auracast playback error:" in log_text
    overflow = bool(error and "queue full" in error.lower())
    xrun_observed = "XRUN" in states
    completed = pending_after == {FOREIGN_A: 0, FOREIGN_B: 0}
    transport_passed = (
        error is None
        and not playback_error
        and not overflow
        and completed
        and all(first_write.values())
        and process_alive_before_stop
    )
    passed = transport_passed and not xrun_observed
    return {
        "device": NRF_DEVICE,
        "queued_chunks": queued,
        "max_pending_chunks": max_pending,
        "pending_after": pending_after,
        "foreign_a_first_write": first_write[FOREIGN_A],
        "foreign_b_first_write": first_write[FOREIGN_B],
        "aplay_pid": process_pid,
        "aplay_alive_before_clean_stop": process_alive_before_stop,
        "alsa_states_observed": sorted(set(states)),
        "alsa_state_transitions": state_transitions,
        "stream_completion": completed,
        "overflow_observed": overflow,
        "playback_error_observed": playback_error,
        "xrun_observed_in_alsa_status": xrun_observed,
        "underrun_observed": xrun_observed or "underrun" in log_text.lower(),
        "underrun_observation_limit": (
            "ALSA XRUN state is authoritative when observed. Existing production aplay "
            "uses -q and discards stderr, so extra stderr detail is unavailable."
        ),
        "elapsed_sec": time.monotonic() - started,
        "error": error,
        "logs": log_text,
        "transport_passed": transport_passed,
        "passed": passed,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)

    assignment_before, assignment_error = runtime_assignment({})
    results = {
        "phase": "4A",
        "scope": "technical_transport_only_not_safety_broadcast_enablement",
        "device": discover_nrf_alsa(),
        "slot_outputs": SLOT_OUTPUTS,
        "default_assignment_before": assignment_before.as_dict(),
        "default_assignment_error_before": assignment_error,
        "capabilities_before": {
            language: get_language_capabilities(language) for language in ("ru", "th")
        },
        "texts_are_unverified_general_fixtures": True,
    }
    save(args.output, results)
    if not results["device"]["found"]:
        raise RuntimeError(f"nRF ALSA device not uniquely found: {results['device']}")

    wavs = {}
    synthesis = {}
    for language in ("ru", "zh", "vi"):
        wav_path = args.output / f"{language}.wav"
        synthesis[language] = synthesize_wav(language, TEXTS[language], wav_path)
        if not synthesis[language].get("ok"):
            raise RuntimeError(synthesis[language])
        synthesis[language]["wav_metadata"] = wav_metadata(wav_path)
        wavs[language] = wav_path

    thai_client = ThaiPersistentTtsClient(startup_timeout=20, synthesis_timeout=15)
    try:
        thai_startup = thai_client.start()
        results["thai_worker_startup"] = thai_startup
        if not thai_startup.get("ok"):
            raise RuntimeError(thai_startup)
        thai_path = args.output / "th.wav"
        synthesis["th"] = thai_client.synthesize_wav(TEXTS["th"], thai_path)
        if not synthesis["th"].get("ok"):
            raise RuntimeError(synthesis["th"])
        synthesis["th"]["wav_metadata"] = wav_metadata(thai_path)
        wavs["th"] = thai_path
        results["synthesis"] = synthesis
        save(args.output, results)

        status_path = Path(results["device"]["matches"][0]["status_path"])
        test_results = {}
        for test_name, mapping in TESTS:
            slot_wavs = {slot: wavs[language] for slot, language in mapping.items()}
            preflight = validate_channel_routing(slot_wavs)
            actual = run_actual_playback(slot_wavs, status_path)
            row = {
                "mapping": mapping,
                "expected_channels": {
                    "LEFT": mapping[FOREIGN_A], "RIGHT": mapping[FOREIGN_B],
                },
                "byte_level_preflight": preflight,
                "actual_nrf_playback": actual,
                "passed": preflight["channel_separation_passed"] and actual["passed"],
            }
            test_results[test_name] = row
            results["tests"] = test_results
            save(args.output, results)
            print(json.dumps({"test": test_name, **row}, ensure_ascii=False), flush=True)
    finally:
        results["thai_worker_shutdown"] = thai_client.shutdown()

    assignment_after, assignment_after_error = runtime_assignment({})
    results["default_assignment_after"] = assignment_after.as_dict()
    results["default_assignment_error_after"] = assignment_after_error
    results["capabilities_after"] = {
        language: get_language_capabilities(language) for language in ("ru", "th")
    }
    results["manual_receiver_confirmation_required"] = [
        "Test A: LEFT Russian, RIGHT Vietnamese",
        "Test B: LEFT Chinese, RIGHT Thai",
        "Test C: LEFT Russian, RIGHT Thai",
        "Confirm language identity, channel separation, audible continuity, and no clicks/dropouts.",
    ]
    results["passed"] = (
        all(row["passed"] for row in results.get("tests", {}).values())
        and results["default_assignment_after"] == DEFAULT_FOREIGN_SLOTS.as_dict()
        and all(not capability["broadcast_supported"]
                for capability in results["capabilities_after"].values())
        and results["thai_worker_shutdown"].get("ok")
    )
    save(args.output, results)
    print(json.dumps(results, ensure_ascii=False, indent=2), flush=True)
    return 0 if results["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
