from __future__ import annotations

import csv
import statistics
import time
from pathlib import Path

from src.audio.auracast_output import (
    AuracastPlaybackQueue,
    PCM_CHUNK_MS,
)
from src.safety.fast_path import get_fast_path_wavs


RUNS = 30

OUT_DIR = Path("benchmark/final")
RESULT_CSV = OUT_DIR / "fast_path_30_results.csv"
SUMMARY_TXT = OUT_DIR / "fast_path_30_summary.txt"


def percentile(values, p):
    if not values:
        return 0.0

    values = sorted(values)

    if len(values) == 1:
        return values[0]

    rank = (len(values) - 1) * p
    low = int(rank)
    high = min(low + 1, len(values) - 1)
    fraction = rank - low

    return (
        values[low] * (1.0 - fraction)
        + values[high] * fraction
    )


def run_once(index: int):
    first_write = {
        "zh": None,
        "vi": None,
    }

    trigger_time = time.perf_counter()

    def sink(_stereo: bytes):
        now = time.perf_counter()

        pending = playback.pending_chunks()

        # 최초 write 시점 이후 각 언어 Queue가 소비되기 시작한 순간을
        # 첫 출력 시점으로 기록한다.
        if (
            first_write["zh"] is None
            and pending["zh"] < zh_chunks
        ):
            first_write["zh"] = now

        if (
            first_write["vi"] is None
            and pending["vi"] < vi_chunks
        ):
            first_write["vi"] = now

    playback = AuracastPlaybackQueue(
        sink=sink,
        max_queue_seconds=30.0,
    )

    zh_wav, vi_wav = get_fast_path_wavs(
        "GAS_DANGER"
    )

    try:
        playback.preempt()

        zh_chunks = playback.enqueue_wav(
            "zh",
            zh_wav,
        )

        vi_chunks = playback.enqueue_wav(
            "vi",
            vi_wav,
        )

        deadline = time.perf_counter() + 2.0

        while time.perf_counter() < deadline:
            if (
                first_write["zh"] is not None
                and first_write["vi"] is not None
            ):
                break

            time.sleep(0.001)

        if first_write["zh"] is None:
            raise RuntimeError(
                "ZH first write timeout"
            )

        if first_write["vi"] is None:
            raise RuntimeError(
                "VI first write timeout"
            )

        zh_ms = (
            first_write["zh"] - trigger_time
        ) * 1000.0

        vi_ms = (
            first_write["vi"] - trigger_time
        ) * 1000.0

        print(
            f"[{index:02d}/{RUNS}] "
            f"ZH={zh_ms:.3f} ms "
            f"VI={vi_ms:.3f} ms"
        )

        return {
            "run": index,
            "zh_latency_ms": zh_ms,
            "vi_latency_ms": vi_ms,
            "status": "ok",
        }

    finally:
        playback.stop()


def main():
    OUT_DIR.mkdir(
        parents=True,
        exist_ok=True,
    )

    results = []

    print("=" * 72)
    print("FAST PATH LATENCY BENCHMARK")
    print(f"EVENT : GAS_DANGER")
    print(f"RUNS  : {RUNS}")
    print("=" * 72)

    for i in range(1, RUNS + 1):
        try:
            result = run_once(i)

        except Exception as exc:
            print(
                f"[{i:02d}/{RUNS}] "
                f"FAIL: {exc}"
            )

            result = {
                "run": i,
                "zh_latency_ms": "",
                "vi_latency_ms": "",
                "status": f"fail:{exc}",
            }

        results.append(result)

        # 각 run 사이 약간의 여유
        time.sleep(0.05)

    with RESULT_CSV.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "run",
                "zh_latency_ms",
                "vi_latency_ms",
                "status",
            ],
        )

        writer.writeheader()
        writer.writerows(results)

    ok = [
        r for r in results
        if r["status"] == "ok"
    ]

    zh = [
        float(r["zh_latency_ms"])
        for r in ok
    ]

    vi = [
        float(r["vi_latency_ms"])
        for r in ok
    ]

    failed = RUNS - len(ok)

    lines = [
        "=" * 72,
        "FAST PATH LATENCY BENCHMARK",
        "=" * 72,
        "",
        "Event                    : GAS_DANGER",
        f"Runs                     : {RUNS}",
        f"Completed                : {len(ok)}/{RUNS}",
        f"Failures                 : {failed}",
        "",
    ]

    if ok:
        lines += [
            "[ZH]",
            f"Mean                     : {statistics.mean(zh):.3f} ms",
            f"P50                      : {percentile(zh, 0.50):.3f} ms",
            f"P95                      : {percentile(zh, 0.95):.3f} ms",
            f"Min                      : {min(zh):.3f} ms",
            f"Max                      : {max(zh):.3f} ms",
            "",
            "[VI]",
            f"Mean                     : {statistics.mean(vi):.3f} ms",
            f"P50                      : {percentile(vi, 0.50):.3f} ms",
            f"P95                      : {percentile(vi, 0.95):.3f} ms",
            f"Min                      : {min(vi):.3f} ms",
            f"Max                      : {max(vi):.3f} ms",
            "",
        ]

    lines += [
        "NOTE:",
        "- Event trigger 시점부터 Auracast playback worker가 첫 PCM frame을 처리하는 시점까지의 소프트웨어 latency이다.",
        "- 실제 Bluetooth LE Audio 무선 전송 및 수신기 음향 출력 지연은 포함하지 않는다.",
        "",
        f"CSV     : {RESULT_CSV}",
        f"SUMMARY : {SUMMARY_TXT}",
        "=" * 72,
    ]

    SUMMARY_TXT.write_text(
        "\n".join(lines),
        encoding="utf-8",
    )

    print()
    print("\n".join(lines))


if __name__ == "__main__":
    main()
