#!/usr/bin/env python3
"""WAV-only, opt-in nRF5340 listening trial; no model or microphone imports."""

from __future__ import annotations

import argparse
import os
import sys
import time
import wave
from pathlib import Path


SCRATCH = Path("/work/scratch")
WAV_DIR = SCRATCH / "model_test/output/tts_4"
# These are the already reviewed final broadcast WAVs. No translation/TTS runs here.
STAGES = (
    ("01 중국어 단독", "case_01_zh.wav", None),
    ("02 베트남어 단독", None, "case_01_vi.wav"),
    ("03 일반방송 동시", "case_02_zh.wav", "case_02_vi.wav"),
    ("04 안전문구 동시", "case_07_zh.wav", "case_07_vi.wav"),
    ("05 안전문구 동시", "case_08_zh.wav", "case_08_vi.wav"),
)


def inspect_wav(name: str) -> tuple[Path, float]:
    path = WAV_DIR / name
    if path.is_symlink() or not path.is_file() or path.resolve().parent != WAV_DIR:
        raise RuntimeError(f"WAV 경로가 잘못되었습니다: {name}")
    with wave.open(str(path), "rb") as wav:
        if (wav.getcomptype(), wav.getnchannels(), wav.getsampwidth(),
                wav.getframerate()) != ("NONE", 1, 2, 22050):
            raise RuntimeError(f"예상하지 못한 WAV 형식: {name}")
        frames = wav.getnframes()
        if frames <= 0:
            raise RuntimeError(f"빈 WAV: {name}")
        return path, frames / wav.getframerate()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="파일/순서만 확인; 장치 접근 없음")
    mode.add_argument("--play", action="store_true", help="승인 후 nRF5340 PCM 송출")
    args = parser.parse_args()

    if args.play and (os.environ.get("SAYFE_DEV_ENABLE_HARDWARE") != "1" or
                      os.environ.get("SAYFE_AURACAST_APPROVED") != "1"):
        raise RuntimeError("장치 송출 승인 및 개발 하드웨어 플래그가 필요합니다")

    stages = []
    for label, zh_name, vi_name in STAGES:
        zh = inspect_wav(zh_name) if zh_name else None
        vi = inspect_wav(vi_name) if vi_name else None
        stages.append((label, zh, vi))
        print(f"{label}: BIG0/ZH={zh_name or '무음'}; "
              f"BIG1/VI={vi_name or '무음'}; "
              f"최대 길이={max(zh[1] if zh else 0, vi[1] if vi else 0):.2f}초",
              flush=True)
    if args.check:
        print("WAV 8개 형식/경로 확인 완료. 장치 송출 없음.", flush=True)
        return 0

    # Import only after the hardware gate and WAV inspection.
    from src.audio.auracast_output import AuracastPlaybackQueue
    from src.audio.foreign_slots import DEFAULT_FOREIGN_SLOTS, FOREIGN_A, FOREIGN_B

    playback = AuracastPlaybackQueue(slot_assignment=DEFAULT_FOREIGN_SLOTS)
    try:
        for label, zh, vi in stages:
            print(f"송출 시작: {label}", flush=True)
            if zh:
                playback.enqueue_slot_wav(FOREIGN_A, zh[0])
            if vi:
                playback.enqueue_slot_wav(FOREIGN_B, vi[0])
            time.sleep(0.25)
            process = playback._process
            if process is None or process.poll() is not None:
                raise RuntimeError("이 시험에서 연 aplay가 실행되지 않았습니다")
            # Queue depletion precedes the sound card buffer, so allow extra time.
            time.sleep(max(zh[1] if zh else 0, vi[1] if vi else 0) + 1.25)
            if any(playback.pending_slot_chunks().values()):
                raise RuntimeError(f"이전 단계 PCM이 남았습니다: {label}")
            print(f"송출 구간 종료: {label}", flush=True)
    finally:
        # Closes only this trial's own aplay child; does not touch host services.
        playback.stop()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, wave.Error) as exc:
        print(f"시험 중단: {exc}", file=sys.stderr)
        sys.exit(1)
