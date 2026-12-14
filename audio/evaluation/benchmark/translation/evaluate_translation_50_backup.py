from __future__ import annotations

from pathlib import Path
import csv
import statistics

from src.translation.nllb_engine import translate_dual_safe


INPUT_CSV = Path(
    "benchmark/stt/stt_50_results_improved.csv"
)

OUTPUT_CSV = Path(
    "benchmark/translation/translation_50_safe_results.csv"
)

SUMMARY_TXT = Path(
    "benchmark/translation/translation_safe_metrics_summary.txt"
)


def percentile(values, p):
    values = sorted(values)

    if not values:
        return 0.0

    index = (len(values) - 1) * p
    lower = int(index)
    upper = min(lower + 1, len(values) - 1)

    fraction = index - lower

    return (
        values[lower] * (1 - fraction)
        + values[upper] * fraction
    )


with INPUT_CSV.open(
    "r",
    encoding="utf-8-sig",
) as f:
    rows = list(csv.DictReader(f))


results = []
times = []

print("=" * 76)
print("Safe Translation 중국어/베트남어 50문장 평가")
print("=" * 76)


for index, row in enumerate(
    rows,
    start=1,
):
    sentence_id = row["id"]
    korean = row["normalized"].strip()

    print(
        f"\n[{index:02d}/50] {sentence_id}"
    )

    result = translate_dual_safe(
        korean
    )

    elapsed = float(
        result["translation_time"]
    )

    times.append(elapsed)

    units_text = " || ".join(
        result["units"]
    )

    unit_details = []

    for unit in result["unit_results"]:
        unit_details.append(
            f'KO={unit["ko"]} '
            f'| ZH={unit["zh"]} '
            f'| VI={unit["vi"]}'
        )

    item = {
        "id": sentence_id,
        "korean_normalized": korean,
        "korean_safe": result["processed"],
        "safe_units": units_text,
        "chinese": result["zh"],
        "vietnamese": result["vi"],
        "unit_details": " || ".join(unit_details),
        "translation_time_sec": round(
            elapsed,
            4,
        ),
    }

    results.append(item)

    print("KO NORMAL :", korean)
    print("KO SAFE   :", result["processed"])

    print("UNITS:")
    for unit_index, unit in enumerate(
        result["unit_results"],
        start=1,
    ):
        print(
            f'  [{unit_index}] '
            f'{unit["ko"]}'
        )
        print(
            f'      ZH: {unit["zh"]}'
        )
        print(
            f'      VI: {unit["vi"]}'
        )

    print("FINAL ZH  :", result["zh"])
    print("FINAL VI  :", result["vi"])
    print(
        "TIME      :",
        f"{elapsed:.4f} sec",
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
            "korean_normalized",
            "korean_safe",
            "safe_units",
            "chinese",
            "vietnamese",
            "unit_details",
            "translation_time_sec",
        ],
    )

    writer.writeheader()
    writer.writerows(results)


summary = [
    "SAFE NLLB TRANSLATION - 50 SENTENCES",
    "",
    f"문장 수 : {len(times)}",
    f"Mean : {statistics.mean(times):.4f} sec",
    f"P50  : {percentile(times, 0.50):.4f} sec",
    f"P95  : {percentile(times, 0.95):.4f} sec",
    f"Min  : {min(times):.4f} sec",
    f"Max  : {max(times):.4f} sec",
    "",
]


if len(times) > 1:
    warm = times[1:]

    summary += [
        "WARM 49",
        f"Mean : {statistics.mean(warm):.4f} sec",
        f"P50  : {percentile(warm, 0.50):.4f} sec",
        f"P95  : {percentile(warm, 0.95):.4f} sec",
        f"Min  : {min(warm):.4f} sec",
        f"Max  : {max(warm):.4f} sec",
        "",
        f"Cold first inference : {times[0]:.4f} sec",
    ]


summary_text = "\n".join(
    summary
)

SUMMARY_TXT.write_text(
    summary_text,
    encoding="utf-8",
)


print("\n" + "=" * 76)
print("Safe Translation 평가 완료")
print("=" * 76)
print(summary_text)

print("\n저장 완료:")
print(OUTPUT_CSV)
print(SUMMARY_TXT)
