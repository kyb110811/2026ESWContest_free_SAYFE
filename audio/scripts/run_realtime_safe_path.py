#!/usr/bin/env python3
"""Realtime Korean construction-safety speech pipeline.

USB microphone -> Silero VAD -> Whisper -> normalizer -> safe NLLB triple
translation -> EN/ZH/VI Piper WAV.  Audio output is deliberately not handled
here: captured Korean source audio and each translated TTS file have separate
paths so they can later be routed to the USB dongle and Auracast independently.
"""

from __future__ import annotations

import argparse
import csv
import os
import subprocess
import sys
import time
import wave
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import torch
from silero_vad import VADIterator, load_silero_vad


# Permit both `python scripts/...` and `python -m scripts...` from any cwd.
PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
from src.runtime_paths import OUTPUT_ROOT, require_hardware_enabled, workspace_path

from src.safety.normalizer import normalize_text
from src.stt import vad_engine
from src.stt.whisper_engine import (
    start_whisper_server,
    stop_whisper_server,
    transcribe_audio,
)
from src.translation.nllb_engine import load_model, translate_triple_safe


PIPER_BIN = Path(os.getenv(
    "CONSTRUCTION_SAFETY_PIPER_BIN",
    str(PROJECT_ROOT / "piper_linux" / "piper" / "piper"),
))
PIPER_MODELS = {
    "en": (
        Path(os.getenv("CONSTRUCTION_SAFETY_PIPER_EN_MODEL",
                       str(PROJECT_ROOT / "piper_models" / "en_US-lessac-medium.onnx"))),
        Path(os.getenv("CONSTRUCTION_SAFETY_PIPER_EN_CONFIG",
                       str(PROJECT_ROOT / "piper_models" / "en_US-lessac-medium.onnx.json"))),
    ),
    "zh": (
        Path(os.getenv("CONSTRUCTION_SAFETY_PIPER_ZH_MODEL",
                       str(PROJECT_ROOT / "piper_models" / "zh_CN-huayan-medium.onnx"))),
        Path(os.getenv("CONSTRUCTION_SAFETY_PIPER_ZH_CONFIG",
                       str(PROJECT_ROOT / "piper_models" / "zh_CN-huayan-medium.onnx.json"))),
    ),
    "vi": (
        Path(os.getenv("CONSTRUCTION_SAFETY_PIPER_VI_MODEL",
                       str(PROJECT_ROOT / "piper_models" / "vi_VN-vais1000-medium.onnx"))),
        Path(os.getenv("CONSTRUCTION_SAFETY_PIPER_VI_CONFIG",
                       str(PROJECT_ROOT / "piper_models" / "vi_VN-vais1000-medium.onnx.json"))),
    ),
}
LANGUAGES = ("en", "zh", "vi")


def save_wav(path: Path, frames: list[bytes], sample_rate: int) -> None:
    """Write captured S16_LE mono frames without changing the source audio."""
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"".join(frames))


def unique_stem(counter: int, output_root: Path) -> str:
    """Use millisecond timestamp plus a process counter; never reuse a WAV name."""
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    stem = f"{timestamp}_{counter:04d}"
    while any((output_root / directory / f"{stem}.wav").exists()
              for directory in ("ko_input", "tts/en", "tts/zh", "tts/vi")):
        counter += 1
        stem = f"{timestamp}_{counter:04d}"
    return stem


def validate_runtime_paths() -> None:
    paths = [PIPER_BIN]
    for model, config in PIPER_MODELS.values():
        paths.extend((model, config))
    missing = [str(path) for path in paths if not path.exists()]
    if missing:
        raise FileNotFoundError("Piper 파일이 없습니다:\n" + "\n".join(missing))


def start_arecord(device: str, sample_rate: int) -> subprocess.Popen[bytes]:
    process = subprocess.Popen(
        ["arecord", "-D", device, "-f", "S16_LE", "-r", str(sample_rate),
         "-c", "1", "-t", "raw", "-q"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    if process.stdout is None:
        process.terminate()
        raise RuntimeError("마이크 스트림을 열 수 없습니다.")
    return process


def capture_utterances(args: argparse.Namespace):
    """Yield VAD-delimited audio frames from one long-lived USB microphone stream."""
    torch.set_num_threads(1)
    model = load_silero_vad(onnx=False)
    vad = VADIterator(
        model, threshold=args.threshold, sampling_rate=args.sample_rate,
        min_silence_duration_ms=args.end_silence_ms, speech_pad_ms=0,
    )
    chunk_samples = args.chunk_samples
    chunk_bytes = chunk_samples * 2
    chunk_ms = chunk_samples * 1000.0 / args.sample_rate
    pre_roll = deque(maxlen=max(1, round(args.pre_roll_ms / chunk_ms)))
    process = start_arecord(args.device, args.sample_rate)
    triggered = False
    frames: list[bytes] = []
    speech_ms = 0.0

    try:
        print(f"마이크 대기 중: {args.device} (Ctrl+C로 종료)", flush=True)
        while True:
            raw = process.stdout.read(chunk_bytes)  # type: ignore[union-attr]
            if not raw:
                detail = process.stderr.read().decode("utf-8", "replace") if process.stderr else ""
                raise RuntimeError("마이크 입력이 중단되었습니다. " + detail.strip())
            if len(raw) != chunk_bytes:
                continue

            audio = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
            event = vad(torch.from_numpy(audio))

            if not triggered:
                pre_roll.append(raw)
                if event and "start" in event:
                    triggered = True
                    frames = list(pre_roll)  # current chunk is already included once.
                    speech_ms = chunk_ms
                    print("VOICE START", flush=True)
                continue

            frames.append(raw)
            speech_ms += chunk_ms
            reached_limit = args.max_utterance_sec > 0 and speech_ms >= args.max_utterance_sec * 1000
            if (event and "end" in event) or reached_limit:
                if reached_limit:
                    print(f"VOICE END (max {args.max_utterance_sec:.1f}s safety limit)", flush=True)
                else:
                    print("VOICE END", flush=True)
                vad.reset_states()
                triggered = False
                pre_roll.clear()
                if speech_ms >= args.min_speech_ms:
                    yield frames, speech_ms
                else:
                    print(f"짧은 발화 무시: {speech_ms:.0f} ms", flush=True)
                frames = []
                speech_ms = 0.0
    finally:
        if process.poll() is None:
            process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()


def run_tts_parallel(translations: dict[str, Any], wav_paths: dict[str, Path]) -> tuple[float, dict[str, float]]:
    """Generate three independent Piper files concurrently and return wall/per-language latency."""
    processes: dict[str, tuple[subprocess.Popen[str], float]] = {}
    started = time.perf_counter()
    for language in LANGUAGES:
        model, config = PIPER_MODELS[language]
        process = subprocess.Popen(
            [str(PIPER_BIN), "--model", str(model), "--config", str(config),
             "--output_file", str(wav_paths[language])],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        processes[language] = (process, time.perf_counter())

    latencies: dict[str, float] = {}
    failures: list[str] = []
    for language, (process, process_started) in processes.items():
        _, stderr = process.communicate(translations[language])
        latencies[language] = time.perf_counter() - process_started
        if process.returncode:
            failures.append(f"{language}: {stderr.strip()}")
    if failures:
        raise RuntimeError("Piper TTS 실패:\n" + "\n".join(failures))
    return time.perf_counter() - started, latencies


CSV_COLUMNS = [
    "timestamp", "utterance", "capture_wav", "stt_text", "normalized_ko",
    "en", "zh", "vi", "en_wav", "zh_wav", "vi_wav", "speech_ms",
    "stt_sec", "translation_sec", "tts_wall_sec", "tts_en_sec", "tts_zh_sec",
    "tts_vi_sec", "total_sec", "fallback_used", "status", "error",
]


def append_csv(path: Path, row: dict[str, Any]) -> None:
    new_file = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS, extrasaction="ignore")
        if new_file:
            writer.writeheader()
        writer.writerow(row)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Realtime construction-safety Safe Path")
    parser.add_argument("--device", default=os.getenv("CONSTRUCTION_SAFETY_CAPTURE_DEVICE", vad_engine.CAPTURE_DEVICE))
    parser.add_argument("--output-dir", type=Path, default=OUTPUT_ROOT / "realtime_safe_path")
    parser.add_argument("--sample-rate", type=int, default=vad_engine.SAMPLE_RATE)
    parser.add_argument("--chunk-samples", type=int, default=vad_engine.CHUNK_SAMPLES)
    parser.add_argument("--threshold", type=float, default=vad_engine.THRESHOLD)
    parser.add_argument("--min-speech-ms", type=int, default=vad_engine.MIN_SPEECH_MS)
    parser.add_argument("--end-silence-ms", type=int, default=vad_engine.END_SILENCE_MS)
    parser.add_argument("--pre-roll-ms", type=int, default=vad_engine.PRE_ROLL_MS)
    parser.add_argument("--max-utterance-sec", type=float, default=30.0,
                        help="safety cutoff only; 0 disables it (default: 30)")
    return parser.parse_args()


def main() -> int:
    require_hardware_enabled()
    args = parse_args()
    if args.sample_rate != 16000:
        raise ValueError("Silero VAD Safe Path는 16 kHz 입력만 지원합니다.")
    if args.chunk_samples != 512:
        raise ValueError("Silero VAD Safe Path는 512-sample chunk를 사용해야 합니다.")

    output_root: Path = workspace_path(args.output_dir)
    for directory in (output_root / "ko_input", output_root / "tts/en",
                      output_root / "tts/zh", output_root / "tts/vi"):
        directory.mkdir(parents=True, exist_ok=True)
    log_path = output_root / "safe_path_log.csv"
    validate_runtime_paths()

    utterance = 0
    try:
        print("Realtime Safe Path 초기화: Whisper/NLLB 모델을 미리 로드합니다.")
        start_whisper_server()
        load_model()
        print(f"한국어 원음 : {output_root / 'ko_input'}")
        print(f"Auracast용 TTS: {output_root / 'tts'}")
        for frames, speech_ms in capture_utterances(args):
            utterance += 1
            stem = unique_stem(utterance, output_root)
            ko_wav = output_root / "ko_input" / f"{stem}.wav"
            wav_paths = {language: output_root / "tts" / language / f"{stem}.wav"
                         for language in LANGUAGES}
            row: dict[str, Any] = {
                "timestamp": datetime.now().isoformat(timespec="milliseconds"),
                "utterance": utterance, "capture_wav": str(ko_wav), "speech_ms": f"{speech_ms:.0f}",
                "en_wav": str(wav_paths["en"]), "zh_wav": str(wav_paths["zh"]), "vi_wav": str(wav_paths["vi"]),
            }
            pipeline_started = time.perf_counter()
            try:
                save_wav(ko_wav, frames, args.sample_rate)
                started = time.perf_counter()
                stt_text = transcribe_audio(ko_wav)
                row["stt_sec"] = f"{time.perf_counter() - started:.3f}"
                normalized = normalize_text(stt_text)
                started = time.perf_counter()
                translated = translate_triple_safe(normalized)
                row["translation_sec"] = f"{time.perf_counter() - started:.3f}"
                tts_wall, tts_latencies = run_tts_parallel(translated, wav_paths)
                row.update({
                    "stt_text": stt_text, "normalized_ko": normalized,
                    "en": translated["en"], "zh": translated["zh"], "vi": translated["vi"],
                    "tts_wall_sec": f"{tts_wall:.3f}",
                    "tts_en_sec": f"{tts_latencies['en']:.3f}",
                    "tts_zh_sec": f"{tts_latencies['zh']:.3f}",
                    "tts_vi_sec": f"{tts_latencies['vi']:.3f}",
                    "fallback_used": translated.get("fallback_used", False), "status": "ok",
                })
                row["total_sec"] = f"{time.perf_counter() - pipeline_started:.3f}"
                print(f"\n[{utterance}] STT ({row['stt_sec']}s): {stt_text}")
                print(f"  NORMALIZED: {normalized}")
                print(f"  EN: {translated['en']}\n  ZH: {translated['zh']}\n  VI: {translated['vi']}")
                print(f"  latency: translation={row['translation_sec']}s, TTS={row['tts_wall_sec']}s "
                      f"(en={row['tts_en_sec']}s zh={row['tts_zh_sec']}s vi={row['tts_vi_sec']}s)")
                print(f"  KO source: {ko_wav}\n  EN WAV: {wav_paths['en']}\n  ZH WAV: {wav_paths['zh']}\n  VI WAV: {wav_paths['vi']}", flush=True)
            except Exception as error:
                row.update({"status": "error", "error": str(error),
                            "total_sec": f"{time.perf_counter() - pipeline_started:.3f}"})
                print(f"\n[{utterance}] Safe Path 실패 (다음 발화를 계속 대기): {error}", flush=True)
            finally:
                append_csv(log_path, row)
    except KeyboardInterrupt:
        print("\nCtrl+C 수신: Safe Path를 종료합니다.", flush=True)
    finally:
        stop_whisper_server()
        print(f"CSV 로그: {log_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
