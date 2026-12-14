from __future__ import annotations

import json
import os
import signal
import shutil
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path
from src.runtime_paths import CACHE_ROOT, OUTPUT_ROOT, PROJECT_ROOT, PYTHON_BIN, require_hardware_enabled

PROJECT = PROJECT_ROOT
VENV_PYTHON = PYTHON_BIN
MIC_STATE_PATH = OUTPUT_ROOT / "final_ui" / "admin_mic_state.json"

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

from src.audio.btd700_ipc import handle_fast_path_request_line  # noqa: F401 - IPC contract lives in a light module
from src.audio.korean_auracast_output import (
    get_korean_auracast_playback,
    stop_korean_auracast_playback,
)


def write_mic_state(status: str, session_id: str) -> None:
    MIC_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "status": status,
        "pid": os.getpid(),
        "session_id": session_id,
        "timestamp": datetime.now().astimezone().isoformat(
            timespec="milliseconds"
        ),
    }
    temporary = MIC_STATE_PATH.with_name(
        f".{MIC_STATE_PATH.name}.{os.getpid()}.tmp"
    )
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, MIC_STATE_PATH)


def main():
    require_hardware_enabled()
    env = os.environ.copy()

    # UI에서 선택한 방송 언어
    selected_languages = {
        lang.strip()
        for lang in env.get(
            "SAYFE_LANGUAGES",
            "ko,zh,vi",
        ).split(",")
        if lang.strip()
    }

    from src.translation.language_support import invalid_language_status
    language_error = invalid_language_status(selected_languages)
    if language_error:
        print("[SAY:FE]", language_error, flush=True)
        return

    from src.translation.language_support import blocked_broadcast_languages, broadcast_block_status
    if blocked_broadcast_languages(selected_languages):
        print("[SAY:FE]", broadcast_block_status(selected_languages), flush=True)
        return

    from src.audio.foreign_slots import runtime_assignment
    _, slot_error = runtime_assignment(env)
    if slot_error:
        print("[SAY:FE]", slot_error, flush=True)
        return

    mic_session_id = env.get("SAYFE_MIC_SESSION_ID", "").strip()
    capture_request = threading.Event()
    capture_phase = "starting"

    def request_one_capture(_signum, _frame):
        nonlocal capture_phase
        if capture_phase != "ready":
            return
        capture_phase = "requested"
        capture_request.set()

    signal.signal(signal.SIGUSR1, request_one_capture)
    write_mic_state(capture_phase, mic_session_id)

    print(
        "[SAY:FE] Selected languages:",
        sorted(selected_languages),
    )

    # -----------------------------------------------------
    # Korean Auracast
    # BTD 700에 무음 PCM을 지속 공급하여
    # 프로그램 실행 중 KO Auracast 방송을 유지한다.
    # -----------------------------------------------------
    # BTD700 is ALWAYS opened, whatever the admin PTT checkboxes say,
    # because automatic emergency warnings and the original Korean microphone audio use it.
    ko_playback = None
    try:
        ko_playback = get_korean_auracast_playback()
        print("[SAY:FE] BTD700 channel enabled · KOREAN")
    except Exception as error:      # nRF-only PTT must still work; BTD700 outputs then report FAILED
        print(f"[SAY:FE] BTD700 channel UNAVAILABLE: {type(error).__name__}: {error}", flush=True)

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
        "CONSTRUCTION_SAFETY_NLLB_TOKENIZER"
    ] = str(
        PROJECT / "models" / "nllb_tokenizer"
    )

    env[
        "HF_HOME"
    ] = str(CACHE_ROOT / "huggingface")

    env[
        "PYTHONPATH"
    ] = str(PROJECT)

    # GPU worker의 Fast Path 스레드는 BTD 700을 직접 열지 않는다.
    # 전용 단방향 pipe로 WAV 경로만 보내고, 이 owner 프로세스가
    # 기존 KoreanAuracastPlayback queue에 넣는다.
    ko_fast_path_read_fd = None
    ko_fast_path_write_fd = None
    pass_fds = ()

    if ko_playback is not None:
        (
            ko_fast_path_read_fd,
            ko_fast_path_write_fd,
        ) = os.pipe()
        env["SAYFE_KO_FAST_PATH_FD"] = str(
            ko_fast_path_write_fd
        )
        pass_fds = (ko_fast_path_write_fd,)
    else:
        env.pop("SAYFE_KO_FAST_PATH_FD", None)

    worker = subprocess.Popen(
        [
            str(VENV_PYTHON),
            str(
                PROJECT
                / "scripts"
                / "ui_gpu_worker.py"
            ),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        cwd=str(PROJECT),
        env=env,
        pass_fds=pass_fds,
    )

    if ko_fast_path_write_fd is not None:
        os.close(ko_fast_path_write_fd)
        ko_fast_path_write_fd = None

    def consume_ko_fast_path_requests():
        if ko_fast_path_read_fd is None or ko_playback is None:
            return

        with os.fdopen(
            ko_fast_path_read_fd,
            "r",
            encoding="utf-8",
        ) as request_pipe:
            for line in request_pipe:
                if not line.strip():
                    continue
                try:
                    outcome = handle_fast_path_request_line(line, ko_playback)
                    if outcome.get("status") not in ("queued", "queued_general"):
                        print(f"[BTD700 IPC] {outcome['status']}", flush=True)
                except Exception as error:
                    print(
                        "[KO FAST PATH IPC] ERROR:",
                        error,
                        flush=True,
                    )

    ko_fast_path_thread = None
    if ko_fast_path_read_fd is not None:
        ko_fast_path_thread = threading.Thread(
            target=consume_ko_fast_path_requests,
            name="ko-fast-path-ipc",
            daemon=True,
        )
        ko_fast_path_thread.start()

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
    capture_phase = "ready"
    write_mic_state(capture_phase, mic_session_id)

    try:
        while True:
            capture_request.wait()
            capture_request.clear()
            capture_phase = "listening"
            write_mic_state(capture_phase, mic_session_id)

            # System Python + Silero VAD
            source = record_one_utterance()
            capture_phase = "processing"
            write_mic_state(capture_phase, mic_session_id)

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

            # The original microphone WAV is retained so BTD700 can play Korean unchanged;
            # the worker creates Chinese/Vietnamese speech for BIG0/BIG1.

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
            print("관리자 음성 입력 대기 중입니다.")
            print("=" * 70)
            capture_phase = "ready"
            write_mic_state(capture_phase, mic_session_id)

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
                worker.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

        if ko_fast_path_thread is not None:
            ko_fast_path_thread.join(timeout=1.0)

        if ko_playback is not None:
            try:
                stop_korean_auracast_playback()
            except Exception:
                pass

        capture_phase = "stopped"
        write_mic_state(capture_phase, mic_session_id)


if __name__ == "__main__":
    main()
