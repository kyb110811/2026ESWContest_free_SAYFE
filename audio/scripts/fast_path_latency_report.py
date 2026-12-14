#!/usr/bin/env python3
"""Read-only report: where did the time go between an emergency event and the first sound?

Reads ``output/final_ui/fast_path_timing.jsonl`` (see ``src/events/fast_path_timing.py``).

    python3 scripts/fast_path_latency_report.py [--last N] [--file PATH]

Columns (milliseconds):
    recv->trig   event arrived at the bridge        -> Fast Path trigger entered
    trig->queued trigger entered                    -> PCM queued / KO request written
    q->nRF       queued                             -> first ZH/VI PCM written to the nRF USB-audio aplay
    q->BTD       queued                             -> first KO PCM written to the BTD700 aplay
    total(nRF/BTD) event arrived at the bridge      -> that first software write

"First write" is when software handed PCM to the sound device.  It is not when a receiver plays
sound; measure that separately (stopwatch / recording at the receiver).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

DEFAULT = Path(__file__).resolve().parents[2] / "output" / "final_ui" / "fast_path_timing.jsonl"
KO_MATCH_SECONDS = 3.0


def load(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and "stage" in row and "ts" in row:
            rows.append(row)
    return rows


def ms(value) -> str:
    return "-" if value is None else f"{value:,.0f}"


def first(rows: list[dict], stage: str) -> dict | None:
    return next((r for r in rows if r["stage"] == stage), None)


def delta_ms(a: dict | None, b: dict | None):
    return None if a is None or b is None else (b["ts"] - a["ts"]) * 1000.0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--file", type=Path, default=DEFAULT)
    parser.add_argument("--last", type=int, default=10)
    args = parser.parse_args(argv)
    if not args.file.exists():
        print(f"타이밍 로그가 아직 없습니다: {args.file}")
        return 1
    rows = load(args.file)
    groups: "OrderedDict[str, list[dict]]" = OrderedDict()
    ko_writes = [r for r in rows if r["stage"] == "KO_FIRST_WRITE"]
    for row in rows:
        if row["stage"] != "KO_FIRST_WRITE" and row.get("journal_id"):
            groups.setdefault(row["journal_id"], []).append(row)
    print(f"{'event':26s} {'recv':12s} {'recv->trig':>10s} {'trig->queued':>12s} {'q->nRF':>8s} "
          f"{'q->BTD':>8s} {'total nRF':>10s} {'total BTD':>10s}  result")
    for journal_id, items in list(groups.items())[-args.last:]:
        recv, trig = first(items, "RECEIVED"), first(items, "TRIGGER_START")
        queued = first(items, "QUEUED")
        foreign = first(items, "FOREIGN_FIRST_WRITE")
        failed = first(items, "FAILED")
        dedup = first(items, "DEDUPLICATED")
        ko = None
        if queued is not None:
            ko = next((r for r in ko_writes if abs(r["ts"] - queued["ts"]) <= 60
                       and r.get("queued_at") and abs(
                           datetime.fromisoformat(r["queued_at"]).timestamp() - queued["ts"]) <= KO_MATCH_SECONDS), None)
        name = (recv or trig or items[0]).get("fast_path_event", "?")
        origin = recv or trig or items[0]
        result = "FAILED: " + str(failed.get("error")) if failed else "DEDUPLICATED" if dedup else (
            "queued" if queued else "no QUEUED line (처리 미완료)")
        if queued and queued.get("nrf_config_state") not in (None, "ok"):
            result += f" | nRF 설정 상태={queued['nrf_config_state']}"
        if queued and queued.get("ko_requested") is False:
            result += " | KO IPC 실패"
        if queued and foreign is None and not dedup:
            result += " | nRF 첫 쓰기 미관측"
        if queued and ko is None and queued.get("ko_requested") and not dedup:
            result += " | BTD 첫 쓰기 미관측"
        print(f"{name:26s} {origin['at'][11:23]:12s} {ms(delta_ms(recv, trig)):>10s} "
              f"{ms(delta_ms(trig, queued)):>12s} {ms(delta_ms(queued, foreign)):>8s} "
              f"{ms(delta_ms(queued, ko)):>8s} {ms(delta_ms(recv, foreign)):>10s} {ms(delta_ms(recv, ko)):>10s}  {result}")
    print("\n* first write = 소프트웨어가 사운드 장치에 PCM을 쓴 시각. 수신기에서 소리가 나는 시각이 아님.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
