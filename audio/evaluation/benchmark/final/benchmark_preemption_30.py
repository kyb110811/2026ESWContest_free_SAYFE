from __future__ import annotations

import csv
import statistics
import threading
import time
from pathlib import Path

from src.audio.auracast_output import (
    AuracastPlaybackQueue,
    wav_to_pcm_chunks,
)
from src.safety.fast_path import get_fast_path_wavs


RUNS = 30
EVENT = "GAS_DANGER"

OUT_DIR = Path("benchmark/final")
RESULT_CSV = OUT_DIR / "preemption_30_results.csv"
SUMMARY_TXT = OUT_DIR / "preemption_30_summary.txt"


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
        self.capture_fast = False

        self.fast_first_write = {
            "zh": None,
            "vi": None,
        }

        self.fast_event = threading.Event()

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
            self.capture_fast
            and event == "PLAYBACK_FIRST_WRITE"
            and self.fast_first_write[language] is None
        ):
            self.fast_first_write[language] = stamp

            if (
                self.fast_first_write["zh"] is not None
                and self.fast_first_write["vi"] is not None
            ):
                self.fast_event.set()

        print(
            f"[AURACAST][{language.upper()}] "
            f"{event}={stamp:.6f}",
            flush=True,
        )


def run_once(index):

    playback = BenchmarkPlayback()

    zh_fast, vi_fast = get_fast_path_wavs(EVENT)

    # Fast Path 음원을 Safe Path용 긴 PCM으로 반복하여 사용한다.
    # 목적은 실제로 queue에 재생 중/대기 중인 일반 PCM이 존재하는
    # 상태에서 preempt()가 이를 제거하는지 검증하는 것이다.
    zh_safe_chunks = wav_to_pcm_chunks(zh_fast) * 3
    vi_safe_chunks = wav_to_pcm_chunks(vi_fast) * 3

    try:
        # -------------------------------------------------
        # 1. Safe Path PCM queue 구성
        # -------------------------------------------------

        for chunk in zh_safe_chunks:
            playback._put_chunk(
                "zh",
                chunk,
                block=False,
            )

        for chunk in vi_safe_chunks:
            playback._put_chunk(
                "vi",
                chunk,
                block=False,
            )

        # 실제 playback worker가 Safe Path를 소비하도록 잠시 대기
        time.sleep(0.10)

        before = playback.pending_chunks()

        if before["zh"] <= 0 or before["vi"] <= 0:
            raise RuntimeError(
                "Safe Path queue was empty before preemption"
            )

        # -------------------------------------------------
        # 2. 위험 이벤트 발생
        # -------------------------------------------------

        trigger_time = time.perf_counter()

        generation = playback.preempt()

        after_preempt = playback.pending_chunks()

        # preempt 직후 기존 Safe Path queue가 제거되어야 한다.
        if (
            after_preempt["zh"] != 0
            or after_preempt["vi"] != 0
        ):
            raise RuntimeError(
                "Safe Path PCM remained after preempt"
            )

        # 이제부터 발생하는 first write만 Fast Path로 기록
        playback.fast_first_write = {
            "zh": None,
            "vi": None,
        }

        playback.fast_event.clear()
        playback.capture_fast = True

        # -------------------------------------------------
        # 3. Fast Path enqueue
        # -------------------------------------------------

        playback.enqueue_wav(
            "zh",
            zh_fast,
        )

        playback.enqueue_wav(
            "vi",
            vi_fast,
        )

        completed = playback.fast_event.wait(
            timeout=2.0
        )

        if not completed:
            raise RuntimeError(
                "Fast Path first write timeout"
            )

        zh_ms = (
            playback.fast_first_write["zh"]
            - trigger_time
        ) * 1000.0

        vi_ms = (
            playback.fast_first_write["vi"]
            - trigger_time
        ) * 1000.0

        print(
            f"[{index:02d}/{RUNS}] "
            f"GEN={generation} "
            f"CLEARED(before) "
            f"ZH={before['zh']} "
            f"VI={before['vi']} | "
            f"FAST ZH={zh_ms:.3f} ms "
            f"VI={vi_ms:.3f} ms"
        )

        return {
            "run": index,
            "generation": generation,
            "cleared_zh": before["zh"],
            "cleared_vi": before["vi"],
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

    print("=" * 76)
    print("PREEMPTION LATENCY BENCHMARK")
    print("Safe Path active -> GAS_DANGER Fast Path")
    print("RUNS :", RUNS)
    print("=" * 76)

    for i in range(1, RUNS + 1):

        try:
            result = run_once(i)

        except Exception as exc:

            print(
                f"[{i:02d}/{RUNS}] FAIL: {exc}"
            )

            result = {
                "run": i,
                "generation": "",
                "cleared_zh": "",
                "cleared_vi": "",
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
                "generation",
                "cleared_zh",
                "cleared_vi",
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

    cleared_zh = [
        int(r["cleared_zh"])
        for r in ok
    ]

    cleared_vi = [
        int(r["cleared_vi"])
        for r in ok
    ]

    lines = [
        "=" * 76,
        "PREEMPTION LATENCY BENCHMARK",
        "=" * 76,
        "",
        f"Event                    : {EVENT}",
        f"Runs                     : {RUNS}",
        f"Completed                : {len(ok)}/{RUNS}",
        f"Failures                 : {RUNS - len(ok)}",
        "",
    ]

    if ok:

        lines += [
            "[SAFE PATH PCM CLEARED]",
            f"ZH Mean queued before    : {statistics.mean(cleared_zh):.1f} chunks",
            f"VI Mean queued before    : {statistics.mean(cleared_vi):.1f} chunks",
            "",
            "[ZH PREEMPTION -> FAST FIRST WRITE]",
            f"Mean                     : {statistics.mean(zh):.3f} ms",
            f"P50                      : {percentile(zh, 0.50):.3f} ms",
            f"P95                      : {percentile(zh, 0.95):.3f} ms",
            f"Min                      : {min(zh):.3f} ms",
            f"Max                      : {max(zh):.3f} ms",
            "",
            "[VI PREEMPTION -> FAST FIRST WRITE]",
            f"Mean                     : {statistics.mean(vi):.3f} ms",
            f"P50                      : {percentile(vi, 0.50):.3f} ms",
            f"P95                      : {percentile(vi, 0.95):.3f} ms",
            f"Min                      : {min(vi):.3f} ms",
            f"Max                      : {max(vi):.3f} ms",
            "",
        ]

    lines += [
        "NOTE:",
        "- Safe Path PCM이 queue에 존재하는 상태에서 GAS_DANGER를 발생시킴.",
        "- preempt()가 기존 ZH/VI Safe Path PCM을 제거하는지 확인.",
        "- 이후 Fast Path의 첫 playback write까지 latency를 측정.",
        "- Bluetooth LE Audio 무선/수신기 자체 지연은 포함하지 않음.",
        "",
        f"CSV     : {RESULT_CSV}",
        f"SUMMARY : {SUMMARY_TXT}",
        "=" * 76,
    ]

    SUMMARY_TXT.write_text(
        "\n".join(lines),
        encoding="utf-8",
    )

    print()
    print("\n".join(lines))


if __name__ == "__main__":
    main()
