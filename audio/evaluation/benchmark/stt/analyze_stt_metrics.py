from __future__ import annotations
from pathlib import Path
import csv
import re
import statistics


RESULT_CSV = Path(
    "benchmark/stt/stt_50_results_improved.csv"
)

DETAIL_CSV = Path(
    "benchmark/stt/stt_metrics_50.csv"
)

REFERENCE_CSV = Path(
    "benchmark/stt/reference_sentences.csv"
)

SUMMARY_TXT = Path(
    "benchmark/stt/stt_metrics_summary.txt"
)


REFERENCES = {
    "N01": "작업 전에 산소와 유해가스 농도를 측정해 주세요.",
    "N02": "유해가스가 감지되었습니다. 즉시 작업을 중단하세요.",
    "N03": "밀폐공간에 들어가기 전에 충분히 환기해 주세요.",
    "N04": "산소 농도가 낮습니다. 작업장에 들어가지 마세요.",
    "N05": "가스 누출이 의심됩니다. 안전구역으로 대피하세요.",
    "N06": "굴착기가 이동 중입니다. 작업 반경 안으로 들어가지 마세요.",
    "N07": "굴착기 후방에는 접근하지 마세요.",
    "N08": "작업자가 장비 이동 경로에 있습니다. 장비를 정지하세요.",
    "N09": "장비와 작업자 사이의 안전거리를 확보하세요.",
    "N10": "중장비 작업이 끝날 때까지 위험구역에 들어가지 마세요.",
    "N11": "고소 작업자는 안전대를 착용하세요.",
    "N12": "안전난간이 없는 구역에 접근하지 마세요.",
    "N13": "상부에서 작업 중입니다. 아래쪽으로 들어가지 마세요.",
    "N14": "인양 중인 하중 아래로 지나가지 마세요.",
    "N15": "기계가 작동 중입니다. 위험부에 손을 넣지 마세요.",
    "N16": "기계를 정비하기 전에 전원을 차단하세요.",
    "N17": "용접 작업 전에 주변 가연물을 제거하세요.",
    "N18": "화재가 발생했습니다. 작업을 중단하고 대피하세요.",
    "N19": "감전 위험이 있습니다. 전원을 차단한 후 작업하세요.",
    "N20": "허가받지 않은 작업자는 장비를 조작하지 마세요.",

    "J01": "작업 들어가기 전에 후앙부터 돌려주세요.",
    "J02": "안에 들어가기 전에 후앙 작동하는지 확인하세요.",
    "J03": "후앙 끄지 말고 계속 환기하세요.",
    "J04": "가스 위험 있으니까 후앙 먼저 켜주세요.",
    "J05": "작업 끝날 때까지 후앙 계속 돌려주세요.",
    "J06": "벽돌 곰방 시작하니까 통로 비워주세요.",
    "J07": "저쪽 가베 쪽으로 곰방해 주세요.",
    "J08": "곰방 끝나면 통로 정리해 주세요.",
    "J09": "오늘 공구리 작업 있으니까 주변 정리하세요.",
    "J10": "공구리 치는 곳에는 들어가지 마세요.",
    "J11": "공구리 작업 전에 단도리하세요.",
    "J12": "곰방하는 구간에 자재 쌓아두지 마세요.",
    "J13": "와꾸 작업 전에 단도리부터 하세요.",
    "J14": "와꾸 주변에 사람 있는지 확인하세요.",
    "J15": "바라시 시작하니까 아래쪽 비워주세요.",
    "J16": "위에서 바라시 중이니까 들어가지 마세요.",
    "J17": "아시바 옮길 단도리하세요.",
    "J18": "아시바 올라가기 전에 하이바 확인하세요.",
    "J19": "아시바 밑에는 자재 두지 마세요.",
    "J20": "바닥 나라시 작업 중이니까 들어오지 마세요.",
    "J21": "나라시 끝날 때까지 이쪽으로 다니지 마세요.",
    "J22": "공구리 치고 나라시 들어갑니다.",
    "J23": "나라시 하기 전에 바닥 확인하세요.",
    "J24": "벽체 노리비끼 작업 시작합니다.",
    "J25": "노리비끼 중이니까 벽면 건드리지 마세요.",
    "J26": "가베 쪽 곰방 끝나면 나라시 작업 준비하세요.",
    "J27": "공구리 치기 전에 와꾸 단도리 다시 확인하세요.",
    "J28": "바라시 들어가니까 아시바 밑에 사람 없는지 확인하세요.",
    "J29": "곰방하는 사람들은 하이바 쓰고 통로로 이동하세요.",
    "J30": "후앙 돌리고 단도리 끝나면 작업 시작하세요.",
}


def clean_text(text: str) -> str:
    text = str(text).strip()
    text = re.sub(r"[^\w가-힣 ]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def char_sequence(text: str) -> list[str]:
    # CER에서는 띄어쓰기 차이를 제외
    return list(clean_text(text).replace(" ", ""))


def word_sequence(text: str) -> list[str]:
    return clean_text(text).split()


def edit_distance(a, b) -> int:
    previous = list(range(len(b) + 1))

    for i, x in enumerate(a, start=1):
        current = [i]

        for j, y in enumerate(b, start=1):
            deletion = previous[j] + 1
            insertion = current[j - 1] + 1
            substitution = previous[j - 1] + (x != y)

            current.append(
                min(
                    deletion,
                    insertion,
                    substitution,
                )
            )

        previous = current

    return previous[-1]


def error_rate(reference, hypothesis) -> float:
    if not reference:
        return 0.0 if not hypothesis else 1.0

    return edit_distance(
        reference,
        hypothesis,
    ) / len(reference)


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


# ---------------------------------------------------------
# Reference CSV 저장
# ---------------------------------------------------------

with REFERENCE_CSV.open(
    "w",
    newline="",
    encoding="utf-8-sig",
) as f:
    writer = csv.writer(f)
    writer.writerow(["id", "reference"])

    for sentence_id, reference in REFERENCES.items():
        writer.writerow(
            [sentence_id, reference]
        )


# ---------------------------------------------------------
# Improved 결과 읽기
# ---------------------------------------------------------

with RESULT_CSV.open(
    "r",
    encoding="utf-8-sig",
) as f:
    rows = list(csv.DictReader(f))


details = []
latencies = []

for row in rows:
    sentence_id = row["id"]

    reference = REFERENCES[sentence_id]
    raw = row["stt_text"]
    corrected = row["stt_corrected"]

    ref_chars = char_sequence(reference)
    raw_chars = char_sequence(raw)
    corrected_chars = char_sequence(corrected)

    ref_words = word_sequence(reference)
    raw_words = word_sequence(raw)
    corrected_words = word_sequence(corrected)

    raw_cer = error_rate(
        ref_chars,
        raw_chars,
    )

    corrected_cer = error_rate(
        ref_chars,
        corrected_chars,
    )

    raw_wer = error_rate(
        ref_words,
        raw_words,
    )

    corrected_wer = error_rate(
        ref_words,
        corrected_words,
    )

    latency = float(
        row["stt_time_sec"]
    )

    latencies.append(latency)

    details.append({
        "id": sentence_id,
        "group": "GENERAL" if sentence_id.startswith("N") else "FIELD",
        "reference": reference,
        "stt_raw": raw,
        "stt_corrected": corrected,
        "raw_cer": round(raw_cer, 4),
        "corrected_cer": round(corrected_cer, 4),
        "raw_wer": round(raw_wer, 4),
        "corrected_wer": round(corrected_wer, 4),
        "stt_time_sec": latency,
    })


with DETAIL_CSV.open(
    "w",
    newline="",
    encoding="utf-8-sig",
) as f:
    writer = csv.DictWriter(
        f,
        fieldnames=list(details[0].keys()),
    )
    writer.writeheader()
    writer.writerows(details)


def summarize(name, selected):
    raw_cer = [
        x["raw_cer"]
        for x in selected
    ]

    corr_cer = [
        x["corrected_cer"]
        for x in selected
    ]

    raw_wer = [
        x["raw_wer"]
        for x in selected
    ]

    corr_wer = [
        x["corrected_wer"]
        for x in selected
    ]

    return [
        f"[{name}]",
        f"문장 수              : {len(selected)}",
        f"Raw CER 평균         : {statistics.mean(raw_cer)*100:.2f}%",
        f"Corrected CER 평균   : {statistics.mean(corr_cer)*100:.2f}%",
        f"Raw WER 평균         : {statistics.mean(raw_wer)*100:.2f}%",
        f"Corrected WER 평균   : {statistics.mean(corr_wer)*100:.2f}%",
        "",
    ]


summary = []

summary += summarize(
    "ALL 50",
    details,
)

summary += summarize(
    "GENERAL N01-N20",
    [
        x for x in details
        if x["group"] == "GENERAL"
    ],
)

summary += summarize(
    "FIELD J01-J30",
    [
        x for x in details
        if x["group"] == "FIELD"
    ],
)


summary += [
    "[STT LATENCY - ALL 50]",
    f"Mean : {statistics.mean(latencies):.4f} sec",
    f"P50  : {percentile(latencies, 0.50):.4f} sec",
    f"P95  : {percentile(latencies, 0.95):.4f} sec",
    f"Min  : {min(latencies):.4f} sec",
    f"Max  : {max(latencies):.4f} sec",
    "",
]


# 첫 문장은 cold-start 영향을 따로 보기 위해 분리
warm_latencies = latencies[1:]

summary += [
    "[STT LATENCY - WARM 49]",
    f"Mean : {statistics.mean(warm_latencies):.4f} sec",
    f"P50  : {percentile(warm_latencies, 0.50):.4f} sec",
    f"P95  : {percentile(warm_latencies, 0.95):.4f} sec",
    f"Min  : {min(warm_latencies):.4f} sec",
    f"Max  : {max(warm_latencies):.4f} sec",
    "",
    f"Cold first inference : {latencies[0]:.4f} sec",
]


summary_text = "\n".join(summary)

SUMMARY_TXT.write_text(
    summary_text,
    encoding="utf-8",
)

print("=" * 72)
print("STT 50문장 성능평가 결과")
print("=" * 72)
print(summary_text)
print()
print("저장 완료:")
print(REFERENCE_CSV)
print(DETAIL_CSV)
print(SUMMARY_TXT)
