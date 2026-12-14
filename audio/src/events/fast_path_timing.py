"""Append-only latency log for emergency (Fast Path) warnings.

One JSON line per stage in ``output/final_ui/fast_path_timing.jsonl`` (separate from the UI's
``events.jsonl`` so the UI history is untouched).  Stages, in order:

    RECEIVED            the event reached this machine's bridge (sensor / Vision timestamps included)
    TRIGGER_START       Fast Path trigger entered
    QUEUED              PCM queued for ZH/VI and the KO request written to the IPC pipe
    FOREIGN_FIRST_WRITE first ZH/VI PCM after the request was written to the nRF USB-audio aplay
    KO_FIRST_WRITE      first emergency KO PCM was written to the BTD700 aplay (mic-controller process)
    OUTPUT_DRAINED      (journal only) ZH/VI queue ran empty

``*_FIRST_WRITE`` means "software handed PCM to the ALSA/USB device".  It is NOT the moment a
receiver plays sound: LE-Audio encoding, the radio and the receiver's own buffer add more.  The
receiver-side time has to be measured by a person (stopwatch / recording) and is never inferred.

Writing never raises and never blocks a warning (single ``O_APPEND`` write per line, safe across
the worker and the mic-controller process).
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from src.runtime_paths import OUTPUT_ROOT, workspace_path

DEFAULT_PATH = OUTPUT_ROOT / "final_ui" / "fast_path_timing.jsonl"
_OFF = {"0", "false", "no", "off"}


def enabled() -> bool:
    return os.environ.get("SAYFE_FAST_PATH_TIMING", "1").strip().lower() not in _OFF


def timing_path() -> Path:
    configured = os.environ.get("SAYFE_FAST_PATH_TIMING_JSONL", "").strip()
    return workspace_path(configured) if configured else DEFAULT_PATH


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="milliseconds")


def record(journal_id: str | None, stage: str, **fields: Any) -> bool:
    """Append one timing line; returns False (never raises) when it could not be written."""
    if not enabled():
        return False
    try:
        now = time.time()
        row: dict[str, Any] = {"ts": round(now, 4), "at": iso(now), "pid": os.getpid(),
                               "journal_id": journal_id or "", "stage": stage}
        row.update({k: v for k, v in fields.items() if v is not None})
        data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
        path = timing_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(str(path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(descriptor, data)
        finally:
            os.close(descriptor)
        return True
    except Exception as error:  # noqa: BLE001 - timing must never break a warning
        print(f"[FAST PATH TIMING] not written ({type(error).__name__}: {error})", flush=True)
        return False
