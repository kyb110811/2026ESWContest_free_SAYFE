from pathlib import Path
import csv
import time

from src.stt.whisper_engine import (
    start_whisper_server,
    transcribe_audio,
    stop_whisper_server,
)
from src.safety.normalizer import normalize_text
from src.safety.construction_rules import normalize_construction_korean


RECORDING_DIR = Path("data/recordings")
OUTPUT_CSV = Path("benchmark/stt/stt_50_results_improved.csv")

IDS = (
    [f"N{i:02d}" for i in range(1, 21)]
    + [f"J{i:02d}" for i in range(1, 31)]
)


def process_one(sentence_id: str):
    wav_path = RECORDING_DIR / f"{sentence_id}.wav"

    if not wav_path.exists():
        raise FileNotFoundError(
            f"파일 없음: {wav_path}"
        )

    start = time.perf_counter()
    stt_text = transcribe_audio(wav_path)
    stt_time = time.perf_counter() - start

    corrected = normalize_text(stt_text)

    construction_result = normalize_construction_korean(
        corrected
    )

    normalized = str(
        construction_result["normalized"]
    )

    matches = construction_result["matches"]

    return {
        "id": sentence_id,
        "wav": str(wav_path),
        "stt_text": stt_text,
        "stt_corrected": corrected,
        "normalized": normalized,
        "construction_matches": str(matches),
        "stt_time_sec": round(stt_time, 4),
    }


results = []

try:
    start_whisper_server()

    print("=" * 72)
    print("50문장 Whisper STT 일괄평가")
    print("=" * 72)

    for index, sentence_id in enumerate(
        IDS,
        start=1,
    ):
        print(
            f"\n[{index:02d}/50] "
            f"{sentence_id}"
        )

        result = process_one(sentence_id)
        results.append(result)

        print("STT       :", result["stt_text"])
        print("CORRECTED :", result["stt_corrected"])
        print("NORMALIZED:", result["normalized"])
        print(
            "STT TIME  :",
            f"{result['stt_time_sec']:.4f} sec",
        )

finally:
    stop_whisper_server()


with OUTPUT_CSV.open(
    "w",
    newline="",
    encoding="utf-8-sig",
) as f:
    writer = csv.DictWriter(
        f,
        fieldnames=[
            "id",
            "wav",
            "stt_text",
            "stt_corrected",
            "normalized",
            "construction_matches",
            "stt_time_sec",
        ],
    )

    writer.writeheader()
    writer.writerows(results)


print("\n" + "=" * 72)
print("평가 완료")
print(f"처리 문장 : {len(results)}/50")
print(f"저장 파일 : {OUTPUT_CSV}")
print("=" * 72)
