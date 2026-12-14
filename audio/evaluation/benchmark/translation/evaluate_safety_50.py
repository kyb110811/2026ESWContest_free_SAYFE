from __future__ import annotations

from pathlib import Path
import csv
import statistics

from src.translation.nllb_engine import translate_dual_safe


INPUT_CSV = Path(
    "benchmark/stt/stt_50_results_improved.csv"
)

OUTPUT_CSV = Path(
    "benchmark/translation/safety_translation_50_results.csv"
)

SUMMARY_TXT = Path(
    "benchmark/translation/safety_translation_summary.txt"
)


with INPUT_CSV.open(
    "r",
    encoding="utf-8-sig",
) as f:
    rows = list(csv.DictReader(f))


results = []
times = []

checked_count = 0
zh_safe_count = 0
vi_safe_count = 0
both_safe_count = 0

zh_missing_total = []
vi_missing_total = []


print("=" * 80)
print("건설안전 다국어 번역 + Safety Guard 50문장 평가")
print("=" * 80)


for index, row in enumerate(rows, start=1):

    sentence_id = row["id"]
    korean = row["normalized"].strip()

    result = translate_dual_safe(korean)

    required = result["required_concepts"]

    checked = len(required) > 0

    zh_safe = result["zh_safe"]
    vi_safe = result["vi_safe"]

    if checked:
        checked_count += 1

        if zh_safe:
            zh_safe_count += 1

        if vi_safe:
            vi_safe_count += 1

        if zh_safe and vi_safe:
            both_safe_count += 1

    zh_missing_total.extend(
        result["zh_missing"]
    )

    vi_missing_total.extend(
        result["vi_missing"]
    )

    elapsed = float(
        result["translation_time"]
    )

    times.append(elapsed)

    item = {
        "id": sentence_id,
        "korean_original": korean,
        "korean_processed": result["processed"],
        "chinese": result["zh"],
        "vietnamese": result["vi"],
        "required_concepts": "|".join(required),
        "checked": checked,
        "zh_safe": zh_safe,
        "vi_safe": vi_safe,
        "zh_missing": "|".join(
            result["zh_missing"]
        ),
        "vi_missing": "|".join(
            result["vi_missing"]
        ),
        "translation_time_sec": round(
            elapsed,
            4,
        ),
    }

    results.append(item)

    print()
    print(
        f"[{index:02d}/50] {sentence_id}"
    )
    print("KO :", korean)
    print("SAFE KO :", result["processed"])
    print("ZH :", result["zh"])
    print("VI :", result["vi"])
    print("REQUIRED :", required)
    print("ZH SAFE :", zh_safe)
    print("VI SAFE :", vi_safe)

    if result["zh_missing"]:
        print(
            "ZH MISS :",
            result["zh_missing"],
        )

    if result["vi_missing"]:
        print(
            "VI MISS :",
            result["vi_missing"],
        )

    print(
        f"TIME : {elapsed:.4f} sec"
    )


with OUTPUT_CSV.open(
    "w",
    newline="",
    encoding="utf-8-sig",
) as f:

    writer = csv.DictWriter(
        f,
        fieldnames=[
            "id",
            "korean_original",
            "korean_processed",
            "chinese",
            "vietnamese",
            "required_concepts",
            "checked",
            "zh_safe",
            "vi_safe",
            "zh_missing",
            "vi_missing",
            "translation_time_sec",
        ],
    )

    writer.writeheader()
    writer.writerows(results)


if checked_count:
    zh_rate = (
        zh_safe_count
        / checked_count
        * 100
    )

    vi_rate = (
        vi_safe_count
        / checked_count
        * 100
    )

    both_rate = (
        both_safe_count
        / checked_count
        * 100
    )

else:
    zh_rate = 0.0
    vi_rate = 0.0
    both_rate = 0.0


summary = [
    "SAFETY-AWARE TRANSLATION - 50 SENTENCES",
    "",
    f"전체 문장 수       : {len(rows)}",
    f"Guard 검사 문장 수 : {checked_count}",
    "",
    f"ZH Safety Pass     : {zh_safe_count}/{checked_count} ({zh_rate:.2f}%)",
    f"VI Safety Pass     : {vi_safe_count}/{checked_count} ({vi_rate:.2f}%)",
    f"Both Safety Pass   : {both_safe_count}/{checked_count} ({both_rate:.2f}%)",
    "",
    f"Mean latency       : {statistics.mean(times):.4f} sec",
    f"Min latency        : {min(times):.4f} sec",
    f"Max latency        : {max(times):.4f} sec",
    "",
    f"ZH missing concepts: {zh_missing_total}",
    f"VI missing concepts: {vi_missing_total}",
]


summary_text = "\n".join(summary)

SUMMARY_TXT.write_text(
    summary_text,
    encoding="utf-8",
)


print()
print("=" * 80)
print("최종 평가 결과")
print("=" * 80)
print(summary_text)

print()
print("저장 완료:")
print(OUTPUT_CSV)
print(SUMMARY_TXT)
