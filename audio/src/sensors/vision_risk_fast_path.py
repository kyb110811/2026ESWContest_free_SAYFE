"""Vision excavator risk -> existing Fast Path (worker side, DISABLED BY DEFAULT).

Source of truth: the Vision Jetson's own status API, ``GET http://<vision>:5010/api/status``
(read-only; the same endpoint the UI's ``VisionStatusBridge`` already uses).  This module
never calls ``/api/vision/events`` (it has consumer/cursor semantics), never POSTs, never
resets the Vision latch and never sends a control command.  ESP32-C3 / excavator restriction
is Vision's job and is not touched here: the warning is broadcast whether or not the ESP32
is connected.

A broadcast is requested only on a NEW rising edge::

    (armed)  risk == "DANGER"  and  intrusion_detected is True   ->  trigger("WORKER_IN_EQUIPMENT_ZONE")

``hazard_latched`` is logged but never a trigger: it stays True after the danger has gone.

Arming (so a leftover latched episode, a worker restart or a link recovery never replays an
old warning).  The bridge is *not armed* at start-up, after any data gap longer than
``gap_sec`` and after each broadcast.  It becomes armed only after it has seen
``risk == "SAFE"`` and ``intrusion_detected is False`` continuously for ``rearm_sec`` (the
hysteresis that swallows SAFE blips; a legitimate re-entry is NOT held back by a long
cooldown: ``cooldown_sec`` defaults to 0).  A DANGER that is already present when the bridge
is not armed (start-up, recovery) is ignored until it has been SAFE again.

Repeat warning: while the SAME danger keeps going (announced, no SAFE long enough to re-arm)
the warning is repeated every ``repeat_sec`` (default 10 s, 0 disables) -- but only when no
Fast Path emergency is being delivered (``is_busy``), so repeats never pile up in the queues.
Repeats are logged and journaled as such ("repeat" field, "반복 경고 N회차").

Polling: ``poll_sec`` while nothing is happening; ``fast_poll_sec`` while the bridge is armed
and Vision already shows a precursor (a camera in DANGER, or risk not SAFE), so the SAFE->DANGER
edge is seen within ~0.1 s without polling Vision fast all the time.

Samples that are not trustworthy (HTTP error, ``running`` false, ``inference_alive`` false,
``observation_fault``, ``observation != OBSERVING``) are treated as a data gap, never as SAFE
or DANGER.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.request import ProxyHandler, Request, build_opener

from src.events.fast_path_journal import (
    get_journal,
    iso_from_epoch,
    building_zones_of_cameras,
    journal_context,
    trigger_building_zones,
    zone_of_cameras,
)
from src.audio.broadcast_mode import BUILDING, load_mode

PREFIX = "[SAY:FE VISION RISK]"
FAST_PATH_EVENT = "WORKER_IN_EQUIPMENT_ZONE"      # same event the RFCOMM excavator path uses
STATUS_PATH = "/api/status"
MAX_RESPONSE_BYTES = 2_000_000

DEFAULT_HOST = "192.168.100.1"
DEFAULT_PORT = 5010
DEFAULT_POLL_SEC = 0.25
DEFAULT_FAST_POLL_SEC = 0.1
DEFAULT_REARM_SEC = 2.0
DEFAULT_COOLDOWN_SEC = 0.0
DEFAULT_REPEAT_SEC = 10.0
MIN_REPEAT_SEC = 6.0            # the excavator warning plays ~5.5 s: never repeat inside its own window
DEFAULT_GAP_SEC = 5.0
RETRY_SEC = 1.0
RETRY_WINDOW_SEC = 5.0


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


def _state(value: object) -> str:
    return value.strip().upper() if isinstance(value, str) and value.strip() else "UNKNOWN"


def classify(sample: Any) -> tuple[bool, str, dict[str, Any]]:
    """Return (usable, reason, normalized).  Strict types: nothing is guessed."""
    if not isinstance(sample, dict):
        return False, "response is not an object", {}
    if sample.get("running") is not True:
        return False, "vision not running", {}
    if sample.get("inference_alive") is not True:
        return False, "inference not alive", {}
    if sample.get("observation_fault") is not False:
        return False, "observation fault", {}
    if sample.get("observation") != "OBSERVING":
        return False, f"observation={sample.get('observation')!r}", {}
    intrusion = sample.get("intrusion_detected")
    if not isinstance(intrusion, bool):
        return False, "intrusion_detected missing/not boolean", {}
    return True, "ok", {
        "risk": _state(sample.get("risk")),
        "intrusion": intrusion,
        "latched": sample.get("hazard_latched") is True,
        "episode_id": str(sample.get("episode_id") or "")[:80],
        "danger_cameras": _danger_cameras(sample),
    }


def _danger_cameras(sample: dict[str, Any]) -> list[str]:
    """Camera ids currently judged DANGER (for the zone shown in the UI)."""
    states = sample.get("camera_states")
    if isinstance(states, dict):
        found = [str(k) for k, v in states.items() if _state(v) == "DANGER"]
        if found:
            return sorted(found)
    cameras = sample.get("cameras")
    if isinstance(cameras, list):
        return sorted(str(c.get("id")) for c in cameras
                      if isinstance(c, dict) and _state(c.get("risk")) == "DANGER" and c.get("id"))
    return []


class VisionRiskFastPathBridge:
    def __init__(
        self,
        fetch: Callable[[], Any],
        trigger: Callable[[str], object],
        *,
        poll_sec: float = DEFAULT_POLL_SEC,
        rearm_sec: float = DEFAULT_REARM_SEC,
        cooldown_sec: float = DEFAULT_COOLDOWN_SEC,
        gap_sec: float = DEFAULT_GAP_SEC,
        clock: Callable[[], float] = time.monotonic,
        repeat_sec: float = DEFAULT_REPEAT_SEC,
        fast_poll_sec: float = DEFAULT_FAST_POLL_SEC,
        is_busy: Callable[[], bool] | None = None,
    ) -> None:
        self.fetch = fetch
        self.trigger = trigger
        self.repeat_sec = repeat_sec
        self.fast_poll_sec = fast_poll_sec
        self.is_busy = is_busy
        self.poll_sec = poll_sec
        self.rearm_sec = rearm_sec
        self.cooldown_sec = cooldown_sec
        self.gap_sec = gap_sec
        self._clock = clock
        self.armed = False
        self._last_good: float | None = None
        self._safe_since: float | None = None
        self._last_fire: float | None = None
        self._retry_at = 0.0
        self._pending_since: float | None = None
        self._last_label: str | None = None
        self._journal_id: str | None = None
        self._announced = False          # the current danger run has been announced
        self._repeat_count = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ logic
    def _log_change(self, label: str, message: str) -> None:
        if label != self._last_label:
            self._last_label = label
            print(f"{PREFIX} {message}", flush=True)

    def _disarm(self, why: str) -> None:
        if self.armed:
            print(f"{PREFIX} disarmed ({why})", flush=True)
        self.armed = False
        self._announced = False
        self._repeat_count = 0
        self._safe_since = None
        self._pending_since = None

    def process(self, sample: Any, now: float | None = None) -> str:
        """Handle one poll result (a dict, or ``None`` when the fetch failed)."""
        now = self._clock() if now is None else now
        usable, reason, view = classify(sample) if sample is not None else (False, "no data", {})
        if not usable:
            # Neither SAFE nor DANGER: the data cannot be trusted.  A short gap keeps the
            # state; a long one forces a fresh SAFE baseline before anything can fire.
            if self._last_good is not None and now - self._last_good > self.gap_sec:
                self._disarm(f"no usable data for {now - self._last_good:.1f}s")
            self._log_change(f"gap:{reason}", f"data unusable: {reason}")
            return f"gap:{reason}"

        if self._last_good is None or now - self._last_good > self.gap_sec:
            if self._last_good is not None:
                self._disarm(f"data gap {now - self._last_good:.1f}s")
        self._last_good = now

        risk, intrusion = view["risk"], view["intrusion"]
        danger = risk == "DANGER" and intrusion
        safe = risk == "SAFE" and not intrusion

        if not danger:
            # The condition ended: a half-finished retry must not leak into the next danger.
            self._pending_since = None
            self._retry_at = 0.0
            self._journal_id = None

        if safe:
            if self._safe_since is None:
                self._safe_since = now
            cooled = self._last_fire is None or now - self._last_fire >= self.cooldown_sec
            if (not self.armed and now - self._safe_since >= self.rearm_sec and cooled):
                self.armed = True
                self._announced = False
                self._repeat_count = 0
                self._log_change("armed", f"armed (SAFE for {now - self._safe_since:.1f}s, "
                                          f"episode={view['episode_id']}, latched={view['latched']})")
            return "armed" if self.armed else "safe_waiting"
        self._safe_since = None

        if not danger:
            self._log_change(f"other:{risk}:{intrusion}", f"risk={risk} intrusion={intrusion}: not a trigger")
            return "no_trigger"

        if self.armed:
            return self._fire(now, view, repeat=False)
        if self._announced and self.repeat_sec > 0:
            return self._maybe_repeat(now, view)
        self._log_change("danger_ignored", f"DANGER+intrusion seen but bridge is not armed "
                                           f"(start-up/recovery/already announced) episode={view['episode_id']}")
        return "danger_ignored"

    def _maybe_repeat(self, now: float, view: dict[str, Any]) -> str:
        """Same danger still present: repeat the warning every ``repeat_sec`` when nothing else is playing."""
        if self._pending_since is None:
            if self._last_fire is not None and now - self._last_fire < self.repeat_sec:
                return "danger_announced"
            try:
                mode, persisted = load_mode()
                # Building mode: busy state is per zone/output and handled by the core's
                # per-zone de-duplication, so a global busy flag must not hold back the other zone.
                busy = (bool(self.is_busy())
                        if self.is_busy is not None and not (persisted and mode.mode == BUILDING)
                        else False)
            except Exception:
                busy = False
            if busy:                      # another emergency is being delivered: no pile-up
                self._log_change("repeat_busy", "danger continues; repeat deferred while a Fast Path warning is playing")
                return "repeat_wait_busy"
        return self._fire(now, view, repeat=True)

    def _fire(self, now: float, view: dict[str, Any], repeat: bool = False) -> str:
        if self._pending_since is None:
            self._pending_since = now
        elif now - self._pending_since > RETRY_WINDOW_SEC:
            print(f"{PREFIX} giving up after {RETRY_WINDOW_SEC:.0f}s of failed broadcasts", flush=True)
            if repeat:
                self._last_fire = now          # a failed repeat is simply tried again after repeat_sec
            else:
                self.armed = False             # a failed first warning needs a fresh SAFE baseline
            self._pending_since = None
            self._journal_id = None
            return "gave_up"
        if now < self._retry_at:
            return "retry_wait"
        journal = get_journal()
        if self._journal_id is None:
            suffix = f":r{self._repeat_count + 1}" if repeat else ""
            self._journal_id = f"vision-risk:{view['episode_id'] or 'unknown'}:{int(time.time() * 1000)}{suffix}"
        cameras = view.get("danger_cameras") or []
        danger_zone = zone_of_cameras(cameras) or None
        details = {
            "kind": "EXCAVATOR",
            "vision_event": "risk=DANGER intrusion_detected=True",
            "vision_event_id": view["episode_id"] or None,
            "zone": danger_zone,
            "camera_id": ",".join(cameras) or None,
            "detected_at": iso_from_epoch(time.time()),
            "origin": "Vision HTTP /api/status (위험 지속 · 반복 경고)" if repeat else "Vision HTTP /api/status (위험 전이)",
        }
        if repeat:
            details["repeat"] = self._repeat_count + 1
        if journal is not None:
            journal.record(self._journal_id, "DETECTED", fast_path_event=FAST_PATH_EVENT, **details)
        try:
            with journal_context(journal_id=self._journal_id, **details):
                mode, persisted = load_mode()
                if persisted and mode.mode == BUILDING:
                    # Each zone is its own broadcast; a failed zone never blocks the other,
                    # and an already delivered zone is de-duplicated by the Fast Path core.
                    result, ok = trigger_building_zones(
                        self.trigger, FAST_PATH_EVENT, building_zones_of_cameras(cameras))
                else:
                    result = self.trigger(FAST_PATH_EVENT)
            if not (persisted and mode.mode == BUILDING):
                ok = isinstance(result, dict) and "event" in result
        except Exception as error:                      # missing WAV, full queue, ...
            result, ok = error, False
        if not ok:
            self._retry_at = now + RETRY_SEC
            print(f"{PREFIX} {FAST_PATH_EVENT} FAILED: {result}", flush=True)
            return "trigger_failed"
        self.armed = False
        self._announced = True
        self._last_fire = now
        self._pending_since = None
        self._retry_at = 0.0
        self._journal_id = None
        self._last_label = "fired"
        if repeat:
            self._repeat_count += 1
        print(f"{PREFIX} {'REPEAT #' + str(self._repeat_count) if repeat else 'NEW'} "
              f"risk=DANGER intrusion_detected=True episode={view['episode_id']} "
              f"latched={view['latched']} -> {FAST_PATH_EVENT}"
              f"{' (already being delivered)' if result.get('deduplicated') else ''}", flush=True)
        return "repeated" if repeat else "fired"

    # ----------------------------------------------------------------- thread
    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                sample = self.fetch()
            except Exception:                                    # network, timeout, bad JSON ...
                sample = None
            self.process(sample)
            self._stop.wait(self._next_wait(sample))

    def _next_wait(self, sample: Any) -> float:
        """Poll fast only while armed and Vision already shows a precursor of DANGER."""
        if not self.armed or self.fast_poll_sec >= self.poll_sec or not isinstance(sample, dict):
            return self.poll_sec
        states = sample.get("camera_states")
        precursor = (
            _state(sample.get("risk")) != "SAFE"
            or sample.get("intrusion_detected") is True
            or (isinstance(states, dict) and any(_state(v) == "DANGER" for v in states.values()))
        )
        return self.fast_poll_sec if precursor else self.poll_sec

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, name="sayfe-vision-risk-fast-path", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)


def make_http_fetch(host: str, port: int, timeout_sec: float = 1.5) -> Callable[[], dict[str, Any]]:
    """GET <host>:<port>/api/status only (no proxy, bounded size, JSON object required)."""
    if not re.fullmatch(r"[A-Za-z0-9.\-]+", host or ""):
        raise ValueError(f"invalid Vision host: {host!r}")
    opener = build_opener(ProxyHandler({}))
    url = f"http://{host}:{int(port)}{STATUS_PATH}"

    def fetch() -> dict[str, Any]:
        request = Request(url, headers={"Accept": "application/json"}, method="GET")
        with opener.open(request, timeout=timeout_sec) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
        if len(data) > MAX_RESPONSE_BYTES:
            raise ValueError("Vision response too large")
        value = json.loads(data.decode("utf-8"))
        if not isinstance(value, dict):
            raise ValueError("Vision response is not a JSON object")
        return value

    return fetch


def _float_env(name: str, default: float, minimum: float) -> float:
    try:
        value = float(os.environ.get(name, ""))
    except ValueError:
        return default
    return value if value >= minimum else default


def _repeat_env() -> float:
    """SAYFE_VISION_RISK_REPEAT_SEC: 0 disables; otherwise never below the warning length."""
    value = _float_env("SAYFE_VISION_RISK_REPEAT_SEC", DEFAULT_REPEAT_SEC, 0.0)
    if value == 0.0:
        return 0.0
    return max(value, MIN_REPEAT_SEC)


def start_vision_risk_fast_path(
    trigger: Callable[[str], object],
    is_busy: Callable[[], bool] | None = None,
) -> VisionRiskFastPathBridge | None:
    """Start the bridge only when explicitly enabled (default: off, no behaviour change)."""
    if not _truthy(os.environ.get("SAYFE_VISION_RISK_FASTPATH")):
        print(f"{PREFIX} disabled (default); set SAYFE_VISION_RISK_FASTPATH=1 to broadcast "
              "WORKER_IN_EQUIPMENT_ZONE on a new Vision DANGER+intrusion", flush=True)
        return None
    host = os.environ.get("SAYFE_VISION_HTTP_HOST", "").strip() or DEFAULT_HOST
    try:
        port = int(os.environ.get("SAYFE_VISION_HTTP_PORT", "") or DEFAULT_PORT)
    except ValueError:
        port = DEFAULT_PORT
    bridge = VisionRiskFastPathBridge(
        make_http_fetch(host, port),
        trigger,
        poll_sec=_float_env("SAYFE_VISION_RISK_POLL_SEC", DEFAULT_POLL_SEC, 0.1),
        rearm_sec=_float_env("SAYFE_VISION_RISK_REARM_SEC", DEFAULT_REARM_SEC, 0.5),
        cooldown_sec=_float_env("SAYFE_VISION_RISK_COOLDOWN_SEC", DEFAULT_COOLDOWN_SEC, 0.0),
        gap_sec=_float_env("SAYFE_VISION_RISK_GAP_SEC", DEFAULT_GAP_SEC, 1.0),
        repeat_sec=_repeat_env(),
        fast_poll_sec=_float_env("SAYFE_VISION_RISK_FAST_POLL_SEC", DEFAULT_FAST_POLL_SEC, 0.05),
        is_busy=is_busy,
    )
    bridge.start()
    print(f"{PREFIX} ENABLED: polling http://{host}:{port}{STATUS_PATH} every {bridge.poll_sec}s "
          f"({bridge.fast_poll_sec}s while armed and a camera shows DANGER; "
          f"re-arm {bridge.rearm_sec}s, cooldown {bridge.cooldown_sec}s, gap {bridge.gap_sec}s, "
          f"repeat {'off' if bridge.repeat_sec <= 0 else str(bridge.repeat_sec) + 's'}); "
          "not armed until a SAFE state has been observed", flush=True)
    return bridge
