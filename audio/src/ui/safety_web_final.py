from __future__ import annotations

from flask import Flask, Response, jsonify, request, stream_with_context

from src.ui.vision_bridge import VisionStatusBridge, VisionMJPEGRelay, summarize_control_status
from src.events.fast_path_journal import fast_path_view, group_by_journal, summarize
from src.ui.translation_history import read_translation_archive
from src.ui import broadcast_view as bv
from src.ui import device_health as dh
from src.events import fast_path_timing
from pathlib import Path
from datetime import datetime, timezone
import csv
import json
import os
import signal
import subprocess
import threading
import time

from src.translation.language_support import blocked_broadcast_languages, broadcast_block_status
from src.audio.foreign_slots import request_assignment
from src.audio.broadcast_mode import (
    BroadcastMode,
    ModeChangeAborted,
    configure_transmitter_names,
    load_mode,
    parse_mode,
    save_mode,
    stop_transmitter,
)
from src.runtime_paths import OUTPUT_ROOT, PROJECT_ROOT, PYTHON_BIN, hardware_enabled, workspace_path


app = Flask(__name__)

ROOT = PROJECT_ROOT
LOG_CSV = OUTPUT_ROOT / "realtime_safe_path" / "safe_path_log.csv"
FINAL_UI_DIR = OUTPUT_ROOT / "final_ui"
VISION_STATUS_JSON = workspace_path(
    os.environ.get(
        "SAYFE_VISION_STATUS_JSON",
        str(FINAL_UI_DIR / "vision_status.json"),
    )
)
CONTROL_STATUS_JSON = workspace_path(
    os.environ.get(
        "SAYFE_CONTROL_STATUS_JSON",
        str(FINAL_UI_DIR / "control_status.json"),
    )
)
GAS_STATUS_JSON = workspace_path(
    os.environ.get(
        "SAYFE_GAS_STATUS_JSON",
        str(FINAL_UI_DIR / "gas_status.json"),
    )
)
EVENTS_JSONL = workspace_path(
    os.environ.get(
        "SAYFE_UI_EVENTS_JSONL",
        str(FINAL_UI_DIR / "events.jsonl"),
    )
)
ADMIN_MIC_STATE_JSON = FINAL_UI_DIR / "admin_mic_state.json"
VISION_STREAM_URL = os.environ.get("SAYFE_VISION_STREAM_URL", "").strip()
# Read-only Vision HTTP path. It never consumes event queues or performs control.
VISION_HTTP_ENABLED = hardware_enabled() and os.environ.get("SAYFE_VISION_HTTP_ENABLED", "1") == "1"
VISION_RESET_PIN = os.environ.get("SAYFE_VISION_RESET_PIN", "")
VISION_HTTP_HOST = os.environ.get("SAYFE_VISION_HTTP_HOST", "192.168.100.1")
VISION_HTTP_PORT = int(os.environ.get("SAYFE_VISION_HTTP_PORT", "5010"))
vision_http = VisionStatusBridge(host=VISION_HTTP_HOST, port=VISION_HTTP_PORT)
vision_relay = VisionMJPEGRelay(host=VISION_HTTP_HOST, port=VISION_HTTP_PORT)
NODE_TIMEOUT_SEC = float(os.environ.get("SAYFE_NODE_TIMEOUT_SEC", "3.0"))
UI_PORT = int(os.environ.get("SAYFE_UI_PORT", "15000"))
CONTROL_STATUS_SOURCE = os.environ.get("SAYFE_CONTROL_STATUS_SOURCE", "telemetry").strip().lower()
CONTROL_VISION_ENABLED = hardware_enabled() and CONTROL_STATUS_SOURCE == "vision_http"
CONTROL_HEARTBEAT_ENABLED = hardware_enabled() and CONTROL_STATUS_SOURCE == "vision_heartbeat"
# Selecting Vision is exclusive: a leftover BLE flag must not create a second central.
CONTROL_BLE_ENABLED = (hardware_enabled() and CONTROL_STATUS_SOURCE not in {"vision_http", "vision_heartbeat"}
                       and os.environ.get("SAYFE_CONTROL_BLE_ENABLED", "0") == "1")
UI_SESSION_STARTED_AT = datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")

# Read-only access to everything already stored (full history, demo main card). Nothing here
# writes, deletes or rotates any log / CSV / status file.  The store is rebuilt only when one of
# the source paths changes, so parsed files stay cached between polls.
_record_store_cache: tuple[tuple, bv.RecordStore] | None = None


def _record_store() -> bv.RecordStore:
    global _record_store_cache
    key = (str(LOG_CSV), str(EVENTS_JSONL), str(fast_path_timing.timing_path()), str(FINAL_UI_DIR))
    if _record_store_cache is None or _record_store_cache[0] != key:
        _record_store_cache = (key, bv.RecordStore(
            csv_path=LOG_CSV,
            events_path=EVENTS_JSONL,
            timing_path=fast_path_timing.timing_path(),
            gas_logs=[FINAL_UI_DIR / "gas_ble_auto.log", FINAL_UI_DIR / "gas_ble_auto.log.1"],
            project_root=PROJECT_ROOT,
            output_root=OUTPUT_ROOT,
        ))
    return _record_store_cache[1]


state = {
    "running": False,
    "languages": ["ko", "zh", "vi"],
    "started_at": None,
    "mic_session_id": None,
}

# The controller is launched only by /api/start. Keep an explicit initial
# value so /api/state works before the first broadcast request.
broadcast_process = None
_broadcast_lock = threading.RLock()
_broadcast_mode_lock = threading.Lock()
_MIC_SESSION_ATTR = "_sayfe_mic_session_id"

# Best-effort health check timestamps. These are only updated when the UI can
# directly verify a local condition. They never claim receiver-side success.
_health_last_seen: dict[str, str | None] = {
    "web": None,
    "audio": None,
    "nrf_usb_audio": None,
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="milliseconds")


def _read_json(path: Path) -> dict:
    try:
        with path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
        return parsed
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y%m%d_%H%M%S_%f", "%Y%m%d_%H%M%S"):
        try:
            parsed = datetime.strptime(text, fmt)
            return parsed.replace(tzinfo=datetime.now().astimezone().tzinfo)
        except Exception:
            continue
    return None


def _age_seconds(timestamp: str | None) -> float | None:
    parsed = _parse_time(timestamp)
    if parsed is None:
        return None
    now = datetime.now().astimezone()
    try:
        return max(0.0, (now - parsed.astimezone(now.tzinfo)).total_seconds())
    except Exception:
        return None


def _health_payload(path: Path) -> dict | None:
    """Distinguish an absent producer from an unreadable/malformed status file."""
    try:
        path.stat()
    except FileNotFoundError:
        return None
    except OSError:
        return {}
    return _read_json(path)


def _health_now() -> datetime:
    return datetime.now(timezone.utc)


def _telemetry_status(path: Path, *, now: datetime | None = None) -> dict:
    return dh.telemetry_health(
        _health_payload(path), now=now or _health_now(), timeout_sec=NODE_TIMEOUT_SEC,
        pid_alive=_pid_alive,
    )


def _control_link_view(path: Path, *, now: datetime | None = None) -> dict:
    if CONTROL_HEARTBEAT_ENABLED:
        payload = _health_payload(VISION_STATUS_JSON)
        return dh.control_heartbeat_health(
            payload, control=summarize_control_status(payload if isinstance(payload, dict) else {}),
            now=now or _health_now(), node_timeout_sec=NODE_TIMEOUT_SEC, pid_alive=_pid_alive,
        )
    if CONTROL_VISION_ENABLED:
        # Never fall back to an old local file when the authoritative Vision
        # observation is missing or faulty. Polling is owned by the background bridge.
        return dh.control_vision_health(
            vision_http.snapshot(), now=now or _health_now(),
            timeout_sec=vision_http.stale_sec, heartbeat_timeout_sec=3.0,
        )
    if not CONTROL_BLE_ENABLED:
        return _telemetry_status(path, now=now)
    # An enabled monitor with no output is a missing observation, never an
    # optional/unconfigured device. Legacy ONLINE files cannot satisfy it.
    result = dh.control_ble_health(
        _health_payload(path), now=now or _health_now(), timeout_sec=NODE_TIMEOUT_SEC,
        pid_alive=_pid_alive,
    )
    result["configured"] = True
    return result


def _vision_link_view(path: Path, *, now: datetime | None = None) -> dict:
    return dh.vision_health(
        _health_payload(path), now=now or _health_now(),
        node_timeout_sec=NODE_TIMEOUT_SEC, pid_alive=_pid_alive,
    )


def _pid_alive(pid) -> bool:
    try:
        return int(pid) > 0 and Path(f"/proc/{int(pid)}").exists()
    except Exception:
        return False


def _gas_link_view(path: Path, *, now: datetime | None = None) -> dict:
    return dh.gas_health(
        _health_payload(path), now=now or _health_now(),
        node_timeout_sec=NODE_TIMEOUT_SEC, pid_alive=_pid_alive,
    )


def _nrf_usb_audio_present() -> bool:
    """Best-effort local USB-audio presence check; not a receiver ACK."""
    try:
        text = Path("/proc/asound/cards").read_text(encoding="utf-8", errors="ignore")
        # The proven production sink is CARD=Audio. Keep this deliberately
        # conservative; the UI labels the result USB AUDIO, not RECEIVED.
        return "[Audio" in text or " Audio " in text or "CARD=Audio" in text
    except Exception:
        return False


def _btd700_usb_audio_present() -> bool:
    """Local ALSA presence of the Sennheiser BTD 700 (card name B700); not a broadcast/receiver check."""
    try:
        text = Path("/proc/asound/cards").read_text(encoding="utf-8", errors="ignore")
        return "[B700" in text or "BTD 700" in text
    except Exception:
        return False


def _row_is_current_ui_session(row: dict) -> bool:
    row_time = _parse_time(row.get("timestamp"))
    session_time = _parse_time(UI_SESSION_STARTED_AT)

    return (
        row_time is not None
        and session_time is not None
        and row_time >= session_time
    )


def read_latest():
    if not LOG_CSV.exists():
        return None

    try:
        with LOG_CSV.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = [
                row
                for row in csv.DictReader(handle)
                if _row_is_current_ui_session(row)
            ]

        return rows[-1] if rows else None

    except Exception:
        return None


def read_history(limit=10):
    if not LOG_CSV.exists():
        return []

    try:
        with LOG_CSV.open("r", encoding="utf-8-sig", newline="") as handle:
            rows = [
                row
                for row in csv.DictReader(handle)
                if _row_is_current_ui_session(row)
            ]

        return list(reversed(rows[-limit:]))

    except Exception:
        return []


def _controller_running() -> bool:
    global broadcast_process

    with _broadcast_lock:
        process = broadcast_process
        if process is None:
            state["running"] = False
            state["mic_session_id"] = None
            return False

        if process.poll() is None:
            state["running"] = True
            process_session_id = getattr(process, _MIC_SESSION_ATTR, None)
            if process_session_id:
                state["mic_session_id"] = process_session_id
            return True

        state["running"] = False
        state["mic_session_id"] = None
        broadcast_process = None
        return False


def _write_admin_mic_state(
    status: str,
    pid: int | None,
    session_id: str | None,
) -> None:
    FINAL_UI_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "status": status,
        "pid": pid,
        "session_id": session_id,
        "timestamp": _now_iso(),
    }
    temporary = ADMIN_MIC_STATE_JSON.with_name(
        f".{ADMIN_MIC_STATE_JSON.name}.{os.getpid()}.{time.time_ns()}.tmp"
    )
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )
    os.replace(temporary, ADMIN_MIC_STATE_JSON)


def _admin_mic_state(running: bool) -> dict:
    with _broadcast_lock:
        process = broadcast_process
        if (
            not running
            or process is None
            or process.poll() is not None
        ):
            return {"status": "stopped", "timestamp": None}

        process_session_id = getattr(process, _MIC_SESSION_ATTR, None)
        if process_session_id:
            state["mic_session_id"] = process_session_id
        session_id = state.get("mic_session_id")
        if not session_id:
            return {"status": "starting", "timestamp": None}

        data = _read_json(ADMIN_MIC_STATE_JSON)
        if (
            data.get("pid") != process.pid
            or data.get("session_id") != session_id
        ):
            return {"status": "starting", "timestamp": None}

        status = str(data.get("status") or "starting").strip().lower()
        if status not in {
            "starting",
            "ready",
            "requested",
            "listening",
            "processing",
            "stopped",
        }:
            status = "starting"
        elif status == "stopped":
            # A live controller can expose "stopped" only during its final
            # teardown window. Reserve MIC OFF for a controller that poll()
            # confirms has actually exited.
            status = "starting"

        return {
            "status": status,
            "timestamp": data.get("timestamp"),
        }


def _safe_float(value):
    try:
        return float(value)
    except Exception:
        return None


def _audio_language_status(latest: dict | None, lang: str, running: bool) -> str:
    if lang not in state.get("languages", []):
        return "OFF"
    if latest:
        status = str(latest.get("status") or "").strip().lower()
        if status == "translation_blocked" and lang in ("zh", "vi"):
            return "BLOCKED"
        if status == "stt_dropped":
            return "STT DROP"
        if status == "ok":
            if lang == "ko":                 # BTD700 carries the unmodified Korean source speech
                return "LAST OK" if (latest.get("stt_raw") or latest.get("stt_corrected")) else "READY" if running else "SELECTED"
            if latest.get(lang):
                return "LAST OK"
    return "READY" if running else "SELECTED"


def _audio_view(latest: dict | None, running: bool) -> dict:
    latest = latest or {}
    return {
        "running": running,
        "languages": state.get("languages", []),
        "stt_raw": latest.get("stt_raw") or "",
        "stt_corrected": latest.get("stt_corrected") or "",
        "zh": latest.get("zh") or "",
        "vi": latest.get("vi") or "",
        "status": latest.get("status") or ("running" if running else "ready"),
        "all_safe": latest.get("all_safe"),
        "fallback_used": latest.get("fallback_used"),
        "timestamp": latest.get("timestamp"),
        "latency": {
            "stt": _safe_float(latest.get("stt_sec")),
            "translation": _safe_float(latest.get("translation_sec")),
            "tts": _safe_float(latest.get("tts_wall_sec")),
            "e2e": _safe_float(latest.get("post_utterance_total_sec")),
        },
        "language_status": {
            "ko": _audio_language_status(latest, "ko", running),
            "zh": _audio_language_status(latest, "zh", running),
            "vi": _audio_language_status(latest, "vi", running),
        },
    }


def _event_name(vision: dict, gas: dict) -> str:
    for source in (vision, gas):
        value = source.get("event") or source.get("hazard_event")
        if value:
            return str(value)
    return "NONE"


def _build_final_state() -> dict:
    running = _controller_running()
    latest = read_latest()
    observed_at = _health_now()
    vision_meta = _vision_link_view(VISION_STATUS_JSON, now=observed_at)
    control_meta = _control_link_view(CONTROL_STATUS_JSON, now=observed_at)
    gas_link = _gas_link_view(GAS_STATUS_JSON, now=observed_at)
    vision = vision_meta["data"]
    final_risk = vision.get("final_risk") if isinstance(vision.get("final_risk"), dict) else {}
    control = control_meta["data"]
    gas = gas_link["data"]
    gas_normal = gas_link["status"] == "NORMAL"

    vision_link_status = vision_meta["status"]
    vision_online = vision_meta["online"]
    vision_detail = vision_meta["detail"]
    nrf_present = _nrf_usb_audio_present()
    btd700_present = _btd700_usb_audio_present()

    now = _now_iso()
    _health_last_seen["web"] = now
    if running:
        _health_last_seen["audio"] = now
    if nrf_present:
        _health_last_seen["nrf_usb_audio"] = now

    stream_url = (
        vision.get("stream_url")
        or vision.get("frame_url")
        or VISION_STREAM_URL
        or ""
    )

    # HTTP risk is a separate READ-ONLY observation, not a received emergency
    # event. Heartbeat is still the independent health source of truth.
    vision_observation = vision_http.snapshot() if VISION_HTTP_ENABLED else {
        "available": False, "fresh": False, "risk": "UNKNOWN", "site_state": "UNKNOWN",
        "observation": "DISABLED", "cameras": {}, "persons": [], "error": "Vision HTTP disabled",
    }
    stream_health = vision_relay.snapshot() if VISION_HTTP_ENABLED else {}

    event = _event_name(vision, gas)
    event_active = event not in ("", "NONE", "SAFE", "NORMAL")

    margin_value = vision.get("decision_margin")
    if margin_value is None:
        margin_value = vision.get("margin")
    margin_unit = vision.get("margin_unit") or vision.get("unit") or ""
    threshold = vision.get("threshold")
    threshold_unit = vision.get("threshold_unit") or margin_unit

    reported_reason = vision.get("reason")
    if not event_active and reported_reason == vision.get("detail"):
        # Some receivers mirror their health detail into reason. Keep current
        # health text consistent without replacing an actual danger reason.
        reported_reason = vision_detail
    risk_reason = (
        reported_reason
        or vision.get("decision_reason")
        or gas.get("reason")
        or ("위험 이벤트가 활성화되었습니다." if event_active else "현재 활성 위험 이벤트가 없습니다.")
    )

    # ---- demo screen view-models (read-only; derived from the data above and the stored logs)
    now_epoch = time.time()
    mic_status = str(_admin_mic_state(running).get("status") or "stopped")
    vision_danger = bool(
        vision_observation.get("available") and vision_observation.get("fresh")
        and (vision_observation.get("risk") == "DANGER" or vision_observation.get("hazard_latched") is True)
    )
    site_plan = bv.load_site_plan(PROJECT_ROOT)
    journal_groups = bv.describe_groups(
        _read_event_jsonl(400), now=now_epoch,
        evidence=bv.read_write_evidence(fast_path_timing.timing_path()),
        texts=bv.load_fast_path_texts(PROJECT_ROOT), plan=site_plan,
    )
    admin_view = bv.describe_admin_row(latest, now=now_epoch, allowed_root=OUTPUT_ROOT) if latest else None
    broadcast_view = bv.build_broadcast_view(
        now=now_epoch, groups=journal_groups, running=running, mic_status=mic_status, admin=admin_view,
        # Device link freshness is no longer promoted to a UI watchdog alarm.
        # Event bridges retain their own input-validity checks before playback.
        problems=[], vision_danger=vision_danger,
    )
    devices = bv.build_devices(
        vision={}, gas={}, control_node_status=None, running=running,
        emergency=broadcast_view["mode"] == "emergency",
        on_air=bool(broadcast_view["pulse"]),   # only a confirmed PCM write / estimated TTS window; a queue entry alone is not "on air"
        nrf_usb_present=nrf_present,
    )
    # Keep event sources visible without presenting link-health watchdog states.
    devices[0] = {"key": "vision", "name": "VISION", "label": "이벤트 입력",
                  "tone": "idle", "note": "폭발음·굴착기 이벤트 입력"}
    devices[2] = {"key": "gas", "name": "GAS BLE", "label": "이벤트 입력",
                  "tone": "idle", "note": "ESP32 가스 이벤트 입력"}
    devices[3] = {"key": "control", "name": "CONTROL", "label": "Vision 경유",
                  "tone": "idle", "note": "굴착기 이벤트는 Vision 이벤트 경로 사용"}

    current_routing = "현재 적용: 이벤트·마이크 음성 전체 출력 · 한국어→BTD700 · 중국어→BIG 0 · 베트남어→BIG 1"
    site_plan_view = {
        "sites": [{"zone": z, "building": v["building"], "languages": v["languages"]}
                  for z, v in sorted(site_plan["sites"].items())],
        "applied": True,
        "current": current_routing,
    }

    return {
        "broadcast": broadcast_view,
        "devices": devices,
        "site_plan": site_plan_view,
        "channels": bv.build_channels(btd700_present=btd700_present, nrf_present=nrf_present),
        "running": running,
        "languages": state.get("languages", []),
        "broadcast_mode": load_mode()[0].public(),
        "latest": latest,
        "audio": _audio_view(latest, running),
        "mic": _admin_mic_state(running),
        "system": {
            "status": (
                "EMERGENCY" if event_active else
                "VISION DANGER" if vision_observation.get("available") and vision_observation.get("risk") == "DANGER" else
                "ON AIR" if running else "NORMAL"
            ),
            "timestamp": now,
        },
        "vision": {
            "configured": vision_meta["configured"],
            "online": vision_online,
            "link_status": vision_link_status,
            "link_detail": vision_detail,
            "last_update": vision_meta["timestamp"],
            "age_sec": vision_meta["age_sec"],
            "last_heartbeat_at": vision.get("last_heartbeat_at"),
            "heartbeat_age_sec": vision_meta["heartbeat_age_sec"],
            "reported_heartbeat_age_sec": vision.get("heartbeat_age_sec"),
            "status_published_at": vision_meta["published_at"],
            "status_publish_age_sec": vision_meta["publish_age_sec"],
            "heartbeat_timeout_sec": vision.get("heartbeat_timeout_sec"),
            "heartbeat_seq": vision.get("heartbeat_seq"),
            "camera_ok": vision.get("camera_ok"),
            "inference_ok": vision.get("inference_ok"),
            "fault_component": vision_meta["fault_component"],
            "fault_reason": vision_meta["fault_reason"],
            "recovery_history": vision_meta["recovery_history"],
            "history_note": vision_meta["history_note"],
            "manual_reset_required": vision.get("manual_reset_required"),
            "recovery_pending": vision.get("recovery_pending"),
            "control_reenable_allowed": bool(
                vision.get("control_reenable_allowed", False)
            ),
            "stream_url": stream_url,
            "event": event,
            "event_active": event_active,
            "reason": risk_reason,
            "confidence": vision.get("confidence"),
            "person_detected": vision.get("person_detected"),
            "equipment_detected": vision.get("equipment_detected"),
            "margin_value": margin_value,
            "margin_unit": margin_unit,
            "threshold": threshold,
            "threshold_unit": threshold_unit,
            "zone": vision.get("zone") or vision.get("danger_zone") or final_risk.get("zone") or "",
        },
        "vision_observation": vision_observation,
        "vision_reset": {"enabled": VISION_HTTP_ENABLED and len(VISION_RESET_PIN) >= 6, "scope": "VISION_LATCH_ONLY"},
        "vision_streams": stream_health,
        "control": {
            "configured": control_meta["configured"],
            "monitor_enabled": CONTROL_HEARTBEAT_ENABLED or CONTROL_VISION_ENABLED or CONTROL_BLE_ENABLED,
            "source": control_meta.get("source") or control.get("source"),
            "source_endpoint": (f"tcp://{os.environ.get('SAYFE_VISION_HEARTBEAT_BIND', '192.168.100.2')}:{os.environ.get('SAYFE_VISION_HEARTBEAT_PORT', '8766')}" if CONTROL_HEARTBEAT_ENABLED
                                else f"http://{VISION_HTTP_HOST}:{VISION_HTTP_PORT}/api/status" if CONTROL_VISION_ENABLED else None),
            "source_file": str(VISION_STATUS_JSON) if CONTROL_HEARTBEAT_ENABLED else None,
            "input_path": control.get("input_path"),
            "direct_ble_enabled": CONTROL_BLE_ENABLED,
            "online": control_meta["online"],
            "link_status": control_meta["status"],
            "link_detail": control_meta["detail"],
            "ble_connected": control.get("ble_connected") if CONTROL_VISION_ENABLED or CONTROL_HEARTBEAT_ENABLED else control.get("connected"),
            "reported_connected": control.get("connected"),
            "reported_online": control.get("online"),
            "reported_status": control.get("status"),
            "connection_state": control.get("connection_state"),
            "heartbeat_status": control.get("heartbeat_status"),
            "heartbeat_count": control.get("heartbeat_count"),
            "device_name": control.get("device_name"),
            "observed_name": control.get("observed_name"),
            "device_address": control.get("device_address"),
            "heartbeat_at": control.get("heartbeat_at"),
            "heartbeat_age_sec": control_meta.get("heartbeat_age_sec"),
            "heartbeat_timeout_sec": control_meta.get("heartbeat_timeout_sec"),
            "status_publish_age_sec": control_meta["publish_age_sec"],
            "receiver_heartbeat_age_sec": control_meta.get("receiver_heartbeat_age_sec"),
            "transport_available": control_meta.get("transport_available"),
            "last_error": control.get("last_error"),
            "source_error": control_meta.get("source_error"),
            "ack_verified": False if control.get("source") == "control_ble" else control.get("ack_verified"),
            "last_sent": control.get("last_sent"),
            "command": control.get("command"),
            "pending": control.get("pending"),
            "episode_id": control.get("episode_id"),
            "hazard_latched": control.get("hazard_latched"),
            "restriction_required": control.get("restriction_required"),
            "request": control.get("request") or control.get("cmd") or control.get("command") or control.get("last_sent") or "-",
            "gate": control.get("gate") or control.get("gate_state") or "-",
            "equipment": control.get("equipment") or control.get("equipment_state") or "-",
            "reset": control.get("reset") if "reset" in control else control.get("reset_required"),
            "last_update": control_meta["timestamp"],
        },
        "gas": {
            "configured": gas_link["status"] != "NO_FILE",
            "online": gas_normal,
            "link_status": gas_link["status"],
            "link_detail": gas_link["detail"],
            "ble_connected": gas.get("ble_connected"),
            "last_update": gas.get("last_valid_rx_at"),
            "last_valid_rx_at": gas.get("last_valid_rx_at"),
            "status_published_at": gas_link["published_at"],
            "status_publish_age_sec": gas_link["publish_age_sec"],
            "seconds_since_valid_rx": gas_link["seconds_since_valid_rx"],
            "reported_seconds_since_valid_rx": gas.get("seconds_since_valid_rx"),
            "rx_timeout_sec": gas_link["rx_timeout_sec"],
            "rx_timeout_enabled": gas_link["rx_timeout_enabled"],
            "last_error": gas.get("last_error"),
            "state": gas.get("gas_state") or "UNKNOWN",
            "esp_status": gas.get("esp_status") or "-",
            "value": gas.get("mq"),
            "motor": gas.get("motor"),
            "ble_link_state": gas.get("ble_link_state") or "-",
            "danger_evaluation_enabled": bool(
                gas.get("danger_evaluation_enabled", False)
            ),
            "notify_interval_sample_count": gas.get("notify_interval_sample_count"),
            "notify_interval_mean_sec": gas.get("notify_interval_mean_sec"),
            "notify_interval_p95_sec": gas.get("notify_interval_p95_sec"),
            "notify_interval_max_sec": gas.get("notify_interval_max_sec"),
            "timeout_to_mean_ratio": gas.get("timeout_to_mean_ratio"),
        },
        "fast_path": fast_path_view(_read_event_jsonl(400), time.time(), running),
        "telemetry": {
            "vision_status_json": str(VISION_STATUS_JSON),
            "control_status_json": str(CONTROL_STATUS_JSON),
            "control_status_json_active": not (CONTROL_VISION_ENABLED or CONTROL_HEARTBEAT_ENABLED),
            "control_status_source": "vision_heartbeat" if CONTROL_HEARTBEAT_ENABLED else "vision_http" if CONTROL_VISION_ENABLED else "local_file",
            "gas_status_json": str(GAS_STATUS_JSON),
            "events_jsonl": str(EVENTS_JSONL),
        },
    }


def _read_event_jsonl(limit=40) -> list[dict]:
    if not EVENTS_JSONL.exists():
        return []
    rows: list[dict] = []
    try:
        with EVENTS_JSONL.open("r", encoding="utf-8") as handle:
            for line in handle:
                text = line.strip()
                if not text:
                    continue
                try:
                    item = json.loads(text)
                except Exception:
                    continue
                if isinstance(item, dict) and _row_is_current_ui_session(item):
                    rows.append(item)
    except Exception:
        return []
    return rows[-limit:]


def _event_sort_key(item: dict) -> float:
    parsed = _parse_time(item.get("timestamp"))
    return parsed.timestamp() if parsed is not None else 0.0


def _build_events(limit=12) -> list[dict]:
    events = []
    journal_rows = _read_event_jsonl(400)
    for records in group_by_journal(journal_rows).values():
        events.append(summarize(records))
    for item in journal_rows:
        if item.get("journal_id"):
            continue
        events.append({
            "timestamp": item.get("timestamp") or "",
            "level": item.get("level") or "INFO",
            "source": item.get("source") or "System",
            "message": item.get("message") or item.get("event") or "",
            "detail": item.get("detail") or "",
            "duration": item.get("duration") or "",
        })

    for row in read_history(20):
        status = str(row.get("status") or "").strip()
        level = "INFO"
        message = "관리자 다국어 방송 처리"
        if status == "translation_blocked":
            level = "BLOCK"
            message = "안전 검증 미통과 — 외국어 TTS 차단"
        elif status == "stt_dropped":
            level = "DROP"
            message = "저신뢰/저정보 STT 입력 차단"
        elif status == "ok":
            message = "관리자 다국어 방송 완료"
        detail_parts = []
        if row.get("stt_raw"):
            detail_parts.append(row.get("stt_raw"))
        if row.get("post_utterance_total_sec"):
            detail_parts.append(f"E2E {row.get('post_utterance_total_sec')}s")
        events.append({
            "timestamp": row.get("timestamp") or "",
            "level": level,
            "source": "Audio",
            "message": message,
            "detail": " · ".join(detail_parts),
            "duration": row.get("post_utterance_total_sec") or "",
        })

    events.sort(key=_event_sort_key, reverse=True)
    return events[:limit]


HTML = r"""
<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>SAYFE | 다국어 안전방송 시스템</title>
<style>
:root {
    --bg: #eef1f5; --card: #ffffff; --text: #0f1319; --muted: #475569; --line: #cfd8e3;
    --accent: #3d5f94; --accent-pale: #e8eef8;
    --green: #15803d; --green-bg: #ecfdf3; --green-line: #4ade80;
    --red: #b91c1c; --red-strong: #d81e1e; --red-bg: #fef2f2; --red-line: #f87171;
    --amber: #b45309; --amber-bg: #fffbeb; --amber-line: #fbbf24;
    --idle: #475569; --idle-bg: #f8fafc;
    --font: "Noto Sans CJK KR", "Noto Sans KR", "Malgun Gothic", "Noto Sans CJK SC", "DejaVu Sans", sans-serif;
    --font-vi: "DejaVu Sans", "Noto Sans", "Noto Sans CJK KR", sans-serif;
    /* presentation sizes: designed for 1920x1080, scale with screen height, never below the floor */
    --bs: 1;
    --fs-title: calc(clamp(38px, 6.8vh, 80px) * var(--bs));
    --fs-status: clamp(20px, 2.8vh, 32px);
    --fs-banner: calc(clamp(32px, 6.4vh, 76px) * var(--bs));
    --fs-badge: clamp(20px, 2.9vh, 34px);
    --fs-sub: calc(clamp(20px, 3.3vh, 40px) * var(--bs));
    --fs-text: clamp(16px, min(2.7vh, 1.55vw), 32px);   /* emergency sentences: was clamp(18px, 4.4vh, 50px) = 47px at 1080p and clipped */
    --fs-dev: clamp(26px, 3.7vh, 40px);         /* device status value: the first thing to read */
    --fs-devname: clamp(17px, 2.7vh, 30px);    /* device name */
    --fs-ev: clamp(16px, 1.9vh, 21px);
    --fs-btn: clamp(18px, 2.4vh, 26px);
}
* { box-sizing: border-box; }
html, body { height: 100%; margin: 0; background: var(--bg); color: var(--text); font-family: var(--font); }
button { font-family: inherit; }
[hidden] { display: none !important; }
.app { min-height: 100vh; padding: 10px 16px 12px; display: grid; grid-template-rows: auto minmax(min-content, 1fr); gap: 10px; }   /* grows with content: nothing is cut at a fixed 100vh */

/* ---------- header ---------- */
.topbar { display: flex; justify-content: space-between; align-items: center; gap: 14px; flex-wrap: wrap; }
.brand { font-size: clamp(24px, 3.2vh, 38px); font-weight: 900; letter-spacing: .5px; white-space: nowrap; }
.brand .accent { color: var(--accent); }
.brand .sep { margin: 0 .5em; color: #9aa5b5; font-weight: 400; }
.brand .sub { font-size: .72em; font-weight: 800; color: #26303f; }
.pills { display: flex; gap: 8px; flex-wrap: wrap; }
.pill { display: inline-flex; align-items: center; gap: 8px; background: #fff; border: 1px solid var(--line); border-radius: 999px; padding: 5px 16px; font-size: clamp(14px, 1.9vh, 21px); font-weight: 900; }
.dot { width: .75em; height: .75em; border-radius: 50%; background: #94a3b8; flex: none; }
.pill[data-tone="ok"] .dot { background: var(--green); }
.pill[data-tone="live"] .dot, .pill[data-tone="bad"] .dot { background: var(--red-strong); }
.pill[data-tone="idle"] .dot { background: #64748b; }
.pill[data-tone="warn"] .dot { background: #d97706; }
.pill[data-tone="bad"] { border-color: var(--red-line); color: var(--red); }
.pill[data-tone="warn"] { border-color: var(--amber-line); color: var(--amber); }

/* ---------- 2x2 board: 65:35 columns, ~60:35 rows ---------- */
.board { display: grid; grid-template-columns: minmax(0, 65fr) minmax(0, 35fr); grid-template-rows: minmax(min-content, 1fr) auto; gap: 12px; min-height: 0; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 14px; padding: 12px 16px; min-height: 0; min-width: 0; }
.card-title { font-size: clamp(16px, 2.1vh, 24px); font-weight: 900; color: #26303f; margin: 0; }

/* ---------- main card: colour band (type / place / status) + white sentence area ---------- */
.main-card { grid-column: 1; grid-row: 1; padding: 0; display: flex; flex-direction: column; overflow: visible; border: 3px solid var(--line); }   /* was overflow:hidden: it clipped the sentences */
.main-card[data-tone="general"] { border-color: var(--green); }
.main-card[data-tone="emergency"] { border-color: var(--red-strong); }
.main-card[data-tone="warn"] { border-color: #d97706; }
.main-band { flex: 1 1 auto; justify-content: center; border-radius: 11px 11px 0 0; padding: 10px 24px 12px; background: #e2e8f0; color: #1e293b; display: flex; flex-direction: column; gap: 6px; }
.main-card[data-tone="general"] .main-band { background: var(--green); color: #fff; }
.main-card[data-tone="emergency"] .main-band { background: var(--red-strong); color: #fff; }
.main-card[data-tone="warn"] .main-band { background: #d97706; color: #fff; }
.main-head { display: flex; align-items: center; gap: 14px; }
.speaker { flex: none; color: currentColor; opacity: .55; }
.speaker .wave { opacity: 0; }
.main-card[data-tone="general"] .speaker .wave, .main-card[data-tone="emergency"] .speaker .wave { opacity: .3; }
.main-card.pulse .speaker .wave { animation: wave 1.1s ease-in-out infinite; }
.main-card.pulse .speaker .w2 { animation-delay: .2s; }
.main-card.pulse .speaker .w3 { animation-delay: .4s; }
@keyframes wave { 0%, 100% { opacity: .15; } 50% { opacity: 1; } }
.badge { font-size: var(--fs-badge); font-weight: 900; padding: 2px 16px; border-radius: 10px; background: rgba(255,255,255,.95); color: #1e293b; }
.main-card[data-tone="general"] .badge { color: var(--green); }
.main-card[data-tone="emergency"] .badge { color: var(--red-strong); }
.main-card[data-tone="warn"] .badge { color: #b45309; }
.status-banner { margin-top: 8px; display: flex; align-items: center; justify-content: center; gap: clamp(12px, 1.6vh, 22px); width: 100%; padding: calc(clamp(10px, 2.1vh, 26px) * var(--bs)) 24px; border-radius: 16px; background: #f1f5f9; color: var(--idle); box-shadow: 0 3px 0 rgba(0,0,0,.18); }
.main-card[data-tone="emergency"] .status-banner { background: #fff; color: var(--red-strong); }
.main-card[data-tone="general"] .status-banner { background: #fff; color: var(--green); }
.main-card[data-tone="warn"] .status-banner { background: #fff; color: #b45309; }
.status-banner .speaker { width: calc(clamp(46px, 7.8vh, 92px) * var(--bs)); height: calc(clamp(46px, 7.8vh, 92px) * var(--bs)); opacity: 1; }
.status-text { font-size: var(--fs-banner); font-weight: 900; line-height: 1.1; text-align: center; overflow-wrap: anywhere; }
.main-title { font-size: var(--fs-title); font-weight: 900; line-height: 1.1; margin: 2px 0 0; overflow-wrap: anywhere; }
.main-sub { font-size: var(--fs-sub); font-weight: 800; opacity: .96; overflow-wrap: anywhere; }
.main-loc { font-size: var(--fs-sub); font-weight: 900; }
.main-loc.unknown { text-decoration: underline wavy rgba(255,255,255,.8); }
.main-basis { font-size: clamp(12px, 1.5vh, 17px); opacity: .9; margin-top: 2px; }
.out-panel { margin: calc(10px * var(--bs)) 20px 0; }
.out-title { font-weight: 900; font-size: calc(clamp(14px, 1.9vh, 21px) * var(--bs)); margin-bottom: 6px; }
.out-title.global { color: var(--red); }
.out-grid { display: grid; grid-template-columns: repeat(3, 1fr); gap: 10px; }
.out-cell { border: 2px solid var(--line, #c9d3e0); border-top-width: 6px; border-radius: 10px; padding: 6px 10px; min-width: 0; }
.out-cell .o-ch { font-weight: 900; font-size: calc(clamp(16px, 2.3vh, 26px) * var(--bs)); overflow-wrap: anywhere; }
.out-cell .o-dev, .out-cell .o-meta { font-size: calc(clamp(12px, 1.6vh, 18px) * var(--bs)); opacity: .85; }
.out-cell .o-state { font-weight: 900; font-size: calc(clamp(14px, 1.9vh, 21px) * var(--bs)); }
.out-cell[data-tone="live"] { border-top-color: var(--red-strong); background: var(--red-bg); }
.out-cell[data-tone="live"] .o-state { color: var(--red); }
.out-cell[data-tone="ok"] { border-top-color: #2e9e5b; }
.out-cell[data-tone="bad"] { border-top-color: var(--red-strong); } .out-cell[data-tone="bad"] .o-state { color: var(--red); }
.out-cell[data-tone="warn"] { border-top-color: var(--amber-line); } .out-cell[data-tone="warn"] .o-state { color: var(--amber); }
.out-cell[data-tone="none"] { opacity: .55; }
.out-note { margin-top: 4px; font-size: calc(clamp(11px, 1.4vh, 15px) * var(--bs)); opacity: .8; }
@media (max-width: 900px) { .out-grid { grid-template-columns: 1fr; } }
.route-warn { margin: calc(10px * var(--bs)) 20px 0; background: var(--amber-bg); border: 2px solid var(--amber-line); color: var(--amber); border-radius: 10px; padding: calc(6px * var(--bs)) 12px; font-weight: 900; font-size: calc(clamp(14px, 1.9vh, 21px) * var(--bs)); }
.sentence-area { flex: 0 0 auto; padding: 12px 16px 10px; display: flex; flex-direction: column; gap: 6px; background: #fff; border-radius: 0 0 11px 11px; }
.lang-grid { flex: 0 0 auto; display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 12px; align-items: stretch; }
.lang-card { background: #f8fafc; border: 2px solid var(--line); border-radius: 12px; padding: 10px 14px; min-width: 0; display: flex; flex-direction: column; gap: 6px; }
.main-card[data-tone="emergency"] .lang-card[data-role="broadcast"] { border-color: var(--red-strong); background: var(--red-bg); }
.main-card[data-tone="general"] .lang-card[data-role="broadcast"] { border-color: var(--green); background: var(--green-bg); }
.lang-card[data-role="reference"] { border-style: dashed; background: #f1f5f9; }
.lang-card[data-role="none"] { opacity: .6; background: #f1f5f9; }
.lang-head { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.lang-name { font-size: clamp(14px, 1.9vh, 22px); font-weight: 900; color: var(--accent); }
.lang-tag { font-size: clamp(12px, 1.6vh, 19px); font-weight: 900; color: var(--muted); }
.lang-card[data-role="broadcast"] .lang-tag { color: var(--green); }
.main-card[data-tone="emergency"] .lang-card[data-role="broadcast"] .lang-tag { color: var(--red); }
.lang-text { flex: 0 0 auto; font-size: var(--fs-text); line-height: 1.5; font-weight: 700; overflow-wrap: anywhere; word-break: keep-all; overflow: visible; hyphens: none; }
.lang-text.empty { color: #7b8696; font-weight: 500; font-size: clamp(15px, 2vh, 22px); }
.lang-text[lang="zh-CN"] { word-break: break-all; }
.lang-text[lang="vi"] { font-family: var(--font-vi); word-break: normal; }
.sentence-note { font-size: clamp(12px, 1.5vh, 17px); color: var(--muted); }
.sentence-note:empty { display: none; }
.hint { font-size: clamp(12px, 1.5vh, 17px); color: var(--muted); }
.hint:empty { display: none; }

/* ---------- devices: 2-column cards ---------- */
.device-card { grid-column: 2; grid-row: 1; display: flex; flex-direction: column; gap: 8px; }
.device-grid { flex: 1; min-height: 0; display: grid; grid-template-columns: 1fr 1fr; grid-auto-rows: minmax(0, 1fr); gap: 10px; }
.dev { display: flex; flex-direction: column; justify-content: center; align-items: center; gap: 6px; text-align: center; border: 1px solid var(--line); border-top: 8px solid #cbd5e1; border-radius: 12px; padding: 6px 8px; background: #fff; min-height: 0; min-width: 0; }
.dev:last-child:nth-child(odd) { grid-column: 1 / -1; }
.dev .name { width: 100%; text-align: center; white-space: nowrap; font-size: var(--fs-devname); font-weight: 800; line-height: 1.1; color: var(--muted); letter-spacing: .3px; }
.dev .label { width: 100%; text-align: center; white-space: nowrap; font-size: var(--fs-dev); font-weight: 900; line-height: 1.1; }
.dev[data-tone="ok"] { border-top-color: var(--green); } .dev[data-tone="ok"] .label { color: var(--green); }
.dev[data-tone="live"] { border-top-color: var(--red-strong); background: var(--red-bg); } .dev[data-tone="live"] .label { color: var(--red); }
.dev[data-tone="idle"] { border-top-color: #94a3b8; } .dev[data-tone="idle"] .label { color: var(--idle); }
.dev[data-tone="warn"] { border-top-color: #d97706; background: var(--amber-bg); } .dev[data-tone="warn"] .label { color: var(--amber); }
.dev[data-tone="bad"] { border-top-color: var(--red-strong); background: var(--red-bg); } .dev[data-tone="bad"] .label { color: var(--red); }
.dev .note { width: 100%; text-align: center; font-size: clamp(11px, 1.45vh, 16px); line-height: 1.25; font-weight: 700; color: var(--muted); overflow-wrap: anywhere; }   /* explanation for non-normal devices (replaces the yellow banner) */
.dev[data-tone="unknown"] { border-top-color: #cbd5e1; border-style: dashed; border-top-style: solid; } .dev[data-tone="unknown"] .label { color: #64748b; }

/* ---------- control: two fixed-height buttons (never stretched to the card) ---------- */
.control-card { grid-column: 1; grid-row: 2; display: flex; flex-direction: column; justify-content: center; gap: 10px; }
.control-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; }
.mic-status { flex: 1 1 auto; font-size: clamp(12px, 1.5vh, 17px); color: var(--muted); }
.chips { display: flex; gap: 6px; flex-wrap: wrap; }
.chip { display: inline-flex; align-items: center; gap: 6px; border: 2px solid var(--line); border-radius: 8px; padding: 2px 10px; font-weight: 900; font-size: clamp(12px, 1.6vh, 18px); background: #fff; }
.chip.selected { border-color: var(--accent); background: var(--accent-pale); color: #243b63; }
.chip input { width: 1em; height: 1em; }
.action-row { flex: none; display: grid; grid-template-columns: 1fr 1fr; gap: 12px; align-items: start; }
.big-btn { display: flex; align-items: center; justify-content: center; gap: .4em; text-align: center; border: 0; border-radius: 12px; height: clamp(72px, 7vh, 80px); min-height: 72px; padding: 0 14px; font-size: clamp(22px, 2.2vh, 24px); font-weight: 900; line-height: 1; cursor: pointer; background: var(--accent); color: #fff; }
.big-btn.running { background: var(--red-strong); }
.big-btn.mic { background: #1d4ed8; }
.big-btn.mic.busy { background: #6b7280; }
.big-btn:disabled { opacity: .45; cursor: not-allowed; }

/* ---------- recent events ---------- */
.events-card { grid-column: 2; grid-row: 2; display: flex; flex-direction: column; justify-content: center; gap: 4px; }
.events-head { display: flex; justify-content: space-between; align-items: center; gap: 10px; }
table { width: 100%; border-collapse: collapse; }
.ev-table th { text-align: left; font-size: clamp(12px, 1.5vh, 17px); color: var(--muted); font-weight: 800; padding: 2px 6px; border-bottom: 1px solid var(--line); }
.ev-table td { font-size: var(--fs-ev); font-weight: 700; padding: 3px 6px; line-height: 1.2; border-bottom: 1px solid #edf0f5; vertical-align: middle; overflow-wrap: anywhere; }
.ev-table td.t { font-variant-numeric: tabular-nums; white-space: nowrap; width: 1%; }
.ev-table td.c { width: 1%; }
.ev-table td.sit { width: 100%; max-width: 0; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }   /* one line per event; full text = tooltip / full history */
.ev-table td.st { width: 1%; }
.cat { white-space: nowrap; display: inline-block; padding: 0 10px; border-radius: 6px; font-weight: 900; background: #e2e8f0; color: #334155; }
.cat.c-긴급 { background: var(--red-strong); color: #fff; }
.cat.c-일반 { background: var(--green); color: #fff; }
.st { white-space: nowrap; }
.st.live { color: var(--red); } .st.ok { color: var(--green); } .st.bad { color: var(--red); } .st.warn { color: var(--amber); } .st.info { color: var(--idle); }
.empty-row { color: var(--muted); padding: 12px 6px; font-size: var(--fs-ev); }
.full-btn { border: 2px solid var(--accent); background: #fff; color: var(--accent); border-radius: 10px; padding: 3px 14px; font-weight: 900; font-size: clamp(16px, 1.9vh, 21px); cursor: pointer; white-space: nowrap; }
.full-btn:hover { background: var(--accent-pale); }

/* ---------- vision manual reset: floating, only when needed (no layout shift) ---------- */
.reset-wrap { position: fixed; left: 14px; right: 14px; bottom: 14px; z-index: 9000; max-width: 920px; }
.vision-manual-alert { background: var(--amber-bg); border: 2px solid var(--amber-line); border-radius: 10px; padding: 10px 14px; font-weight: 900; color: var(--amber); }
.vision-reset-box { background: #fff; border: 3px solid var(--red-line); border-radius: 12px; padding: 12px 14px; margin-top: 8px; box-shadow: 0 8px 30px rgba(0,0,0,.25); }
.vision-reset-title { font-weight: 900; color: var(--red); margin-bottom: 4px; }
.vision-reset-status, .vision-reset-note, .vision-reset-result { font-size: 13px; color: var(--muted); margin: 4px 0; }
.vision-reset-confirm { display: flex; gap: 8px; align-items: flex-start; font-size: 14px; margin: 6px 0; }
.vision-reset-action { display: flex; gap: 8px; flex-wrap: wrap; }
.vision-reset-action input { border: 1px solid #bfc9d6; border-radius: 8px; padding: 9px 10px; font-size: 14px; }
.vision-reset-action button { border: 0; border-radius: 8px; background: var(--red-strong); color: #fff; padding: 9px 16px; font-weight: 900; cursor: pointer; }
.vision-reset-action button:disabled { opacity: .45; cursor: not-allowed; }

/* ---------- full history modal ---------- */
dialog.history { width: min(1280px, 96vw); height: min(860px, 94vh); border: 0; border-radius: 16px; padding: 0; box-shadow: 0 20px 60px rgba(15, 23, 42, .35); font-family: var(--font); color: var(--text); }
dialog.history::backdrop { background: rgba(15, 23, 42, .5); }
.h-wrap { display: flex; flex-direction: column; height: 100%; }
.h-head { display: flex; justify-content: space-between; align-items: center; padding: 14px 18px; border-bottom: 1px solid var(--line); }
.h-head h2 { margin: 0; font-size: 22px; }
.h-bar { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; padding: 10px 18px; border-bottom: 1px solid var(--line); background: #f8fafc; }
.tab { border: 1px solid var(--line); background: #fff; border-radius: 999px; padding: 7px 14px; font-weight: 800; font-size: 14px; cursor: pointer; }
.tab.on { background: var(--accent); border-color: var(--accent); color: #fff; }
.h-bar input, .h-bar select { border: 1px solid #bfc9d6; border-radius: 8px; padding: 8px 10px; font-size: 14px; font-family: inherit; }
.h-bar input[type="search"] { min-width: 220px; flex: 1 1 220px; }
.h-body { flex: 1; display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); min-height: 0; }
.h-list { overflow: auto; border-right: 1px solid var(--line); }
.h-list table th { position: sticky; top: 0; background: #fff; text-align: left; font-size: 12px; color: var(--muted); padding: 7px 8px; border-bottom: 1px solid var(--line); }
.h-list td { padding: 8px; font-size: 15px; border-bottom: 1px solid #edf0f5; vertical-align: top; overflow-wrap: anywhere; }
.h-list tr.row { cursor: pointer; }
.h-list tr.row:hover, .h-list tr.row.sel { background: var(--accent-pale); }
.h-list td.t { white-space: nowrap; font-variant-numeric: tabular-nums; }
.h-detail { overflow: auto; padding: 14px 18px; }
.h-detail h3 { margin: 14px 0 4px; font-size: 13px; color: var(--accent); letter-spacing: .3px; }
.h-detail h3:first-child { margin-top: 0; }
.h-detail p { margin: 0; font-size: 15px; line-height: 1.5; overflow-wrap: anywhere; white-space: pre-wrap; }
.h-detail p[lang="vi"] { font-family: var(--font-vi); }
.h-detail ol { margin: 4px 0 0; padding-left: 20px; font-size: 14px; line-height: 1.5; }
.h-foot { display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; padding: 10px 18px; border-top: 1px solid var(--line); font-size: 13px; color: var(--muted); }
.pager button { border: 1px solid var(--line); background: #fff; border-radius: 8px; padding: 7px 14px; font-weight: 800; cursor: pointer; }
.pager button:disabled { opacity: .4; cursor: not-allowed; }
.note-warn { color: var(--amber); font-weight: 700; }

/* ---------- small screens: keep everything readable, never overlap or clip ---------- */
@media (max-height: 800px) {
    .app { padding: 8px 12px 10px; gap: 8px; }
    .board { gap: 10px; }
    .main-band { padding: 8px 16px 10px; }
    .sentence-area { padding: 8px 12px 6px; }
    .main-title { margin: 0; }
    .main-basis { display: none; }
}
@media (max-width: 1100px) {
    .app { height: auto; min-height: 100vh; }
    .board { grid-template-columns: 1fr; grid-template-rows: none; }
    .main-card, .device-card, .control-card, .events-card { grid-column: 1; grid-row: auto; }
    .lang-grid { grid-template-columns: 1fr; }
    .action-row { min-height: 90px; }
    .h-body { grid-template-columns: 1fr; }
}
@media (prefers-reduced-motion: reduce) { .main-card.pulse .speaker .wave { animation: none; opacity: .8; } }
</style>
</head>
<body>
<div class="app">
    <header class="topbar">
        <div class="brand">SAY<span class="accent">FE</span><span class="sep">|</span><span class="sub">다국어 안전방송 시스템</span></div>
        <div class="pills" id="pills" aria-label="주요 연결 및 방송 상태">
            <div class="pill" id="pillVision" data-tone="unknown"><span class="dot"></span><span>VISION · 확인 중</span></div>
            <div class="pill" id="pillAudio" data-tone="unknown"><span class="dot"></span><span>AUDIO · 확인 중</span></div>
            <div class="pill" id="pillGas" data-tone="unknown"><span class="dot"></span><span>GAS · 확인 중</span></div>
            <div class="pill" id="pillAuracast" data-tone="unknown"><span class="dot"></span><span>AURACAST · 확인 중</span></div>
        </div>
    </header>

    <main class="board">
        <section class="card main-card" id="mainCard" data-tone="idle" data-mode="standby" aria-live="polite">
            <div class="main-band">
                <div class="main-head"><span class="badge" id="mainBadge">대기</span></div>
                <div class="main-title" id="mainTitle">방송 대기 중</div>
                <div class="main-sub" id="mainSub">상태 확인 중</div>
                <div class="main-loc" id="mainLoc" hidden></div>
                <div class="status-banner" id="statusBanner">
                    <svg class="speaker" viewBox="0 0 48 48" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round">
                        <path d="M6 18h8l10-8v28l-10-8H6z" fill="currentColor" stroke="none"/>
                        <path class="wave w1" d="M30 18c2.5 3.5 2.5 8.5 0 12"/>
                        <path class="wave w2" d="M35 13c5 6.5 5 15.5 0 22"/>
                        <path class="wave w3" d="M40 8c7.5 9.5 7.5 22.5 0 32"/>
                    </svg>
                    <span class="status-text" id="mainStatus">대기</span>
                </div>
                <div class="main-basis" id="mainBasis"></div>
            </div>
            <div class="route-warn" id="routeWarn" hidden></div>
            <div class="out-panel" id="outPanel" aria-label="출력 경로">
            <div class="out-title" id="outTitle">출력 경로 · 전체 이벤트 전체 송출</div>
                <div class="out-grid" id="outGrid"></div>
                <div class="out-note">채널명은 설정값이며 수신기 실제 표시명·청취는 미검증 · 단계: USB 인식 → 큐 등록 → ALSA 쓰기 → 수신기(확인 불가)</div>
            </div>
            <div class="sentence-area" id="sentenceArea">
                <div class="lang-grid" id="langGrid"></div>
                <div class="sentence-note" id="sentenceNote"></div>
                <div class="hint" id="mainHint"></div>
            </div>
        </section>

        <section class="card device-card">
            <h2 class="card-title">장치 상태</h2>
            <div class="device-grid" id="deviceGrid"></div>
        </section>

        <section class="card control-card">
            <div class="control-head">
                <h2 class="card-title">다국어 안전방송 조작</h2>
                <div class="mic-status" id="micStatusText">MIC OFF · 방송 시스템을 먼저 시작해주세요.</div>
                <div class="chips" aria-label="송출 채널">
                    <label class="chip selected" id="box-ko"><input type="checkbox" id="lang-ko" checked disabled>KOREAN(BTD700)</label>
                    <label class="chip selected" id="box-zh"><input type="checkbox" id="lang-zh" checked disabled>CHINESE(BIG0)</label>
                    <label class="chip selected" id="box-vi"><input type="checkbox" id="lang-vi" checked disabled>VIETNAMESE(BIG1)</label>
                </div>
            </div>
            <div class="action-row">
                <button class="big-btn mic" id="micButton" onclick="startMicCapture()" disabled>🎙 관리자 음성 입력 시작</button>
                <button class="big-btn" id="startButton" onclick="toggleBroadcast()">▶ 방송 시작</button>
            </div>
        </section>

        <section class="card events-card">
            <div class="events-head">
                <h2 class="card-title">이벤트 · 방송 이력</h2>
                <button type="button" class="full-btn" id="fullHistoryButton" onclick="openHistory()">전체 기록 보기</button>
            </div>
            <table class="ev-table">
                <thead><tr><th>시간</th><th>구분</th><th>상황</th><th>방송 상태</th></tr></thead>
                <tbody id="recentRows"><tr><td colspan="4" class="empty-row">기록 확인 중…</td></tr></tbody>
            </table>
        </section>
    </main>
</div>

<!-- 비전 LATCH 관리자 RESET: LATCH가 유지되거나 수동 확인이 필요할 때만 화면 아래에 떠오름 (기능 유지) -->
<section class="reset-wrap" id="resetWrap" hidden>
    <div class="vision-manual-alert" id="visionManualAlert" hidden></div>
    <section class="vision-reset-box" id="visionResetPanel" hidden aria-label="비전 위험 관리자 복구">
        <div class="vision-reset-title">비전 위험 LATCH · 관리자 RESET</div>
        <div class="vision-reset-status" id="visionResetEligibility">비전 상태 확인 중</div>
        <label class="vision-reset-confirm">
            <input type="checkbox" id="visionResetConfirm" onchange="syncVisionResetButton()">
            <span>모든 작업자가 위험구역에서 이탈했음을 현장에서 직접 확인했습니다.</span>
        </label>
        <div class="vision-reset-action">
            <input type="password" id="visionResetPin" placeholder="관리자 RESET PIN" autocomplete="off" oninput="syncVisionResetButton()" aria-label="관리자 RESET PIN">
            <button type="button" id="visionResetButton" onclick="submitVisionReset()" disabled>관리자 RESET</button>
        </div>
        <div class="vision-reset-note">Vision SITE SAFE와 양쪽 카메라 상태를 서버에서 재확인합니다. 이 버튼은 <b>비전 LATCH만</b> 해제하며 음성 워치독·굴착기 제어를 해제하지 않습니다.</div>
        <div class="vision-reset-result" id="visionResetMessage" role="status" aria-live="polite"></div>
    </section>
</section>

<dialog id="historyDialog" class="history" aria-labelledby="historyTitle">
  <div class="h-wrap">
    <div class="h-head">
        <h2 id="historyTitle">전체 기록</h2>
        <button type="button" class="tab" onclick="closeHistory()" aria-label="기록 창 닫기">닫기 ×</button>
    </div>
    <div class="h-bar">
        <button type="button" class="tab on" data-f="all">전체 <span data-c="all"></span></button>
        <button type="button" class="tab" data-f="admin">관리자 발화 <span data-c="admin"></span></button>
        <button type="button" class="tab" data-f="emergency">긴급 이벤트 <span data-c="emergency"></span></button>
        <button type="button" class="tab" data-f="broadcast">방송 기록 <span data-c="broadcast"></span></button>
        <button type="button" class="tab" data-f="system">시스템 로그 <span data-c="system"></span></button>
        <input type="search" id="historySearch" placeholder="검색 (문장 · 위치 · 상태)" aria-label="기록 검색">
        <input type="date" id="historyDate" aria-label="날짜">
        <select id="historySort" aria-label="정렬">
            <option value="time_desc">최신순</option>
            <option value="time_asc">오래된순</option>
            <option value="type">유형별</option>
        </select>
        <button type="button" class="tab" onclick="loadHistory(1)">새로고침</button>
    </div>
    <div class="h-body">
        <div class="h-list">
            <table>
                <thead><tr><th>날짜 · 시간</th><th>구분</th><th>상황</th><th>상태</th></tr></thead>
                <tbody id="historyRows"></tbody>
            </table>
        </div>
        <div class="h-detail" id="historyDetail"><p class="empty-row">왼쪽에서 기록을 선택하면 상세 내용이 표시됩니다.</p></div>
    </div>
    <div class="h-foot">
        <div id="historyInfo">-</div>
        <div class="pager"><button type="button" id="histPrev" onclick="loadHistory(historyState.page - 1)">‹ 이전</button> <span id="histPage">1 / 1</span> <button type="button" id="histNext" onclick="loadHistory(historyState.page + 1)">다음 ›</button></div>
    </div>
    <div class="h-foot note-warn">저장된 기록만 표시합니다. 큐 등록 · 출력 큐 소진은 수신기 청취 확인(ACK)이 아닙니다.</div>
  </div>
</dialog>

<script>
const $ = id => document.getElementById(id);

// ---------------------------------------------------------------- vision latch RESET (unchanged behaviour)
let visionResetSnapshot = null;
let visionResetConfigured = false;
let visionResetReady = false;
let visionResetBusy = false;
let visionResetEpisode = null;

function syncVisionResetButton() {
    const check = $("visionResetConfirm");
    const pin = $("visionResetPin");
    const button = $("visionResetButton");
    button.disabled = visionResetBusy || !visionResetConfigured || !visionResetReady ||
        !check.checked || pin.value.length < 6;
}

function renderVisionReset(observed, config) {
    const panel = $("visionResetPanel");
    const status = $("visionResetEligibility");
    const pin = $("visionResetPin");
    const check = $("visionResetConfirm");
    const currentEpisode = observed && observed.available && observed.fresh &&
        observed.hazard_latched === true ? observed.episode_id : null;
    if (currentEpisode !== visionResetEpisode) {
        check.checked = false;
        pin.value = "";
        $("visionResetMessage").textContent = "";
        visionResetEpisode = currentEpisode;
    }
    const latched = !!currentEpisode;
    panel.hidden = !latched;
    $("resetWrap").hidden = !(latched || !$("visionManualAlert").hidden);
    visionResetSnapshot = latched ? observed : null;
    visionResetConfigured = config && config.enabled === true;
    visionResetReady = latched && observed.reset_allowed === true &&
        observed.site_state === "SAFE" && observed.observation === "OBSERVING" &&
        observed.observation_fault === false && observed.inference_alive === true &&
        observed.running === true && ["CAM1", "CAM2"].every(cid =>
            observed.cameras?.[cid]?.observation_valid === true);
    status.textContent = !visionResetConfigured ?
        "관리자 RESET이 비활성화되어 있습니다. 음성 젯슨 실행 시 PIN 환경설정이 필요합니다." :
        visionResetReady ? "SITE SAFE 확인됨 · LATCH 유지 중 · 현장 직접 확인 후 RESET 가능" :
        "현재 비전 최신 SAFE/양쪽 카메라 상태가 확인되지 않아 RESET이 금지됩니다.";
    syncVisionResetButton();
}

async function submitVisionReset() {
    if (visionResetBusy || !visionResetConfigured || !visionResetReady || !visionResetSnapshot) return;
    const pin = $("visionResetPin");
    const check = $("visionResetConfirm");
    const message = $("visionResetMessage");
    if (!check.checked || pin.value.length < 6) return;
    if (!window.confirm("모든 작업자의 위험구역 이탈을 직접 확인했나요?\n비전 위험 LATCH만 해제합니다. 장비 제한 및 워치독은 별도입니다.")) return;
    visionResetBusy = true;
    syncVisionResetButton();
    message.textContent = "비전에서 최신 상태 확인 및 RESET 처리 중...";
    const episode = visionResetSnapshot.episode_id;
    const password = pin.value;
    try {
        const response = await fetch("/api/vision/admin/reset", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({episode_id: episode, confirm_all_workers_safe: true, pin: password}),
            cache: "no-store"
        });
        const result = await response.json();
        message.textContent = result.message || result.error || "결과를 확인하지 못했습니다.";
        message.style.color = response.ok && result.ok ? "#166534" : "#b42318";
        if (response.ok && result.ok) { check.checked = false; pin.value = ""; }
    } catch (error) {
        message.style.color = "#b42318";
        message.textContent = "RESET 결과 확인 실패 · 최신 비전 상태를 다시 확인하세요.";
    } finally {
        visionResetBusy = false;
        syncVisionResetButton();
        refreshState();
    }
}

// ---------------------------------------------------------------- broadcast controls (unchanged behaviour)
let running = false;

function setBroadcastUi(isRunning) {
    const button = $("startButton");
    running = isRunning;
    button.innerText = isRunning ? "■ 방송 종료" : "▶ 방송 시작";
    button.classList.toggle("running", isRunning);
    ["ko", "zh", "vi"].forEach(lang => { $("lang-" + lang).disabled = isRunning; });
}
function setMicUi(mic, isRunning) {
    const button = $("micButton");
    const statusText = $("micStatusText");
    const status = String((mic || {}).status || "stopped").toLowerCase();
    const labels = {
        stopped: ["🎙 관리자 음성 입력 시작", "MIC OFF · 방송 시스템을 먼저 시작해주세요."],
        starting: ["음성 시스템 준비 중", "MIC STARTING · Worker 초기화 중"],
        ready: ["🎙 관리자 음성 입력 시작", "MIC READY / OFF · 버튼을 누르면 한 문장만 입력합니다."],
        requested: ["관리자 음성 입력 준비 중", "MIC ARMING"],
        listening: ["관리자 음성 입력 중", "MIC LISTENING · 한 문장을 말하고 잠시 침묵하세요."],
        processing: ["안전지시 처리 중", "MIC BUSY · STT / 번역 / 방송 처리 중"],
    };
    const view = labels[status] || labels.starting;
    button.innerText = view[0];
    statusText.innerText = view[1];
    button.disabled = !isRunning || status !== "ready";
    button.classList.toggle("busy", ["requested", "listening", "processing"].includes(status));
}
function updateLanguageStyle(lang) {
    $("box-" + lang).classList.toggle("selected", $("lang-" + lang).checked);
}
["ko", "zh", "vi"].forEach(lang => {
    $("lang-" + lang).addEventListener("change", () => updateLanguageStyle(lang));
});
async function toggleBroadcast() {
    if (!running) {
        // Fixed all-output routing: Chinese to BTD700/BIG0, Vietnamese to BIG1.
        const outputs = ["BTD700", "BIG0", "BIG1"];
        const response = await fetch("/api/start", {
            method: "POST",
            headers: {"Content-Type": "application/json"},
            body: JSON.stringify({outputs, foreign_slots: {FOREIGN_A: "zh", FOREIGN_B: "vi"}})
        });
        const data = await response.json();
        if (!data.ok) { alert(data.error || "시작할 수 없습니다."); return; }
        setBroadcastUi(true);
    } else {
        const response = await fetch("/api/stop", {method: "POST"});
        const data = await response.json();
        if (!data.ok) { alert(data.error || "방송을 종료할 수 없습니다."); return; }
        setBroadcastUi(false);
    }
    await refreshState();
}
async function startMicCapture() {
    const button = $("micButton");
    button.disabled = true;
    try {
        const response = await fetch("/api/mic/start", {method: "POST"});
        const data = await response.json();
        if (!data.ok) alert(data.error || "관리자 음성 입력을 시작할 수 없습니다.");
    } catch (error) {
        alert("관리자 음성 입력 요청에 실패했습니다.");
    }
    await refreshState();
}

// ---------------------------------------------------------------- main card / devices / pills
const NOTES = {
    registered: "※ 한국어는 팀 확정 문장이며 중국어·베트남어는 그 번역 등록본입니다. 실제 음원과의 일치는 별도 검수 전입니다.",
    draft: "※ 검수 전 초안 문구입니다. 실제 음원(특히 한국어 녹음)과 표현이 다를 수 있습니다.",
    fixed_in_code: "※ 코드에 명시된 고정 문구입니다. 해당 음원 파일은 아직 탑재되지 않았습니다.",
    missing: "※ 이 긴급방송 음원에 대응하는 문장 텍스트가 등록되어 있지 않습니다. (src/ui/fast_path_texts.json)",
    unverified: "※ 문장 검수 상태 미확인",
    verified: "사전 저장 음원 기준 문장",
    live: "실제 STT · 현장용어 정규화 · 번역 결과",
    pending: "STT · 번역 완료 후 문장이 표시됩니다.",
    idle: ""
};
const LANG_HTML = {ko: "ko", zh: "zh-CN", vi: "vi"};
let cardsSignature = "";
let lastBandSignature = "";
function fitText(el) {
    // Sentences are never shrunk by script any more: the card grows with its text (CSS), so nothing is cut.
    el.style.fontSize = "";
}
let fitting = false;
function fitAll() {
    // Layout is content-sized (see .app / .sentence-area / .lang-text).  Kept as a hook for callers: it only
    // clears any inline size left behind by older code, so no sentence can be clipped by a fixed ratio.
    if (fitting) return;
    fitting = true;
    try {
        document.documentElement.style.setProperty("--bs", "1");
        const area = $("sentenceArea");
        if (area) area.style.flexBasis = "";
        document.querySelectorAll("#langGrid .lang-text").forEach(fitText);
    } finally { fitting = false; }
}
window.addEventListener("resize", fitAll);
if (window.ResizeObserver) new ResizeObserver(() => fitAll()).observe($("langGrid"));   // card height changes when other cards re-flow
function renderCards(b) {
    const signature = JSON.stringify([b.mode, b.sentence_status, b.cards]);
    if (signature === cardsSignature) return;
    cardsSignature = signature;
    const grid = $("langGrid");
    grid.replaceChildren();
    const emergency = b.mode === "emergency";
    (b.cards || []).forEach(card => {
        const box = document.createElement("div");
        box.className = "lang-card"; box.dataset.role = card.role || "pending";
        const head = document.createElement("div"); head.className = "lang-head";
        const name = document.createElement("span"); name.className = "lang-name"; name.textContent = card.name;
        const tag = document.createElement("span"); tag.className = "lang-tag"; tag.textContent = card.tag || "";
        head.append(name, tag);
        const text = document.createElement("div"); text.className = "lang-text"; text.lang = LANG_HTML[card.lang] || "ko";
        const has = typeof card.text === "string" && card.text.trim().length > 0;
        if (card.role === "none") { text.textContent = "이 건물에서는 송출하지 않음"; text.classList.add("empty"); }
        else if (has) { text.textContent = card.text; }
        else { text.textContent = emergency ? "문장 텍스트 미등록" : (b.sentence_status === "pending" ? "처리 중…" : "방송이 시작되면 이 곳에 문장이 표시됩니다"); text.classList.add("empty"); }
        box.append(head, text);
        grid.appendChild(box);
    });
    fitAll();
}
function renderMain(b) {
    if (!b) return;
    const card = $("mainCard");
    card.dataset.tone = b.tone || "idle";
    card.dataset.mode = b.mode || "standby";
    card.classList.toggle("pulse", b.pulse === true);
    $("mainBadge").textContent = b.badge || "";
    const statusEl = $("mainStatus");
    statusEl.textContent = b.status_text || "";
    // long wording (e.g. "큐 등록 · 출력 확인 중") is scaled down so the banner stays on ONE line
    statusEl.style.fontSize = (b.status_text || "").length > 13 ? "calc(var(--fs-banner) * " + Math.max(0.5, 13 / (b.status_text || "").length).toFixed(2) + ")" : "";
    $("mainTitle").textContent = b.title || "";
    $("mainSub").textContent = b.subtitle || "";
    $("mainSub").hidden = !b.subtitle;      // an empty subtitle takes no space (no leftover gap in the panel)
    const loc = $("mainLoc");
    if (b.mode === "emergency") {
        loc.hidden = false;
        loc.classList.toggle("unknown", !b.location_known);
        loc.textContent = "발생 위치 · " + (b.location || "위치 확인 필요") + (b.camera ? " · " + b.camera : "") +
            (b.since ? "  |  감지 " + b.since : "");
    } else {
        loc.hidden = true;
    }
    $("mainBasis").textContent = b.basis || "";
    const warn = $("routeWarn");
    const r = b.routing;
    warn.hidden = !(r && r.match === false);
    warn.textContent = r && r.match === false ? "⚠ " + r.note : "";
    const bandSignature = [b.title, b.subtitle, b.status_text, b.basis, warn.hidden, warn.textContent, loc.textContent].join("|");
    const relayout = bandSignature !== lastBandSignature;
    lastBandSignature = bandSignature;
    renderCards(b);
    let note = NOTES[b.sentence_status] ?? "";
    if (b.mode === "emergency" && (b.sentence_status === "missing" || !(b.cards || []).some(c => c.text))) note = NOTES.missing;
    if (b.mode === "general" && b.sentence_status === "live" && b.sentence_source) note = b.sentence_source;
    $("sentenceNote").textContent = note;
    $("mainHint").textContent = b.hint || "";
    if (relayout) fitAll();
}
function renderOutputs(b, channels) {
    const grid = $("outGrid");
    const rows = (b && b.outputs) ? b.outputs : (channels || []).map(c => ({
        channel: c.channel, device: c.device, role: c.role, tone: c.usb_ok ? "idle" : "bad", targeted: true,
        state: c.usb, write: "", heard: c.name_note }));
    const title = $("outTitle");
    if (b && b.outputs) { title.textContent = "전체 방송 · KOREAN(BTD700) / CHINESE(BIG 0) / VIETNAMESE(BIG 1)"; title.className = "out-title global"; }
    else { title.textContent = "출력 경로 · KOREAN(BTD700) / CHINESE(BIG0) / VIETNAMESE(BIG1) · 장치 인식 상태"; title.className = "out-title"; }
    const sig = JSON.stringify(rows) + title.textContent;
    if (grid.dataset.sig === sig) return;
    grid.dataset.sig = sig;
    grid.replaceChildren();
    rows.forEach(r => {
        const c = document.createElement("div"); c.className = "out-cell"; c.dataset.tone = r.tone || "idle";
        const add = (cls, t) => { const e = document.createElement("div"); e.className = cls; e.textContent = t; c.appendChild(e); };
        add("o-ch", r.channel); add("o-dev", r.device + " · " + r.role); add("o-state", r.state);
        if (r.write) add("o-meta", r.write);
        if (r.heard && r.targeted !== false && b && b.outputs) add("o-meta", r.heard);
        grid.appendChild(c);
    });
}
function fitDevices() {
    document.querySelectorAll("#deviceGrid .name, #deviceGrid .label").forEach(el => {
        el.style.fontSize = "";
        let size = parseFloat(getComputedStyle(el).fontSize);
        while (el.scrollWidth > el.clientWidth + 1 && size > 14) { size -= 1; el.style.fontSize = size + "px"; }
    });
}
window.addEventListener("resize", fitDevices);
const STATE_REQUEST_TIMEOUT_MS = 5000;
const REQUIRED_DEVICE_KEYS = ["vision", "audio", "gas", "control", "auracast"];
let deviceDescriptors = [
    {key: "vision", name: "VISION"}, {key: "audio", name: "AUDIO / UI"},
    {key: "gas", name: "GAS BLE"}, {key: "control", name: "CONTROL"},
    {key: "auracast", name: "AURACAST"},
];
let stateRequestSerial = 0;
let stateRequestInFlight = null;

function renderDevices(devices) {
    deviceDescriptors = devices.map(d => ({key: d.key, name: d.name}));
    const grid = $("deviceGrid");
    grid.replaceChildren();
    (devices || []).forEach(d => {
        const box = document.createElement("div");
        box.className = "dev"; box.dataset.tone = d.tone || "unknown"; box.title = d.note || "";
        const name = document.createElement("div"); name.className = "name"; name.textContent = d.name;
        const label = document.createElement("div"); label.className = "label"; label.textContent = d.label;
        box.append(name, label);
        if (d.note && ["warn", "bad", "unknown"].includes(d.tone)) {      // normal devices stay compact; the tooltip (title) is unchanged
            const note = document.createElement("div"); note.className = "note"; note.textContent = d.note;
            box.appendChild(note);
        }
        grid.appendChild(box);
    });
    fitDevices();
    const byKey = Object.fromEntries((devices || []).map(d => [d.key, d]));
    const setPill = (id, title, d, text) => {
        const pill = $(id);
        pill.dataset.tone = d ? d.tone : "unknown";
        pill.lastElementChild.textContent = title + " · " + (d ? text : "상태 확인 불가");
    };
    setPill("pillVision", "VISION", byKey.vision, byKey.vision?.label);
    const audioLabel = byKey.audio?.label;
    setPill("pillAudio", "AUDIO", byKey.audio,
        audioLabel === "송출 중" ? "방송 중" : audioLabel === "방송 대기" ? "대기" : audioLabel);
    setPill("pillGas", "GAS", byKey.gas, byKey.gas?.label);
    setPill("pillAuracast", "AURACAST", byKey.auracast, byKey.auracast?.label);
}
function markUnavailable() {
    renderDevices(deviceDescriptors.map(d => ({...d, label: "상태 확인 불가",
        tone: "unknown", note: "UI 상태 응답 지연 또는 연결 오류 · 최신 상태 확인 중"})));
    // Keep the existing hazard display; stale data cannot grant RESET eligibility.
    visionResetReady = false;
    if (!$("visionResetPanel").hidden) {
        $("visionResetEligibility").textContent = "최신 비전 상태 확인 불가 · 상태 응답 복구 전 RESET이 금지됩니다.";
    }
    syncVisionResetButton();
}
function validStatePayload(data) {
    const object = value => value !== null && typeof value === "object" && !Array.isArray(value);
    const strings = (value, names) => names.every(name => typeof value[name] === "string");
    const nullableText = value => value == null || typeof value === "string";
    if (!object(data) || typeof data.running !== "boolean" || !object(data.broadcast) ||
        !Array.isArray(data.channels) || !Array.isArray(data.devices) ||
        !object(data.vision_observation) || !object(data.vision_reset) ||
        typeof data.vision_reset.enabled !== "boolean" ||
        !object(data.mic) || typeof data.mic.status !== "string") return false;
    // Validate nested values before any renderer changes the previous hazard
    // display. A partial response is unavailable, never an implicit standby.
    const b = data.broadcast;
    if (!["standby", "general", "emergency"].includes(b.mode) ||
        !strings(b, ["tone", "badge", "title", "subtitle", "status_text", "basis",
            "sentence_status", "sentence_source", "location", "camera", "since"]) ||
        !b.title.trim() || !b.status_text.trim() || typeof b.pulse !== "boolean" ||
        typeof b.location_known !== "boolean" || !nullableText(b.hint) ||
        !Array.isArray(b.cards) || b.cards.length !== 3) return false;
    const languages = new Set();
    for (const card of b.cards) {
        if (!object(card) || !strings(card, ["lang", "name", "role", "tag"]) ||
            !["ko", "zh", "vi"].includes(card.lang) || languages.has(card.lang) ||
            !nullableText(card.text)) return false;
        languages.add(card.lang);
    }
    if (b.routing != null && (!object(b.routing) ||
        (b.routing.match !== null && typeof b.routing.match !== "boolean") ||
        typeof b.routing.note !== "string")) return false;
    if (b.mode === "emergency" && !Array.isArray(b.outputs)) return false;
    if (b.outputs != null && (!Array.isArray(b.outputs) || b.outputs.length !== 3 ||
        !b.outputs.every(row => object(row) && strings(row,
            ["channel", "device", "role", "state", "tone", "write", "heard"]) &&
            typeof row.targeted === "boolean"))) return false;
    if (data.channels.length !== 3 || !data.channels.every(row => object(row) &&
        strings(row, ["key", "channel", "device", "role", "usb", "name_note"]) &&
        typeof row.usb_ok === "boolean") ||
        !["BTD700", "BIG0", "BIG1"].every(key => data.channels.some(row => row.key === key))) return false;
    const observed = data.vision_observation;
    if (typeof observed.available !== "boolean" || typeof observed.fresh !== "boolean" ||
        observed.available !== observed.fresh || !object(observed.cameras) ||
        !strings(observed, ["site_state", "observation"])) return false;
    if (observed.available && (
        !["hazard_latched", "reset_allowed", "observation_fault", "inference_alive", "running"]
            .every(key => typeof observed[key] === "boolean") ||
        typeof observed.episode_id !== "string" ||
        !["CAM1", "CAM2"].every(key => object(observed.cameras[key]) &&
            typeof observed.cameras[key].observation_valid === "boolean"))) return false;
    const keys = new Set();
    for (const device of data.devices) {
        if (!object(device) || typeof device.key !== "string" || keys.has(device.key) ||
            typeof device.name !== "string" || !device.name.trim() ||
            typeof device.label !== "string" || !device.label.trim() ||
            !["ok", "warn", "bad", "unknown", "idle", "live"].includes(device.tone) ||
            (device.note !== undefined && typeof device.note !== "string")) return false;
        keys.add(device.key);
    }
    return REQUIRED_DEVICE_KEYS.every(key => keys.has(key));
}
async function refreshState() {
    if (stateRequestInFlight !== null) return;
    const requestId = ++stateRequestSerial;
    stateRequestInFlight = requestId;
    const controller = new AbortController();
    let timeout;
    try {
        const deadline = new Promise((resolve, reject) => {
            timeout = setTimeout(() => {
                controller.abort();
                reject(new Error("UI state request timed out"));
            }, STATE_REQUEST_TIMEOUT_MS);
        });
        const readState = async () => {
            const response = await fetch("/api/state", {cache: "no-store", signal: controller.signal});
            if (!response.ok) throw new Error("UI state HTTP " + response.status);
            const data = await response.json();
            if (!validStatePayload(data)) throw new Error("Invalid UI state response");
            return data;
        };
        // A deadline also covers a stalled body or a transport that ignores abort.
        // Late responses only resolve readState; they can never render directly.
        const data = await Promise.race([readState(), deadline]);
        if (stateRequestSerial !== requestId) return;
        setBroadcastUi(Boolean(data.running));
        setMicUi(data.mic || {}, Boolean(data.running));
        renderMain(data.broadcast);
        renderOutputs(data.broadcast, data.channels);
        renderDevices(data.devices);
        // The yellow "비전 통신 복구 · 관리자 수동 확인 필요" banner remains hidden.
        // Recovery flags remain in /api/state as history; current healthy devices
        // display normal. Hazard LATCH and administrator RESET stay independent.
        $("visionManualAlert").hidden = true;
        renderVisionReset(data.vision_observation || {}, data.vision_reset || {});
    } catch (error) {
        if (stateRequestSerial === requestId) {
            console.log(error);
            markUnavailable();
        }
    } finally {
        clearTimeout(timeout);
        if (stateRequestInFlight === requestId) stateRequestInFlight = null;
    }
}

// ---------------------------------------------------------------- recent history (main screen)
async function refreshRecent() {
    try {
        const response = await fetch("/api/records/recent?limit=3", {cache: "no-store"});
        const data = await response.json();
        const tbody = $("recentRows");
        tbody.replaceChildren();
        if (!data.rows || !data.rows.length) {
            const tr = document.createElement("tr"), td = document.createElement("td");
            td.colSpan = 4; td.className = "empty-row"; td.textContent = "이번 실행에서 기록된 방송 이력이 없습니다.";
            tr.appendChild(td); tbody.appendChild(tr); return;
        }
        data.rows.forEach(row => {
            const tr = document.createElement("tr");
            const t = document.createElement("td"); t.className = "t"; t.textContent = row.time;
            const c = document.createElement("td"); c.className = "c"; const tag = document.createElement("span");
            tag.className = "cat c-" + row.category; tag.textContent = row.category; c.appendChild(tag);
            const s = document.createElement("td"); s.className = "sit"; s.textContent = row.situation; s.title = row.situation;
            const st = document.createElement("td"); st.className = "st " + (row.level || "info"); st.textContent = row.status;
            tr.append(t, c, s, st); tbody.appendChild(tr);
        });
    } catch (error) { console.log(error); }
}

// ---------------------------------------------------------------- full history modal
const historyState = {filter: "all", page: 1, pages: 1, selected: null, rows: []};
function openHistory() {
    $("historyDialog").showModal();
    loadHistory(1);
}
function closeHistory() { $("historyDialog").close(); }
document.querySelectorAll(".h-bar .tab[data-f]").forEach(btn => btn.addEventListener("click", () => {
    historyState.filter = btn.dataset.f;
    document.querySelectorAll(".h-bar .tab[data-f]").forEach(b => b.classList.toggle("on", b === btn));
    loadHistory(1);
}));
let searchTimer = null;
$("historySearch").addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(() => loadHistory(1), 300); });
$("historyDate").addEventListener("change", () => loadHistory(1));
$("historySort").addEventListener("change", () => loadHistory(1));

async function loadHistory(page) {
    page = Math.max(1, page || 1);
    const params = new URLSearchParams({
        filter: historyState.filter, page: String(page), page_size: "30",
        q: $("historySearch").value.trim(), date: $("historyDate").value, sort: $("historySort").value
    });
    const body = $("historyRows");
    try {
        const response = await fetch("/api/records?" + params.toString(), {cache: "no-store"});
        if (!response.ok) throw Error("조회 실패");
        const data = await response.json();
        historyState.page = data.page; historyState.pages = data.pages; historyState.rows = data.rows;
        document.querySelectorAll("[data-c]").forEach(el => { el.textContent = "(" + (data.counts?.[el.dataset.c] ?? 0) + ")"; });
        body.replaceChildren();
        if (!data.rows.length) {
            const tr = document.createElement("tr"), td = document.createElement("td");
            td.colSpan = 4; td.className = "empty-row"; td.textContent = "조건에 맞는 저장된 기록이 없습니다.";
            tr.appendChild(td); body.appendChild(tr);
            $("historyDetail").replaceChildren();
        }
        data.rows.forEach((row, index) => {
            const tr = document.createElement("tr"); tr.className = "row";
            const t = document.createElement("td"); t.className = "t"; t.textContent = (row.date ? row.date.slice(5) + " " : "") + row.time;
            const c = document.createElement("td"); const tag = document.createElement("span");
            tag.className = "cat c-" + row.cat_label; tag.textContent = row.cat_label; c.appendChild(tag);
            const s = document.createElement("td"); s.textContent = row.situation;
            const st = document.createElement("td"); st.className = "st " + (row.level || "info"); st.textContent = row.status;
            tr.append(t, c, s, st);
            tr.addEventListener("click", () => selectHistory(index, tr));
            body.appendChild(tr);
        });
        $("historyInfo").textContent = `총 ${data.total}건 · ${data.page_size}건씩`;
        $("histPage").textContent = `${data.page} / ${data.pages}`;
        $("histPrev").disabled = data.page <= 1;
        $("histNext").disabled = data.page >= data.pages;
        if (data.rows.length) selectHistory(0, body.firstElementChild);
    } catch (error) {
        body.replaceChildren();
        const tr = document.createElement("tr"), td = document.createElement("td");
        td.colSpan = 4; td.className = "empty-row"; td.textContent = "기록을 불러오지 못했습니다.";
        tr.appendChild(td); body.appendChild(tr);
    }
}
function field(parent, label, value, lang) {
    const h = document.createElement("h3"); h.textContent = label;
    const p = document.createElement("p"); p.textContent = (value === undefined || value === null || value === "") ? "기록 없음" : String(value);
    if (lang) p.lang = lang;
    parent.append(h, p);
}
function selectHistory(index, tr) {
    const row = historyState.rows[index];
    if (!row) return;
    document.querySelectorAll("#historyRows tr.row").forEach(el => el.classList.toggle("sel", el === tr));
    const box = $("historyDetail");
    box.replaceChildren();
    const d = row.detail || {};
    field(box, "일시 · 상태", `${row.date} ${row.time} · ${row.cat_label} · ${row.status}`);
    if (d.type === "admin") {
        field(box, "한국어 STT 결과", d.stt_raw, "ko");
        field(box, "현장 용어 정규화 결과", d.stt_corrected || "변경 없음 (STT 결과와 동일)", "ko");
        field(box, "중국어 번역문", d.zh || (d.blocked_zh ? "" : "번역문 없음"), "zh-CN");
        field(box, "베트남어 번역문", d.vi || (d.blocked_vi ? "" : "번역문 없음"), "vi");
        if (d.blocked_zh || d.blocked_vi || d.block_reasons) {
            field(box, "검증 미통과 번역 후보 (미송출)", `ZH: ${d.blocked_zh || "-"}\nVI: ${d.blocked_vi || "-"}\n사유: ${d.block_reasons || "-"}`);
        }
        field(box, "처리 시간(초)", `STT ${d.stt_sec || "-"} · 번역 ${d.translation_sec || "-"} · TTS ${d.tts_wall_sec || "-"} · 전체 ${d.total_sec || "-"}`);
        field(box, "처리 상태 코드", d.status);
    } else if (d.type === "emergency") {
        field(box, "위험", `${d.title} — ${d.subtitle}`);
        field(box, "발생 위치", d.location + (d.camera ? " · " + d.camera : ""));
        field(box, "방송 상태", d.card_status);
        field(box, "한국어 방송 문장", d.sentences?.ko || "문장 텍스트 미등록", "ko");
        field(box, "중국어 방송 문장", d.sentences?.zh || "문장 텍스트 미등록", "zh-CN");
        field(box, "베트남어 방송 문장", d.sentences?.vi || "문장 텍스트 미등록", "vi");
        field(box, "문장 출처", d.sentence_source || "-");
        field(box, "감지 출처", `${d.origin || "-"} · ${d.vision_event || "-"}`);
        const h = document.createElement("h3"); h.textContent = "방송 요청 · 큐 등록 · 출력 처리 기록";
        const ol = document.createElement("ol");
        (d.stages || []).forEach(s => { const li = document.createElement("li"); li.textContent = `${s.time}  ${s.label}`; ol.appendChild(li); });
        box.append(h, ol);
    } else {
        field(box, "출처", d.source);
        field(box, "내용", d.message);
        field(box, "상세", d.detail);
    }
}

setInterval(refreshState, 1000);
setInterval(refreshRecent, 2000);
refreshState();
refreshRecent();
</script>
</body>
</html>
"""


@app.route("/")
def index():
    return HTML


@app.route("/api/state")
def api_state():
    return jsonify(_build_final_state())


@app.get("/api/vision/stream/<camera_id>")
def api_vision_stream(camera_id):
    if camera_id not in {"CAM1", "CAM2"}:
        return jsonify({"error": "unknown camera"}), 404
    if not VISION_HTTP_ENABLED:
        return jsonify({"error": "Vision HTTP bridge disabled"}), 503
    response = Response(stream_with_context(vision_relay.frames(camera_id)),
                        content_type="multipart/x-mixed-replace; boundary=frame")
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response



@app.post("/api/vision/admin/reset")
def api_vision_admin_reset():
    # Privileged action: never make this a GET or a transparent open proxy.
    from urllib.parse import urlsplit
    from src.ui.vision_reset import reset_vision_latch
    if not request.is_json:
        return jsonify({"ok": False, "error": "JSON 요청만 허용됩니다."}), 415
    origin = request.headers.get("Origin", "")
    if not origin or urlsplit(origin).netloc != request.host:
        return jsonify({"ok": False, "error": "관리자 요청 출처가 올바르지 않습니다."}), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or set(data) != {"episode_id", "confirm_all_workers_safe", "pin"}:
        return jsonify({"ok": False, "error": "관리자 RESET 요청 형식 오류"}), 400
    status, result = reset_vision_latch(
        host=VISION_HTTP_HOST,
        port=VISION_HTTP_PORT,
        pin=data["pin"],
        expected_pin=VISION_RESET_PIN,
        episode_id=data["episode_id"],
        confirmed=data["confirm_all_workers_safe"],
        enabled=VISION_HTTP_ENABLED,
    )
    return jsonify(result), status


@app.get("/api/translation/history")
def api_translation_history():
    # On-demand, read-only archive; never sends audio or replays recordings.
    try:
        limit = max(1, min(int(request.args.get("limit", "30")), 50))
    except (TypeError, ValueError):
        limit = 30
    response = jsonify({"rows": read_translation_archive(LOG_CSV, limit=limit),
                        "note": "CSV 처리 기록 · 수신기 재생 ACK 아님"})
    response.headers["Cache-Control"] = "no-store"
    return response


@app.route("/api/history")
def api_history():
    return jsonify({"rows": read_history(10)})


@app.route("/api/events")
def api_events():
    return jsonify({"rows": _build_events(6)})


def _int_arg(name: str, default: int) -> int:
    try:
        return int(request.args.get(name, default))
    except (TypeError, ValueError):
        return default


@app.get("/api/records")
def api_records():
    """Read-only, server-side paged / filtered / searchable view of every stored record."""
    date = request.args.get("date", "").strip()
    if date and (len(date) != 10 or date[4] != "-" or date[7] != "-"):
        date = ""
    result = _record_store().query(
        flt=request.args.get("filter", "all"),
        q=request.args.get("q", "")[:200],
        sort=request.args.get("sort", "time_desc"),
        page=_int_arg("page", 1),
        page_size=_int_arg("page_size", 30),
        date=date,
    )
    response = jsonify(result)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/api/records/recent")
def api_records_recent():
    """Main-screen list: last few general/emergency records of the current UI session."""
    since = bv.parse_epoch(UI_SESSION_STARTED_AT)
    response = jsonify({"rows": _record_store().recent(limit=_int_arg("limit", 5), since_epoch=since)})
    response.headers["Cache-Control"] = "no-store"
    return response


def stop_broadcast_process() -> None:
    """Stop the controller session and every inherited worker/aplay child."""
    global broadcast_process

    with _broadcast_lock:
        process = broadcast_process
        session_id = state.get("mic_session_id")

    if process is None:
        with _broadcast_lock:
            state["running"] = False
            state["mic_session_id"] = None
        return

    if process.poll() is not None:
        with _broadcast_lock:
            if broadcast_process is process:
                broadcast_process = None
                state["running"] = False
                state["mic_session_id"] = None
        return

    try:
        process_group = os.getpgid(process.pid)
        os.killpg(process_group, signal.SIGINT)
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            os.killpg(process_group, signal.SIGTERM)
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                os.killpg(process_group, signal.SIGKILL)
                process.wait(timeout=3)
    except ProcessLookupError:
        pass
    finally:
        process_ended = process.poll() is not None
        with _broadcast_lock:
            if broadcast_process is process:
                if process_ended:
                    try:
                        _write_admin_mic_state("stopped", process.pid, session_id)
                    finally:
                        broadcast_process = None
                        state["running"] = False
                        state["mic_session_id"] = None
                else:
                    state["running"] = True


def _fast_path_active() -> bool:
    """True while an emergency Fast Path broadcast is active. Fails closed on unexpected errors."""
    try:
        return bool(fast_path_view(_read_event_jsonl(400), time.time(), _controller_running()).get("active"))
    except Exception as error:  # noqa: BLE001
        print(f"[NRF MODE] Fast Path 상태 확인 실패 - 안전을 위해 변경 차단: {error}", flush=True)
        return True


@app.post("/api/auracast/mode")
def api_auracast_mode():
    """Fully rebuild the two nRF BIGs and publish the matching route mode."""

    if not hardware_enabled():
        return jsonify({"ok": False, "error": "개발본 nRF 설정 실행은 비활성화되어 있습니다."}), 403
    if not request.is_json:
        return jsonify({"ok": False, "error": "JSON 요청만 허용됩니다."}), 415
    try:
        config = parse_mode(request.get_json(silent=True))
    except ValueError as error:
        return jsonify({"ok": False, "error": str(error)}), 400

    if _fast_path_active():
        return jsonify({
            "ok": False,
            "error": "긴급(Fast Path) 방송 진행 중에는 방송 모드를 변경할 수 없습니다. 방송이 끝난 뒤 다시 시도해주세요.",
        }), 409
    if not _broadcast_mode_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "다른 nRF 모드 변경이 진행 중입니다."}), 409
    try:
        # Sends stop, clear, the complete preset/BIS/program/name setup and start, plus read-only
        # `nac show` queries that verify the real BIG state.  The controller/GPU worker process is
        # not stopped or restarted.
        configure_transmitter_names(config, abort_check=_fast_path_active)
        save_mode(config)
    except ModeChangeAborted as error:
        print(f"[NRF MODE] 변경 취소: {error}", flush=True)
        return jsonify({"ok": False, "error": str(error)}), 409
    except Exception as error:
        print(f"[NRF MODE] 변경 실패: {type(error).__name__}: {error}", flush=True)
        return jsonify({
            "ok": False,
            "error": f"nRF 방송 모드 재설정 실패: {type(error).__name__}: {error}",
        }), 500
    finally:
        _broadcast_mode_lock.release()

    return jsonify({
        "ok": True,
        "broadcast_mode": config.public(),
        "note": "송신기 광고명/Broadcast Name/Program Info와 라우팅 모드 적용됨 · 수신기 목록 캐시는 재검색 필요 · 실제 재생 ACK는 확인되지 않음",
    })


@app.route("/api/start", methods=["POST"])
def api_start():
    global broadcast_process

    if not hardware_enabled():
        return jsonify({"ok": False, "error": "개발본 방송 실행은 비활성화되어 있습니다."}), 403
    if _controller_running():
        return jsonify({"ok": False, "error": "이미 방송이 실행 중입니다."}), 400

    data = request.get_json(silent=True) or {}
    # Fixed site policy: translated microphone audio always goes to every output.
    ptt_outputs = ["BTD700", "BIG0", "BIG1"]
    languages = ["zh", "vi"]

    from src.translation.language_support import invalid_language_status
    language_error = invalid_language_status(languages)
    if language_error:
        return jsonify(language_error), 400

    if blocked_broadcast_languages(languages):
        return jsonify(broadcast_block_status(languages)), 400

    assignment, slot_error = request_assignment(data.get("foreign_slots"))
    if slot_error:
        return jsonify(slot_error), 400

    valid = [lang for lang in languages if lang in ("zh", "vi")]
    if not valid:
        return jsonify({"ok": False, "error": "송출 언어를 선택해주세요."}), 400
    # state["languages"] keys are legacy UI keys; the corresponding output language is Chinese/Chinese/Vietnamese.
    shown = [{"BTD700": "ko", "BIG0": "zh", "BIG1": "vi"}[o] for o in ptt_outputs]

    if not _broadcast_mode_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "다른 nRF 시작/종료 작업이 진행 중입니다."}), 409
    try:
        if _controller_running():
            return jsonify({"ok": False, "error": "이미 방송이 실행 중입니다."}), 400
        if _fast_path_active():
            return jsonify({"ok": False, "error": "긴급방송 진행 중에는 송신기 설정을 다시 시작할 수 없습니다."}), 409
        mode, _ = load_mode()
        try:
            # Starting the UI broadcast now also configures and starts both nRF BIGs.
            configure_transmitter_names(mode, abort_check=_fast_path_active)
            save_mode(mode)
        except ModeChangeAborted as error:
            return jsonify({"ok": False, "error": str(error)}), 409
        except Exception as error:
            print(f"[NRF START] 실패: {type(error).__name__}: {error}", flush=True)
            return jsonify({"ok": False, "error": f"nRF NAC 시작/검증 실패: {error}"}), 500

        mic_session_id = f"{os.getpid()}-{time.time_ns()}"
        env = os.environ.copy()
        env["SAYFE_FOREIGN_A"] = assignment.foreign_a
        env["SAYFE_FOREIGN_B"] = assignment.foreign_b
        env["SAYFE_LANGUAGES"] = ",".join(valid)
        env["SAYFE_PTT_OUTPUTS"] = ",".join(ptt_outputs)
        env["TOKENIZERS_PARALLELISM"] = "false"
        env["CONSTRUCTION_SAFETY_NLLB_MODEL"] = os.environ.get(
            "CONSTRUCTION_SAFETY_NLLB_MODEL", str(ROOT / "models" / "nllb_600m_ct2_int8")
        )
        env["CONSTRUCTION_SAFETY_TRANSLATION_DEVICE"] = "cuda"
        env["PYTHONPATH"] = str(ROOT)
        env["SAYFE_MIC_SESSION_ID"] = mic_session_id
        # The UI owns the receive-only gas BLE client; do not start a second BLE link in the worker.
        env["SAYFE_GAS_ENABLED"] = "0"

        command = [str(PYTHON_BIN), str(ROOT / "scripts" / "ui_mic_controller.py")]
        with _broadcast_lock:
            if _controller_running():
                return jsonify({"ok": False, "error": "이미 방송이 실행 중입니다."}), 400
            try:
                process = subprocess.Popen(
                    command,
                    cwd=str(ROOT),
                    env=env,
                    start_new_session=True,
                )
                setattr(process, _MIC_SESSION_ATTR, mic_session_id)
                broadcast_process = process
                state["running"] = True
                state["languages"] = shown
                state["started_at"] = _now_iso()
                state["mic_session_id"] = mic_session_id
                _write_admin_mic_state(
                    "starting",
                    process.pid,
                    mic_session_id,
                )

                print()
                print("=" * 60)
                print("SAYFE BROADCAST START")
                print("PTT OUTPUTS:", ptt_outputs, "| TRANSLATION:", valid)
                print("nRF NAC: BIG0/BIG1 configured and streaming")
                print("PID:", process.pid)
                print("=" * 60)

                return jsonify({
                    "ok": True, "languages": valid, "outputs": ptt_outputs,
                    "nrf": {"streaming": True, "names": ["CHINESE", "VIETNAMESE"]},
                    "pid": process.pid,
                })
            except Exception as exc:
                broadcast_process = None
                state["running"] = False
                state["mic_session_id"] = None
                return jsonify({"ok": False, "error": str(exc)}), 500
    finally:
        _broadcast_mode_lock.release()


@app.route("/api/mic/start", methods=["POST"])
def api_mic_start():
    global broadcast_process

    if not hardware_enabled():
        return jsonify({"ok": False, "error": "개발본 마이크 실행은 비활성화되어 있습니다."}), 403

    if not _controller_running() or broadcast_process is None:
        return jsonify({
            "ok": False,
            "error": "방송 시스템을 먼저 시작해주세요.",
        }), 409

    process = broadcast_process
    mic = _admin_mic_state(True)
    if mic.get("status") != "ready":
        return jsonify({
            "ok": False,
            "error": "관리자 마이크가 아직 준비되지 않았거나 처리 중입니다.",
            "status": mic.get("status"),
        }), 409

    session_id = state.get("mic_session_id")
    _write_admin_mic_state("requested", process.pid, session_id)

    try:
        if process.poll() is not None:
            raise ProcessLookupError
        os.kill(process.pid, signal.SIGUSR1)
    except ProcessLookupError:
        state["running"] = False
        state["mic_session_id"] = None
        broadcast_process = None
        return jsonify({
            "ok": False,
            "error": "관리자 음성 컨트롤러가 종료되었습니다.",
        }), 409

    return jsonify({"ok": True, "status": "requested"})


@app.route("/api/stop", methods=["POST"])
def api_stop():
    if not hardware_enabled():
        return jsonify({"ok": False, "error": "개발본 방송 실행은 비활성화되어 있습니다."}), 403
    if not _broadcast_mode_lock.acquire(blocking=False):
        return jsonify({"ok": False, "error": "다른 nRF 시작/종료 작업이 진행 중입니다."}), 409
    try:
        stop_broadcast_process()
        if _controller_running():
            return jsonify({"ok": False, "error": "오디오 Controller 종료를 확인하지 못해 nRF를 중지하지 않았습니다."}), 500
        try:
            nrf = stop_transmitter()
        except Exception as error:
            print(f"[NRF STOP] 실패: {type(error).__name__}: {error}", flush=True)
            return jsonify({"ok": False, "error": f"nRF NAC 종료/검증 실패: {error}"}), 500
    finally:
        _broadcast_mode_lock.release()
    print()
    print("=" * 60)
    print("SAYFE BROADCAST STOP")
    print("=" * 60)
    return jsonify({"ok": True, "nrf": nrf})


if __name__ == "__main__":
    FINAL_UI_DIR.mkdir(parents=True, exist_ok=True)
    from src.sensors.esp32_ble_ui_service import start_esp32_ble_ui_service
    from src.sensors.control_ble_service import start_control_ble_service_from_env
    from src.watchdog.vision_heartbeat import start_vision_heartbeat_receiver

    gas_ui_service = start_esp32_ble_ui_service() if hardware_enabled() else None
    vision_heartbeat_service = start_vision_heartbeat_receiver() if hardware_enabled() else None
    control_ble_service = None
    if CONTROL_BLE_ENABLED:
        try:
            control_ble_service = start_control_ble_service_from_env(CONTROL_STATUS_JSON)
        except Exception as error:
            # Keep the UI available to show the missing/stale publisher fault.
            print(f"[CONTROL BLE] Monitor startup failed: {error}", flush=True)
    if VISION_HTTP_ENABLED or CONTROL_VISION_ENABLED:
        vision_http.start()
    print("=" * 60)
    print("SAYFE Final Competition UI")
    print(f"http://0.0.0.0:{UI_PORT}")
    print("=" * 60)
    try:
        app.run(host="0.0.0.0" if hardware_enabled() else "127.0.0.1",
                port=UI_PORT, debug=False, threaded=True)
    finally:
        if control_ble_service is not None:
            control_ble_service.stop()
        vision_http.stop()
        vision_relay.stop()
        if gas_ui_service is not None:
            gas_ui_service.stop()
        if vision_heartbeat_service is not None:
            vision_heartbeat_service.stop()
