"""Vision DANGER event_id -> existing excavator Fast Path (worker side, DISABLED BY DEFAULT).

Source: ``vision.final_risk`` of the Vision heartbeat (TCP 192.168.100.1 -> 192.168.100.2:8766),
republished by the final UI's heartbeat receiver in ``vision_status.json``::

    SAFE    {"state": "SAFE",   "event": null,     "event_id": null}
    DANGER  {"state": "DANGER", "event": "DANGER", "event_id": "danger-1", "episode_id": "episode-A"}
    held    same event_id          -> nothing (the same danger)
    again   {"state": "DANGER", ..., "event_id": "danger-2"}   -> a NEW danger

Rule: every NEW ``event_id`` seen while ``state == "DANGER"`` is broadcast exactly once with the
existing ``WORKER_IN_EQUIPMENT_ZONE`` Fast Path (pre-generated WAVs, no STT/NLLB/TTS).  Vision
decides when a danger is a new one; this bridge adds no hysteresis, no cooldown and no repeat.

Safety
* (boot_id, event_id) is remembered in a persisted file, so a worker restart or a UI restart
  never replays a danger that was already announced; a danger that is still active and was never
  announced IS announced (the person is in the zone now);
* the carrying heartbeat must be NORMAL and fresh by this machine's clock; COMM_LOST,
  DEVICE_FAULT (camera / inference not trustworthy), ERROR and STOPPED never fire;
* older heartbeats (lower ``heartbeat_seq`` within one boot) are ignored;
* a refused broadcast is retried a bounded number of times, never repeated after it went out;
* ``hazard_latched`` is not a trigger; nothing is ever sent to Vision or to the ESP32-C3.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from src.events.fast_path_journal import (
    building_zones_from_label,
    get_journal,
    iso_from_epoch,
    journal_context,
    trigger_building_zones,
)
from src.audio.broadcast_mode import BUILDING, load_mode
from src.runtime_paths import OUTPUT_ROOT, workspace_path
from src.watchdog.vision_heartbeat import DEFAULT_STATUS_PATH

PREFIX = "[SAY:FE VISION DANGER]"
FAST_PATH_EVENT = "WORKER_IN_EQUIPMENT_ZONE"

POLL_SECONDS = 0.05                  # one os.stat per tick; the file is only parsed when it changed
RETRY_SECONDS = 0.5
MAX_ATTEMPTS = 5                     # about 2 s of refused broadcasts, then a final FAILED
SEEN_RETENTION_SEC = 24 * 3600.0
SEEN_MAX_ENTRIES = 1000
DEFAULT_SEEN_PATH = OUTPUT_ROOT / "final_ui" / "vision_danger_seen.json"


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def parse_epoch(value: object) -> float | None:
    from datetime import datetime
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    return parsed.timestamp()


def _write_json_atomic(path: Path, payload: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


class VisionDangerEventBridge:
    def __init__(
        self,
        status_path: Path | str,
        trigger: Callable[[str], object],
        *,
        seen_path: Path | str | None = None,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.status_path = Path(status_path)
        self.trigger = trigger
        self.seen_path = Path(seen_path) if seen_path is not None else None
        self._wall = wall
        self._seen: dict[str, float] = {}
        self._attempts: dict[str, int] = {}
        self._retry_after: dict[str, float] = {}
        self._last_seq: dict[str, int] = {}
        self._last_mtime: int | None = None
        self._last_gate: str | None = None
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._load_seen()

    # ------------------------------------------------------------ persistence
    def _load_seen(self) -> None:
        if self.seen_path is None:
            return
        try:
            data = json.loads(self.seen_path.read_text(encoding="utf-8"))
            entries = data.get("seen", {}) if isinstance(data, dict) else {}
            now = self._wall()
            self._seen = {
                str(key): float(stamp) for key, stamp in entries.items()
                if _number(stamp) is not None and now - float(stamp) <= SEEN_RETENTION_SEC
            }
        except (OSError, ValueError, AttributeError):
            self._seen = {}

    def _remember(self, key: str, now: float) -> None:
        self._seen[key] = now
        if len(self._seen) > SEEN_MAX_ENTRIES:
            for old in sorted(self._seen, key=self._seen.get)[: len(self._seen) - SEEN_MAX_ENTRIES]:
                del self._seen[old]
        for old in [k for k, stamp in self._seen.items() if now - stamp > SEEN_RETENTION_SEC]:
            del self._seen[old]
        if self.seen_path is not None:
            try:
                _write_json_atomic(self.seen_path, {"version": 1, "seen": self._seen})
            except OSError as error:
                print(f"{PREFIX} seen-set not persisted ({error})", flush=True)

    # ---------------------------------------------------------------- gating
    def _gate(self, data: Any, now: float) -> tuple[str, str | None]:
        """Return (reason, boot_id); reason == 'ok' when the heartbeat may be trusted."""
        if not isinstance(data, dict):
            return "invalid_payload", None
        if data.get("watchdog_status") != "NORMAL":
            return f"heartbeat_state_{data.get('watchdog_status')}", None
        boot_id = data.get("boot_id")
        if not isinstance(boot_id, str) or not boot_id:
            return "no_boot_id", None
        limit, age = _number(data.get("heartbeat_timeout_sec")), _number(data.get("heartbeat_age_sec"))
        if limit is None or limit <= 0 or age is None or age < 0:
            return "no_heartbeat_age", None
        published = parse_epoch(data.get("published_at"))
        if published is None:
            return "no_published_at", None
        publish_age = max(0.0, now - published)
        if publish_age > limit or age + publish_age > limit:
            return "heartbeat_stale", None
        return "ok", boot_id

    # ------------------------------------------------------------- evaluation
    def evaluate(self, data: Any) -> str:
        """Process one status snapshot; returns what happened (for logs and tests)."""
        now = self._wall()
        with self._lock:
            reason, boot_id = self._gate(data, now)
            if reason != "ok":
                return reason
            seq = data.get("heartbeat_seq")
            if isinstance(seq, int) and not isinstance(seq, bool):
                if seq < self._last_seq.get(boot_id, -1):
                    return "older_heartbeat"
                self._last_seq[boot_id] = seq
            risk = data.get("final_risk")
            if not isinstance(risk, dict):
                return "no_final_risk"
            state = str(risk.get("state") or "").strip().upper()
            site = str(risk.get("site_state") or "").strip().upper()
            event_id = risk.get("event_id")
            if state != "DANGER" or (site and site != "DANGER"):
                self._drop_retry_state(boot_id)
                return "not_danger"
            if isinstance(event_id, bool) or not isinstance(event_id, str) or not event_id.strip():
                return "danger_without_event_id"
            key = f"{boot_id}|{event_id.strip()}"
            if key in self._seen:
                return "duplicate"
            return self._announce(key, boot_id, event_id.strip(), risk, now)

    def _drop_retry_state(self, boot_id: str) -> None:
        """The danger ended while a broadcast was still being retried: close the history line."""
        for key in [k for k in self._attempts if k.startswith(f"{boot_id}|")]:
            self._give_up(key, key.split("|", 1)[1], self._wall(), "위험 해제 전에 방송 요청이 처리되지 않음")

    def _details(self, event_id: str, risk: Mapping[str, Any]) -> dict[str, Any]:
        raw_zone = risk.get("zone")
        zone = raw_zone.strip().upper() if isinstance(raw_zone, str) else None
        details = {
            "kind": "EXCAVATOR",
            "vision_event": "final_risk DANGER",
            "vision_event_id": event_id[:64],
            "detected_at": iso_from_epoch(self._wall()),
            "origin": "Vision 하트비트 final_risk (event_id 갱신)",
        }
        if zone in ("A", "B"):
            details["zone"] = zone
        elif raw_zone is not None and len(building_zones_from_label(raw_zone)) != 2:
            details["route_note"] = f"final_risk.zone 불명확({raw_zone!r}) → 3개 국어 전체 경고"
        return details

    def _announce(self, key: str, boot_id: str, event_id: str, risk: Mapping[str, Any], now: float) -> str:
        if now < self._retry_after.get(key, 0.0):
            return "retry_wait"
        attempt = self._attempts.get(key, 0) + 1
        journal = get_journal()
        journal_id = f"vision-event:{boot_id}:{event_id}"
        details = self._details(event_id, risk)
        if journal is not None:
            journal.record(journal_id, "DETECTED", fast_path_event=FAST_PATH_EVENT, **details)
        context = dict(details)
        if attempt >= 2:
            context["attempt"] = attempt
        try:
            with journal_context(journal_id=journal_id, **context):
                mode, persisted = load_mode()
                zone = details.get("zone")
                building = persisted and mode.mode == BUILDING
                if building:
                    # "A/B" (both zones in danger) is two independent broadcasts; anything
                    # unclear yields no zone and therefore no broadcast.
                    result, ok = trigger_building_zones(
                        self.trigger, FAST_PATH_EVENT, building_zones_from_label(risk.get("zone")))
                else:
                    result = self.trigger(FAST_PATH_EVENT)
            if not building:
                ok = isinstance(result, dict) and "event" in result
        except Exception as error:                   # missing WAV, full queue, ...
            result, ok = error, False
        if not ok:
            self._attempts[key] = attempt
            print(f"{PREFIX} event_id={event_id} -> {FAST_PATH_EVENT} FAILED "
                  f"(attempt {attempt}/{MAX_ATTEMPTS}): {result}", flush=True)
            if attempt >= MAX_ATTEMPTS:
                self._give_up(key, event_id, now, f"방송 요청 {MAX_ATTEMPTS}회 모두 실패: {result}", journal_id, details)
                return "trigger_failed_final"
            self._retry_after[key] = now + RETRY_SECONDS
            return "trigger_failed_retry"
        self._remember(key, now)
        self._attempts.pop(key, None)
        self._retry_after.pop(key, None)
        print(f"{PREFIX} NEW event_id={event_id} episode={risk.get('episode_id')} -> {FAST_PATH_EVENT}"
              f"{' (already being delivered)' if result.get('deduplicated') else ''}", flush=True)
        return "triggered"

    def _give_up(self, key: str, event_id: str, now: float, reason: str,
                 journal_id: str | None = None, details: dict | None = None) -> None:
        attempts = self._attempts.pop(key, 0)
        self._retry_after.pop(key, None)
        self._remember(key, now)
        journal = get_journal()
        if journal is not None:
            boot_id = key.split("|", 1)[0]
            journal.record(journal_id or f"vision-event:{boot_id}:{event_id}", "FAILED",
                           final=True, attempts=attempts, error=reason, fast_path_event=FAST_PATH_EVENT,
                           **(details or self._details(event_id, {})))

    # ----------------------------------------------------------------- thread
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                mtime = self.status_path.stat().st_mtime_ns
            except OSError:
                mtime = None
            if mtime is not None and (mtime != self._last_mtime or self._retry_after):
                self._last_mtime = mtime
                try:
                    data = json.loads(self.status_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    data = None
                if data is not None:
                    outcome = self.evaluate(data)
                    if outcome != self._last_gate:
                        self._last_gate = outcome
                        if outcome not in ("not_danger", "duplicate", "triggered", "retry_wait"):
                            print(f"{PREFIX} {outcome}", flush=True)
            self._stop.wait(POLL_SECONDS)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="sayfe-vision-danger-event", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def vision_danger_event_enabled() -> bool:
    return _truthy(os.environ.get("SAYFE_VISION_DANGER_EVENT_FASTPATH"))


def start_vision_danger_event_fast_path(
    trigger: Callable[[str], object],
) -> VisionDangerEventBridge | None:
    """Start the bridge only when explicitly enabled (default: off, no behaviour change)."""
    if not vision_danger_event_enabled():
        print(f"{PREFIX} disabled (default); set SAYFE_VISION_DANGER_EVENT_FASTPATH=1 to broadcast "
              f"{FAST_PATH_EVENT} for every new Vision DANGER event_id", flush=True)
        return None
    status_path = workspace_path(
        os.environ.get("SAYFE_VISION_STATUS_JSON", "").strip() or DEFAULT_STATUS_PATH)
    seen_path = workspace_path(
        os.environ.get("SAYFE_VISION_DANGER_SEEN_JSON", "").strip() or DEFAULT_SEEN_PATH)
    bridge = VisionDangerEventBridge(status_path, trigger, seen_path=seen_path)
    bridge.start()
    print(f"{PREFIX} ENABLED: watching {status_path} for vision.final_risk (every {POLL_SECONDS}s stat); "
          f"one broadcast per new DANGER event_id; seen-set {seen_path}", flush=True)
    return bridge
