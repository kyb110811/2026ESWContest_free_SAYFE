"""Vision explosion / siren events -> existing Fast Path (worker side, DISABLED BY DEFAULT).

Transport (unchanged): Vision Jetson 192.168.100.1 -> TCP 192.168.100.2:8766, UTF-8 JSON
Lines ``VISION_HEARTBEAT`` about every second, no ACK.  The existing receiver
(``vision_heartbeat.py``, UI process) keeps the last heartbeat and republishes
``vision.audio_events`` in ``vision_status.json``.  This bridge runs in the worker
(the process that owns Fast Path / Auracast), reads that JSON and calls the supplied
trigger.  It opens no socket and never writes the status file.

Rules
* classification uses the ``event`` field only (A_/B_ EXPLOSION / SIREN); ``label`` is ignored;
* ``vision.final_risk``, ``vision.status == "DANGER"`` and ``audio_explosions`` are never read;
* an event is processed once per ``(boot_id, event_id)``; the seen set is persisted so a
  worker restart does not re-broadcast the up-to-60-second repetitions;
* the event must carry a parseable ``occurred_at`` that is not older than the max age
  relative to the SAME heartbeat's ``sent_at`` (both Vision clock, so no cross-Jetson clock
  dependence) and the heartbeat itself must be fresh by this machine's clock;
* COMM_LOST / ERROR / STOPPED / waiting states never fire;
* sirens additionally need ``SAYFE_AUDIO_SIREN_FASTPATH=1``: there is no operational check
  yet that separates a site alarm from an ambulance.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.events import fast_path_timing
from src.events.fast_path_journal import ZONE_OF_CAMERA, get_journal, iso_from_epoch, journal_context
from src.audio.broadcast_mode import BUILDING, load_mode
from src.runtime_paths import OUTPUT_ROOT, workspace_path
from src.watchdog.vision_heartbeat import DEFAULT_STATUS_PATH

PREFIX = "[SAY:FE AUDIO EVENT]"

EXPLOSION_FAST_PATH_EVENT = "EXPLOSION_SUSPECTED"
SIREN_FAST_PATH_EVENT = "SITE_SIREN_DETECTED"
EVENT_TO_FAST_PATH = {
    "A_EXPLOSION": EXPLOSION_FAST_PATH_EVENT,
    "B_EXPLOSION": EXPLOSION_FAST_PATH_EVENT,
    "A_SIREN": SIREN_FAST_PATH_EVENT,
    "B_SIREN": SIREN_FAST_PATH_EVENT,
}

# Camera/inference faults do not prove the audio detector is unavailable; every other
# state (waiting, COMM_LOST, ERROR, STOPPED) means the heartbeat cannot be trusted.
ALLOWED_WATCHDOG_STATES = frozenset({"NORMAL", "DEVICE_FAULT"})

POLL_SECONDS = 0.25
RETRY_SECONDS = 1.0
SEEN_RETENTION_SEC = 300.0          # 5x the longest (60 s) repetition window
DEFAULT_MAX_EVENT_AGE_SEC = 10.0    # relative to the carrying heartbeat's sent_at
DEFAULT_CLOCK_SKEW_SEC = 5.0        # tolerated "future" occurred_at (Vision clock)
DEFAULT_SEEN_PATH = OUTPUT_ROOT / "final_ui" / "audio_event_seen.json"
# Zone-routed explosion only: a refused channel request (e.g. BTD 700 IPC down) is retried a
# bounded number of times; an unknown outcome is never retried (no duplicate broadcast).
MAX_ZONE_ATTEMPTS = 3
ZONE_RETRY_SECONDS = 0.5


ZONE_ROUTING_ENV = "SAYFE_EXPLOSION_ZONE_ROUTING"      # same switch as src.safety.fast_path


def zone_routing_enabled() -> bool:
    return (os.environ.get(ZONE_ROUTING_ENV) or "0").strip().lower() in {"1", "true", "yes", "on"}


def building_mode_enabled() -> bool:
    config, persisted = load_mode()
    return persisted and config.mode == BUILDING


def resolve_explosion_zone(
    item: Mapping[str, Any], name: str, *, strict_camera_mapping: bool = False,
) -> tuple[str | None, str | None]:
    """Zone for an explosion from event name, ``zone`` and ``camera_id`` -> (zone, note).

    The Vision heartbeat's explicit ``zone`` is authoritative and must agree
    with the A_/B_ event prefix.  ``camera_id`` is only a legacy fallback when
    ``zone`` is absent: camera numbering can differ between Vision deployments
    (for example the current contract can send CAM2 with zone B).

    Anything unclear or contradictory returns ``(None, note)``: the caller then
    keeps the three-language warning (never silence).
    """
    event_zone = name[:1]
    zone = item.get("zone")
    if zone is not None and not (isinstance(zone, str) and not zone.strip()):
        value = zone.strip().upper() if isinstance(zone, str) else None
        if value not in ("A", "B"):
            return None, f"zone 값 불명확({zone!r}) → 3개 국어 전체 경고"
        if value != event_zone:
            return None, (
                f"구역 불일치(이벤트명 {event_zone}, zone {value}) "
                "→ 3개 국어 전체 경고"
            )
        if strict_camera_mapping:
            camera = item.get("camera_id")
            if camera is not None and not (isinstance(camera, str) and not camera.strip()):
                camera_zone = ZONE_OF_CAMERA.get(camera.strip().upper()) if isinstance(camera, str) else None
                if camera_zone is None or camera_zone != value:
                    return None, f"구역 불일치(zone={value}, camera_id={camera!r}) → building route 차단"
        return value, None

    camera = item.get("camera_id")
    if camera is not None and not (isinstance(camera, str) and not camera.strip()):
        value = ZONE_OF_CAMERA.get(camera.strip().upper()) if isinstance(camera, str) else None
        if value is None:
            return None, f"camera_id 불명확({camera!r}) → 3개 국어 전체 경고"
        if value != event_zone:
            return None, (
                f"구역 불일치(이벤트명 {event_zone}, camera_id {value}) "
                "→ 3개 국어 전체 경고"
            )
        if strict_camera_mapping and value is None:
            return None, f"camera_id 불명확({camera!r}) → building route 차단"
    return event_zone, None


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def parse_time(value: object, assume_tzinfo=None) -> float | None:
    """Epoch seconds from ISO-8601 text or an epoch number (seconds or milliseconds)."""
    number = _number(value)
    if number is not None:
        if number <= 0:
            return None
        return number / 1000.0 if number >= 1e11 else number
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
        if assume_tzinfo is None:
            return None            # a clock reading without a zone cannot be trusted
        parsed = parsed.replace(tzinfo=assume_tzinfo)
    return parsed.timestamp()


def _write_json_atomic(path: Path, payload: Mapping[str, object]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


class AudioEventFastPathBridge:
    def __init__(
        self,
        status_path: Path | str,
        trigger: Callable[[str], object],
        *,
        siren_enabled: bool = False,
        seen_path: Path | str | None = None,
        max_event_age_sec: float = DEFAULT_MAX_EVENT_AGE_SEC,
        clock_skew_sec: float = DEFAULT_CLOCK_SKEW_SEC,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.status_path = Path(status_path)
        self.trigger = trigger
        self.siren_enabled = siren_enabled
        self.seen_path = Path(seen_path) if seen_path is not None else None
        self.max_event_age_sec = max_event_age_sec
        self.clock_skew_sec = clock_skew_sec
        self._wall = wall
        self._seen: dict[str, float] = {}
        self._retry_after: dict[str, float] = {}
        self._attempts: dict[str, int] = {}           # zone-routed channel failures per event
        self._queued_langs: dict[str, set[str]] = {}  # languages already handed over (never resent)
        self._last_snapshot_key: tuple[object, object] | None = None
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

    def _persist_seen(self) -> None:
        if self.seen_path is None:
            return
        try:
            _write_json_atomic(self.seen_path, {"version": 1, "seen": self._seen})
        except OSError as error:
            print(f"{PREFIX} seen-set not persisted ({error})", flush=True)

    def _prune_seen(self, now: float) -> None:
        for key in [k for k, stamp in self._seen.items() if now - stamp > SEEN_RETENTION_SEC]:
            del self._seen[key]
        for key in [k for k, due in self._retry_after.items() if now - due > SEEN_RETENTION_SEC]:
            del self._retry_after[key]

    # ---------------------------------------------------------------- gating
    def _heartbeat_gate(self, data: Any, now: float) -> tuple[str, float | None, str | None]:
        """Return (reason, sent_at_epoch, boot_id); reason == 'ok' when usable."""
        if not isinstance(data, dict):
            return "invalid_payload", None, None
        if data.get("watchdog_status") not in ALLOWED_WATCHDOG_STATES:
            return f"heartbeat_state_{data.get('watchdog_status')}", None, None
        boot_id = data.get("boot_id")
        if not isinstance(boot_id, str) or not boot_id:
            return "no_boot_id", None, None
        limit = _number(data.get("heartbeat_timeout_sec"))
        age = _number(data.get("heartbeat_age_sec"))
        if limit is None or limit <= 0 or age is None or age < 0:
            return "no_heartbeat_age", None, None
        published = parse_time(data.get("published_at"))
        if published is None:
            return "no_published_at", None, None
        publish_age = max(0.0, now - published)
        if publish_age > limit or age + publish_age > limit:
            return "heartbeat_stale", None, None
        sent_at = parse_time(data.get("last_heartbeat_at"))
        if sent_at is None:
            return "no_sent_at", None, None
        if not isinstance(data.get("audio_events"), list):
            return "no_audio_events", None, None
        return "ok", sent_at, boot_id

    # ------------------------------------------------------------- evaluation
    def evaluate(self, data: Any) -> dict[str, list[str] | str]:
        """Process one status snapshot.  Returns what happened (for logs and tests)."""
        now = self._wall()
        outcome: dict[str, list[str] | str] = {"gate": "", "triggered": [], "ignored": []}
        with self._lock:
            reason, sent_at, boot_id = self._heartbeat_gate(data, now)
            outcome["gate"] = reason
            if reason != "ok":
                return outcome
            self._prune_seen(now)
            sent_tz = None
            sent_text = data.get("last_heartbeat_at")
            if isinstance(sent_text, str):
                try:
                    sent_tz = datetime.fromisoformat(sent_text.replace("Z", "+00:00")).tzinfo
                except ValueError:
                    sent_tz = None
            for item in data["audio_events"]:
                verdict = self._handle_item(item, boot_id, sent_at, sent_tz, now)
                if verdict.startswith("triggered"):
                    outcome["triggered"].append(verdict)
                elif verdict != "duplicate":
                    outcome["ignored"].append(verdict)
        return outcome

    def _handle_item(self, item: Any, boot_id: str, sent_at: float, sent_tz, now: float) -> str:
        if not isinstance(item, dict):
            return "invalid_event_object"
        name = item.get("event")
        if not isinstance(name, str) or name.strip() not in EVENT_TO_FAST_PATH:
            return f"unknown_event:{name!r}"
        name = name.strip()
        event_id = item.get("event_id")
        if isinstance(event_id, bool) or not isinstance(event_id, (str, int)) or str(event_id) == "":
            return f"{name}:no_event_id"
        key = f"{boot_id}|{event_id}"
        if key in self._seen:
            return "duplicate"
        occurred = parse_time(item.get("occurred_at"), assume_tzinfo=sent_tz)
        if occurred is None:
            self._seen[key] = now
            self._persist_seen()
            return f"{name}:invalid_occurred_at"
        relative_age = sent_at - occurred
        if relative_age > self.max_event_age_sec:
            self._seen[key] = now
            self._persist_seen()
            if key in self._attempts:                  # retries were running: say it ended unsuccessfully
                self._record_final_failure(
                    key, f"audio:{boot_id}:{event_id}", EVENT_TO_FAST_PATH[name],
                    self._journal_details(item, name, event_id, occurred),
                    "신선도 기준 초과로 재시도 중단")
            return f"{name}:stale({relative_age:.1f}s)"
        if relative_age < -self.clock_skew_sec:
            self._seen[key] = now
            self._persist_seen()
            return f"{name}:occurred_in_future({-relative_age:.1f}s)"
        fast_path_event = EVENT_TO_FAST_PATH[name]
        details = self._journal_details(item, name, event_id, occurred)
        # The explicit SITE A/B mode needs the event zone for both explosion and
        # siren alerts.  In original three-channel mode the old optional
        # explosion split is suppressed; without a saved new-mode choice the
        # pre-existing environment switch remains backward compatible.
        building_routing = building_mode_enabled()
        legacy_explosion_routing = (
            fast_path_event == EXPLOSION_FAST_PATH_EVENT
            and zone_routing_enabled()
            and not building_routing
        )
        # In the fixed all-output policy, detector zone is informational for every event.
        # Keep zone routing only for the legacy non-building explosion mode.
        global_explosion = building_routing and fast_path_event == EXPLOSION_FAST_PATH_EVENT
        zone_routing = legacy_explosion_routing
        routed_zone: str | None = None
        if global_explosion:
            info_zone, _ = resolve_explosion_zone(item, name)
            if info_zone is not None:
                details["zone"] = info_zone
            details["route_note"] = "GLOBAL_EMERGENCY: 폭발음은 구역과 무관하게 BTD700·BIG0·BIG1 전체 방송"
        if zone_routing:
            routed_zone, route_note = resolve_explosion_zone(
                item, name, strict_camera_mapping=building_routing
            )
            if routed_zone is not None:
                details["zone"] = routed_zone
            else:
                details["route_note"] = (
                    f"BUILDING_ROUTE_BLOCKED: {route_note or '구역 정보 없음'}"
                    if building_routing else route_note
                )
                print(f"{PREFIX} {name} id={event_id} zone unclear: {route_note}", flush=True)
        journal = get_journal()
        journal_id = f"audio:{boot_id}:{event_id}"
        if key not in self._attempts and key not in self._retry_after:
            # first time this event is seen by the bridge (repeated heartbeats are "duplicate" above)
            fast_path_timing.record(
                journal_id, "RECEIVED", fast_path_event=fast_path_event, vision_event=name,
                vision_event_id=str(event_id)[:64], occurred_at=iso_from_epoch(occurred),
                heartbeat_sent_at=iso_from_epoch(sent_at), bridge_seen_at=fast_path_timing.iso(now),
                heartbeat_to_bridge_ms=round((now - sent_at) * 1000.0, 1),
                note="heartbeat_to_bridge_ms 는 Vision/음성 Jetson 시계 차이를 포함")
        if journal is not None:
            journal.record(journal_id, "DETECTED", fast_path_event=fast_path_event, **details)
        if fast_path_event == SIREN_FAST_PATH_EVENT and not self.siren_enabled:
            self._seen[key] = now
            self._persist_seen()
            if journal is not None:
                journal.record(journal_id, "SUPPRESSED", fast_path_event=fast_path_event, **details)
            return f"{name}:siren_auto_broadcast_disabled"
        if now < self._retry_after.get(key, 0.0):
            return f"{name}:retry_wait"
        attempt = self._attempts.get(key, 0) + 1
        context = dict(details)
        if attempt >= 2:                         # only retries carry the attempt number
            context["attempt"] = attempt
        try:
            with journal_context(journal_id=journal_id, **context):
                result = (
                    self.trigger(fast_path_event, zone=routed_zone)
                    if zone_routing else self.trigger(fast_path_event)
                )
            channel_failure = result.get("failed") if isinstance(result, dict) else None
            ok = isinstance(result, dict) and "event" in result and not channel_failure
        except Exception as error:               # missing WAV, full queue, ...
            result, ok, channel_failure = error, False, None
        if channel_failure:
            # Some requested channel was refused (nothing queued there).  Languages that
            # were queued stay queued: a retry only asks for the missing ones.
            self._queued_langs.setdefault(key, set()).update(result.get("queued") or [])
            self._attempts[key] = attempt
            unclear = result.get("unclear") or []
            reason = "; ".join(str(v) for v in channel_failure.values())
            if unclear or attempt >= MAX_ZONE_ATTEMPTS:
                why = ("요청 결과가 불명확해 중복 방송 방지를 위해 재시도하지 않음" if unclear
                       else f"재시도 {MAX_ZONE_ATTEMPTS}회 모두 실패")
                self._seen[key] = now
                self._retry_after.pop(key, None)
                self._persist_seen()
                self._record_final_failure(key, journal_id, fast_path_event, details, f"{why} — {reason}")
                print(f"{PREFIX} {name} id={event_id} -> {fast_path_event} FAILED (final): {reason}", flush=True)
                return f"{name}:trigger_failed_final"
            self._retry_after[key] = now + ZONE_RETRY_SECONDS
            print(f"{PREFIX} {name} id={event_id} -> {fast_path_event} channel request failed "
                  f"(attempt {attempt}/{MAX_ZONE_ATTEMPTS}), retry: {reason}", flush=True)
            return f"{name}:trigger_failed_retry"
        if not ok:
            # Keep the event eligible for retries until it becomes stale; a failed
            # broadcast must not be silently consumed.
            self._retry_after[key] = now + RETRY_SECONDS
            print(f"{PREFIX} {name} id={event_id} -> {fast_path_event} FAILED: {result}", flush=True)
            return f"{name}:trigger_failed"
        self._seen[key] = now
        self._retry_after.pop(key, None)
        self._attempts.pop(key, None)
        self._queued_langs.pop(key, None)
        self._persist_seen()
        print(f"{PREFIX} {name} id={event_id} -> {fast_path_event} "
              f"{'(already being delivered)' if result.get('deduplicated') else 'triggered'}", flush=True)
        return f"triggered:{name}:{fast_path_event}"

    def _record_final_failure(self, key: str, journal_id: str, fast_path_event: str,
                              details: dict, reason: str) -> None:
        """Last line of an event whose channel request never went through (not a success)."""
        attempts = self._attempts.pop(key, 0)
        queued = sorted(self._queued_langs.pop(key, set()))
        journal = get_journal()
        if journal is not None:
            note = f" (일부 언어는 큐 등록됨: {', '.join(l.upper() for l in queued)})" if queued else ""
            journal.record(journal_id, "FAILED", final=True, attempts=attempts,
                           error=reason + note, fast_path_event=fast_path_event, **details)

    @staticmethod
    def _journal_details(item: dict, name: str, event_id: object, occurred: float) -> dict:
        """What the UI shows about the detection (kind, zone, camera, time)."""
        zone = item.get("zone")
        zone_text = str(zone).strip()[:12] if isinstance(zone, (str, int)) and not isinstance(zone, bool) and str(zone).strip() else name[:1]
        camera = item.get("camera_id")
        score = item.get("score")
        return {
            "kind": "EXPLOSION" if name.endswith("EXPLOSION") else "SIREN",
            "vision_event": name,
            "vision_event_id": str(event_id)[:64],
            "zone": zone_text,
            "camera_id": str(camera)[:16] if isinstance(camera, (str, int)) and not isinstance(camera, bool) else None,
            "score": float(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
            "detected_at": iso_from_epoch(occurred),
            "origin": "Vision audio_events (TCP 하트비트)",
        }

    # ----------------------------------------------------------------- thread
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                data = json.loads(self.status_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            snapshot_key = None
            if isinstance(data, dict):
                snapshot_key = (data.get("boot_id"), data.get("heartbeat_seq"), data.get("published_at"))
            if data is not None and (snapshot_key != self._last_snapshot_key or self._retry_after):
                self._last_snapshot_key = snapshot_key
                outcome = self.evaluate(data)
                gate = str(outcome["gate"])
                if gate != self._last_gate:
                    self._last_gate = gate
                    if gate != "ok":
                        print(f"{PREFIX} not evaluating events: {gate}", flush=True)
            elif data is None and self._last_gate != "unreadable":
                self._last_gate = "unreadable"
                print(f"{PREFIX} vision_status.json unreadable", flush=True)
            self._stop.wait(POLL_SECONDS)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="sayfe-audio-event-fast-path", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def start_audio_event_fast_path(
    trigger: Callable[[str], object],
) -> AudioEventFastPathBridge | None:
    """Start the bridge only when explicitly enabled (default: off, no behaviour change)."""
    if not _truthy(os.environ.get("SAYFE_AUDIO_EVENT_FASTPATH")):
        print(f"{PREFIX} disabled (default); set SAYFE_AUDIO_EVENT_FASTPATH=1 only after the "
              "six warning WAVs have been reviewed", flush=True)
        return None
    siren = _truthy(os.environ.get("SAYFE_AUDIO_SIREN_FASTPATH"))
    max_age = _number_from_env("SAYFE_AUDIO_EVENT_MAX_AGE_SEC", DEFAULT_MAX_EVENT_AGE_SEC)
    skew = _number_from_env("SAYFE_AUDIO_EVENT_CLOCK_SKEW_SEC", DEFAULT_CLOCK_SKEW_SEC)
    status_path = workspace_path(
        os.environ.get("SAYFE_VISION_STATUS_JSON", "").strip() or DEFAULT_STATUS_PATH
    )
    seen_path = workspace_path(
        os.environ.get("SAYFE_AUDIO_EVENT_SEEN_JSON", "").strip() or DEFAULT_SEEN_PATH
    )
    bridge = AudioEventFastPathBridge(
        status_path, trigger, siren_enabled=siren, seen_path=seen_path,
        max_event_age_sec=max_age, clock_skew_sec=skew,
    )
    bridge.start()
    print(f"{PREFIX} ENABLED (explosion=on, siren={'on' if siren else 'off'}) "
          f"reading {status_path}; max age {max_age}s", flush=True)
    return bridge


def _number_from_env(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if math.isfinite(value) and value >= 0 else default
