from __future__ import annotations

import csv
import statistics
import threading
import time
from pathlib import Path

from src.audio.auracast_output import AuracastPlaybackQueue
from src.safety.fast_path import get_fast_path_wavs


RUNS = 30
EVENT = "GAS_DANGER"

OUT_DIR = Path("benchmark/final")
RESULT_CSV = OUT_DIR / "fast_path_30_results.csv"
SUMMARY_TXT = OUT_DIR / "fast_path_30_summary.txt"


def percentile(values, p):
    values = sorted(values)

    if len(values) == 1:
        return values[0]

    pos = (len(values) - 1) * p
    lo = int(pos)
    hi = min(lo + 1, len(values) - 1)
    frac = pos - lo

    return (
        values[lo] * (1.0 - frac)
        + values[hi] * frac
    )


class BenchmarkPlayback(AuracastPlaybackQueue):

    def __init__(self):
        self.first_write = {
            "zh": None,
            "vi": None,
        }

        self.first_write_event = threading.Event()

        # 실제 ALSA 대신 sink 사용.
        # 따라서 무선/이어폰 latency가 아니라
        # Fast Path software playback latency를 측정한다.
        super().__init__(
            sink=lambda _stereo: None,
            max_queue_seconds=30.0,
        )

    def _log_timestamp(
        self,
        language,
        event,
        when=None,
    ):
        stamp = (
            time.perf_counter()
            if when is None
            else when
        )

        if (
            event == "PLAYBACK_FIRST_WRITE"
            and self.first_write[language] is None
        ):
            self.first_write[language] = stamp

            if (
                self.first_write["zh"] is not None
                and self.first_write["vi"] is not None
            ):
                self.first_write_event.set()

        print(
            f"[AURACAST][{language.upper()}] "
            f"{event}={stamp:.6f}",
            flush=True,
        )


def run_once(index):
    playback = BenchmarkPlayback()

    zh_wav, vi_wav = get_fast_path_wavs(EVENT)

    try:
        # trigger_fast_path()와 동일하게
        # Fast Path 진입 시 기존 Safe Path를 선점한다.
        trigger_time = time.perf_counter()

        playback.preempt()

        playback.enqueue_wav(
            "zh",
            zh_wav,
        )

        playback.enqueue_wav(
            "vi",
            vi_wav,
        )

        completed = playback.first_write_event.wait(
            timeout=2.0
        )

        if not completed:
            raise RuntimeError(
                "first playback write timeout"
            )

        zh_ms = (
            playback.first_write["zh"]
            - trigger_time
        ) * 1000.0

        vi_ms = (
            playback.first_write["vi"]
            - trigger_time
        ) * 1000.0

        print(
            f"[{index:02d}/{RUNS}] "
            f"ZH={zh_ms:.3f} ms "
            f"VI={vi_ms:.3f} ms"
        )

        return {
            "run": index,
            "zh_latency_ms": f"{zh_ms:.6f}",
            "vi_latency_ms": f"{vi_ms:.6f}",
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
    print("EVENT :", EVENT)
    print("RUNS  :", RUNS)
    print("=" * 72)

    for i in range(1, RUNS + 1):

        try:
            result = run_once(i)

        except Exception as exc:

            print(
                f"[{i:02d}/{RUNS}] FAIL: {exc}"
            )

            result = {
                "run": i,
                "zh_latency_ms": "",
                "vi_latency_ms": "",
                "status": f"fail:{exc}",
            }

        results.append(result)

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
        r
        for r in results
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

    lines = [
        "=" * 72,
        "FAST PATH LATENCY BENCHMARK",
        "=" * 72,
        "",
        f"Event                    : {EVENT}",
        f"Runs                     : {RUNS}",
        f"Completed                : {len(ok)}/{RUNS}",
        f"Failures                 : {RUNS-len(ok)}",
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
        "- Fast Path event 진입부터 playback worker의 첫 PCM write까지 측정.",
        "- 사전 생성된 ZH/VI 경고음 사용.",
        "- STT / NLLB / realtime Piper는 우회.",
        "- Bluetooth LE Audio 무선 및 수신기 자체 지연은 포함하지 않음.",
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
