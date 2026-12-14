#!/usr/bin/env python3
"""Evaluate the 50 original Jetson recordings through the production text path.

This script intentionally stops after safe ZH/VI translation.  It does not
import or run Piper, ALSA, nRF5340, BTD700, or any Auracast output module.
"""

from __future__ import annotations

import csv
import sys
import time
from datetime import datetime
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RECORDING_DIR = ROOT / "data" / "recordings"
REFERENCE_CSV = ROOT / "benchmark" / "stt" / "reference_sentences.csv"
RESULT_DIR = ROOT / "benchmark" / "e2e"

CASE_IDS = tuple(
    [f"N{number:02d}" for number in range(1, 21)]
    + [f"J{number:02d}" for number in range(1, 31)]
)

FIELDNAMES = (
    "id",
    "group",
    "reference_ko",
    "stt_raw",
    "stt_corrected",
    "stt_time_sec",
    "translation_zh",
    "translation_vi",
    "translation_time_sec",
    "verified_translation_used",
    "fallback_used",
    "all_safe",
    "error",
)


def load_references() -> dict[str, str]:
    with REFERENCE_CSV.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))

    references = {
        row["id"].strip(): row["reference"].strip()
        for row in rows
    }
    reference_ids = [row["id"].strip() for row in rows]

    if reference_ids != list(CASE_IDS):
        raise RuntimeError(
            "reference_sentences.csv IDs/order do not exactly match N01-N20, J01-J30"
        )
    if len(references) != len(CASE_IDS):
        raise RuntimeError("reference_sentences.csv contains duplicate IDs")

    missing_wavs = [
        case_id
        for case_id in CASE_IDS
        if not (RECORDING_DIR / f"{case_id}.wav").is_file()
    ]
    if missing_wavs:
        raise FileNotFoundError(
            "Missing required original recordings: " + ", ".join(missing_wavs)
        )

    return references


def empty_row(case_id: str, reference: str) -> dict[str, object]:
    return {
        "id": case_id,
        "group": "GENERAL" if case_id.startswith("N") else "FIELD",
        "reference_ko": reference,
        "stt_raw": "",
        "stt_corrected": "",
        "stt_time_sec": "",
        "translation_zh": "",
        "translation_vi": "",
        "translation_time_sec": "",
        "verified_translation_used": False,
        "fallback_used": False,
        "all_safe": False,
        "error": "",
    }


def main() -> int:
    # Production modules use absolute imports rooted at the project directory.
    sys.path.insert(0, str(ROOT))

    from src.safety.construction_rules import normalize_construction_korean
    from src.safety.normalizer import normalize_text
    from src.stt.construction_stt_recovery import (
        recover_construction_stt,
        unverified_field_block_reason,
    )
    from src.stt.whisper_engine import (
        start_whisper_server,
        stop_whisper_server,
        transcribe_audio,
    )
    from src.translation.nllb_engine import load_model, translate_dual_safe
    from src.translation.verified_site_translations import (
        get_guarded_verified_translation,
    )

    references = load_references()
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    result_path = RESULT_DIR / f"new_jetson_translation_eval_{timestamp}.csv"

    # Exclusive creation guarantees that an existing benchmark is never
    # overwritten, even if two runs happen to receive the same timestamp.
    with result_path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDNAMES)
        writer.writeheader()
        stream.flush()

        start_whisper_server()
        try:
            # nllb_engine caches these process-global objects.  Load exactly
            # once before evaluating any of the 50 recordings.
            load_model()

            for index, case_id in enumerate(CASE_IDS, start=1):
                row = empty_row(case_id, references[case_id])
                wav_path = RECORDING_DIR / f"{case_id}.wav"
                print(f"[{index:02d}/50] {case_id}", flush=True)

                try:
                    stt_started = time.perf_counter()
                    raw = transcribe_audio(wav_path)
                    row["stt_time_sec"] = round(
                        time.perf_counter() - stt_started, 6
                    )
                    row["stt_raw"] = raw

                    if not raw:
                        row["error"] = "stt_dropped"
                    else:
                        # This order mirrors scripts/ui_gpu_worker.py:
                        # RAW -> STT_RECOVERY -> normalizer -> field rules.
                        recovery = recover_construction_stt(raw)
                        recovered = recovery["corrected"]
                        normalized = normalize_text(recovered)
                        construction = normalize_construction_korean(normalized)
                        corrected = construction["normalized"]
                        row["stt_corrected"] = corrected

                        translation_started = time.perf_counter()
                        verified = (
                            get_guarded_verified_translation(recovered)
                            or get_guarded_verified_translation(normalized)
                            or get_guarded_verified_translation(corrected)
                            or get_guarded_verified_translation(raw)
                        )

                        fail_closed = {
                            "assembly_order_unverified",
                            "no_entry_unverified",
                        }.intersection(recovery["candidate_types"])

                        if verified is None and fail_closed:
                            row["error"] = (
                                "translation_blocked: "
                                + ", ".join(sorted(fail_closed))
                            )
                        else:
                            translation = (
                                verified
                                if verified is not None
                                else translate_dual_safe(corrected)
                            )
                            verified_used = verified is not None or bool(
                                translation.get("verified_translation_used", False)
                            )
                            block_reasons = unverified_field_block_reason(
                                raw,
                                recovered,
                                corrected,
                                translation,
                                recovery,
                            )
                            blocked = bool(
                                translation.get("blocked")
                                or translation.get("all_safe") is False
                                or block_reasons
                            )

                            row.update(
                                {
                                    "translation_zh": translation.get("zh", ""),
                                    "translation_vi": translation.get("vi", ""),
                                    "verified_translation_used": verified_used,
                                    "fallback_used": bool(
                                        translation.get("fallback_used", False)
                                    ),
                                    "all_safe": bool(
                                        translation.get("all_safe", False)
                                    )
                                    and not blocked,
                                }
                            )
                            if blocked:
                                reasons = block_reasons or ["safety_guard"]
                                row["error"] = (
                                    "translation_blocked: " + ", ".join(reasons)
                                )

                        row["translation_time_sec"] = round(
                            time.perf_counter() - translation_started, 6
                        )

                except Exception as exc:
                    row["error"] = f"{type(exc).__name__}: {exc}"

                writer.writerow(row)
                stream.flush()

        finally:
            stop_whisper_server()

    print(f"RESULT_CSV={result_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
