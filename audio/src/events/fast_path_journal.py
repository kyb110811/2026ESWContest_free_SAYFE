"""Fast Path journal for the final UI (events.jsonl compatible).

The worker (the process that owns Fast Path / Auracast) appends one JSON line per stage of
an emergency announcement; the UI process folds the lines that share a ``journal_id`` into a
single history row and derives the "FAST PATH ACTIVE" indicator from them.

Stages are deliberately separate and none of them claims a successful broadcast::

    DETECTED       the detector (Vision) reported the event
    REQUESTED      a broadcast was requested from Fast Path
    QUEUED         PCM was queued for ZH/VI and the KO request was written to the IPC pipe
    DEDUPLICATED   the same warning was already being delivered; request ignored
    OUTPUT_DRAINED the ZH/VI output queues ran empty (PCM handed to the output device);
                   NOT a receiver acknowledgement, KO is not observable from the worker
    DRAIN_TIMEOUT  the ZH/VI queues did not drain in the expected time
    FAILED         the request or the queueing failed
    SUPPRESSED     the event was recorded but automatic broadcast is disabled

Lines carry the keys the existing UI already reads (``timestamp``, ``level``, ``source``,
``message``, ``detail``, ``duration``) plus structured fields.  Writing never raises.
"""

from __future__ import annotations

import contextvars
import json
import os
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from src.runtime_paths import OUTPUT_ROOT, workspace_path

PREFIX = "[SAY:FE JOURNAL]"
DEFAULT_PATH = OUTPUT_ROOT / "final_ui" / "events.jsonl"

STAGE_LABELS = {
    "DETECTED": "감지",
    "REQUESTED": "방송 요청 접수",
    "QUEUED": "큐 등록",
    "DEDUPLICATED": "이미 전달 중 · 중복 요청 무시",
    "OUTPUT_DRAINED": "ZH/VI 출력 큐 소진",
    "DRAIN_TIMEOUT": "ZH/VI 출력 큐 소진 미확인",
    "FAILED": "실패",
    "SUPPRESSED": "자동방송 비활성 · 기록만",
}
KIND_LABELS = {
    "EXPLOSION": "폭발음 의심",
    "SIREN": "현장 경보음",
    "EXCAVATOR": "굴착기 위험구역 진입",
    "GAS": "가스 위험",
    "FALL": "추락 위험구역 진입",
}
FAST_PATH_KIND = {
    "EXPLOSION_SUSPECTED": "EXPLOSION",
    "SITE_SIREN_DETECTED": "SIREN",
    "WORKER_IN_EQUIPMENT_ZONE": "EXCAVATOR",
    "GAS_DANGER": "GAS",
    "FALL_HAZARD_ZONE_ENTRY": "FALL",
}
DEFAULT_ORIGIN = {
    "GAS_DANGER": "가스 센서(ESP32 BLE)",
    "WORKER_IN_EQUIPMENT_ZONE": "굴착기 이벤트(RFCOMM·직접 호출)",
    "EXPLOSION_SUSPECTED": "직접 호출",
    "SITE_SIREN_DETECTED": "직접 호출",
}
ZONE_OF_CAMERA = {"CAM1": "A", "CAM2": "A", "CAM3": "B"}
BAD_STAGES = {"FAILED", "DRAIN_TIMEOUT"}
RECENT_SEC = 120.0          # how long the latest event stays in the overview text


def iso_from_epoch(epoch: float) -> str:
    return datetime.fromtimestamp(epoch).astimezone().isoformat(timespec="milliseconds")


def epoch_from_iso(value: object) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.astimezone()
    return parsed.timestamp()


def clock_text(value: object) -> str:
    epoch = epoch_from_iso(value)
    return "" if epoch is None else datetime.fromtimestamp(epoch).strftime("%H:%M:%S")


def zone_of_cameras(camera_ids: Sequence[str]) -> str:
    zones = sorted({ZONE_OF_CAMERA[c] for c in camera_ids if c in ZONE_OF_CAMERA})
    return "/".join(zones)


def building_zones_of_cameras(camera_ids: Sequence[str]) -> list[str]:
    """Strict building-mode zones for a camera list: ``["A"]``, ``["B"]`` or ``["A", "B"]``.

    Any unknown / non-string camera id (or an empty list) returns ``[]`` so that an unclear
    input is never assigned to a building.
    """
    ids = [c.strip().upper() if isinstance(c, str) else None for c in camera_ids]
    if not ids or any(c not in ZONE_OF_CAMERA for c in ids):
        return []
    return sorted({ZONE_OF_CAMERA[c] for c in ids})


def building_zones_from_label(zone: object) -> list[str]:
    """Strict zones from a label such as ``"A"``, ``"B"`` or ``"A/B"``; anything else -> ``[]``."""
    if not isinstance(zone, str):
        return []
    parts = [part.strip().upper() for part in zone.split("/")]
    if parts and all(part in ("A", "B") for part in parts) and len(set(parts)) == len(parts):
        return sorted(parts)
    return []


def new_journal_id(prefix: str) -> str:
    return f"{prefix}:{int(time.time() * 1000)}:{os.getpid()}"


# ---------------------------------------------------------------- context
_CONTEXT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    "fast_path_journal_context", default=None)


@contextmanager
def journal_context(**fields: Any):
    """Attach detector details to the Fast Path call made inside the ``with`` block."""
    token = _CONTEXT.set(dict(fields))
    try:
        yield
    finally:
        _CONTEXT.reset(token)


def current_context() -> dict[str, Any]:
    return dict(_CONTEXT.get() or {})


def trigger_building_zones(trigger, event: str, zones: Sequence[str]) -> tuple[dict[str, Any], bool]:
    """Fire one Fast Path call per building zone, each with its own journal line.

    A failed zone never prevents the other one.  ``ok`` is True only if every zone was
    accepted without a failed output (a de-duplicated zone counts as delivered).  Calling again
    after a partial failure is safe: the core skips outputs that were already delivered.
    """
    if not zones:
        return {"status": "invalid_zone", "error": "building mode: unclear or unknown zone"}, False
    base = current_context()
    base_id = base.get("journal_id")
    results: dict[str, Any] = {}
    ok = True
    for zone in zones:
        fields = {**base, "zone": zone}
        if base_id:
            fields["journal_id"] = f"{base_id}:{zone}"
        try:
            with journal_context(**fields):
                result = trigger(event, zone=zone)
        except Exception as error:               # missing WAV, full queue, ...
            result = error
        results[zone] = result
        if not (isinstance(result, dict) and "event" in result and not result.get("failed")):
            ok = False
    return {
        "event": event, "zones": results,
        "deduplicated": all(isinstance(r, dict) and r.get("deduplicated") for r in results.values()),
    }, ok


# ---------------------------------------------------------------- text
def _zone_phrase(zone: object) -> str:
    """'A구역' / 'B구역'; the global-emergency scope 'ALL' is shown as the whole site, never as 'ALL구역'."""
    return "전체 현장" if str(zone).strip().upper() == "ALL" else f"{zone}구역"


def _kind_label(row: Mapping[str, Any]) -> str:
    return KIND_LABELS.get(str(row.get("kind") or ""), str(row.get("kind") or "Fast Path"))


def stage_text(row: Mapping[str, Any]) -> str:
    stage = str(row.get("stage") or "")
    label = STAGE_LABELS.get(stage, stage)
    attempt = row.get("attempt")
    if stage == "FAILED" and row.get("final"):
        return f"최종 실패(총 {row.get('attempts', '-')}회 시도): {row.get('error') or '원인 미상'}"
    if isinstance(attempt, int) and not isinstance(attempt, bool) and attempt >= 2 \
            and stage in ("REQUESTED", "QUEUED", "FAILED", "DEDUPLICATED"):
        label = f"재시도 {attempt}회차 · {label}"
    if stage == "DETECTED":
        parts = [f"Vision {row['vision_event']} 수신" if row.get("vision_event") else label]
        if isinstance(row.get("repeat"), int) and row["repeat"] >= 1:
            parts = ["위험 지속 중"]
        if isinstance(row.get("score"), (int, float)) and not isinstance(row.get("score"), bool):
            parts.append(f"score {row['score']:.3f}")
        return " ".join(parts)
    if stage == "QUEUED" and isinstance(row.get("routes"), list) and row.get("routes"):
        # Zone-routed explosion: list only the languages that were really requested.
        routes = row["routes"]
        parts = []
        if "ko" in routes:
            ko = row.get("ko_requested")
            parts.append("KO 요청됨" if ko is True else "KO 요청 실패" if ko is False else "KO 미확인")
        for language in ("zh", "vi"):
            if language in routes:
                parts.append(f"{language.upper()} {row.get(f'{language}_chunks', '-')}청크")
        until = clock_text(iso_from_epoch(row["active_until"])) if isinstance(row.get("active_until"), (int, float)) else ""
        text = f"{label}(요청: {' · '.join(parts)})"
        if routes == ["ko"]:
            text += " · KO 큐 소진은 이 프로세스에서 확인 불가"
        return text + (f" · 예상 종료 {until}" if until else "")
    if stage == "QUEUED":
        ko = row.get("ko_requested")
        ko_text = "KO 요청됨" if ko is True else "KO 요청 실패" if ko is False else "KO 미확인"
        counts = f"ZH {row.get('zh_chunks', '-')}·VI {row.get('vi_chunks', '-')} 청크"
        until = clock_text(iso_from_epoch(row["active_until"])) if isinstance(row.get("active_until"), (int, float)) else ""
        note = f" · {row['route_note']}" if row.get("route_note") else ""
        return f"{label}({counts}, {ko_text}){f' · 예상 종료 {until}' if until else ''}{note}"
    if stage == "FAILED":
        return f"{label}: {row.get('error') or '원인 미상'}"
    if stage == "OUTPUT_DRAINED":
        seconds = row.get("drained_after_sec")
        took = f" {seconds:.1f}s" if isinstance(seconds, (int, float)) else ""
        return f"{label}{took} · 수신기 청취 미확인 · KO 큐는 이 프로세스에서 확인 불가"
    return label


def summarize(records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Fold all lines of one ``journal_id`` into one UI history row (chronological)."""
    first, last = records[0], records[-1]
    head = {k: v for r in records for k, v in r.items() if k in
            ("kind", "zone", "camera_id", "vision_event", "vision_event_id", "detected_at", "origin", "repeat")
            and v not in (None, "")}
    where = []
    if head.get("zone"):
        where.append(_zone_phrase(head['zone']))
    if head.get("camera_id"):
        where.append(str(head["camera_id"]))
    message = _kind_label(head)
    if where:
        message += " · " + " ".join(where)
    detected = clock_text(head.get("detected_at")) or clock_text(first.get("timestamp"))
    stages: list[str] = []
    for record in records:
        text = stage_text(record)
        if not stages or stages[-1] != text:
            stages.append(text)
    origin = f" [{head['origin']}]" if head.get("origin") else ""
    detail = f"감지 {detected} · " + " → ".join(stages) + origin
    bad = any(r.get("stage") in BAD_STAGES for r in records)
    level = "CRITICAL" if bad else str(last.get("level") or "INFO")
    drained = next((r.get("drained_after_sec") for r in reversed(records) if r.get("stage") == "OUTPUT_DRAINED"), None)
    return {
        "timestamp": first.get("timestamp") or "",
        "level": level,
        "source": "Fast Path",
        "message": message,
        "detail": detail,
        "duration": f"{drained:.1f}s" if isinstance(drained, (int, float)) else "",
    }


def group_by_journal(rows: Sequence[Mapping[str, Any]]) -> dict[str, list[Mapping[str, Any]]]:
    groups: dict[str, list[Mapping[str, Any]]] = {}
    for row in rows:
        jid = row.get("journal_id")
        if isinstance(jid, str) and jid:
            groups.setdefault(jid, []).append(row)
    return groups


def fast_path_view(rows: Sequence[Mapping[str, Any]], now: float, running: bool = True) -> dict[str, Any]:
    """UI view: is a Fast Path warning active, and what was the latest event."""
    active_until = 0.0
    active_kinds: list[str] = []
    latest: tuple[float, dict[str, Any], Sequence[Mapping[str, Any]]] | None = None
    for records in group_by_journal(rows).values():
        summary = summarize(records)
        stamp = max((epoch_from_iso(r.get("timestamp")) or 0.0) for r in records)
        if latest is None or stamp > latest[0]:
            latest = (stamp, summary, records)
        final_failed = records[-1].get("stage") in BAD_STAGES and not any(
            r.get("stage") in ("QUEUED", "DEDUPLICATED") for r in records)
        until = max((r["active_until"] for r in records
                     if isinstance(r.get("active_until"), (int, float)) and r.get("stage") in ("QUEUED", "DEDUPLICATED")),
                    default=0.0)
        if running and not final_failed and until > now:
            active_until = max(active_until, until)
            kind = KIND_LABELS.get(str(next((r.get("kind") for r in records if r.get("kind")), "")), "")
            if kind and kind not in active_kinds:
                active_kinds.append(kind)
    text = ""
    if latest is not None and (active_until > now or now - latest[0] <= RECENT_SEC):
        records = latest[2]
        head = {k: v for r in records for k, v in r.items() if k in ("kind", "zone", "camera_id", "detected_at") and v}
        zone = f" {_zone_phrase(head['zone'])}" if head.get("zone") else ""
        text = (f"{_kind_label(head)}{zone} · {clock_text(head.get('detected_at')) or clock_text(records[0].get('timestamp'))}"
                f" · {stage_text(records[-1]).split('(')[0].split(' ·')[0]}")
    return {
        "active": active_until > now,
        "active_until": active_until or None,
        "active_kinds": active_kinds,
        "latest_text": text,
        "latest": latest[1] if latest else None,
        "note": "큐 등록·출력 큐 소진은 수신기 재생 확인(ACK)이 아님",
    }


# ---------------------------------------------------------------- writer
class FastPathJournal:
    def __init__(self, path: Path | str, *, wall=time.time) -> None:
        self.path = Path(path)
        self._wall = wall
        self._lock = threading.Lock()
        self._written: set[tuple] = set()

    def record(self, journal_id: str, stage: str, **fields: Any) -> bool:
        """Append one stage line.  Idempotent per (journal_id, stage); never raises."""
        try:
            if not journal_id or stage not in STAGE_LABELS:
                return False
            # one line per stage; a retry (``attempt`` >= 2) or the final failure gets its own line
            key = (journal_id, stage, fields.get("attempt"), bool(fields.get("final")))
            with self._lock:
                if key in self._written:
                    return False
                self._written.add(key)
            clean = {k: v for k, v in fields.items() if v is not None}
            kind = clean.get("kind") or FAST_PATH_KIND.get(str(clean.get("fast_path_event") or ""), "")
            if kind:
                clean["kind"] = kind
            if not clean.get("origin") and clean.get("fast_path_event") in DEFAULT_ORIGIN:
                clean["origin"] = DEFAULT_ORIGIN[clean["fast_path_event"]]
            row = {"timestamp": iso_from_epoch(self._wall()), "journal_id": journal_id, "stage": stage,
                   "stage_label": STAGE_LABELS[stage], **clean}
            row["level"] = "CRITICAL" if stage in BAD_STAGES or stage in ("DETECTED", "REQUESTED", "QUEUED") else "INFO"
            folded = summarize([row])
            row.update({k: folded[k] for k in ("source", "message", "detail", "duration")})
            data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            descriptor = os.open(str(self.path), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
            try:
                os.write(descriptor, data)
            finally:
                os.close(descriptor)
            return True
        except Exception as error:                      # the journal must never break a warning
            print(f"{PREFIX} not written ({type(error).__name__}: {error})", flush=True)
            return False


_JOURNAL: FastPathJournal | None = None


def configure(journal: FastPathJournal | None) -> None:
    global _JOURNAL
    _JOURNAL = journal


def get_journal() -> FastPathJournal | None:
    return _JOURNAL


def default_journal() -> FastPathJournal | None:
    """Journal for the worker: on by default, ``SAYFE_FAST_PATH_JOURNAL=0`` turns it off."""
    if os.environ.get("SAYFE_FAST_PATH_JOURNAL", "1").strip().lower() in {"0", "false", "no", "off"}:
        print(f"{PREFIX} disabled by SAYFE_FAST_PATH_JOURNAL", flush=True)
        return None
    path = workspace_path(os.environ.get("SAYFE_UI_EVENTS_JSONL", "").strip() or DEFAULT_PATH)
    print(f"{PREFIX} writing Fast Path history to {path}", flush=True)
    return FastPathJournal(path)
