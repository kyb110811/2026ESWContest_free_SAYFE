#!/usr/bin/env python3
"""Aggregate measured latencies from the demo runtime logs (read-only).

Added during the 2026-12 archive step; it does not touch any runtime code.
It only summarises what the demo workspace *recorded*:

* ``realtime_safe_path/safe_path_log.csv``  (Safe Path: one row per administrator utterance)
* ``final_ui/fast_path_timing.jsonl``       (Fast Path: one JSON line per stage)

Nothing is estimated or interpolated.  Rows with a missing / non-numeric value are
skipped for that metric and the sample size ``n`` is printed next to every figure.
The raw logs also contain rehearsal / test events, so the figures describe the logged
runs, not field operation.

Usage:
    python3 summarize_runtime_logs.py SAFE_PATH_LOG.csv FAST_PATH_TIMING.jsonl [OUT_PREFIX]
"""
from __future__ import annotations

import csv
import json
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path


def pct(values, q):
    values = sorted(values)
    if not values:
        return None
    k = (len(values) - 1) * q
    lo = int(k)
    hi = min(lo + 1, len(values) - 1)
    return values[lo] + (values[hi] - values[lo]) * (k - lo)


def stats(values):
    values = [v for v in values if v is not None]
    if not values:
        return {"n": 0}
    return {"n": len(values), "mean": round(statistics.fmean(values), 3), "p50": round(pct(values, .5), 3),
            "p95": round(pct(values, .95), 3), "min": round(min(values), 3), "max": round(max(values), 3)}


def num(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def safe_path(csv_path):
    with open(csv_path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    out = {"rows": len(rows), "status_counts": dict(Counter(r.get("status", "") for r in rows)),
           "first_timestamp": rows[0]["timestamp"] if rows else None,
           "last_timestamp": rows[-1]["timestamp"] if rows else None}
    ok = [r for r in rows if r.get("status") == "ok"]
    for column in ("stt_sec", "translation_sec", "tts_wall_sec", "post_utterance_total_sec"):
        out[column + "_status_ok"] = stats([num(r.get(column)) for r in ok])
    out["stt_sec_all_rows"] = stats([num(r.get("stt_raw") and r.get("stt_sec")) for r in rows])
    out["fallback_used_true_in_ok"] = sum(1 for r in ok if r.get("fallback_used") == "True")
    out["all_safe_true_in_ok"] = sum(1 for r in ok if r.get("all_safe") == "True")
    return out


def fast_path(jsonl_path):
    series = defaultdict(list)
    counts = Counter()
    first = last = None
    with open(jsonl_path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            row = json.loads(line)
            counts[(row.get("fast_path_event") or "-", row.get("stage"))] += 1
            first = first or row.get("at")
            last = row.get("at")
            for key in ("sensor_to_bridge_ms", "heartbeat_to_bridge_ms", "trigger_to_queued_ms", "queue_to_write_ms"):
                if key in row:
                    series[(row.get("fast_path_event") or "-", row.get("stage"), key)].append(num(row[key]))
    return {"first_at": first, "last_at": last,
            "stage_counts": {f"{e}/{s}": n for (e, s), n in sorted(counts.items(), key=lambda kv: str(kv[0]))},
            "latency_ms": {f"{e}/{s}/{k}": stats(v) for (e, s, k), v in sorted(series.items(), key=lambda kv: str(kv[0]))}}


def markdown(result):
    lines = ["# Demo runtime log summary (generated, read-only aggregation)", ""]
    sp = result["safe_path"]
    lines += ["## Safe Path (`safe_path_log.csv`)", "",
              f"* rows: {sp['rows']}  ·  status counts: {sp['status_counts']}",
              f"* first / last: {sp['first_timestamp']} / {sp['last_timestamp']}",
              f"* fallback_used=True among ok rows: {sp['fallback_used_true_in_ok']}  ·  all_safe=True among ok rows: {sp['all_safe_true_in_ok']}", "",
              "| metric (status=ok rows) | n | mean | p50 | p95 | min | max |", "|---|---:|---:|---:|---:|---:|---:|"]
    for key in ("stt_sec", "translation_sec", "tts_wall_sec", "post_utterance_total_sec"):
        s = sp[key + "_status_ok"]
        lines.append(f"| {key} (s) | {s.get('n')} | {s.get('mean')} | {s.get('p50')} | {s.get('p95')} | {s.get('min')} | {s.get('max')} |")
    fp = result["fast_path"]
    lines += ["", "## Fast Path (`fast_path_timing.jsonl`)", "", f"* span: {fp['first_at']} → {fp['last_at']}", "",
              "| event / stage / metric | n | mean (ms) | p50 | p95 | min | max |", "|---|---:|---:|---:|---:|---:|---:|"]
    for key, s in fp["latency_ms"].items():
        lines.append(f"| {key} | {s.get('n')} | {s.get('mean')} | {s.get('p50')} | {s.get('p95')} | {s.get('min')} | {s.get('max')} |")
    lines += ["", "### Stage counts", ""] + [f"* {k}: {v}" for k, v in fp["stage_counts"].items()]
    lines += ["", "> The logs mix rehearsal / test events and live demo runs; they are *recorded* values, not a controlled benchmark.", ""]
    return "\n".join(lines)


def main(argv):
    if len(argv) < 3:
        print(__doc__)
        return 2
    result = {"safe_path": safe_path(argv[1]), "fast_path": fast_path(argv[2])}
    if len(argv) > 3:
        prefix = Path(argv[3])
        prefix.with_suffix(".json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        prefix.with_suffix(".md").write_text(markdown(result), encoding="utf-8")
    print(markdown(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
