from __future__ import annotations

import csv
import gc
import os
import re
import statistics
import subprocess
import threading
import time
from pathlib import Path

import ctranslate2
import psutil
from transformers import AutoTokenizer

from src.translation.nllb_engine import (
    CT2_MODEL_DIR,
    NLLB_MODEL_NAME,
    SOURCE_LANGUAGE,
    LANGUAGES,
    BEAM_SIZE,
    MAX_DECODING_LENGTH,
)
from src.translation.safety_preprocessor import (
    preprocess_for_translation,
)


# =========================================================
# 경로
# =========================================================

INPUT_CSV = Path(
    "benchmark/stt/stt_50_results_improved.csv"
)

OUT_DIR = Path(
    "benchmark/execution_modes"
)

OUT_DIR.mkdir(
    parents=True,
    exist_ok=True,
)

RESULT_CSV = OUT_DIR / "execution_modes_results.csv"
SUMMARY_TXT = OUT_DIR / "execution_modes_summary.txt"
RESOURCE_CSV = OUT_DIR / "execution_modes_resources.csv"
PARALLEL_LOG_CSV = OUT_DIR / "parallel_overlap_log.csv"


# =========================================================
# 설정
# =========================================================

DEVICE = os.getenv(
    "CONSTRUCTION_SAFETY_TRANSLATION_DEVICE",
    "cuda",
).strip().lower()

COMPUTE_TYPE = (
    "int8_float16"
    if DEVICE == "cuda"
    else "int8"
)

TEGRA_INTERVAL_MS = 100

MODES = [
    "sequential",
    "batch",
    "parallel",
]


# =========================================================
# 통계
# =========================================================

def percentile(values, p):
    if not values:
        return 0.0

    values = sorted(values)

    index = (len(values) - 1) * p
    lower = int(index)
    upper = min(
        lower + 1,
        len(values) - 1,
    )

    fraction = index - lower

    return (
        values[lower] * (1 - fraction)
        + values[upper] * fraction
    )


# =========================================================
# tegrastats
# =========================================================

def start_tegrastats(mode):
    logfile = OUT_DIR / f"tegrastats_{mode}.log"

    try:
        process = subprocess.Popen(
            [
                "tegrastats",
                "--interval",
                str(TEGRA_INTERVAL_MS),
            ],
            stdout=logfile.open("w"),
            stderr=subprocess.STDOUT,
            text=True,
        )

        return process, logfile

    except Exception as e:
        print(
            f"[WARN] tegrastats 시작 실패: {e}"
        )

        return None, logfile


def stop_tegrastats(process):
    if process is None:
        return

    try:
        process.terminate()
        process.wait(timeout=3)

    except Exception:
        try:
            process.kill()
        except Exception:
            pass


def parse_tegrastats(path):
    gpu_values = []
    ram_used_values = []
    swap_used_values = []

    if not path.exists():
        return {
            "gpu_mean": None,
            "gpu_peak": None,
            "ram_peak_mb": None,
            "swap_peak_mb": None,
        }

    text = path.read_text(
        encoding="utf-8",
        errors="ignore",
    )

    for line in text.splitlines():

        # Jetson GPU utilization
        gpu_match = re.search(
            r"GR3D_FREQ\s+(\d+)%",
            line,
        )

        if gpu_match:
            gpu_values.append(
                float(gpu_match.group(1))
            )

        # RAM 1234/8000MB
        ram_match = re.search(
            r"RAM\s+(\d+)/(\d+)MB",
            line,
        )

        if ram_match:
            ram_used_values.append(
                float(ram_match.group(1))
            )

        # SWAP 123/4000MB
        swap_match = re.search(
            r"SWAP\s+(\d+)/(\d+)MB",
            line,
        )

        if swap_match:
            swap_used_values.append(
                float(swap_match.group(1))
            )

    return {
        "gpu_mean": (
            statistics.mean(gpu_values)
            if gpu_values
            else None
        ),
        "gpu_peak": (
            max(gpu_values)
            if gpu_values
            else None
        ),
        "ram_peak_mb": (
            max(ram_used_values)
            if ram_used_values
            else None
        ),
        "swap_peak_mb": (
            max(swap_used_values)
            if swap_used_values
            else None
        ),
    }


# =========================================================
# CPU/RAM 모니터
# =========================================================

class ResourceMonitor:
    def __init__(self):
        self.running = False
        self.thread = None

        self.cpu_values = []
        self.ram_values = []
        self.swap_values = []

    def _loop(self):
        while self.running:
            self.cpu_values.append(
                psutil.cpu_percent(
                    interval=None
                )
            )

            vm = psutil.virtual_memory()
            sw = psutil.swap_memory()

            self.ram_values.append(
                vm.used / 1024 / 1024
            )

            self.swap_values.append(
                sw.used / 1024 / 1024
            )

            time.sleep(0.1)

    def start(self):
        self.running = True

        psutil.cpu_percent(
            interval=None
        )

        self.thread = threading.Thread(
            target=self._loop,
            daemon=True,
        )

        self.thread.start()

    def stop(self):
        self.running = False

        if self.thread:
            self.thread.join(
                timeout=2
            )

    def summary(self):
        return {
            "cpu_mean": (
                statistics.mean(
                    self.cpu_values
                )
                if self.cpu_values
                else 0.0
            ),
            "cpu_peak": (
                max(self.cpu_values)
                if self.cpu_values
                else 0.0
            ),
            "ram_peak_mb_psutil": (
                max(self.ram_values)
                if self.ram_values
                else 0.0
            ),
            "swap_peak_mb_psutil": (
                max(self.swap_values)
                if self.swap_values
                else 0.0
            ),
        }


# =========================================================
# Tokenizer
# =========================================================

print("=" * 80)
print("Tokenizer loading")
print("=" * 80)

tokenizer = AutoTokenizer.from_pretrained(
    NLLB_MODEL_NAME,
    src_lang=SOURCE_LANGUAGE,
)

tokenizer.src_lang = SOURCE_LANGUAGE


def get_target_token(lang):
    code = LANGUAGES[lang]["nllb_code"]

    target_id = tokenizer.convert_tokens_to_ids(
        code
    )

    if target_id == tokenizer.unk_token_id:
        raise RuntimeError(
            f"언어 토큰 없음: {code}"
        )

    return tokenizer.convert_ids_to_tokens(
        [target_id]
    )[0]


ZH_TOKEN = get_target_token("zh")
VI_TOKEN = get_target_token("vi")


# =========================================================
# 입력 50문장 사전 준비
# =========================================================

with INPUT_CSV.open(
    "r",
    encoding="utf-8-sig",
) as f:
    input_rows = list(
        csv.DictReader(f)
    )


prepared = []

for row in input_rows:

    original = row["normalized"].strip()

    safe = preprocess_for_translation(
        original
    )

    units = safe.get(
        "units",
        [],
    )

    if not units:
        units = [
            safe["processed"]
        ]

    prepared_units = []

    for unit in units:

        encoded = tokenizer(
            unit,
            add_special_tokens=True,
            truncation=True,
            max_length=192,
            return_attention_mask=False,
        )

        source_tokens = (
            tokenizer.convert_ids_to_tokens(
                encoded["input_ids"]
            )
        )

        prepared_units.append(
            source_tokens
        )

    prepared.append({
        "id": row["id"],
        "original": original,
        "processed": safe["processed"],
        "units": prepared_units,
    })


# =========================================================
# Translator 생성
# =========================================================

def make_translator(inter_threads):
    return ctranslate2.Translator(
        str(CT2_MODEL_DIR),
        device=DEVICE,
        device_index=0,
        compute_type=COMPUTE_TYPE,
        inter_threads=inter_threads,
        intra_threads=2 if DEVICE == "cuda" else 4,
    )


# =========================================================
# 공통 번역 옵션
# =========================================================

TRANSLATE_KWARGS = {
    "beam_size": BEAM_SIZE,
    "max_decoding_length": MAX_DECODING_LENGTH,
    "repetition_penalty": 1.05,
    "return_scores": False,
}


# =========================================================
# Sequential
# =========================================================

def translate_sequential(
    translator,
    source_tokens,
):
    start = time.perf_counter()

    zh_start = time.perf_counter()

    translator.translate_batch(
        [source_tokens],
        target_prefix=[
            [ZH_TOKEN]
        ],
        **TRANSLATE_KWARGS,
    )

    zh_end = time.perf_counter()

    vi_start = time.perf_counter()

    translator.translate_batch(
        [source_tokens],
        target_prefix=[
            [VI_TOKEN]
        ],
        **TRANSLATE_KWARGS,
    )

    vi_end = time.perf_counter()

    end = time.perf_counter()

    return {
        "total": end - start,
        "zh_time": zh_end - zh_start,
        "vi_time": vi_end - vi_start,
        "overlap": 0.0,
        "max_active_batches": 1,
    }


# =========================================================
# Batch
# =========================================================

def translate_batch_mode(
    translator,
    source_tokens,
):
    start = time.perf_counter()

    translator.translate_batch(
        [
            source_tokens,
            source_tokens,
        ],
        target_prefix=[
            [ZH_TOKEN],
            [VI_TOKEN],
        ],
        **TRANSLATE_KWARGS,
    )

    end = time.perf_counter()

    return {
        "total": end - start,
        "zh_time": None,
        "vi_time": None,
        "overlap": None,
        "max_active_batches": 1,
    }


# =========================================================
# Parallel
# =========================================================

def translate_parallel(
    translator,
    source_tokens,
    overlap_rows,
    sentence_id,
):

    monitor_running = True
    active_values = []

    t0 = time.perf_counter()

    def monitor():
        while monitor_running:
            now = time.perf_counter()

            active = (
                translator.num_active_batches
            )

            queued = (
                translator.num_queued_batches
            )

            active_values.append(
                active
            )

            overlap_rows.append({
                "sentence_id": sentence_id,
                "time_from_start_sec":
                    round(now - t0, 6),
                "active_batches": active,
                "queued_batches": queued,
            })

            time.sleep(0.005)

    thread = threading.Thread(
        target=monitor,
        daemon=True,
    )

    thread.start()

    start = time.perf_counter()

    zh_submit = time.perf_counter()

    zh_async = translator.translate_batch(
        [source_tokens],
        target_prefix=[
            [ZH_TOKEN]
        ],
        asynchronous=True,
        **TRANSLATE_KWARGS,
    )[0]

    vi_submit = time.perf_counter()

    vi_async = translator.translate_batch(
        [source_tokens],
        target_prefix=[
            [VI_TOKEN]
        ],
        asynchronous=True,
        **TRANSLATE_KWARGS,
    )[0]

    zh_async.result()
    zh_done = time.perf_counter()

    vi_async.result()
    vi_done = time.perf_counter()

    end = time.perf_counter()

    monitor_running = False
    thread.join(
        timeout=1
    )

    # 두 요청의 실행 구간은 내부 스케줄링과
    # 완전히 동일하다고 볼 수 없으므로 참고 지표로 사용.
    overlap = max(
        0.0,
        min(
            zh_done,
            vi_done,
        )
        - max(
            zh_submit,
            vi_submit,
        ),
    )

    return {
        "total": end - start,
        "zh_time": zh_done - zh_submit,
        "vi_time": vi_done - vi_submit,
        "overlap": overlap,
        "max_active_batches": (
            max(active_values)
            if active_values
            else 0
        ),
    }


# =========================================================
# 모드 실행
# =========================================================

all_results = []
resource_results = []
parallel_overlap_rows = []


for mode in MODES:

    print()
    print("=" * 80)
    print(
        f"MODE: {mode.upper()}"
    )
    print("=" * 80)

    inter_threads = (
        2
        if mode == "parallel"
        else 1
    )

    translator = make_translator(
        inter_threads
    )

    print(
        "inter_threads:",
        inter_threads,
    )

    # ---------------------------------------------
    # Warm-up
    # ---------------------------------------------

    warm_tokens = prepared[0][
        "units"
    ][0]

    if mode == "sequential":
        translate_sequential(
            translator,
            warm_tokens,
        )

    elif mode == "batch":
        translate_batch_mode(
            translator,
            warm_tokens,
        )

    else:
        dummy_rows = []

        translate_parallel(
            translator,
            warm_tokens,
            dummy_rows,
            "WARMUP",
        )

    time.sleep(1.0)

    # ---------------------------------------------
    # Resource monitor
    # ---------------------------------------------

    monitor = ResourceMonitor()
    monitor.start()

    tegra_proc, tegra_log = (
        start_tegrastats(mode)
    )

    mode_start = time.perf_counter()

    mode_times = []

    oom = False
    error_text = ""

    for index, item in enumerate(
        prepared,
        start=1,
    ):

        sentence_start = (
            time.perf_counter()
        )

        unit_times = []
        zh_times = []
        vi_times = []
        overlaps = []
        max_active = 0

        try:
            for unit_index, source_tokens in enumerate(
                item["units"],
                start=1,
            ):

                unit_id = (
                    f'{item["id"]}_U'
                    f'{unit_index}'
                )

                if mode == "sequential":
                    result = (
                        translate_sequential(
                            translator,
                            source_tokens,
                        )
                    )

                elif mode == "batch":
                    result = (
                        translate_batch_mode(
                            translator,
                            source_tokens,
                        )
                    )

                else:
                    result = (
                        translate_parallel(
                            translator,
                            source_tokens,
                            parallel_overlap_rows,
                            unit_id,
                        )
                    )

                unit_times.append(
                    result["total"]
                )

                if result["zh_time"] is not None:
                    zh_times.append(
                        result["zh_time"]
                    )

                if result["vi_time"] is not None:
                    vi_times.append(
                        result["vi_time"]
                    )

                if result["overlap"] is not None:
                    overlaps.append(
                        result["overlap"]
                    )

                max_active = max(
                    max_active,
                    result[
                        "max_active_batches"
                    ],
                )

        except RuntimeError as e:
            message = str(e)

            if (
                "out of memory"
                in message.lower()
                or "cuda"
                in message.lower()
            ):
                oom = True

            error_text = message

            print(
                f"[ERROR] {item['id']}:",
                message,
            )

            break

        sentence_elapsed = (
            time.perf_counter()
            - sentence_start
        )

        mode_times.append(
            sentence_elapsed
        )

        all_results.append({
            "mode": mode,
            "id": item["id"],
            "processed": item["processed"],
            "unit_count": len(
                item["units"]
            ),
            "sentence_wall_sec":
                round(
                    sentence_elapsed,
                    6,
                ),
            "engine_sum_sec":
                round(
                    sum(unit_times),
                    6,
                ),
            "zh_time_sec":
                (
                    round(
                        sum(zh_times),
                        6,
                    )
                    if zh_times
                    else ""
                ),
            "vi_time_sec":
                (
                    round(
                        sum(vi_times),
                        6,
                    )
                    if vi_times
                    else ""
                ),
            "overlap_sec":
                (
                    round(
                        sum(overlaps),
                        6,
                    )
                    if overlaps
                    else ""
                ),
            "max_active_batches":
                max_active,
        })

        print(
            f"[{index:02d}/50] "
            f"{item['id']} "
            f"{sentence_elapsed:.4f}s "
            f"active_max={max_active}"
        )

    mode_total = (
        time.perf_counter()
        - mode_start
    )

    stop_tegrastats(
        tegra_proc
    )

    monitor.stop()

    resource = monitor.summary()

    tegra = parse_tegrastats(
        tegra_log
    )

    if mode_times:
        resource_results.append({
            "mode": mode,
            "sentences_completed":
                len(mode_times),
            "total_wall_sec":
                round(
                    mode_total,
                    4,
                ),
            "mean_sec":
                round(
                    statistics.mean(
                        mode_times
                    ),
                    4,
                ),
            "p50_sec":
                round(
                    percentile(
                        mode_times,
                        0.50,
                    ),
                    4,
                ),
            "p95_sec":
                round(
                    percentile(
                        mode_times,
                        0.95,
                    ),
                    4,
                ),
            "min_sec":
                round(
                    min(mode_times),
                    4,
                ),
            "max_sec":
                round(
                    max(mode_times),
                    4,
                ),
            "cpu_mean_percent":
                round(
                    resource[
                        "cpu_mean"
                    ],
                    2,
                ),
            "cpu_peak_percent":
                round(
                    resource[
                        "cpu_peak"
                    ],
                    2,
                ),
            "ram_peak_mb_psutil":
                round(
                    resource[
                        "ram_peak_mb_psutil"
                    ],
                    2,
                ),
            "swap_peak_mb_psutil":
                round(
                    resource[
                        "swap_peak_mb_psutil"
                    ],
                    2,
                ),
            "gpu_mean_percent":
                (
                    round(
                        tegra[
                            "gpu_mean"
                        ],
                        2,
                    )
                    if tegra[
                        "gpu_mean"
                    ] is not None
                    else ""
                ),
            "gpu_peak_percent":
                (
                    round(
                        tegra[
                            "gpu_peak"
                        ],
                        2,
                    )
                    if tegra[
                        "gpu_peak"
                    ] is not None
                    else ""
                ),
            "ram_peak_mb_tegrastats":
                (
                    tegra[
                        "ram_peak_mb"
                    ]
                    if tegra[
                        "ram_peak_mb"
                    ] is not None
                    else ""
                ),
            "swap_peak_mb_tegrastats":
                (
                    tegra[
                        "swap_peak_mb"
                    ]
                    if tegra[
                        "swap_peak_mb"
                    ] is not None
                    else ""
                ),
            "oom":
                oom,
            "error":
                error_text,
        })

    # ---------------------------------------------
    # translator 상태
    # ---------------------------------------------

    print(
        "Translator workers :",
        translator.num_translators,
    )

    print(
        "Active batches      :",
        translator.num_active_batches,
    )

    print(
        "Queued batches      :",
        translator.num_queued_batches,
    )

    del translator
    gc.collect()

    time.sleep(2)


# =========================================================
# CSV 저장
# =========================================================

with RESULT_CSV.open(
    "w",
    newline="",
    encoding="utf-8-sig",
) as f:

    fieldnames = [
        "mode",
        "id",
        "processed",
        "unit_count",
        "sentence_wall_sec",
        "engine_sum_sec",
        "zh_time_sec",
        "vi_time_sec",
        "overlap_sec",
        "max_active_batches",
    ]

    writer = csv.DictWriter(
        f,
        fieldnames=fieldnames,
    )

    writer.writeheader()
    writer.writerows(
        all_results
    )


with RESOURCE_CSV.open(
    "w",
    newline="",
    encoding="utf-8-sig",
) as f:

    if resource_results:

        writer = csv.DictWriter(
            f,
            fieldnames=list(
                resource_results[0].keys()
            ),
        )

        writer.writeheader()
        writer.writerows(
            resource_results
        )


with PARALLEL_LOG_CSV.open(
    "w",
    newline="",
    encoding="utf-8-sig",
) as f:

    fieldnames = [
        "sentence_id",
        "time_from_start_sec",
        "active_batches",
        "queued_batches",
    ]

    writer = csv.DictWriter(
        f,
        fieldnames=fieldnames,
    )

    writer.writeheader()
    writer.writerows(
        parallel_overlap_rows
    )


# =========================================================
# Parallel overlap 분석
# =========================================================

parallel_rows = [
    row
    for row in all_results
    if row["mode"] == "parallel"
]

parallel_active2 = sum(
    1
    for row in parallel_rows
    if int(
        row["max_active_batches"]
    ) >= 2
)

parallel_overlap_values = [
    float(row["overlap_sec"])
    for row in parallel_rows
    if row["overlap_sec"] != ""
]


# =========================================================
# Summary
# =========================================================

summary = []

summary.append(
    "=" * 80
)

summary.append(
    "NLLB EXECUTION MODE BENCHMARK"
)

summary.append(
    "=" * 80
)

summary.append("")

for row in resource_results:

    summary.append(
        f'[{row["mode"].upper()}]'
    )

    summary.append(
        f'Completed : '
        f'{row["sentences_completed"]}/50'
    )

    summary.append(
        f'Total     : '
        f'{row["total_wall_sec"]} sec'
    )

    summary.append(
        f'Mean      : '
        f'{row["mean_sec"]} sec'
    )

    summary.append(
        f'P50       : '
        f'{row["p50_sec"]} sec'
    )

    summary.append(
        f'P95       : '
        f'{row["p95_sec"]} sec'
    )

    summary.append(
        f'CPU Mean  : '
        f'{row["cpu_mean_percent"]}%'
    )

    summary.append(
        f'CPU Peak  : '
        f'{row["cpu_peak_percent"]}%'
    )

    summary.append(
        f'GPU Mean  : '
        f'{row["gpu_mean_percent"]}%'
    )

    summary.append(
        f'GPU Peak  : '
        f'{row["gpu_peak_percent"]}%'
    )

    summary.append(
        f'RAM Peak  : '
        f'{row["ram_peak_mb_tegrastats"]} MB'
    )

    summary.append(
        f'SWAP Peak : '
        f'{row["swap_peak_mb_tegrastats"]} MB'
    )

    summary.append(
        f'OOM       : '
        f'{row["oom"]}'
    )

    summary.append("")


summary.append(
    "[PARALLEL OVERLAP]"
)

summary.append(
    f"max_active_batches >= 2 : "
    f"{parallel_active2}/"
    f"{len(parallel_rows)}"
)

if parallel_overlap_values:

    summary.append(
        f"Mean overlap estimate    : "
        f"{statistics.mean(parallel_overlap_values):.4f} sec"
    )

summary.append("")

summary.append(
    "NOTE:"
)

summary.append(
    "- max_active_batches >= 2이면 CTranslate2 worker 관점에서 동시 batch 실행이 관찰됨."
)

summary.append(
    "- tegrastats 로그와 jtop 화면을 함께 확인해 GPU/RAM 사용을 교차 검증할 것."
)

summary_text = "\n".join(
    summary
)

SUMMARY_TXT.write_text(
    summary_text,
    encoding="utf-8",
)

print()
print(summary_text)

print()
print("Saved:")
print(RESULT_CSV)
print(RESOURCE_CSV)
print(PARALLEL_LOG_CSV)
print(SUMMARY_TXT)
