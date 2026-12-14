import subprocess
import time

PIPER_BIN = "/home/user/project/piper_linux/piper/piper"

ZH_MODEL = "/home/user/project/piper_models/zh_CN-huayan-medium.onnx"
ZH_CONFIG = "/home/user/project/piper_models/zh_CN-huayan-medium.onnx.json"

VI_MODEL = "/home/user/project/piper_models/vi_VN-vais1000-medium.onnx"
VI_CONFIG = "/home/user/project/piper_models/vi_VN-vais1000-medium.onnx.json"

ZH_TEXT = "请立即离开重型设备危险区域。"
VI_TEXT = "Hãy rời khỏi khu vực nguy hiểm của thiết bị hạng nặng ngay lập tức."

# 4096 bytes = 16-bit mono PCM 기준 약 93ms 분량
FIRST_CHUNK_BYTES = 4096


def measure_first_audio(name, text, model, config):
    cmd = [
        PIPER_BIN,
        "--model", model,
        "--config", config,
        "--output_raw",
    ]

    start = time.perf_counter()

    process = subprocess.Popen(
        cmd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )

    # Piper에 문장 전달
    process.stdin.write((text + "\n").encode("utf-8"))
    process.stdin.close()

    # 첫 PCM chunk가 나올 때까지 대기
    first_chunk = process.stdout.read(FIRST_CHUNK_BYTES)

    first_audio_time = time.perf_counter() - start

    if not first_chunk:
        process.kill()
        raise RuntimeError(f"{name}: PCM 데이터가 나오지 않았습니다.")

    # 나머지 PCM도 끝까지 읽어서 전체 완료시간 측정
    total_bytes = len(first_chunk)

    while True:
        chunk = process.stdout.read(4096)

        if not chunk:
            break

        total_bytes += len(chunk)

    process.wait()

    total_time = time.perf_counter() - start

    return {
        "name": name,
        "first_audio": first_audio_time,
        "total": total_time,
        "bytes": total_bytes,
    }


def run_language(name, text, model, config):
    print(f"\n===== {name} =====")

    results = []

    for i in range(5):
        result = measure_first_audio(
            name,
            text,
            model,
            config,
        )

        results.append(result)

        print(
            f"{i+1}회 | "
            f"First Audio={result['first_audio']:.3f}s | "
            f"Total={result['total']:.3f}s | "
            f"PCM={result['bytes']} bytes"
        )

    avg_first = sum(r["first_audio"] for r in results) / len(results)
    avg_total = sum(r["total"] for r in results) / len(results)

    print(
        f"\nAverage First Audio : {avg_first:.3f}s"
    )

    print(
        f"Average Total       : {avg_total:.3f}s"
    )


run_language(
    "Chinese",
    ZH_TEXT,
    ZH_MODEL,
    ZH_CONFIG,
)

run_language(
    "Vietnamese",
    VI_TEXT,
    VI_MODEL,
    VI_CONFIG,
)
