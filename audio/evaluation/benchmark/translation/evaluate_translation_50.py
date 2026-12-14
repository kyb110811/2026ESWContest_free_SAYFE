from __future__ import annotations

from pathlib import Path
import csv
import statistics

from src.translation.nllb_engine import translate_dual_safe


# =========================================================
# 경로 설정
# =========================================================

INPUT_CSV = Path(
    "benchmark/stt/stt_50_results_improved.csv"
)

OUTPUT_CSV = Path(
    "benchmark/translation/translation_50_results.csv"
)

SUMMARY_TXT = Path(
    "benchmark/translation/translation_metrics_summary.txt"
)


# =========================================================
# Percentile
# =========================================================

def percentile(values, p):
    if not values:
        return 0.0

    values = sorted(values)

    index = (len(values) - 1) * p
    lower = int(index)
    upper = min(lower + 1, len(values) - 1)

    fraction = index - lower

    return (
        values[lower] * (1 - fraction)
        + values[upper] * fraction
    )


# =========================================================
# 입력
# =========================================================

with INPUT_CSV.open(
    "r",
    encoding="utf-8-sig",
) as f:
    rows = list(csv.DictReader(f))


results = []
times = []

guard_checked = 0

initial_zh_pass = 0
initial_vi_pass = 0
initial_both_pass = 0

final_zh_pass = 0
final_vi_pass = 0
final_both_pass = 0

fallback_count = 0

final_failures = []
unchecked_sentences = []


print("=" * 90)
print("Safety-aware NLLB 중국어/베트남어 50문장 평가")
print("=" * 90)


# =========================================================
# 50문장 평가
# =========================================================

for index, row in enumerate(
    rows,
    start=1,
):
    sentence_id = row["id"]
    korean = row["normalized"].strip()

    print()
    print(
        f"[{index:02d}/{len(rows)}] "
        f"{sentence_id}"
    )

    result = translate_dual_safe(
        korean
    )

    elapsed = float(
        result["translation_time"]
    )

    times.append(elapsed)

    required = result.get(
        "required_concepts",
        [],
    )

    checked = len(required) > 0

    initial_zh_safe = bool(
        result.get(
            "initial_zh_safe",
            True,
        )
    )

    initial_vi_safe = bool(
        result.get(
            "initial_vi_safe",
            True,
        )
    )

    zh_safe = bool(
        result.get(
            "zh_safe",
            True,
        )
    )

    vi_safe = bool(
        result.get(
            "vi_safe",
            True,
        )
    )

    fallback_used = bool(
        result.get(
            "fallback_used",
            False,
        )
    )

    if checked:
        guard_checked += 1

        if initial_zh_safe:
            initial_zh_pass += 1

        if initial_vi_safe:
            initial_vi_pass += 1

        if initial_zh_safe and initial_vi_safe:
            initial_both_pass += 1

        if zh_safe:
            final_zh_pass += 1

        if vi_safe:
            final_vi_pass += 1

        if zh_safe and vi_safe:
            final_both_pass += 1
        else:
            final_failures.append({
                "id": sentence_id,
                "korean": korean,
                "processed": result["processed"],
                "zh_missing": result.get(
                    "zh_missing",
                    [],
                ),
                "vi_missing": result.get(
                    "vi_missing",
                    [],
                ),
            })

    else:
        unchecked_sentences.append({
            "id": sentence_id,
            "korean": korean,
            "processed": result["processed"],
        })

    if fallback_used:
        fallback_count += 1


    # -----------------------------------------------------
    # CSV 저장 데이터
    # -----------------------------------------------------

    item = {
        "id": sentence_id,

        "korean_original": korean,
        "korean_processed": result["processed"],

        "raw_chinese": result.get(
            "raw_zh",
            "",
        ),

        "raw_vietnamese": result.get(
            "raw_vi",
            "",
        ),

        "final_chinese": result["zh"],
        "final_vietnamese": result["vi"],

        "required_concepts": "|".join(
            required
        ),

        "guard_checked": checked,

        "initial_zh_safe": initial_zh_safe,
        "initial_vi_safe": initial_vi_safe,

        "fallback_used": fallback_used,

        "zh_fallback_added": str(
            result.get(
                "zh_fallback_added",
                [],
            )
        ),

        "vi_fallback_added": str(
            result.get(
                "vi_fallback_added",
                [],
            )
        ),

        "final_zh_safe": zh_safe,
        "final_vi_safe": vi_safe,

        "zh_missing": "|".join(
            result.get(
                "zh_missing",
                [],
            )
        ),

        "vi_missing": "|".join(
            result.get(
                "vi_missing",
                [],
            )
        ),

        "translation_time_sec": round(
            elapsed,
            4,
        ),
    }

    results.append(item)


    # -----------------------------------------------------
    # 터미널 출력
    # -----------------------------------------------------

    print("KO ORIGINAL :", korean)
    print("KO SAFE     :", result["processed"])

    print("RAW ZH      :", result.get("raw_zh", ""))
    print("RAW VI      :", result.get("raw_vi", ""))

    print("FINAL ZH    :", result["zh"])
    print("FINAL VI    :", result["vi"])

    print("CONCEPTS    :", required)

    print(
        "INITIAL SAFE:",
        initial_zh_safe,
        initial_vi_safe,
    )

    print(
        "FALLBACK    :",
        fallback_used,
    )

    print(
        "FINAL SAFE  :",
        zh_safe,
        vi_safe,
    )

    print(
        "MISSING     :",
        result.get("zh_missing", []),
        result.get("vi_missing", []),
    )

    print(
        "TIME        :",
        f"{elapsed:.4f} sec",
    )


# =========================================================
# CSV 저장
# =========================================================

OUTPUT_CSV.parent.mkdir(
    parents=True,
    exist_ok=True,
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
            "raw_chinese",
            "raw_vietnamese",
            "final_chinese",
            "final_vietnamese",
            "required_concepts",
            "guard_checked",
            "initial_zh_safe",
            "initial_vi_safe",
            "fallback_used",
            "zh_fallback_added",
            "vi_fallback_added",
            "final_zh_safe",
            "final_vi_safe",
            "zh_missing",
            "vi_missing",
            "translation_time_sec",
        ],
    )

    writer.writeheader()
    writer.writerows(results)


# =========================================================
# 성능 요약
# =========================================================

total = len(rows)

guard_rate = (
    guard_checked / total * 100
    if total
    else 0
)

initial_zh_rate = (
    initial_zh_pass / guard_checked * 100
    if guard_checked
    else 0
)

initial_vi_rate = (
    initial_vi_pass / guard_checked * 100
    if guard_checked
    else 0
)

initial_both_rate = (
    initial_both_pass / guard_checked * 100
    if guard_checked
    else 0
)

final_zh_rate = (
    final_zh_pass / guard_checked * 100
    if guard_checked
    else 0
)

final_vi_rate = (
    final_vi_pass / guard_checked * 100
    if guard_checked
    else 0
)

final_both_rate = (
    final_both_pass / guard_checked * 100
    if guard_checked
    else 0
)

fallback_rate = (
    fallback_count / total * 100
    if total
    else 0
)


summary = [
    "=" * 72,
    "SAFETY-AWARE TRANSLATION - 50 SENTENCES",
    "=" * 72,
    "",
    f"전체 문장 수             : {total}",
    (
        f"Guard 검사 문장          : "
        f"{guard_checked}/{total} "
        f"({guard_rate:.1f}%)"
    ),
    (
        f"Guard 미검사 문장        : "
        f"{len(unchecked_sentences)}/{total}"
    ),
    "",
    "[NLLB RAW SAFETY PASS]",
    (
        f"Chinese                  : "
        f"{initial_zh_pass}/{guard_checked} "
        f"({initial_zh_rate:.1f}%)"
    ),
    (
        f"Vietnamese               : "
        f"{initial_vi_pass}/{guard_checked} "
        f"({initial_vi_rate:.1f}%)"
    ),
    (
        f"Both                     : "
        f"{initial_both_pass}/{guard_checked} "
        f"({initial_both_rate:.1f}%)"
    ),
    "",
    "[FALLBACK]",
    (
        f"Fallback 사용 문장       : "
        f"{fallback_count}/{total} "
        f"({fallback_rate:.1f}%)"
    ),
    "",
    "[FINAL SAFETY PASS]",
    (
        f"Chinese                  : "
        f"{final_zh_pass}/{guard_checked} "
        f"({final_zh_rate:.1f}%)"
    ),
    (
        f"Vietnamese               : "
        f"{final_vi_pass}/{guard_checked} "
        f"({final_vi_rate:.1f}%)"
    ),
    (
        f"Both                     : "
        f"{final_both_pass}/{guard_checked} "
        f"({final_both_rate:.1f}%)"
    ),
    "",
    "[TRANSLATION TIME]",
    f"Mean                     : {statistics.mean(times):.4f} sec",
    f"P50                      : {percentile(times, 0.50):.4f} sec",
    f"P95                      : {percentile(times, 0.95):.4f} sec",
    f"Min                      : {min(times):.4f} sec",
    f"Max                      : {max(times):.4f} sec",
]


if len(times) > 1:
    warm = times[1:]

    summary += [
        "",
        "[WARM INFERENCE]",
        f"Mean                     : {statistics.mean(warm):.4f} sec",
        f"P50                      : {percentile(warm, 0.50):.4f} sec",
        f"P95                      : {percentile(warm, 0.95):.4f} sec",
        f"Cold first inference     : {times[0]:.4f} sec",
    ]


# =========================================================
# 실패 문장
# =========================================================

summary += [
    "",
    "=" * 72,
    "FINAL GUARD FAILURES",
    "=" * 72,
]

if final_failures:

    for failure in final_failures:

        summary += [
            "",
            f'ID        : {failure["id"]}',
            f'KO        : {failure["korean"]}',
            f'PROCESSED : {failure["processed"]}',
            (
                "ZH MISS   : "
                + str(failure["zh_missing"])
            ),
            (
                "VI MISS   : "
                + str(failure["vi_missing"])
            ),
        ]

else:
    summary += [
        "",
        "없음",
    ]


# =========================================================
# Guard 미검사 문장
# =========================================================

summary += [
    "",
    "=" * 72,
    "GUARD UNCHECKED SENTENCES",
    "=" * 72,
]

if unchecked_sentences:

    for item in unchecked_sentences:

        summary += [
            "",
            f'ID        : {item["id"]}',
            f'KO        : {item["korean"]}',
            f'PROCESSED : {item["processed"]}',
        ]

else:
    summary += [
        "",
        "없음",
    ]


summary_text = "\n".join(
    summary
)

SUMMARY_TXT.write_text(
    summary_text,
    encoding="utf-8",
)


# =========================================================
# 최종 출력
# =========================================================

print()
print(summary_text)

print()
print("=" * 72)
print("평가 완료")
print("=" * 72)

print("CSV:")
print(OUTPUT_CSV)

print()
print("SUMMARY:")
print(SUMMARY_TXT)
