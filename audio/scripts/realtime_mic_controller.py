from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from src.runtime_paths import CACHE_ROOT, OUTPUT_ROOT, PROJECT_ROOT, PYTHON_BIN, require_hardware_enabled

PROJECT = PROJECT_ROOT
VENV_PYTHON = PYTHON_BIN

KO_DIR = (
    OUTPUT_ROOT
    / "realtime_safe_path"
    / "ko_input"
)

KO_DIR.mkdir(
    parents=True,
    exist_ok=True,
)

sys.path.insert(
    0,
    str(PROJECT),
)

from src.stt.vad_engine import (
    record_one_utterance,
)

from src.audio.korean_auracast_output import (
    get_korean_auracast_playback,
    stop_korean_auracast_playback,
)


def main():
    require_hardware_enabled()
    env = os.environ.copy()

    # -----------------------------------------------------
    # Korean Auracast
    # BTD 700에 무음 PCM을 지속 공급하여
    # 프로그램 실행 중 KO Auracast 방송을 유지한다.
    # -----------------------------------------------------
    ko_playback = get_korean_auracast_playback()

    # Hugging Face tokenizer 내부 CPU 병렬화 비활성화
    # NLLB CUDA/GPU 사용 및 TTS 병렬 실행에는 영향 없음
    env["TOKENIZERS_PARALLELISM"] = "false"

    env[
        "CONSTRUCTION_SAFETY_NLLB_MODEL"
    ] = os.environ.get(
        "CONSTRUCTION_SAFETY_NLLB_MODEL",
        str(PROJECT / "models" / "nllb_600m_ct2_int8"),
    )

    env[
        "CONSTRUCTION_SAFETY_TRANSLATION_DEVICE"
    ] = "cuda"

    env[
        "HF_HOME"
    ] = str(CACHE_ROOT / "huggingface")

    env[
        "PYTHONPATH"
    ] = str(PROJECT)

    worker = subprocess.Popen(
        [
            str(VENV_PYTHON),
            str(
                PROJECT
                / "scripts"
                / "realtime_gpu_worker.py"
            ),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        cwd=str(PROJECT),
        env=env,
    )

    if (
        worker.stdin is None
        or worker.stdout is None
    ):
        raise RuntimeError(
            "GPU Worker 시작 실패"
        )

    # Wait until models are loaded
    while True:
        line = worker.stdout.readline()

        if not line:
            raise RuntimeError(
                "GPU Worker가 종료되었습니다."
            )

        print(line, end="")

        if "WORKER_READY" in line:
            break

    print()
    print("=" * 70)
    print("REALTIME SAFE PATH READY")
    print("한국어로 말해주세요.")
    print("Ctrl+C : 종료")
    print("=" * 70)

    utterance = 0

    try:
        while True:
            # System Python + Silero VAD
            source = record_one_utterance()

            utterance += 1

            timestamp = datetime.now().strftime(
                "%Y%m%d_%H%M%S_%f"
            )[:-3]

            destination = (
                KO_DIR
                / f"{timestamp}_{utterance:04d}.wav"
            )

            shutil.copy2(
                source,
                destination,
            )

            print()
            print(
                "한국어 원음 저장:",
                destination,
            )

            # -------------------------------------------------
            # KO Auracast
            # 관리자 한국어 원음을 별도 TTS 없이
            # BTD 700 Auracast 방송으로 즉시 출력한다.
            # 기존 ZH/VI 처리와 독립적으로 동작한다.
            # -------------------------------------------------
            try:
                ko_chunks = ko_playback.enqueue_wav(
                    destination
                )

                print(
                    "[KO AURACAST] "
                    f"한국어 원음 queued "
                    f"chunks={ko_chunks}"
                )

            except Exception as error:
                print(
                    "[KO AURACAST] ERROR:",
                    error,
                )

            # Send WAV path to warm GPU worker
            worker.stdin.write(
                str(destination) + "\n"
            )

            worker.stdin.flush()

            # Wait for this utterance to finish
            while True:
                line = worker.stdout.readline()

                if not line:
                    raise RuntimeError(
                        "GPU Worker가 종료되었습니다."
                    )

                print(
                    line,
                    end="",
                )

                if line.startswith(
                    "WORKER_DONE"
                ):
                    break

            print()
            print("=" * 70)
            print("다음 발화를 기다립니다.")
            print("=" * 70)

    except KeyboardInterrupt:
        print()
        print("Ctrl+C : 종료합니다.")

    finally:
        try:
            worker.stdin.write(
                "__QUIT__\n"
            )

            worker.stdin.flush()
        except Exception:
            pass

        try:
            worker.wait(
                timeout=5
            )
        except subprocess.TimeoutExpired:
            worker.terminate()

        try:
            stop_korean_auracast_playback()
        except Exception:
            pass


if __name__ == "__main__":
    main()
