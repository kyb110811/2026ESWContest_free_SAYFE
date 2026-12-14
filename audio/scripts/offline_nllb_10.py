"""Print raw NLLB ZH/VI output for ten fixed probes; never start audio or UI."""

from __future__ import annotations

import csv
import os
from pathlib import Path
import resource
import sys
import time

if os.environ.get("SAYFE_ISOLATED_MODEL") != "1":
    raise SystemExit("Run only through scripts/run_model_readonly.sh")
sys.path.insert(0, "/work/source")

from src.translation.nllb_engine import translate_text_batch
from src.translation.safety_guard import validate_translation


CASES = (
    ("general", "오늘은 날씨가 좋습니다."),
    ("general", "점심시간은 12시부터입니다."),
    ("general", "잠시 후에 회의를 시작하겠습니다."),
    ("general", "작업이 끝나면 장비를 정리해 주세요."),
    ("general", "오늘은 비가 많이 오니까 조심하세요."),
    ("safety", "작업을 즉시 중단하세요."),
    ("safety", "위험 구역에서 즉시 대피하세요."),
    ("safety", "위험 구역에 들어가지 마세요."),
    ("safety", "굴착기 작업 반경 안에 들어가지 마세요."),
    ("safety", "가스 누출이 의심됩니다. 작업을 중단하고 대피하세요."),
)


def cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def current_rss_mb() -> float:
    for line in Path("/proc/self/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            return round(int(line.split()[1]) / 1024, 1)
    raise RuntimeError("VmRSS unavailable")


def main() -> None:
    output = Path("/work/scratch/model_test/output/nllb_10_raw.csv")
    rows = []
    print("| 번호 | 유형 | 한국어 원문 | NLLB 중국어 | NLLB 베트남어 | 추론 초 | RSS MiB | 최대 RSS MiB | Guard |")
    print("|---:|---|---|---|---|---:|---:|---:|---|")
    for index, (kind, source) in enumerate(CASES, 1):
        started = time.perf_counter()
        result = translate_text_batch(source, selected_languages=("zh", "vi"))
        wall_sec = round(time.perf_counter() - started, 3)
        rss_mb = current_rss_mb()
        peak_rss_mb = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)
        zh = result["translations"]["zh"]
        vi = result["translations"]["vi"]
        guard = validate_translation(source, zh, vi)
        verdict = ("미판정" if guard["all_safe"] is None
                   else "통과" if guard["all_safe"] else "차단")
        rows.append({"id": index, "kind": kind, "source_ko": source,
                     "raw_zh": zh, "raw_vi": vi, "guard": verdict,
                     "translation_sec": result["translation_time"],
                     "wall_sec": wall_sec, "rss_mb": rss_mb,
                     "peak_rss_mb": peak_rss_mb})
        print("| " + " | ".join(map(cell, (
            index, kind, source, zh, vi,
            round(result["translation_time"], 3), rss_mb, peak_rss_mb, verdict,
        ))) + " |", flush=True)
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"CSV: {output}")
    print("Raw model output only. Guard 미판정은 번역 품질 승인이나 방송 승인이 아닙니다.")


if __name__ == "__main__":
    main()
