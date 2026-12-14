"""Create eight review WAVs from four previously permitted final translations."""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
import subprocess
import time
import wave

if os.environ.get("SAYFE_ISOLATED_MODEL") != "1":
    raise SystemExit("Run only through scripts/run_model_readonly.sh")


PRODUCTION = Path("/home/user/construction_safety")
PIPER = PRODUCTION / "piper_linux/piper/piper"
MODEL_ROOT = PRODUCTION / "piper_models"
OUTPUT = Path("/work/scratch/model_test/output")
SELECTION = {1: "general", 2: "general", 7: "safety", 8: "safety"}
MODELS = {
    "zh": MODEL_ROOT / "zh_CN-huayan-medium.onnx",
    "vi": MODEL_ROOT / "vi_VN-vais1000-medium.onnx",
}


def main() -> None:
    source_csv = OUTPUT / "final_pipeline_10.csv"
    rows = {int(row["id"]): row for row in csv.DictReader(
        source_csv.open(encoding="utf-8-sig", newline=""))}
    for case_id, kind in SELECTION.items():
        row = rows[case_id]
        if (row["kind"] != kind or row["broadcast_permitted"] != "True"
                or row["blocked"] != "False"
                or (kind == "safety" and row["all_safe"] != "True")
                or (kind == "general" and row["general_unchecked"] != "True")
                or not row["final_zh"] or not row["final_vi"]):
            raise RuntimeError(f"Case {case_id} has no permitted final translation")

    wav_dir = OUTPUT / "tts_4"
    wav_dir.mkdir(exist_ok=True)
    results = []
    print("| 번호 | 언어 | 길이 초 | Hz | 채널 | 비트 | 생성 초 | WAV |")
    print("|---:|---|---:|---:|---:|---:|---:|---|")
    for case_id in SELECTION:
        row = rows[case_id]
        for lang in ("zh", "vi"):
            model = MODELS[lang]
            config = Path(str(model) + ".json")
            wav = wav_dir / f"case_{case_id:02d}_{lang}.wav"
            if wav.exists():
                raise FileExistsError(f"Refusing to overwrite existing WAV: {wav}")
            expected_rate = json.loads(config.read_text(encoding="utf-8"))["audio"]["sample_rate"]
            started = time.perf_counter()
            completed = subprocess.run(
                [str(PIPER), "--model", str(model), "--config", str(config),
                 "--output_file", str(wav)],
                input=row[f"final_{lang}"] + "\n", text=True,
                stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=120,
                check=False,
            )
            elapsed = round(time.perf_counter() - started, 3)
            if completed.returncode != 0:
                raise RuntimeError(f"Piper failed for {case_id}/{lang}: {completed.stderr.strip()}")
            with wave.open(str(wav), "rb") as handle:
                channels = handle.getnchannels()
                width = handle.getsampwidth()
                rate = handle.getframerate()
                frames = handle.getnframes()
                duration = round(frames / rate, 3)
            if channels != 1 or width != 2 or rate != expected_rate or frames <= 0:
                raise RuntimeError(f"Invalid Piper WAV format: {wav}")
            result = {"id": case_id, "kind": row["kind"], "language": lang,
                      "source_ko": row["source_ko"], "final_text": row[f"final_{lang}"],
                      "wav": str(wav), "duration_sec": duration,
                      "sample_rate_hz": rate, "channels": channels,
                      "sample_width_bits": width * 8, "generation_sec": elapsed,
                      "size_bytes": wav.stat().st_size}
            results.append(result)
            print(f"| {case_id} | {lang} | {duration} | {rate} | {channels} | "
                  f"{width * 8} | {elapsed} | {wav.name} |", flush=True)
    summary = OUTPUT / "tts_4_summary.csv"
    with summary.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=results[0].keys())
        writer.writeheader()
        writer.writerows(results)
    print(f"Summary: {summary}")


if __name__ == "__main__":
    main()
