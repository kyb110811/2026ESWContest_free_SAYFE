from __future__ import annotations

import json
import os
import threading
import time
import wave
from pathlib import Path
from typing import Final
from src.runtime_paths import PROJECT_ROOT, WORKSPACE_ROOT, workspace_path

from src.audio.auracast_output import get_auracast_playback
import contextvars
from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B

from src.audio.broadcast_mode import (
    BUILDING,
    building_mode_enabled,
    load_mode,
    read_nrf_state,
)
from src.events import fast_path_timing
from src.events.fast_path_journal import (
    current_context,
    get_journal,
    iso_from_epoch,
    new_journal_id,
)


ROOT: Final = PROJECT_ROOT
FAST_PATH_DIR: Final = ROOT / "assets" / "fast_path"

FAST_PATH_WAV_FILES: Final = {
    "WORKER_IN_EQUIPMENT_ZONE": {
        "ko": "worker_equipment_warning.wav",
        "zh": "worker_equipment_warning.wav",
        "vi": "worker_equipment_warning.wav",
    },
    "GAS_DANGER": {
        "ko": "gas_ko_warning.wav",
        "zh": "gas_zh_warning.wav",
        "vi": "gas_vi_warning.wav",
    },
    # Fixed wording for the deferred pre-generated WAV assets:
    # KO: 추락 위험구역입니다. 즉시 안전구역으로 이동하세요.
    # ZH: 此处为坠落危险区域，请立即撤离至安全区域。
    # VI: Đây là khu vực có nguy cơ ngã từ trên cao. Hãy di chuyển ngay đến khu vực an toàn.
    "FALL_HAZARD_ZONE_ENTRY": {
        "ko": "FALL_HAZARD_ZONE_ENTRY.wav",
        "zh": "FALL_HAZARD_ZONE_ENTRY.wav",
        "vi": "FALL_HAZARD_ZONE_ENTRY.wav",
    },
}

SUPPORTED_EVENTS: Final = frozenset(FAST_PATH_WAV_FILES)

# Start-trimmed copy of the Korean excavator warning (0.8 s of leading silence removed; the
# original file is kept untouched).  Used when present, otherwise the original is played.
FAST_PATH_PREFERRED_WAV_FILES: Final = {
    ("WORKER_IN_EQUIPMENT_ZONE", "ko"): "worker_equipment_warning_fast.wav",
}

# Explosion / siren warnings.  The six WAVs are still unreviewed CANDIDATES (spoken
# content and pronunciation not yet approved), so they are read from the candidate
# folder instead of assets/fast_path/ and nothing is copied or overwritten.  The
# worker-side bridge that calls these events is disabled by default.
CANDIDATE_FAST_PATH_WAV_FILES: Final = {
    "EXPLOSION_SUSPECTED": {
        "ko": "ko/explosion_ko_warning.wav",
        "zh": "zh/explosion_zh_warning.wav",
        "vi": "vi/explosion_vi_warning.wav",
    },
    "SITE_SIREN_DETECTED": {
        "ko": "ko/siren_ko_warning.wav",
        "zh": "zh/siren_zh_warning.wav",
        "vi": "vi/siren_vi_warning.wav",
    },
}


def candidate_wav_dir() -> Path:
    """Folder of the unreviewed candidate WAVs (must stay inside the workspace)."""
    configured = os.environ.get("SAYFE_FAST_PATH_CANDIDATE_DIR", "").strip()
    return workspace_path(
        configured or (WORKSPACE_ROOT / "scratch" / "candidates_20261102")
    )


# ---------------------------------------------------------------------------
# Emergency event control (this process only).
#
# Policy, applied identically to KO / ZH / VI because the same decision gates
# all three requests:
#   * the same event is ignored while its warning is still being delivered
#     (a repeating sensor must not restart the WAV and keep it from ending);
#   * an emergency that is already being delivered is never preempted by a
#     different emergency: the new one is queued strictly after it (FIFO), so
#     ZH/VI and KO play the warnings in the same order;
#   * only when no emergency is active does a trigger call playback.preempt()
#     to discard general Safe Path audio.
# The playback classes are unchanged.
# ---------------------------------------------------------------------------
_PCM_CHUNK_SECONDS: Final = 0.02       # auracast_output.PCM_CHUNK_MS
_ACTIVE_MARGIN_SECONDS: Final = 0.5    # ALSA pipe residual (estimate)
_state_lock = threading.Lock()
_event_until: dict[str, float] = {}
_busy_until = 0.0
_monotonic = time.monotonic
# Automatic safety events are broadcast on every output regardless of detector zone.
GLOBAL_SCOPE: Final = "ALL"
BUILDING_ROUTE_TABLE: Final = {
    GLOBAL_SCOPE: (("BTD700", "ko"), ("BIG0", "zh"), ("BIG1", "vi")),
}
_building_until: dict[tuple[str, str, str], float] = {}   # (event, zone, output) -> window end
_building_output_until: dict[str, float] = {"BTD700": 0.0, "BIG0": 0.0, "BIG1": 0.0}
_BUILDING_OUTPUTS_OF_CHANNEL: Final = {"ko": ("BTD700",), "foreign": ("BIG0", "BIG1")}

# ---------------------------------------------------------------------------
# Explosion zone routing (OFF by default: SAYFE_EXPLOSION_ZONE_ROUTING=1 enables it).
#
# Only EXPLOSION_SUSPECTED, and only when the caller passes zone "A" or "B":
#   A -> Korean (BTD 700) only          B -> Chinese + Vietnamese (nRF) only
# Every other call (gas, excavator, siren, no/unknown zone, switch off) keeps the
# three-language behaviour above, byte for byte.
#
# State: ``_busy_until`` stays the legacy "every channel is busy" bound (set by the
# three-language events); a zone-routed event only touches its own channel entry in
# ``_channel_busy_until`` ("ko" = BTD 700, "foreign" = nRF ZH/VI), and its dedupe
# window is kept per (event, language) so A and B never suppress each other.
# ---------------------------------------------------------------------------
ZONE_ROUTING_ENV: Final = "SAYFE_EXPLOSION_ZONE_ROUTING"
ALL_ROUTES: Final = ("ko", "zh", "vi")
EXPLOSION_ZONE_ROUTES: Final = {"A": ("ko",), "B": ("zh", "vi")}
ZONE_ROUTED_EVENT: Final = "EXPLOSION_SUSPECTED"
_CHANNEL_OF: Final = {"ko": "ko", "zh": "foreign", "vi": "foreign"}
LANGUAGE_NAMES: Final = {"ko": "한국어(KO)", "zh": "중국어(ZH)", "vi": "베트남어(VI)"}
_channel_busy_until: dict[str, float] = {"ko": 0.0, "foreign": 0.0}
_lang_until: dict[tuple[str, str], float] = {}
_site_until: dict[tuple[str, str], float] = {}


def explosion_zone_routing_enabled() -> bool:
    return os.environ.get(ZONE_ROUTING_ENV, "0").strip().lower() in {"1", "true", "yes", "on"}


def resolve_routes(event: str, zone: object = None) -> tuple[str, ...]:
    """Languages to broadcast: all three unless this is a zone-routed explosion."""
    if zone is None or str(event).strip().upper() != ZONE_ROUTED_EVENT or not explosion_zone_routing_enabled():
        return ALL_ROUTES
    return EXPLOSION_ZONE_ROUTES.get(str(zone).strip().upper(), ALL_ROUTES)


def _wav_seconds(path: Path) -> float:
    try:
        with wave.open(str(path), "rb") as wav:
            return wav.getnframes() / float(wav.getframerate())
    except (OSError, EOFError, wave.Error, ZeroDivisionError):
        return 0.0


def emergency_active(channel: str | None = None) -> bool:
    """True while a Fast Path warning is still queued or playing.

    ``channel`` None: any emergency (legacy meaning).  ``"ko"`` / ``"foreign"``: that output
    channel only (a zone-routed explosion keeps the other channel free).  ``"BTD700"`` /
    ``"BIG0"`` / ``"BIG1"``: one physical building-mode output (independent per zone).
    """
    with _state_lock:
        now = _monotonic()
        if channel in _building_output_until:      # one physical building output
            return now < _building_output_until[channel]
        if channel is None:
            return now < max(_busy_until, *_channel_busy_until.values(),
                             *_building_output_until.values())
        if channel not in _channel_busy_until:
            raise ValueError(f"unknown emergency channel: {channel}")
        building = max((_building_output_until[o] for o in _BUILDING_OUTPUTS_OF_CHANNEL[channel]),
                       default=0.0)
        return now < max(_busy_until, _channel_busy_until[channel], building)


def _reset_event_state_for_tests() -> None:
    global _busy_until
    with _state_lock:
        _event_until.clear()
        _building_until.clear()
        for output in _building_output_until:
            _building_output_until[output] = 0.0
        _lang_until.clear()
        _site_until.clear()
        for channel in _channel_busy_until:
            _channel_busy_until[channel] = 0.0
        _busy_until = 0.0


# Journal id of the Fast Path call being processed in this thread (timing log only).
_ACTIVE_JOURNAL_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "fast_path_active_journal_id", default=None)


def _arm_foreign_output_timing(playback, journal_id: str | None, event: str, queued_at: float,
                               behind_other_emergency: bool) -> None:
    """Log when the first ZH/VI PCM after this request reaches the nRF USB-audio device."""
    watch = getattr(playback, "watch_first_write", None)
    if watch is None:
        return

    def _written(stamp: float, has_a: bool, has_b: bool) -> None:
        fast_path_timing.record(
            journal_id, "FOREIGN_FIRST_WRITE", fast_path_event=event, channel="foreign",
            queued_at=fast_path_timing.iso(queued_at),
            queue_to_write_ms=round((stamp - queued_at) * 1000.0, 1),
            behind_other_emergency=behind_other_emergency,
            note="nRF USB 오디오(aplay)에 PCM을 쓴 시각 · 수신기 재생 시각 아님")

    try:
        watch(_written)
    except Exception:  # noqa: BLE001 - observation only
        pass


def _warn_if_nrf_not_ready(event: str) -> dict | None:
    """Loud console warning when the last nRF shell configuration did not complete.

    The USB-audio queue still accepts PCM in that case, so a ZH/VI "queued" line alone says nothing
    about whether the BIGs are on air.
    """
    state = read_nrf_state()
    if state and state.get("state") not in (None, "ok"):
        print(f"[FAST PATH] WARNING {event}: nRF 설정 상태={state.get('state')} "
              f"({state.get('error') or '원인 미상'}) at {state.get('at')} - "
              "ZH/VI는 큐에 등록돼도 nRF 방송이 꺼져 있으면 수신기에서 들리지 않음", flush=True)
    return state


def request_korean_fast_path(
    wav_path: Path,
    *,
    language: str = "ko",
    zone: str | None = None,
    request_id: str | None = None,
) -> bool:
    """Send a BTD700 WAV request to the mic-controller-owned output queue."""
    legacy_request = (
        language == "ko" and zone is None and request_id is None
        and _ACTIVE_JOURNAL_ID.get() is None
    )
    request_id = request_id or _ACTIVE_JOURNAL_ID.get() or ""
    raw_fd = os.environ.get("SAYFE_KO_FAST_PATH_FD")
    if raw_fd is None:
        print(
            "[KO FAST PATH IPC] unavailable; KO channel is not owned "
            "by this process",
            flush=True,
        )
        fast_path_timing.record(
            request_id, "BTD700_IPC_FAILED", output="BTD700", language=language,
            zone=zone, reason="request pipe unavailable",
        )
        return False

    try:
        fd = int(raw_fd)
        if legacy_request:
            payload = str(wav_path)
        else:
            payload = json.dumps({
                "wav_path": str(wav_path), "language": language,
                "zone": zone, "request_id": request_id,
            }, ensure_ascii=False, separators=(",", ":"))
        os.write(fd, (payload + "\n").encode("utf-8"))
    except (ValueError, OSError) as error:
        print(
            "[KO FAST PATH IPC] request failed:",
            error,
            flush=True,
        )
        fast_path_timing.record(
            request_id, "BTD700_IPC_FAILED", output="BTD700", language=language,
            zone=zone, error=f"{type(error).__name__}: {error}",
        )
        return False

    fast_path_timing.record(
        request_id, "BTD700_IPC_ACCEPTED", output="BTD700", language=language,
        zone=zone, wav=Path(wav_path).name,
        note="controller IPC pipe accepted bytes; queue/PCM output is a separate stage",
    )
    return True


def _trigger_building_fast_path_core(event: str, zone: object) -> dict[str, object]:
    """Broadcast every automatic safety event to BTD700 and both nRF BIGs."""
    event = event.strip().upper()
    normalized_zone = GLOBAL_SCOPE
    route = BUILDING_ROUTE_TABLE[GLOBAL_SCOPE]
    wav_paths = get_fast_path_wav_map(event)
    request_id = _ACTIVE_JOURNAL_ID.get() or new_journal_id(event)
    failures: dict[str, str] = {}
    queued_languages: list[str] = []
    output_state: dict[str, str] = {}
    chunks_by_language: dict[str, int] = {}
    durations: dict[str, float] = {}

    # All automatic events feed both nRF BIGs.
    playback = None
    playback_error: Exception | None = None
    if any(target.startswith("BIG") for target, _ in route):
        try:
            playback = get_auracast_playback()
        except Exception as error:  # noqa: BLE001 - reported per output below
            playback_error = error

    nrf_busy = False
    with _state_lock:
        now = _monotonic()
        pending = [(target, language) for target, language in route
                   if now >= _building_until.get((event, normalized_zone, target), 0.0)]
        if not pending:
            return {
                "event": event, "deduplicated": True, "building_mode": True,
                "zone": normalized_zone, "routes": [lang for _, lang in route],
                "queued": [], "outputs": {output: "DEDUPLICATED" for output, _ in route},
                "output_targets": [target for target, _ in route],
                "failed": {},
                "active_until": max(_building_until.get((event, normalized_zone, t), 0.0)
                                    for t, _ in route),
            }
        for target, _ in route:
            if all(target != pending_target for pending_target, _ in pending):
                output_state[target] = "ALREADY_DELIVERED"

        nrf_pending = [target for target, _ in pending if target.startswith("BIG")]
        if nrf_pending:
            if playback is None:
                reason = f"{type(playback_error).__name__}: {playback_error}" if playback_error else "nRF playback unavailable"
                for target in nrf_pending:
                    failures[target] = reason
                    output_state[target] = "FAILED"
            else:
                nrf_busy = any(now < _building_output_until[t] for t in ("BIG0", "BIG1"))
                if not nrf_busy:
                    # Discards general Safe Path PCM only while no building emergency
                    # is queued on the nRF slots; a pending B warning is never deleted.
                    try:
                        playback.preempt()
                    except Exception as error:  # noqa: BLE001
                        for target in nrf_pending:
                            failures[target] = f"preempt failed: {type(error).__name__}: {error}"
                            output_state[target] = "FAILED"

        for target, language in pending:
            if target in failures:
                continue
            wav_path = wav_paths[language]
            try:
                if target == "BTD700":
                    accepted = request_korean_fast_path(
                        wav_path, language=language, zone=normalized_zone, request_id=request_id
                    )
                    if not accepted:
                        raise RuntimeError("BTD700 IPC request was not accepted")
                    duration = _wav_seconds(wav_path)
                    output_state[target] = "IPC_ACCEPTED"
                else:
                    slot = FOREIGN_A if target == "BIG0" else FOREIGN_B
                    chunks = playback.enqueue_slot_wav(slot, wav_path)
                    chunks_by_language[language] = chunks
                    duration = float(chunks) * _PCM_CHUNK_SECONDS
                    output_state[target] = "PCM_QUEUED"
                queued_languages.append(language)
                durations[target] = duration
            except Exception as error:  # a failed output never touches its peers
                failures[target] = f"{type(error).__name__}: {error}"
                output_state[target] = "FAILED"

        for target, duration in durations.items():
            end = max(now, _building_output_until[target]) + duration + _ACTIVE_MARGIN_SECONDS
            _building_output_until[target] = end
            _building_until[(event, normalized_zone, target)] = end

    if chunks_by_language:
        _arm_foreign_output_timing(
            playback, request_id, event, time.time(),
            behind_other_emergency=nrf_busy,
        )
    result: dict[str, object] = {
        "event": event,
        "building_mode": True,
        "zone": normalized_zone,
        "routes": [language for _, language in route],
        "queued": queued_languages,
        "outputs": output_state,
        "output_targets": [target for target, _ in route],
        "failed": failures,
        "request_id": request_id,
        "ko_requested": output_state.get("BTD700") in ("IPC_ACCEPTED", "ALREADY_DELIVERED"),
        "zh_chunks": chunks_by_language.get("zh"),
        "vi_chunks": chunks_by_language.get("vi"),
        "pending": playback.pending_slot_chunks() if playback is not None else None,
    }
    if any(target.startswith("BIG") for target, _ in route):
        # Same visibility as before: a queued BIG warning says nothing if the nRF was never configured.
        nrf_state = _warn_if_nrf_not_ready(event)
        if nrf_state:
            result["nrf_config_state"] = nrf_state.get("state")
    print(
        f"[FAST PATH BUILDING] event={event} zone={normalized_zone} "
        f"outputs={output_state} failures={failures}", flush=True,
    )
    return result


def get_fast_path_wav_map(
    event: str,
) -> dict[str, Path]:
    """Return the pre-generated KO / ZH / VI WAV paths for an event."""

    event = event.strip().upper()

    if event in CANDIDATE_FAST_PATH_WAV_FILES:
        base = candidate_wav_dir()
        candidate_paths = {
            language: base / relative
            for language, relative in CANDIDATE_FAST_PATH_WAV_FILES[event].items()
        }
        for language, wav_path in candidate_paths.items():
            if not wav_path.exists():
                raise FileNotFoundError(
                    f"{language.upper()} candidate Fast Path WAV missing: {wav_path}"
                )
        return candidate_paths

    if event not in SUPPORTED_EVENTS:
        raise ValueError(
            f"Unsupported Fast Path event: {event}"
        )

    wav_paths = {
        language: FAST_PATH_DIR / language / filename
        for language, filename in FAST_PATH_WAV_FILES[event].items()
    }
    for (preferred_event, language), filename in FAST_PATH_PREFERRED_WAV_FILES.items():
        preferred = FAST_PATH_DIR / language / filename
        if preferred_event == event and preferred.exists():
            wav_paths[language] = preferred

    for language, wav_path in wav_paths.items():
        if not wav_path.exists():
            raise FileNotFoundError(
                f"{language.upper()} Fast Path WAV missing: {wav_path}"
            )

    return wav_paths


def get_fast_path_wavs(
    event: str,
) -> tuple[Path, Path]:
    """
    Return pre-generated ZH / VI Fast Path WAV files
    for one structured safety event.
    """

    wav_paths = get_fast_path_wav_map(event)
    return wav_paths["zh"], wav_paths["vi"]


def _trigger_fast_path_core(
    event: str,
    zone: object = None,
) -> dict[str, object]:
    """
    Bypass STT / NLLB / realtime Piper.

    Pre-generated ZH / VI safety audio is queued immediately into the
    existing independent Auracast PCM queues.  The KO WAV path is sent by
    IPC to ui_mic_controller, which exclusively owns the BTD 700 stream.

    Building is the only mode: every event goes through the same all-output route.  The detected
    zone remains event context and does not change which language reaches each transmitter.
    """

    event = event.strip().upper()
    if building_mode_enabled():
        return _trigger_building_fast_path_core(event, zone)

    routes = resolve_routes(event, zone)
    routed = routes != ALL_ROUTES
    channels = sorted({_CHANNEL_OF[language] for language in routes})

    from src.audio.foreign_slots import runtime_assignment
    assignment, slot_error = runtime_assignment()
    if slot_error:
        return slot_error

    wav_paths = get_fast_path_wav_map(event)
    ko_wav = wav_paths["ko"]
    zh_wav = wav_paths["zh"]
    vi_wav = wav_paths["vi"]

    playback = get_auracast_playback()

    global _busy_until
    failures: dict[str, str] = {}      # zone-routed only: language -> reason (nothing was queued)
    unclear: list[str] = []            # zone-routed only: outcome of the request is not known
    with _state_lock:
        now = _monotonic()
        event_until = None if routed else _event_until.get(event)
        # Zone-routed: a language whose window is still open was already delivered (or is
        # being delivered) and is never sent again; a retry only sends what is missing.
        todo = [language for language in routes if _lang_until.get((event, language), 0.0) <= now]
        if (event_until is not None and now < event_until) or (routed and not todo):
            print(
                f"[FAST PATH] {event} already being delivered; "
                "duplicate trigger ignored",
                flush=True,
            )
            ignored = {
                "event": event,
                "deduplicated": True,
                "ko_requested": False,
            }
            if routed:
                ignored["routes"] = list(routes)
            return ignored

        def effective_busy(channel: str) -> float:
            return max(_busy_until, _channel_busy_until[channel])

        if not routed:
            # ---- three languages: exactly the original behaviour ----
            busy_until = max(effective_busy(channel) for channel in channels)
            if now < effective_busy("foreign"):
                # Another emergency is being delivered: never delete it.  The new
                # warning is queued behind it in ZH/VI here and in KO by its own
                # FIFO emergency deque.
                generation = playback.current_generation()
            else:
                # Fast Path는 현재 재생 중이거나 대기 중인
                # 일반 Safe Path 음성을 즉시 선점한다.
                generation = playback.preempt()

            behind_other = now < effective_busy("foreign")
            queued_wall = time.time()
            zh_chunks = playback.enqueue_slot_wav(assignment.slot_for("zh"), zh_wav)
            vi_chunks = playback.enqueue_slot_wav(assignment.slot_for("vi"), vi_wav)
            _arm_foreign_output_timing(playback, _ACTIVE_JOURNAL_ID.get(), event, queued_wall, behind_other)
            ko_requested = request_korean_fast_path(ko_wav)
            if not ko_requested:
                print(f"[FAST PATH] {event}: 한국어(BTD700) IPC 요청 실패 - KO 경고가 전달되지 않음", flush=True)
            done = list(ALL_ROUTES)
            try:
                seconds = max(
                    float(zh_chunks) * _PCM_CHUNK_SECONDS,
                    float(vi_chunks) * _PCM_CHUNK_SECONDS,
                    _wav_seconds(ko_wav),
                )
            except (TypeError, ValueError):
                seconds = 0.0
            end = max(now, busy_until) + seconds + _ACTIVE_MARGIN_SECONDS
            _busy_until = end
            _event_until[event] = end
            for language in ALL_ROUTES:
                _lang_until[(event, language)] = end
        else:
            # ---- zone-routed explosion: per-language outcome ----
            todo_channels = sorted({_CHANNEL_OF[language] for language in todo})
            busy_until = max(effective_busy(channel) for channel in todo_channels)
            if "zh" in todo or "vi" in todo:
                if now < effective_busy("foreign"):
                    generation = playback.current_generation()
                else:
                    generation = playback.preempt()
            else:
                # KO-only: the ZH/VI queues (and their general broadcast) are neither
                # preempted nor cleared.
                generation = playback.current_generation()

            zh_chunks = vi_chunks = ko_requested = None
            for language in ("zh", "vi"):
                if language not in todo:
                    continue
                try:
                    chunks = playback.enqueue_slot_wav(
                        assignment.slot_for(language), zh_wav if language == "zh" else vi_wav)
                except Exception as error:      # the nRF queue rejects a whole utterance: nothing queued
                    failures[language] = f"{type(error).__name__}: {error}"
                else:
                    if language == "zh":
                        zh_chunks = chunks
                    else:
                        vi_chunks = chunks
            if zh_chunks is not None or vi_chunks is not None:
                _arm_foreign_output_timing(
                    playback, _ACTIVE_JOURNAL_ID.get(), event, time.time(), False)
            if "ko" in todo:
                try:
                    ko_requested = request_korean_fast_path(ko_wav)
                except Exception as error:      # unknown whether the line reached the pipe
                    ko_requested = None
                    failures["ko"] = f"요청 결과 불명확({type(error).__name__}: {error})"
                    unclear.append("ko")
                else:
                    if not ko_requested:        # fd missing / pipe write refused: nothing was sent
                        failures["ko"] = "한국어 BTD700 IPC 요청 실패(요청이 전달되지 않음)"
            done = [language for language in todo if language not in failures]
            try:
                seconds = max(
                    float(zh_chunks) * _PCM_CHUNK_SECONDS if zh_chunks is not None else 0.0,
                    float(vi_chunks) * _PCM_CHUNK_SECONDS if vi_chunks is not None else 0.0,
                    _wav_seconds(ko_wav) if "ko" in done else 0.0,
                )
            except (TypeError, ValueError):
                seconds = 0.0
            if done:
                # Only what really went out opens a window: a failed language stays
                # eligible for a retry, a delivered one is never repeated.
                end = max(now, busy_until) + seconds + _ACTIVE_MARGIN_SECONDS
                for channel in {_CHANNEL_OF[language] for language in done}:
                    _channel_busy_until[channel] = end
                for language in done:
                    _lang_until[(event, language)] = end

    result = {
        "event": event,
        "generation": generation,
        "ko_wav": str(ko_wav),
        "zh_wav": str(zh_wav),
        "vi_wav": str(vi_wav),
        "ko_requested": ko_requested,
        "zh_chunks": zh_chunks,
        "vi_chunks": vi_chunks,
        "pending": playback.pending_chunks(),
    }
    if routed:
        result["routes"] = list(routes)
        result["queued"] = list(done)             # languages handed over in THIS call
        if failures:
            result["failed"] = dict(failures)
            result["unclear"] = list(unclear)
            if "ko" in failures and ko_requested is not None:
                result["ko_requested"] = False

    nrf_state = _warn_if_nrf_not_ready(event)
    if nrf_state:
        result["nrf_config_state"] = nrf_state.get("state")

    def _ipc_text() -> str:
        if ko_requested is None:
            return "not requested (zone routing)" if "ko" not in failures else "UNCLEAR"
        return "requested" if ko_requested else "unavailable"

    def _pcm_text(chunks: int | None, language: str = "") -> str:
        if language in failures:
            return "FAILED"
        return "not requested (zone routing)" if chunks is None else f"{chunks} chunks"

    print("=" * 60)
    print("FAST PATH TRIGGERED")
    print("=" * 60)
    print("EVENT :", event)
    if routed:
        print("ROUTES:", "+".join(language.upper() for language in routes), f"(zone {str(zone).strip().upper()})")
    print("KO    :", ko_wav)
    print("ZH    :", zh_wav)
    print("VI    :", vi_wav)
    print("KO IPC:", _ipc_text())
    print("ZH PCM:", _pcm_text(zh_chunks, "zh") if routed else f"{zh_chunks} chunks")
    print("VI PCM:", _pcm_text(vi_chunks, "vi") if routed else f"{vi_chunks} chunks")
    for language, reason in failures.items():
        print(f"FAILED: {language.upper()} {reason}")
    print("QUEUE :", result["pending"])
    print("=" * 60)

    return result


# ---------------------------------------------------------------------------
# Journal (UI history / FAST PATH indicator).  Pure observation: with no journal
# configured, trigger_fast_path() is exactly the core function above.
# ---------------------------------------------------------------------------
DRAIN_START_DELAY_SEC = 0.3
DRAIN_POLL_SEC = 0.25
DRAIN_GRACE_SEC = 5.0


def _pending_slot_chunks() -> dict[str, int] | None:
    """ZH/VI output queue depth, or None when it cannot be observed."""
    try:
        value = get_auracast_playback().pending_slot_chunks()
    except Exception:
        return None
    if isinstance(value, dict) and all(isinstance(v, int) for v in value.values()):
        return value
    return None


def _watch_output_drain(journal, journal_id: str, started: float, expected_end: float, base: dict) -> None:
    """Record when the ZH/VI output queues run empty (PCM handed to the output device)."""
    try:
        time.sleep(DRAIN_START_DELAY_SEC)
        deadline = expected_end + DRAIN_GRACE_SEC
        while time.time() < deadline:
            pending = _pending_slot_chunks()
            if pending is None:
                return                                  # not observable here: say nothing
            if sum(pending.values()) == 0:
                journal.record(journal_id, "OUTPUT_DRAINED", drained_after_sec=round(time.time() - started, 2), **base)
                return
            time.sleep(DRAIN_POLL_SEC)
        if _pending_slot_chunks() is not None:
            journal.record(journal_id, "DRAIN_TIMEOUT", **base)
    except Exception:
        return


def trigger_fast_path(
    event: str,
    zone: object = None,
) -> dict[str, object]:
    """Fast Path entry point (see ``_trigger_fast_path_core``) plus stage journaling."""
    journal = get_journal()
    # ``zone`` is only forwarded when given, so every existing call is unchanged.
    core_args = (event,) if zone is None else (event, zone)
    name = str(event).strip().upper()
    context = current_context()
    journal_id = context.pop("journal_id", None) or new_journal_id(name)
    started = time.time()
    fast_path_timing.record(journal_id, "TRIGGER_START", fast_path_event=name,
                            zone=None if zone is None else str(zone),
                            detected_at=context.get("detected_at"))
    token = _ACTIVE_JOURNAL_ID.set(journal_id)
    try:
        if journal is None:
            try:
                result = _trigger_fast_path_core(*core_args)
            except Exception as error:
                fast_path_timing.record(journal_id, "FAILED", fast_path_event=name,
                                        error=f"{type(error).__name__}: {error}")
                raise
            _record_queued_timing(journal_id, name, started, result)
            return result
        return _trigger_fast_path_journaled(journal, journal_id, name, context, core_args, started)
    finally:
        _ACTIVE_JOURNAL_ID.reset(token)


def _record_queued_timing(journal_id: str, name: str, started: float, result: object) -> None:
    if not isinstance(result, dict):
        return
    ok = "event" in result
    stage = "QUEUED" if ok and not result.get("deduplicated") else ("DEDUPLICATED" if ok else "FAILED")
    now = time.time()
    fast_path_timing.record(
        journal_id, stage, fast_path_event=name,
        trigger_to_queued_ms=round((now - started) * 1000.0, 1),
        ko_requested=result.get("ko_requested"), zh_chunks=result.get("zh_chunks"),
        vi_chunks=result.get("vi_chunks"), routes=result.get("routes"),
        zone=result.get("zone"), building_mode=result.get("building_mode"),
        output_targets=result.get("output_targets"), outputs=result.get("outputs"),
        nrf_config_state=result.get("nrf_config_state"),
        error=None if ok else str(result.get("error") or result.get("status") or "")[:200] or None,
        note=None if not ok or result.get("deduplicated") else "큐 등록 ≠ 출력 시작 ≠ 수신기 재생")


def _trigger_fast_path_journaled(journal, journal_id: str, name: str, context: dict,
                                 core_args: tuple, started: float):
    base = {**context, "fast_path_event": name}
    try:
        journal.record(journal_id, "REQUESTED", **base)
    except Exception:
        pass
    try:
        result = _trigger_fast_path_core(*core_args)
    except Exception as error:
        fast_path_timing.record(journal_id, "FAILED", fast_path_event=name,
                                error=f"{type(error).__name__}: {error}")
        journal.record(journal_id, "FAILED", error=f"{type(error).__name__}: {error}", **base)
        raise
    _record_queued_timing(journal_id, name, started, result)

    try:
        if not isinstance(result, dict) or "event" not in result:
            detail = result.get("error") or result.get("status") if isinstance(result, dict) else None
            journal.record(journal_id, "FAILED", error=str(detail or "Fast Path가 요청을 거부함"), **base)
            return result
        routes = result.get("routes")
        routed = isinstance(routes, list) and bool(routes)
        queued = result.get("queued") if routed else None
        failed = result.get("failed") if routed else None
        with _state_lock:
            if result.get("building_mode"):
                output_targets = result.get("output_targets") or []
                window_end = max(
                    (_building_output_until[target] for target in output_targets
                     if target in _building_output_until), default=0.0)
            elif routed:
                if result.get("site_mode"):
                    window_end = _channel_busy_until["foreign"]
                else:
                    window_end = max(
                        (_channel_busy_until[_CHANNEL_OF[language]] for language in (queued or routes)),
                        default=0.0)
            else:
                window_end = _busy_until
            now_monotonic = _monotonic()
        expected_end = time.time() + max(0.0, window_end - now_monotonic)
        if routed:
            # only the languages handed over in this call (or requested, if deduplicated)
            base = {**base, "routes": list(queued) if queued else list(routes)}
        if result.get("building_mode"):
            base = {**base, "zone": result.get("zone"),
                    "output_targets": list(result.get("output_targets") or []),
                    "outputs": dict(result.get("outputs") or {})}
        if result.get("deduplicated"):
            journal.record(journal_id, "DEDUPLICATED", active_until=expected_end, **base)
            return result
        shown_routes = base.get("routes") if routed else None
        if not (routed and failed and not queued):
            journal.record(
                journal_id, "QUEUED",
                ko_requested=result.get("ko_requested"),
                zh_chunks=result.get("zh_chunks"), vi_chunks=result.get("vi_chunks"),
                active_until=expected_end, **base,
            )
            watch_foreign = (
                bool({"BIG0", "BIG1"} & set(result.get("output_targets") or []))
                if result.get("building_mode") else
                (result.get("site_mode") or not routed
                 or "zh" in shown_routes or "vi" in shown_routes)
            )
            if watch_foreign:
                # ZH/VI output queues are only watched when ZH/VI were actually queued.
                threading.Thread(
                    target=_watch_output_drain,
                    args=(journal, journal_id, started, expected_end, base),
                    name="sayfe-fast-path-drain-watch", daemon=True,
                ).start()
        if routed and failed:
            # Request refused / outcome unknown for some language: never shown as delivered.
            journal.record(
                journal_id, "FAILED",
                error="; ".join(f"{LANGUAGE_NAMES.get(k, k)}: {v}" for k, v in failed.items()),
                failed_channels=sorted(failed), unclear=list(result.get("unclear") or []),
                **{k: v for k, v in base.items() if k != "routes"},
            )
    except Exception:
        pass
    return result

