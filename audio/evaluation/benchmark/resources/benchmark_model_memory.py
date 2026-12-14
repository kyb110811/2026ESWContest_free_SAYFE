from __future__ import annotations

import csv
import os
import re
import subprocess
import threading
import time
from pathlib import Path

import psutil
from src.runtime_paths import OUTPUT_ROOT, PROJECT_ROOT, require_model_benchmark_enabled

require_model_benchmark_enabled()

from src.stt.whisper_engine import (
    start_whisper_server,
    stop_whisper_server,
)
from src.translation.nllb_engine import (
    load_model,
    translate_dual_safe,
)

ROOT = PROJECT_ROOT

OUT_DIR = OUTPUT_ROOT / "benchmark" / "resources"
OUT_DIR.mkdir(parents=True, exist_ok=True)

CSV_PATH = OUT_DIR / "model_memory_stages.csv"
SUMMARY_PATH = OUT_DIR / "model_memory_summary.txt"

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
    + ENV.get("LD_LIBRARY_PATH", "")
)


def tegra_sample():
    try:
        p = subprocess.run(
            ["tegrastats", "--interval", "100"],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=0.35,
        )
        line = p.stdout.splitlines()[0] if p.stdout else ""
    except subprocess.TimeoutExpired as e:
        out = e.stdout or ""
        if isinstance(out, bytes):
            out = out.decode(errors="ignore")
        line = out.splitlines()[0] if out else ""
    except Exception:
        line = ""

    ram = None
    swap = None
    gpu = None

    m = re.search(r"RAM\s+(\d+)/(\d+)MB", line)
    if m:
        ram = float(m.group(1))

    m = re.search(r"SWAP\s+(\d+)/(\d+)MB", line)
    if m:
        swap = float(m.group(1))

    m = re.search(r"GR3D_FREQ\s+(\d+)%", line)
    if m:
        gpu = float(m.group(1))

    return {
        "tegrastats_ram_mb": ram,
        "tegrastats_swap_mb": swap,
        "gpu_percent": gpu,
        "raw": line,
    }


def snapshot(stage, baseline_ram):
    vm = psutil.virtual_memory()
    sm = psutil.swap_memory()

    t = tegra_sample()

    ram_mb = vm.used / 1024 / 1024
    swap_mb = sm.used / 1024 / 1024

    return {
        "stage": stage,
        "ram_used_mb": round(ram_mb, 1),
        "ram_delta_mb": round(ram_mb - baseline_ram, 1),
        "ram_available_mb": round(vm.available / 1024 / 1024, 1),
        "swap_used_mb": round(swap_mb, 1),
        "tegrastats_ram_mb": t["tegrastats_ram_mb"],
        "tegrastats_swap_mb": t["tegrastats_swap_mb"],
        "gpu_percent": t["gpu_percent"],
    }


def run_piper(text, model, config):
    cmd = [
        str(PIPER),
        "--model", str(model),
        "--config", str(config),
        "--output_raw",
    ]

    p = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=ENV,
    )

    p.stdin.write((text + "\n").encode("utf-8"))
    p.stdin.close()

    return p


def drain(proc):
    if proc.stdout:
        while proc.stdout.read(4096):
            pass
    proc.wait()


rows = []

print("============================================================")
print("MODEL MEMORY STAGE BENCHMARK")
print("============================================================")

baseline_ram = psutil.virtual_memory().used / 1024 / 1024

rows.append(snapshot("baseline", baseline_ram))
print(rows[-1])

print("\n[1] Whisper load")
start_whisper_server()
time.sleep(1)
rows.append(snapshot("whisper_loaded", baseline_ram))
print(rows[-1])

print("\n[2] NLLB load")
load_model()
time.sleep(1)
rows.append(snapshot("nllb_loaded", baseline_ram))
print(rows[-1])

print("\n[3] ZH TTS active")
zh = run_piper(
    "请立即撤离危险区域，并保持通风设备运行。",
    ZH_MODEL,
    ZH_CONFIG,
)

time.sleep(0.25)
rows.append(snapshot("zh_tts_active", baseline_ram))
print(rows[-1])
drain(zh)

print("\n[4] VI TTS active")
vi = run_piper(
    "Hãy rời khỏi khu vực nguy hiểm ngay lập tức và tiếp tục vận hành thiết bị thông gió.",
    VI_MODEL,
    VI_CONFIG,
)

time.sleep(0.25)
rows.append(snapshot("vi_tts_active", baseline_ram))
print(rows[-1])
drain(vi)

print("\n[5] Dual TTS active")

zh = run_piper(
    "请立即撤离危险区域，并保持通风设备运行。",
    ZH_MODEL,
    ZH_CONFIG,
)

vi = run_piper(
    "Hãy rời khỏi khu vực nguy hiểm ngay lập tức và tiếp tục vận hành thiết bị thông gió.",
    VI_MODEL,
    VI_CONFIG,
)

time.sleep(0.25)
rows.append(snapshot("dual_tts_active", baseline_ram))
print(rows[-1])

t1 = threading.Thread(target=drain, args=(zh,))
t2 = threading.Thread(target=drain, args=(vi,))

t1.start()
t2.start()
t1.join()
t2.join()

print("\n[6] Full translation path")
_ = translate_dual_safe(
    "가스 위험이 있습니다. 환기 장치를 계속 작동하십시오."
)
time.sleep(0.2)

rows.append(snapshot("full_safe_path_after_translation", baseline_ram))
print(rows[-1])

stop_whisper_server()

with CSV_PATH.open(
    "w",
    newline="",
    encoding="utf-8-sig",
) as f:
    writer = csv.DictWriter(
        f,
        fieldnames=list(rows[0].keys()),
    )
    writer.writeheader()
    writer.writerows(rows)

lines = []

lines.append("=" * 85)
lines.append("MODEL MEMORY STAGE BENCHMARK")
lines.append("=" * 85)
lines.append(
    f"{'Stage':35s}"
    f"{'RAM MB':>12s}"
    f"{'Delta MB':>12s}"
    f"{'SWAP MB':>12s}"
    f"{'GPU %':>10s}"
)
lines.append("-" * 85)

for r in rows:
    gpu = (
        "-"
        if r["gpu_percent"] is None
        else f'{r["gpu_percent"]:.1f}'
    )

    lines.append(
        f'{r["stage"]:35s}'
        f'{r["ram_used_mb"]:12.1f}'
        f'{r["ram_delta_mb"]:12.1f}'
        f'{r["swap_used_mb"]:12.1f}'
        f'{gpu:>10s}'
    )

lines.append("")
lines.append("Execution devices:")
lines.append("Whisper : CUDA (whisper.cpp / ggml-cuda)")
lines.append("NLLB    : CUDA / CTranslate2 int8_float16")
lines.append("Piper ZH: CPU / ONNX Runtime")
lines.append("Piper VI: CPU / ONNX Runtime")

SUMMARY_PATH.write_text(
    "\n".join(lines),
    encoding="utf-8",
)

print()
print("\n".join(lines))
print()
print("CSV    :", CSV_PATH)
print("SUMMARY:", SUMMARY_PATH)
