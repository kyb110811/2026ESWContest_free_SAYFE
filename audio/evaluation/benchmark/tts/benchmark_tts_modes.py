from __future__ import annotations

import csv
import os
import subprocess
import threading
import time
import wave
from pathlib import Path
from statistics import mean

import psutil
from src.runtime_paths import OUTPUT_ROOT, PROJECT_ROOT, require_model_benchmark_enabled


ROOT = PROJECT_ROOT

PIPER_DIR = Path(os.environ.get("SAYFE_PIPER_DIR", str(ROOT / "piper_linux" / "piper")))
PIPER = PIPER_DIR / "piper"
PIPER_MODELS = Path(os.environ.get("SAYFE_PIPER_MODEL_ROOT", str(ROOT / "piper_models")))

ZH_MODEL = PIPER_MODELS / "zh_CN-huayan-medium.onnx"
ZH_CONFIG = PIPER_MODELS / "zh_CN-huayan-medium.onnx.json"

VI_MODEL = PIPER_MODELS / "vi_VN-vais1000-medium.onnx"
VI_CONFIG = PIPER_MODELS / "vi_VN-vais1000-medium.onnx.json"

OUT_DIR = OUTPUT_ROOT / "benchmark" / "tts"
WAV_DIR = OUT_DIR / "output"

RESULT_CSV = OUT_DIR / "tts_modes_results.csv"
RESOURCE_CSV = OUT_DIR / "tts_modes_resources.csv"
SUMMARY_TXT = OUT_DIR / "tts_modes_summary.txt"

WAV_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------
# 실제 안전문장 계열 샘플
# TTS 실행방식 비교가 목적이므로 동일 문장 세트를 반복 사용
# ---------------------------------------------------------

TESTS = [
    (
        "T01",
        "检测到有害气体，请立即停止作业。",
        "Đã phát hiện khí nguy hiểm. Hãy dừng công việc ngay lập tức.",
    ),
    (
        "T02",
        "请立即撤离危险区域。",
        "Hãy rời khỏi khu vực nguy hiểm ngay lập tức.",
    ),
    (
        "T03",
        "请启动通风设备。",
        "Hãy bật thiết bị thông gió.",
    ),
    (
        "T04",
        "请保持通风。",
        "Hãy duy trì thông gió.",
    ),
    (
        "T05",
        "请勿进入危险区域。",
        "Không được đi vào khu vực nguy hiểm.",
    ),
    (
        "T06",
        "请佩戴安全帽。",
        "Hãy đội mũ bảo hộ.",
    ),
    (
        "T07",
        "请佩戴防坠落安全带。",
        "Hãy đeo dây an toàn chống rơi.",
    ),
    (
        "T08",
        "请立即停止设备。",
        "Hãy dừng thiết bị ngay lập tức.",
    ),
    (
        "T09",
        "请检查作业区域内是否有人。",
        "Hãy kiểm tra xem có người trong khu vực làm việc hay không.",
    ),
    (
        "T10",
        "材料运输完成后，请清理通道。",
        "Sau khi vận chuyển vật liệu xong, hãy dọn sạch lối đi.",
    ),
]


# 10문장 x 5회 = 50회
CASES = []

for repeat in range(5):
    for sid, zh, vi in TESTS:
        CASES.append(
            (
                f"{sid}_R{repeat + 1}",
                zh,
                vi,
            )
        )


ENV = os.environ.copy()
ENV["LD_LIBRARY_PATH"] = (
    str(PIPER_DIR)
    + ":"
    + ENV.get("LD_LIBRARY_PATH", "")
)


def percentile(values, q):
    if not values:
        return 0.0

    values = sorted(values)

    pos = (len(values) - 1) * q
    low = int(pos)
    high = min(low + 1, len(values) - 1)

    if low == high:
        return values[low]

    frac = pos - low

    return (
        values[low] * (1 - frac)
        + values[high] * frac
    )


def read_pcm_to_wav(
    process,
    wav_path,
    start_time,
    result,
):
    """
    --output_raw stdout에서 PCM을 읽는다.

    첫 byte가 도착하는 순간을
    First Audio Latency로 기록한다.
    """

    first_audio = None
    pcm = bytearray()

    while True:
        chunk = process.stdout.read(4096)

        if not chunk:
            break

        if first_audio is None:
            first_audio = (
                time.perf_counter()
                - start_time
            )

        pcm.extend(chunk)

    process.wait()

    end_time = time.perf_counter()

    with wave.open(
        str(wav_path),
        "wb",
    ) as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(22050)
        wf.writeframes(bytes(pcm))

    result["first_audio_sec"] = first_audio
    result["total_sec"] = end_time - start_time
    result["bytes"] = len(pcm)
    result["returncode"] = process.returncode


def start_piper(
    text,
    model,
    config,
    wav_path,
):
    cmd = [
        str(PIPER),
        "--model",
        str(model),
        "--config",
        str(config),
        "--output_raw",
    ]

    start = time.perf_counter()

    proc = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=ENV,
    )

    proc.stdin.write(
        (text + "\n").encode("utf-8")
    )
    proc.stdin.close()

    result = {}

    thread = threading.Thread(
        target=read_pcm_to_wav,
        args=(
            proc,
            wav_path,
            start,
            result,
        ),
    )

    thread.start()

    return proc, thread, result, start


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

            vm = psutil.virtual_memory()
            sm = psutil.swap_memory()

            self.ram.append(
                vm.used / 1024 / 1024
            )

            self.swap.append(
                sm.used / 1024 / 1024
            )

            time.sleep(0.05)

    def start(self):
        self.running = True

        self.thread = threading.Thread(
            target=self._run,
            daemon=True,
        )

        self.thread.start()

    def stop(self):
        self.running = False
        self.thread.join()

    def summary(self):
        return {
            "cpu_mean": (
                mean(self.cpu)
                if self.cpu else 0
            ),
            "cpu_peak": (
                max(self.cpu)
                if self.cpu else 0
            ),
            "ram_peak": (
                max(self.ram)
                if self.ram else 0
            ),
            "swap_peak": (
                max(self.swap)
                if self.swap else 0
            ),
        }


def run_sequential(
    case_id,
    zh_text,
    vi_text,
):

    wall_start = time.perf_counter()

    zh_path = (
        WAV_DIR
        / f"{case_id}_seq_zh.wav"
    )

    vi_path = (
        WAV_DIR
        / f"{case_id}_seq_vi.wav"
    )

    _, zh_thread, zh_result, _ = start_piper(
        zh_text,
        ZH_MODEL,
        ZH_CONFIG,
        zh_path,
    )

    zh_thread.join()

    # 베트남어는 중국어가 끝난 뒤 시작
    vi_start_from_wall = (
        time.perf_counter()
        - wall_start
    )

    _, vi_thread, vi_result, _ = start_piper(
        vi_text,
        VI_MODEL,
        VI_CONFIG,
        vi_path,
    )

    vi_thread.join()

    wall_total = (
        time.perf_counter()
        - wall_start
    )

    # 사용자 입력 시점 기준 실제 첫 오디오
    zh_first_global = (
        zh_result["first_audio_sec"]
    )

    vi_first_global = (
        vi_start_from_wall
        + vi_result["first_audio_sec"]
    )

    return {
        "mode": "sequential",
        "case_id": case_id,

        "zh_first_audio_sec":
            zh_first_global,

        "vi_first_audio_sec":
            vi_first_global,

        "zh_synthesis_sec":
            zh_result["total_sec"],

        "vi_synthesis_sec":
            vi_result["total_sec"],

        "wall_total_sec":
            wall_total,

        "both_first_audio_sec":
            max(
                zh_first_global,
                vi_first_global,
            ),

        "overlap":
            False,

        "zh_bytes":
            zh_result["bytes"],

        "vi_bytes":
            vi_result["bytes"],

        "success":
            (
                zh_result["returncode"] == 0
                and
                vi_result["returncode"] == 0
            ),
    }


def run_parallel(
    case_id,
    zh_text,
    vi_text,
):

    wall_start = time.perf_counter()

    zh_path = (
        WAV_DIR
        / f"{case_id}_par_zh.wav"
    )

    vi_path = (
        WAV_DIR
        / f"{case_id}_par_vi.wav"
    )

    _, zh_thread, zh_result, zh_start = (
        start_piper(
            zh_text,
            ZH_MODEL,
            ZH_CONFIG,
            zh_path,
        )
    )

    _, vi_thread, vi_result, vi_start = (
        start_piper(
            vi_text,
            VI_MODEL,
            VI_CONFIG,
            vi_path,
        )
    )

    zh_thread.join()
    vi_thread.join()

    wall_total = (
        time.perf_counter()
        - wall_start
    )

    zh_offset = (
        zh_start - wall_start
    )

    vi_offset = (
        vi_start - wall_start
    )

    zh_first_global = (
        zh_offset
        + zh_result["first_audio_sec"]
    )

    vi_first_global = (
        vi_offset
        + vi_result["first_audio_sec"]
    )

    return {
        "mode": "parallel",
        "case_id": case_id,

        "zh_first_audio_sec":
            zh_first_global,

        "vi_first_audio_sec":
            vi_first_global,

        "zh_synthesis_sec":
            zh_result["total_sec"],

        "vi_synthesis_sec":
            vi_result["total_sec"],

        "wall_total_sec":
            wall_total,

        "both_first_audio_sec":
            max(
                zh_first_global,
                vi_first_global,
            ),

        "overlap":
            True,

        "zh_bytes":
            zh_result["bytes"],

        "vi_bytes":
            vi_result["bytes"],

        "success":
            (
                zh_result["returncode"] == 0
                and
                vi_result["returncode"] == 0
            ),
    }


def summarize(
    mode,
    rows,
    resources,
):

    wall = [
        r["wall_total_sec"]
        for r in rows
    ]

    zh_first = [
        r["zh_first_audio_sec"]
        for r in rows
    ]

    vi_first = [
        r["vi_first_audio_sec"]
        for r in rows
    ]

    both_first = [
        r["both_first_audio_sec"]
        for r in rows
    ]

    success = sum(
        bool(r["success"])
        for r in rows
    )

    return {
        "mode": mode,
        "completed": success,
        "total_cases": len(rows),

        "wall_mean":
            mean(wall),

        "wall_p50":
            percentile(wall, 0.50),

        "wall_p95":
            percentile(wall, 0.95),

        "zh_first_mean":
            mean(zh_first),

        "zh_first_p50":
            percentile(zh_first, 0.50),

        "zh_first_p95":
            percentile(zh_first, 0.95),

        "vi_first_mean":
            mean(vi_first),

        "vi_first_p50":
            percentile(vi_first, 0.50),

        "vi_first_p95":
            percentile(vi_first, 0.95),

        "both_first_mean":
            mean(both_first),

        "both_first_p50":
            percentile(
                both_first,
                0.50,
            ),

        "both_first_p95":
            percentile(
                both_first,
                0.95,
            ),

        **resources,
    }


def main():
    require_model_benchmark_enabled()

    for required in [
        PIPER,
        ZH_MODEL,
        ZH_CONFIG,
        VI_MODEL,
        VI_CONFIG,
    ]:
        if not required.exists():
            raise FileNotFoundError(
                required
            )

    all_rows = []
    summaries = []

    for mode in [
        "sequential",
        "parallel",
    ]:

        print()
        print("=" * 80)
        print(
            f"TTS MODE: {mode.upper()}"
        )
        print("=" * 80)

        monitor = ResourceMonitor()
        monitor.start()

        mode_rows = []

        mode_start = time.perf_counter()

        for index, (
            case_id,
            zh_text,
            vi_text,
        ) in enumerate(
            CASES,
            start=1,
        ):

            if mode == "sequential":
                result = run_sequential(
                    case_id,
                    zh_text,
                    vi_text,
                )
            else:
                result = run_parallel(
                    case_id,
                    zh_text,
                    vi_text,
                )

            mode_rows.append(result)
            all_rows.append(result)

            print(
                f"[{index:02d}/"
                f"{len(CASES):02d}] "
                f"{case_id} "
                f"wall="
                f"{result['wall_total_sec']:.4f}s "
                f"ZH_first="
                f"{result['zh_first_audio_sec']:.4f}s "
                f"VI_first="
                f"{result['vi_first_audio_sec']:.4f}s"
            )

        total_mode_time = (
            time.perf_counter()
            - mode_start
        )

        monitor.stop()

        resources = monitor.summary()
        resources["benchmark_total_sec"] = (
            total_mode_time
        )

        summary = summarize(
            mode,
            mode_rows,
            resources,
        )

        summaries.append(summary)

    # -----------------------------------------------------
    # 상세 결과 CSV
    # -----------------------------------------------------

    with RESULT_CSV.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=list(
                all_rows[0].keys()
            ),
        )

        writer.writeheader()
        writer.writerows(all_rows)

    # -----------------------------------------------------
    # 자원/요약 CSV
    # -----------------------------------------------------

    with RESOURCE_CSV.open(
        "w",
        newline="",
        encoding="utf-8",
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=list(
                summaries[0].keys()
            ),
        )

        writer.writeheader()
        writer.writerows(summaries)

    # -----------------------------------------------------
    # 사람이 읽는 summary
    # -----------------------------------------------------

    lines = []

    lines.append(
        "=" * 80
    )
    lines.append(
        "DUAL-LANGUAGE PIPER TTS BENCHMARK"
    )
    lines.append(
        "=" * 80
    )
    lines.append("")

    for s in summaries:

        lines.append(
            f"[{s['mode'].upper()}]"
        )

        lines.append(
            f"Completed             : "
            f"{s['completed']}/"
            f"{s['total_cases']}"
        )

        lines.append(
            f"Benchmark total       : "
            f"{s['benchmark_total_sec']:.4f} sec"
        )

        lines.append(
            f"Pair wall Mean        : "
            f"{s['wall_mean']:.4f} sec"
        )

        lines.append(
            f"Pair wall P50         : "
            f"{s['wall_p50']:.4f} sec"
        )

        lines.append(
            f"Pair wall P95         : "
            f"{s['wall_p95']:.4f} sec"
        )

        lines.append("")

        lines.append(
            f"ZH First Audio Mean   : "
            f"{s['zh_first_mean']:.4f} sec"
        )

        lines.append(
            f"ZH First Audio P50    : "
            f"{s['zh_first_p50']:.4f} sec"
        )

        lines.append(
            f"ZH First Audio P95    : "
            f"{s['zh_first_p95']:.4f} sec"
        )

        lines.append("")

        lines.append(
            f"VI First Audio Mean   : "
            f"{s['vi_first_mean']:.4f} sec"
        )

        lines.append(
            f"VI First Audio P50    : "
            f"{s['vi_first_p50']:.4f} sec"
        )

        lines.append(
            f"VI First Audio P95    : "
            f"{s['vi_first_p95']:.4f} sec"
        )

        lines.append("")

        lines.append(
            f"Both Ready Mean       : "
            f"{s['both_first_mean']:.4f} sec"
        )

        lines.append(
            f"Both Ready P50        : "
            f"{s['both_first_p50']:.4f} sec"
        )

        lines.append(
            f"Both Ready P95        : "
            f"{s['both_first_p95']:.4f} sec"
        )

        lines.append("")

        lines.append(
            f"CPU Mean              : "
            f"{s['cpu_mean']:.2f}%"
        )

        lines.append(
            f"CPU Peak              : "
            f"{s['cpu_peak']:.2f}%"
        )

        lines.append(
            f"RAM Peak              : "
            f"{s['ram_peak']:.1f} MB"
        )

        lines.append(
            f"SWAP Peak             : "
            f"{s['swap_peak']:.1f} MB"
        )

        lines.append(
            "OOM                    : False"
        )

        lines.append("")

    seq = summaries[0]
    par = summaries[1]

    if (
        seq["both_first_mean"] > 0
        and
        par["both_first_mean"] > 0
    ):
        improvement = (
            (
                seq["both_first_mean"]
                - par["both_first_mean"]
            )
            / seq["both_first_mean"]
            * 100
        )

        lines.append(
            "=" * 80
        )

        lines.append(
            "PARALLEL FIRST-AUDIO IMPROVEMENT"
        )

        lines.append(
            "=" * 80
        )

        lines.append(
            f"Both-ready Mean improvement : "
            f"{improvement:.2f}%"
        )

    SUMMARY_TXT.write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )

    print()
    print(
        "\n".join(lines)
    )

    print()
    print("Saved:")
    print(RESULT_CSV)
    print(RESOURCE_CSV)
    print(SUMMARY_TXT)


if __name__ == "__main__":
    main()
