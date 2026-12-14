"""Offline final ZH/VI pipeline probe; never starts TTS, UI, or audio devices."""

from __future__ import annotations

import csv
import os
from pathlib import Path
import sys

if os.environ.get("SAYFE_ISOLATED_MODEL") != "1":
    raise SystemExit("Run only through scripts/run_model_readonly.sh")
sys.path.insert(0, "/work/source")

from scripts.offline_nllb_10 import CASES
from src.translation.nllb_engine import translate_dual_safe


def main() -> None:
    rows = []
    print("| 번호 | 유형 | 방송 중국어 | 방송 베트남어 | 판정 | 대체 | 검증문 |")
    print("|---:|---|---|---|---|---|---|")
    for index, (kind, source) in enumerate(CASES, 1):
        result = translate_dual_safe(source)
        permitted = not result.get("blocked") and bool(result.get("zh") and result.get("vi"))
        if kind == "safety":
            permitted = permitted and result.get("all_safe") is True
        elif kind == "general":
            permitted = permitted and result.get("general_unchecked") is True
        row = {
            "id": index, "kind": kind, "source_ko": source,
            "raw_zh": result.get("raw_zh", ""), "raw_vi": result.get("raw_vi", ""),
            "final_zh": result.get("zh", ""), "final_vi": result.get("vi", ""),
            "all_safe": result.get("all_safe"),
            "general_unchecked": result.get("general_unchecked", False),
            "blocked": result.get("blocked"), "broadcast_permitted": permitted,
            "fallback_used": result.get("fallback_used", False),
            "verified_translation_used": result.get("verified_translation_used", False),
            "required_concepts": ",".join(result.get("required_concepts", [])),
            "zh_missing": ",".join(result.get("zh_missing", [])),
            "vi_missing": ",".join(result.get("vi_missing", [])),
            "translation_sec": result.get("translation_time", 0.0),
        }
        rows.append(row)
        verdict = ("허용(일반·미판정)" if permitted and kind == "general" else
                   "허용(안전검사)" if permitted else "차단")
        columns = (index, kind, row["final_zh"], row["final_vi"], verdict,
                   row["fallback_used"], row["verified_translation_used"])
        print("| " + " | ".join(str(value).replace("|", "\\|").replace("\n", " ")
                               for value in columns) + " |", flush=True)

    output = Path("/work/scratch/model_test/output/final_pipeline_10.csv")
    with output.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"CSV: {output}")


if __name__ == "__main__":
    main()
