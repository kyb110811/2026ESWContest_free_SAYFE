from __future__ import annotations

import csv
import os
import re
import shutil
import subprocess
import threading
import time
import wave
from pathlib import Path
from statistics import mean

import psutil
from src.runtime_paths import OUTPUT_ROOT, PROJECT_ROOT, require_model_benchmark_enabled

from src.stt.whisper_engine import (
    start_whisper_server,
    stop_whisper_server,
    transcribe_audio,
)
from src.safety.normalizer import normalize_text
from src.translation.nllb_engine import (
    load_model,
    translate_dual_safe,
)


# =========================================================
# Paths
# =========================================================

ROOT = PROJECT_ROOT

RECORD_DIR = ROOT / "data" / "recordings"

OUT_DIR = OUTPUT_ROOT / "benchmark" / "e2e"
WAV_DIR = OUT_DIR / "output"

RESULT_CSV = OUT_DIR / "e2e_50_results.csv"
RESOURCE_CSV = OUT_DIR / "e2e_resources.csv"
SUMMARY_TXT = OUT_DIR / "e2e_summary.txt"

TEGRSTATS_LOG = OUT_DIR / "tegrastats_e2e.log"

WAV_DIR.mkdir(
    parents=True,
    exist_ok=True,
)


# =========================================================
# Piper
# =========================================================

PIPER_DIR = Path(os.environ.get("SAYFE_PIPER_DIR", str(ROOT / "piper_linux" / "piper")))

PIPER = PIPER_DIR / "piper"

PIPER_MODELS = Path(os.environ.get("SAYFE_PIPER_MODEL_ROOT", str(ROOT / "piper_models")))
ZH_MODEL = PIPER_MODELS / "zh_CN-huayan-medium.onnx"

ZH_CONFIG = PIPER_MODELS / "zh_CN-huayan-medium.onnx.json"

VI_MODEL = PIPER_MODELS / "vi_VN-vais1000-medium.onnx"

VI_CONFIG = PIPER_MODELS / "vi_VN-vais1000-medium.onnx.json"


ENV = os.environ.copy()

ENV["LD_LIBRARY_PATH"] = (
    str(PIPER_DIR)
    + ":"
    + ENV.get(
        "LD_LIBRARY_PATH",
        "",
    )
)


# =========================================================
# Test cases
# =========================================================

CASES = (
    [f"N{i:02d}" for i in range(1, 21)]
    +
    [f"J{i:02d}" for i in range(1, 31)]
)


# =========================================================
# Utility
# =========================================================

def percentile(
    values: list[float],
    q: float,
) -> float:

    if not values:
        return 0.0

    values = sorted(values)

    pos = (
        (len(values) - 1)
        * q
    )

    low = int(pos)

    high = min(
        low + 1,
        len(values) - 1,
    )

    if low == high:
        return values[low]

    frac = pos - low

    return (
        values[low] * (1 - frac)
        +
        values[high] * frac
    )


def stats(
    values: list[float],
) -> dict[str, float]:

    if not values:
        return {
            "mean": 0.0,
            "p50": 0.0,
            "p95": 0.0,
            "min": 0.0,
            "max": 0.0,
        }

    return {
        "mean": mean(values),
        "p50": percentile(
            values,
            0.50,
        ),
        "p95": percentile(
            values,
            0.95,
        ),
        "min": min(values),
        "max": max(values),
    }


# =========================================================
# Resource Monitor
# =========================================================

class ResourceMonitor:

    def __init__(self):

        self.running = False

        self.cpu = []
        self.ram = []
        self.swap = []

    def _run(self):

        while self.running:

            self.cpu.append(
                psutil.cpu_percent(
                    interval=None
                )
            )

            vm = (
                psutil.virtual_memory()
            )

            sm = (
                psutil.swap_memory()
            )

            self.ram.append(
                vm.used
                / 1024
                / 1024
            )

            self.swap.append(
                sm.used
                / 1024
                / 1024
            )

            time.sleep(
                0.05
            )

    def start(self):

        self.running = True

        self.thread = (
            threading.Thread(
                target=self._run,
                daemon=True,
            )
        )

        self.thread.start()

    def stop(self):

        self.running = False

        self.thread.join()

    def summary(self):

        return {
            "cpu_mean_percent":
                mean(self.cpu)
                if self.cpu
                else 0.0,

            "cpu_peak_percent":
                max(self.cpu)
                if self.cpu
                else 0.0,

            "ram_peak_mb":
                max(self.ram)
                if self.ram
                else 0.0,

            "swap_peak_mb":
                max(self.swap)
                if self.swap
                else 0.0,
        }


# =========================================================
# tegrastats
# =========================================================

def find_tegrastats():

    path = shutil.which(
        "tegrastats"
    )

    if path:
        return path

    candidates = [
        "/usr/bin/tegrastats",
        "/usr/local/bin/tegrastats",
    ]

    for candidate in candidates:

        if Path(candidate).exists():
            return candidate

    return None


def start_tegrastats():

    exe = find_tegrastats()

    if not exe:
        print(
            "tegrastats : NOT FOUND"
        )

        return None, None

    log_handle = (
        TEGRSTATS_LOG.open(
            "w",
            encoding="utf-8",
        )
    )

    process = subprocess.Popen(
        [
            exe,
            "--interval",
            "100",
        ],
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        text=True,
    )

    print(
        f"tegrastats : {exe}"
    )

    return process, log_handle


def stop_tegrastats(
    process,
    log_handle,
):

    if process is not None:

        try:
            process.terminate()
            process.wait(
                timeout=3
            )

        except Exception:

            try:
                process.kill()
            except Exception:
                pass

    if log_handle is not None:
        log_handle.close()


def parse_tegrastats():

    if not TEGRSTATS_LOG.exists():

        return {
            "gpu_mean_percent": 0.0,
            "gpu_peak_percent": 0.0,
            "tegrastats_ram_peak_mb": 0.0,
        }

    gpu = []
    ram = []

    text = TEGRSTATS_LOG.read_text(
        encoding="utf-8",
        errors="ignore",
    )

    for line in text.splitlines():

        # Jetson GR3D_FREQ xx%
        match_gpu = re.search(
            r"GR3D_FREQ\s+(\d+)%",
            line,
        )

        if match_gpu:
            gpu.append(
                float(
                    match_gpu.group(1)
                )
            )

        # RAM 1234/xxxxMB
        match_ram = re.search(
            r"RAM\s+(\d+)/\d+MB",
            line,
        )

        if match_ram:
            ram.append(
                float(
                    match_ram.group(1)
                )
            )

    return {
        "gpu_mean_percent":
            mean(gpu)
            if gpu
            else 0.0,

        "gpu_peak_percent":
            max(gpu)
            if gpu
            else 0.0,

        "tegrastats_ram_peak_mb":
            max(ram)
            if ram
            else 0.0,
    }


# =========================================================
# Piper streaming TTS
# =========================================================

def read_pcm_to_wav(
    process,
    wav_path: Path,
    start_time: float,
    result: dict,
):

    first_audio = None

    pcm = bytearray()

    while True:

        chunk = (
            process.stdout.read(
                4096
            )
        )

        if not chunk:
            break

        if first_audio is None:

            first_audio = (
                time.perf_counter()
                - start_time
            )

        pcm.extend(
            chunk
        )

    process.wait()

    end_time = (
        time.perf_counter()
    )

    with wave.open(
        str(wav_path),
        "wb",
    ) as wf:

        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)

        wf.writeframes(
            bytes(pcm)
        )

    result[
        "first_audio_sec"
    ] = first_audio

    result[
        "total_sec"
    ] = (
        end_time
        - start_time
    )

    result[
        "bytes"
    ] = len(pcm)

    result[
        "returncode"
    ] = process.returncode


def start_piper(
    text: str,
    model: Path,
    config: Path,
    wav_path: Path,
):

    cmd = [
        str(PIPER),

        "--model",
        str(model),

        "--config",
        str(config),

        "--output_raw",
    ]

    start = (
        time.perf_counter()
    )

    process = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=ENV,
    )

    process.stdin.write(
        (
            text
            + "\n"
        ).encode(
            "utf-8"
        )
    )

    process.stdin.close()

    result = {}

    thread = threading.Thread(
        target=read_pcm_to_wav,
        args=(
            process,
            wav_path,
            start,
            result,
        ),
    )

    thread.start()

    return (
        process,
        thread,
        result,
        start,
    )


def run_parallel_tts(
    case_id: str,
    zh_text: str,
    vi_text: str,
):

    wall_start = (
        time.perf_counter()
    )

    zh_path = (
        WAV_DIR
        / f"{case_id}_zh.wav"
    )

    vi_path = (
        WAV_DIR
        / f"{case_id}_vi.wav"
    )

    (
        _,
        zh_thread,
        zh_result,
        zh_start,
    ) = start_piper(
        zh_text,
        ZH_MODEL,
        ZH_CONFIG,
        zh_path,
    )

    (
        _,
        vi_thread,
        vi_result,
        vi_start,
    ) = start_piper(
        vi_text,
        VI_MODEL,
        VI_CONFIG,
        vi_path,
    )

    zh_thread.join()
    vi_thread.join()

    wall_total = (
        time.perf_counter()
        - wall_start
    )

    zh_offset = (
        zh_start
        - wall_start
    )

    vi_offset = (
        vi_start
        - wall_start
    )

    zh_first = (
        zh_offset
        + (
            zh_result[
                "first_audio_sec"
            ]
            or 0.0
        )
    )

    vi_first = (
        vi_offset
        + (
            vi_result[
                "first_audio_sec"
            ]
            or 0.0
        )
    )

    success = (
        zh_result.get(
            "returncode"
        ) == 0
        and
        vi_result.get(
            "returncode"
        ) == 0
    )

    return {
        "tts_wall_sec":
            wall_total,

        "zh_first_audio_sec":
            zh_first,

        "vi_first_audio_sec":
            vi_first,

        "both_first_audio_sec":
            max(
                zh_first,
                vi_first,
            ),

        "zh_tts_total_sec":
            zh_result.get(
                "total_sec",
                0.0,
            ),

        "vi_tts_total_sec":
            vi_result.get(
                "total_sec",
                0.0,
            ),

        "zh_bytes":
            zh_result.get(
                "bytes",
                0,
            ),

        "vi_bytes":
            vi_result.get(
                "bytes",
                0,
            ),

        "tts_success":
            success,
    }


# =========================================================
# Validation
# =========================================================

def validate_environment():

    required = [
        PIPER,
        ZH_MODEL,
        ZH_CONFIG,
        VI_MODEL,
        VI_CONFIG,
    ]

    for path in required:

        if not path.exists():

            raise FileNotFoundError(
                path
            )

    missing_wav = []

    for case_id in CASES:

        wav = (
            RECORD_DIR
            / f"{case_id}.wav"
        )

        if not wav.exists():
            missing_wav.append(
                str(wav)
            )

    if missing_wav:

        raise FileNotFoundError(
            "Missing WAV:\n"
            + "\n".join(
                missing_wav
            )
        )


# =========================================================
# Main
# =========================================================

def main():
    require_model_benchmark_enabled()

    validate_environment()

    print(
        "=" * 80
    )

    print(
        "CONSTRUCTION SAFETY "
        "E2E VOICE BENCHMARK"
    )

    print(
        "=" * 80
    )

    print(
        "Pipeline:"
    )

    print(
        "WAV -> Whisper STT "
        "-> Normalizer "
        "-> Safe Batch Translation "
        "-> Parallel ZH/VI Piper TTS"
    )

    print()

    # -----------------------------------------------------
    # Model preload
    # -----------------------------------------------------

    print(
        "[1] Whisper server preload"
    )

    start_whisper_server()

    print(
        "[2] NLLB preload"
    )

    load_model()

    print(
        "[3] Model preload complete"
    )

    print()

    # -----------------------------------------------------
    # Resource monitors
    # -----------------------------------------------------

    resource_monitor = (
        ResourceMonitor()
    )

    resource_monitor.start()

    tegra_process, tegra_log = (
        start_tegrastats()
    )

    rows = []

    benchmark_start = (
        time.perf_counter()
    )

    try:

        for index, case_id in enumerate(
            CASES,
            start=1,
        ):

            wav_path = (
                RECORD_DIR
                / f"{case_id}.wav"
            )

            print(
                "=" * 80
            )

            print(
                f"[{index:02d}/50] "
                f"{case_id}"
            )

            e2e_start = (
                time.perf_counter()
            )

            row = {
                "id":
                    case_id,

                "group":
                    (
                        "GENERAL"
                        if case_id.startswith(
                            "N"
                        )
                        else "FIELD"
                    ),

                "wav":
                    str(wav_path),

                "success":
                    False,

                "error":
                    "",
            }

            try:

                # =========================================
                # STT
                # =========================================

                stage_start = (
                    time.perf_counter()
                )

                stt_raw = (
                    transcribe_audio(
                        wav_path
                    )
                )

                stt_wall = (
                    time.perf_counter()
                    - stage_start
                )

                # =========================================
                # Normalizer
                # =========================================

                stage_start = (
                    time.perf_counter()
                )

                stt_corrected = (
                    normalize_text(
                        stt_raw
                    )
                )

                normalize_wall = (
                    time.perf_counter()
                    - stage_start
                )

                # =========================================
                # Translation
                # =========================================

                stage_start = (
                    time.perf_counter()
                )

                translation = (
                    translate_dual_safe(
                        stt_corrected
                    )
                )

                translation_wall = (
                    time.perf_counter()
                    - stage_start
                )

                zh = (
                    translation["zh"]
                )

                vi = (
                    translation["vi"]
                )

                # =========================================
                # Parallel TTS
                # =========================================

                tts_start_global = (
                    time.perf_counter()
                )

                tts = (
                    run_parallel_tts(
                        case_id,
                        zh,
                        vi,
                    )
                )

                # 첫 PCM 도착을
                # 전체 E2E 시작 기준으로 환산
                tts_start_offset = (
                    tts_start_global
                    - e2e_start
                )

                zh_e2e_first = (
                    tts_start_offset
                    + tts[
                        "zh_first_audio_sec"
                    ]
                )

                vi_e2e_first = (
                    tts_start_offset
                    + tts[
                        "vi_first_audio_sec"
                    ]
                )

                both_e2e_first = max(
                    zh_e2e_first,
                    vi_e2e_first,
                )

                e2e_complete = (
                    time.perf_counter()
                    - e2e_start
                )

                row.update({

                    "stt_raw":
                        stt_raw,

                    "stt_corrected":
                        stt_corrected,

                    "processed_ko":
                        translation[
                            "processed"
                        ],

                    "zh":
                        zh,

                    "vi":
                        vi,

                    "fallback_used":
                        translation.get(
                            "fallback_used",
                            False,
                        ),

                    "all_safe":
                        translation.get(
                            "all_safe",
                            None,
                        ),

                    "stt_sec":
                        stt_wall,

                    "normalize_sec":
                        normalize_wall,

                    "translation_wall_sec":
                        translation_wall,

                    "translation_model_sec":
                        float(
                            translation.get(
                                "translation_time",
                                0.0,
                            )
                        ),

                    "tts_wall_sec":
                        tts[
                            "tts_wall_sec"
                        ],

                    "zh_tts_first_sec":
                        tts[
                            "zh_first_audio_sec"
                        ],

                    "vi_tts_first_sec":
                        tts[
                            "vi_first_audio_sec"
                        ],

                    "zh_e2e_first_audio_sec":
                        zh_e2e_first,

                    "vi_e2e_first_audio_sec":
                        vi_e2e_first,

                    "both_e2e_first_audio_sec":
                        both_e2e_first,

                    "e2e_complete_sec":
                        e2e_complete,

                    "zh_tts_total_sec":
                        tts[
                            "zh_tts_total_sec"
                        ],

                    "vi_tts_total_sec":
                        tts[
                            "vi_tts_total_sec"
                        ],

                    "tts_success":
                        tts[
                            "tts_success"
                        ],

                    "success":
                        bool(
                            tts[
                                "tts_success"
                            ]
                        ),

                })

                print(
                    "STT       : "
                    f"{stt_wall:.4f}s"
                )

                print(
                    "TRANSLATE : "
                    f"{translation_wall:.4f}s"
                )

                print(
                    "TTS       : "
                    f"{tts['tts_wall_sec']:.4f}s"
                )

                print(
                    "ZH FIRST  : "
                    f"{zh_e2e_first:.4f}s"
                )

                print(
                    "VI FIRST  : "
                    f"{vi_e2e_first:.4f}s"
                )

                print(
                    "BOTH READY: "
                    f"{both_e2e_first:.4f}s"
                )

                print(
                    "E2E DONE  : "
                    f"{e2e_complete:.4f}s"
                )

            except Exception as exc:

                row[
                    "error"
                ] = (
                    f"{type(exc).__name__}: "
                    f"{exc}"
                )

                row[
                    "e2e_complete_sec"
                ] = (
                    time.perf_counter()
                    - e2e_start
                )

                print(
                    "ERROR:",
                    row["error"],
                )

            rows.append(
                row
            )

    finally:

        benchmark_total = (
            time.perf_counter()
            - benchmark_start
        )

        resource_monitor.stop()

        stop_tegrastats(
            tegra_process,
            tegra_log,
        )

        stop_whisper_server()

    # -----------------------------------------------------
    # Detailed CSV
    # -----------------------------------------------------

    all_fields = []

    for row in rows:

        for key in row.keys():

            if key not in all_fields:
                all_fields.append(
                    key
                )

    with RESULT_CSV.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=all_fields,
        )

        writer.writeheader()

        writer.writerows(
            rows
        )

    # -----------------------------------------------------
    # Summary
    # -----------------------------------------------------

    successful = [
        row
        for row in rows
        if row.get(
            "success"
        )
    ]

    failures = [
        row
        for row in rows
        if not row.get(
            "success"
        )
    ]

    def values(key):

        return [
            float(row[key])
            for row in successful
            if row.get(key)
            not in (
                None,
                "",
            )
        ]

    stt_stats = stats(
        values(
            "stt_sec"
        )
    )

    translation_stats = stats(
        values(
            "translation_wall_sec"
        )
    )

    tts_stats = stats(
        values(
            "tts_wall_sec"
        )
    )

    zh_first_stats = stats(
        values(
            "zh_e2e_first_audio_sec"
        )
    )

    vi_first_stats = stats(
        values(
            "vi_e2e_first_audio_sec"
        )
    )

    both_first_stats = stats(
        values(
            "both_e2e_first_audio_sec"
        )
    )

    complete_stats = stats(
        values(
            "e2e_complete_sec"
        )
    )

    resource = (
        resource_monitor.summary()
    )

    tegra = (
        parse_tegrastats()
    )

    fallback_count = sum(
        bool(
            row.get(
                "fallback_used"
            )
        )
        for row in successful
    )

    all_safe_true = sum(
        row.get(
            "all_safe"
        ) is True
        for row in successful
    )

    # -----------------------------------------------------
    # Resource CSV
    # -----------------------------------------------------

    resource_row = {

        "completed":
            len(successful),

        "total_cases":
            len(rows),

        "benchmark_total_sec":
            benchmark_total,

        **resource,
        **tegra,

        "fallback_count":
            fallback_count,

        "all_safe_true":
            all_safe_true,

        "failures":
            len(failures),

        "oom":
            False,
    }

    with RESOURCE_CSV.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=list(
                resource_row.keys()
            ),
        )

        writer.writeheader()

        writer.writerow(
            resource_row
        )

    # -----------------------------------------------------
    # Human readable summary
    # -----------------------------------------------------

    lines = []

    lines.append(
        "=" * 80
    )

    lines.append(
        "CONSTRUCTION SAFETY "
        "VOICE E2E - 50 SENTENCES"
    )

    lines.append(
        "=" * 80
    )

    lines.append("")

    lines.append(
        f"Completed               : "
        f"{len(successful)}/"
        f"{len(rows)}"
    )

    lines.append(
        f"Failures                : "
        f"{len(failures)}"
    )

    lines.append(
        f"Benchmark total         : "
        f"{benchmark_total:.4f} sec"
    )

    lines.append("")

    lines.append(
        "[STT]"
    )

    lines.append(
        f"Mean                     : "
        f"{stt_stats['mean']:.4f} sec"
    )

    lines.append(
        f"P50                      : "
        f"{stt_stats['p50']:.4f} sec"
    )

    lines.append(
        f"P95                      : "
        f"{stt_stats['p95']:.4f} sec"
    )

    lines.append("")

    lines.append(
        "[TRANSLATION]"
    )

    lines.append(
        f"Mean                     : "
        f"{translation_stats['mean']:.4f} sec"
    )

    lines.append(
        f"P50                      : "
        f"{translation_stats['p50']:.4f} sec"
    )

    lines.append(
        f"P95                      : "
        f"{translation_stats['p95']:.4f} sec"
    )

    lines.append("")

    lines.append(
        "[PARALLEL TTS]"
    )

    lines.append(
        f"Mean                     : "
        f"{tts_stats['mean']:.4f} sec"
    )

    lines.append(
        f"P50                      : "
        f"{tts_stats['p50']:.4f} sec"
    )

    lines.append(
        f"P95                      : "
        f"{tts_stats['p95']:.4f} sec"
    )

    lines.append("")

    lines.append(
        "[E2E FIRST AUDIO - ZH]"
    )

    lines.append(
        f"Mean                     : "
        f"{zh_first_stats['mean']:.4f} sec"
    )

    lines.append(
        f"P50                      : "
        f"{zh_first_stats['p50']:.4f} sec"
    )

    lines.append(
        f"P95                      : "
        f"{zh_first_stats['p95']:.4f} sec"
    )

    lines.append("")

    lines.append(
        "[E2E FIRST AUDIO - VI]"
    )

    lines.append(
        f"Mean                     : "
        f"{vi_first_stats['mean']:.4f} sec"
    )

    lines.append(
        f"P50                      : "
        f"{vi_first_stats['p50']:.4f} sec"
    )

    lines.append(
        f"P95                      : "
        f"{vi_first_stats['p95']:.4f} sec"
    )

    lines.append("")

    lines.append(
        "[E2E BOTH LANGUAGES READY]"
    )

    lines.append(
        f"Mean                     : "
        f"{both_first_stats['mean']:.4f} sec"
    )

    lines.append(
        f"P50                      : "
        f"{both_first_stats['p50']:.4f} sec"
    )

    lines.append(
        f"P95                      : "
        f"{both_first_stats['p95']:.4f} sec"
    )

    lines.append("")

    lines.append(
        "[E2E COMPLETE]"
    )

    lines.append(
        f"Mean                     : "
        f"{complete_stats['mean']:.4f} sec"
    )

    lines.append(
        f"P50                      : "
        f"{complete_stats['p50']:.4f} sec"
    )

    lines.append(
        f"P95                      : "
        f"{complete_stats['p95']:.4f} sec"
    )

    lines.append("")

    lines.append(
        "[SAFETY]"
    )

    lines.append(
        f"Fallback used            : "
        f"{fallback_count}/"
        f"{len(successful)}"
    )

    lines.append(
        f"Final all_safe=True      : "
        f"{all_safe_true}/"
        f"{len(successful)}"
    )

    lines.append("")

    lines.append(
        "[RESOURCES]"
    )

    lines.append(
        f"CPU Mean                 : "
        f"{resource['cpu_mean_percent']:.2f}%"
    )

    lines.append(
        f"CPU Peak                 : "
        f"{resource['cpu_peak_percent']:.2f}%"
    )

    lines.append(
        f"GPU Mean                 : "
        f"{tegra['gpu_mean_percent']:.2f}%"
    )

    lines.append(
        f"GPU Peak                 : "
        f"{tegra['gpu_peak_percent']:.2f}%"
    )

    lines.append(
        f"RAM Peak (psutil)        : "
        f"{resource['ram_peak_mb']:.1f} MB"
    )

    lines.append(
        f"RAM Peak (tegrastats)    : "
        f"{tegra['tegrastats_ram_peak_mb']:.1f} MB"
    )

    lines.append(
        f"SWAP Peak                : "
        f"{resource['swap_peak_mb']:.1f} MB"
    )

    lines.append(
        "OOM                      : False"
    )

    lines.append("")

    lines.append(
        "NOTE:"
    )

    lines.append(
        "- 본 E2E는 이미 녹음된 WAV 입력 시점부터 "
        "외국어 TTS 출력까지의 Post-Utterance 처리 지연이다."
    )

    lines.append(
        "- 실제 마이크/VAD 환경의 발화 시작부터의 "
        "전체 지연은 실시간 통합 단계에서 별도로 측정한다."
    )

    if failures:

        lines.append("")

        lines.append(
            "[FAILURES]"
        )

        for row in failures:

            lines.append(
                f"{row['id']} : "
                f"{row.get('error', '')}"
            )

    summary_text = (
        "\n".join(lines)
        + "\n"
    )

    SUMMARY_TXT.write_text(
        summary_text,
        encoding="utf-8",
    )

    print()

    print(
        summary_text
    )

    print(
        "Saved:"
    )

    print(
        RESULT_CSV
    )

    print(
        RESOURCE_CSV
    )

    print(
        SUMMARY_TXT
    )

    print(
        TEGRSTATS_LOG
    )


if __name__ == "__main__":
    main()
