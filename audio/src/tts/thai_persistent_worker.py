"""Isolated CPU-only persistent Piper 1.8 worker for Thai WAV synthesis."""

from __future__ import annotations

import argparse
import itertools
import json
import os
from pathlib import Path
import signal
import socket
import tempfile
import time
import wave


PROCESS_STARTED = time.perf_counter()
MAX_REQUEST_BYTES = 64 * 1024
WARMUP_TEXT = "ทดสอบระบบเสียง"


class SynthesisTimedOut(TimeoutError):
    """Raised by the per-request worker timer."""


def _rss_kib() -> int:
    with open("/proc/self/status", encoding="utf-8") as status_file:
        for line in status_file:
            if line.startswith("VmRSS:"):
                return int(line.split()[1])
    raise RuntimeError("VmRSS is unavailable")


def _send(connection: socket.socket, response: dict) -> None:
    payload = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
    connection.sendall(payload.encode("utf-8") + b"\n")


def _read_request(connection: socket.socket) -> dict:
    with connection.makefile("rb") as request_file:
        raw = request_file.readline(MAX_REQUEST_BYTES + 1)
    if not raw:
        raise ValueError("empty_request")
    if len(raw) > MAX_REQUEST_BYTES:
        raise ValueError("request_too_large")
    try:
        request = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("malformed_json") from exc
    if not isinstance(request, dict):
        raise ValueError("request_must_be_object")
    return request


def _timeout_handler(_signum, _frame) -> None:
    raise SynthesisTimedOut("synthesis_timeout")


def _synthesize(voice, synthesis_config, request: dict, first_synthesis: bool) -> dict:
    text = request.get("text")
    output_value = request.get("output_path")
    timeout_value = request.get("timeout_sec", 30.0)
    if not isinstance(text, str) or not text.strip():
        raise ValueError("invalid_text")
    if not isinstance(output_value, str) or not output_value:
        raise ValueError("invalid_output_path")
    output_path = Path(output_value)
    if not output_path.is_absolute():
        raise ValueError("output_path_must_be_absolute")
    if output_path.exists():
        raise FileExistsError("output_exists")
    if not output_path.parent.is_dir():
        raise ValueError("output_parent_missing")
    if isinstance(timeout_value, bool) or not isinstance(timeout_value, (int, float)):
        raise ValueError("invalid_timeout")
    timeout_sec = float(timeout_value)
    if not (0 < timeout_sec <= 300):
        raise ValueError("invalid_timeout")

    temporary_fd, temporary_name = tempfile.mkstemp(
        prefix=f".{output_path.name}.", suffix=".tmp", dir=output_path.parent
    )
    os.close(temporary_fd)
    temporary_path = Path(temporary_name)
    started = time.perf_counter()
    previous_handler = signal.getsignal(signal.SIGALRM)
    signal.signal(signal.SIGALRM, _timeout_handler)
    signal.setitimer(signal.ITIMER_REAL, timeout_sec)
    try:
        audio_chunks = iter(voice.synthesize(text.strip(), synthesis_config))
        try:
            first_chunk = next(audio_chunks)
        except StopIteration as exc:
            raise RuntimeError("empty_audio") from exc
        frames = 0
        sample_rate = first_chunk.sample_rate
        with wave.open(str(temporary_path), "wb") as wav_file:
            wav_file.setframerate(first_chunk.sample_rate)
            wav_file.setsampwidth(first_chunk.sample_width)
            wav_file.setnchannels(first_chunk.sample_channels)
            for audio_chunk in itertools.chain((first_chunk,), audio_chunks):
                wav_file.writeframes(audio_chunk.audio_int16_bytes)
                frames += len(audio_chunk.audio_int16_array)
        if frames <= 0:
            raise RuntimeError("empty_audio")
        # Hard-linking is atomic and fails if another process created the target.
        os.link(temporary_path, output_path)
        wall_sec = time.perf_counter() - started
        return {
            "ok": True,
            "wall_sec": wall_sec,
            "synthesis_sec": wall_sec,
            "sample_rate": sample_rate,
            "duration_sec": frames / sample_rate,
            "file_size": output_path.stat().st_size,
            "rss_kib": _rss_kib(),
            "first_synthesis": first_synthesis,
        }
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous_handler)
        try:
            temporary_path.unlink()
        except FileNotFoundError:
            pass


def _handle_request(voice, synthesis_config, request: dict, first_synthesis: bool):
    operation = request.get("op", "synthesize")
    if operation == "status":
        return {"ok": True, "status": "ready", "rss_kib": _rss_kib()}, False
    if operation == "shutdown":
        return {"ok": True, "status": "shutting_down"}, True
    if operation != "synthesize":
        return {"ok": False, "error": "unsupported_operation"}, False
    try:
        return _synthesize(voice, synthesis_config, request, first_synthesis), False
    except SynthesisTimedOut:
        return {
            "ok": False, "status": "synthesis_timeout",
            "error": "synthesis_timeout", "rss_kib": _rss_kib(),
        }, False
    except FileExistsError as exc:
        return {"ok": False, "error": str(exc), "rss_kib": _rss_kib()}, False
    except Exception as exc:  # Keep one bad request from terminating the worker.
        return {
            "ok": False,
            "error": str(exc) or type(exc).__name__,
            "error_type": type(exc).__name__,
            "rss_kib": _rss_kib(),
        }, False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()

    if not args.socket.is_absolute():
        raise ValueError("socket path must be absolute")
    if args.socket.exists():
        raise FileExistsError(args.socket)
    if not args.model.is_file() or not Path(str(args.model) + ".json").is_file():
        raise FileNotFoundError(args.model)

    import_started = time.perf_counter()
    from piper import PiperVoice, SynthesisConfig
    import_sec = time.perf_counter() - import_started

    model_started = time.perf_counter()
    voice = PiperVoice.load(args.model, use_cuda=False)
    model_load_sec = time.perf_counter() - model_started
    rss_after_model_kib = _rss_kib()

    warmup_started = time.perf_counter()
    warmup_phonemes = voice.phonemize(WARMUP_TEXT)
    if not warmup_phonemes or not any(warmup_phonemes):
        raise RuntimeError("thai_phonemizer_warmup_failed")
    phonemizer_warmup_sec = time.perf_counter() - warmup_started
    rss_after_warmup_kib = _rss_kib()
    synthesis_config = SynthesisConfig()

    stopping = False

    def request_stop(_signum, _frame) -> None:
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(str(args.socket))
        os.chmod(args.socket, 0o600)
        server.listen(4)
        server.settimeout(0.2)
        print(json.dumps({
            "status": "ready",
            "startup_sec": time.perf_counter() - PROCESS_STARTED,
            "piper_import_sec": import_sec,
            "model_load_sec": model_load_sec,
            "phonemizer_warmup_sec": phonemizer_warmup_sec,
            "rss_after_model_kib": rss_after_model_kib,
            "rss_after_warmup_kib": rss_after_warmup_kib,
        }, separators=(",", ":")), flush=True)

        first_synthesis = True
        while not stopping:
            try:
                connection, _ = server.accept()
            except socket.timeout:
                continue
            with connection:
                try:
                    request = _read_request(connection)
                    response, stop_requested = _handle_request(
                        voice, synthesis_config, request, first_synthesis
                    )
                    if response.get("ok") and request.get("op", "synthesize") == "synthesize":
                        first_synthesis = False
                    _send(connection, response)
                    if stop_requested:
                        stopping = True
                except Exception as exc:
                    try:
                        _send(connection, {
                            "ok": False,
                            "error": str(exc) or type(exc).__name__,
                            "error_type": type(exc).__name__,
                        })
                    except OSError:
                        pass
    finally:
        server.close()
        try:
            args.socket.unlink()
        except FileNotFoundError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
