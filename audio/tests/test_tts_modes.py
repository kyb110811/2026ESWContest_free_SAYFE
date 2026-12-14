import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PIPER_BIN = "/home/user/project/piper_linux/piper/piper"

ZH_MODEL = "/home/user/project/piper_models/zh_CN-huayan-medium.onnx"
ZH_CONFIG = "/home/user/project/piper_models/zh_CN-huayan-medium.onnx.json"

VI_MODEL = "/home/user/project/piper_models/vi_VN-vais1000-medium.onnx"
VI_CONFIG = "/home/user/project/piper_models/vi_VN-vais1000-medium.onnx.json"

ZH_TEXT = "请立即离开重型设备危险区域。"
VI_TEXT = "Hãy rời khỏi khu vực nguy hiểm của thiết bị hạng nặng ngay lập tức."

Path("tts_benchmark").mkdir(exist_ok=True)


def run_tts(text, model, config, output):
    start = time.perf_counter()

    subprocess.run(
        [
            PIPER_BIN,
            "--model", model,
            "--config", config,
            "--output_file", output,
        ],
        input=text,
        text=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
    )

    return time.perf_counter() - start


def sequential():
    start = time.perf_counter()

    zh_time = run_tts(
        ZH_TEXT,
        ZH_MODEL,
        ZH_CONFIG,
        "tts_benchmark/zh_seq.wav",
    )

    vi_time = run_tts(
        VI_TEXT,
        VI_MODEL,
        VI_CONFIG,
        "tts_benchmark/vi_seq.wav",
    )

    total = time.perf_counter() - start

    return total, zh_time, vi_time


def parallel():
    start = time.perf_counter()

    with ThreadPoolExecutor(max_workers=2) as executor:
        f_zh = executor.submit(
            run_tts,
            ZH_TEXT,
            ZH_MODEL,
            ZH_CONFIG,
            "tts_benchmark/zh_par.wav",
        )

        f_vi = executor.submit(
            run_tts,
            VI_TEXT,
            VI_MODEL,
            VI_CONFIG,
            "tts_benchmark/vi_par.wav",
        )

        zh_time = f_zh.result()
        vi_time = f_vi.result()

    total = time.perf_counter() - start

    return total, zh_time, vi_time


print("===== Sequential =====")
for i in range(5):
    total, zh, vi = sequential()
    print(
        f"{i+1}회 | "
        f"total={total:.3f}s "
        f"zh={zh:.3f}s "
        f"vi={vi:.3f}s"
    )

print("\n===== Parallel =====")
for i in range(5):
    total, zh, vi = parallel()
    print(
        f"{i+1}회 | "
        f"total={total:.3f}s "
        f"zh={zh:.3f}s "
        f"vi={vi:.3f}s"
    )
