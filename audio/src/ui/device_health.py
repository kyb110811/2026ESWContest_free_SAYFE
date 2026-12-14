"""Read-only current-health judgments for UI state snapshots.

These functions never reset receiver history, hazards, or control permissions.
The caller supplies a clock and process probe so file/API tests need no devices.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
import math


FUTURE_SKEW_SEC = 1.0
VISION_STATES = {
    "WAITING_FIRST_HEARTBEAT", "NORMAL", "COMM_LOST",
    "DEVICE_FAULT", "ERROR", "STOPPED",
}
GAS_STATES = {
    "WAITING_FIRST_DATA", "NORMAL", "DISCONNECTED",
    "RX_TIMEOUT", "ERROR", "STOPPED",
}
CONTROL_BLE_STATES = {
    "SCANNING", "CONNECTING", "WAITING_HEARTBEAT", "ONLINE",
    "HEARTBEAT_TIMEOUT", "DISCONNECTED", "ERROR", "STOPPED",
}


def _number(value: object, *, positive: bool = False) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        return None
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(number) or number < 0 or (positive and number == 0):
        return None
    return number


def _age(timestamp: object, now: datetime) -> float | None:
    # Only explicit source timestamps count. A fresh mtime is not a heartbeat.
    if not isinstance(timestamp, str) or not timestamp.strip():
        return None
    try:
        parsed = datetime.fromisoformat(timestamp.strip().replace("Z", "+00:00"))
        if parsed.tzinfo is None or now.tzinfo is None:
            return None
        age = (now - parsed).total_seconds()
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(age) or age < -FUTURE_SKEW_SEC:
        return None
    return max(0.0, age)


def _base(data: object, now: datetime) -> dict:
    payload = dict(data) if isinstance(data, Mapping) else {}
    published_at = payload.get("published_at")
    publish_age = _age(published_at, now)
    return {
        "data": payload, "configured": data is not None,
        "online": False, "stale": False, "timestamp": published_at,
        "age_sec": publish_age, "published_at": published_at,
        "publish_age_sec": publish_age,
    }


def _result(view: dict, status: str, detail: str, **extra: object) -> dict:
    return {**view, "status": status, "detail": detail, **extra}


def _alive(pid: object, probe: Callable[[int], bool]) -> bool:
    # bool, floats and strings are not receiver PID evidence.
    if type(pid) is not int or pid <= 0:
        return False
    try:
        return bool(probe(pid))
    except Exception:
        return False


def vision_health(data: object, *, now: datetime, node_timeout_sec: float,
                  pid_alive: Callable[[int], bool]) -> dict:
    view = _base(data, now)
    raw = view["data"]
    recovery_history = any(raw.get(key) is True for key in (
        "manual_reset_required", "recovery_pending"))
    reported_age = _number(raw.get("heartbeat_age_sec"))
    publish_age = view["publish_age_sec"]
    effective_age = (
        reported_age + publish_age
        if reported_age is not None and publish_age is not None else None
    )
    view.update({
        "timestamp": raw.get("last_heartbeat_at") or raw.get("timestamp"),
        "age_sec": effective_age, "heartbeat_age_sec": effective_age,
        "recovery_history": recovery_history,
        "history_note": "이전 장애·재시작 이력 있음" if recovery_history else None,
        "fault_component": None, "fault_reason": None,
    })

    def fault(status: str, detail: str, *, component: str = "COMMUNICATION",
              stale: bool = False) -> dict:
        return _result(view, status, detail, fault_component=component,
                       fault_reason=detail, stale=stale)

    if data is None:
        return _result(view, "WAITING_FIRST_HEARTBEAT", "vision heartbeat 대기")
    reported = raw.get("watchdog_status")
    if not isinstance(reported, str) or reported not in VISION_STATES:
        return fault("ERROR", "Vision 상태 형식 오류")
    if publish_age is None:
        return fault("ERROR", "Vision 상태 게시 시각 오류")
    if reported == "STOPPED":
        return fault("STOPPED", "Vision 수신 중지")
    if publish_age > node_timeout_sec:
        return fault("COMM_LOST", f"Vision 상태 게시 {publish_age:.1f}s 중단", stale=True)
    if "pid" in raw and not _alive(raw["pid"], pid_alive):
        return fault("ERROR", "Vision 수신 프로세스 종료 또는 PID 오류")
    timeout = _number(raw.get("heartbeat_timeout_sec", 3.5), positive=True)
    if timeout is None:
        return fault("ERROR", "Vision heartbeat 제한시간 오류")
    if effective_age is not None and effective_age > timeout:
        return fault("COMM_LOST", f"Heartbeat {effective_age:.1f}s 미수신", stale=True)
    if reported == "WAITING_FIRST_HEARTBEAT":
        return _result(view, reported, "vision heartbeat 대기")
    if reported in {"COMM_LOST", "ERROR"}:
        detail = str(raw.get("fault_reason") or raw.get("detail") or reported)
        return fault(reported, detail)
    if reported == "DEVICE_FAULT":
        # Preserve the receiver's component diagnosis while it is current.
        detail = str(raw.get("fault_reason") or raw.get("detail") or "Vision 장치 장애")
        return fault(reported, detail, component=str(raw.get("fault_component") or "VISION"))
    if effective_age is None:
        return fault("ERROR", "Vision heartbeat 경과시간 오류")
    if type(raw.get("camera_ok")) is not bool or type(raw.get("inference_ok")) is not bool:
        return fault("ERROR", "Vision 카메라·추론 상태 확인 불가", component="VISION")
    failed = [name for name, key in (("CAMERA", "camera_ok"), ("INFERENCE", "inference_ok"))
              if raw[key] is False]
    if failed:
        return fault("DEVICE_FAULT", "Vision " + "+".join(failed) + " 장애",
                     component="+".join(failed))
    if raw.get("online") is not True:
        return fault("ERROR", "Vision 정상 상태와 online 값 불일치")
    return _result(view, "NORMAL", "Heartbeat 수신 중", online=True)


def gas_health(data: object, *, now: datetime, node_timeout_sec: float,
               pid_alive: Callable[[int], bool]) -> dict:
    view = _base(data, now)
    raw = view["data"]
    publish_age = view["publish_age_sec"]
    reported_age = _number(raw.get("seconds_since_valid_rx"))
    effective_age = (reported_age + publish_age
                     if reported_age is not None and publish_age is not None else None)
    timeout_value = raw.get("rx_timeout_sec", 3.0)
    timeout = _number(timeout_value, positive=True)
    # GasLinkMonitor explicitly uses null to disable receive timeout. Keep
    # that producer policy; publication/PID/connection evidence still applies.
    timeout_disabled = "rx_timeout_sec" in raw and timeout_value is None
    view.update({"seconds_since_valid_rx": effective_age, "age_sec": effective_age,
                 "rx_timeout_sec": timeout, "rx_timeout_enabled": not timeout_disabled})
    if data is None:
        return _result(view, "NO_FILE", "gas_status.json 없음")
    reported = raw.get("watchdog_status")
    if not isinstance(reported, str) or reported not in GAS_STATES or publish_age is None:
        return _result(view, "INVALID_JSON", "gas_status.json 형식 오류")
    if reported == "STOPPED":
        return _result(view, reported, "가스 수신 중지")
    if publish_age > node_timeout_sec:
        return _result(view, "STATUS_STALE", f"상태 게시 {publish_age:.1f}s 중단", stale=True)
    if not _alive(raw.get("pid"), pid_alive):
        return _result(view, "WORKER_DEAD", "worker 종료 또는 PID 오류")
    if reported != "NORMAL":
        detail = raw.get("last_error") if reported in {"ERROR", "DISCONNECTED"} else None
        return _result(view, reported, str(detail or reported))
    if raw.get("ble_connected") is not True:
        return _result(view, "DISCONNECTED", "BLE 연결 확인 필요")
    if (timeout is None and not timeout_disabled) or (raw.get("seconds_since_valid_rx") is not None and reported_age is None):
        return _result(view, "INVALID_JSON", "가스 수신 경과시간 또는 제한시간 오류")
    if effective_age is None or not raw.get("last_valid_rx_at"):
        return _result(view, "WAITING_FIRST_DATA", "유효 Notify 수신 대기")
    if _age(raw.get("last_valid_rx_at"), now) is None:
        return _result(view, "INVALID_JSON", "가스 유효 수신 시각 오류")
    if timeout is not None and effective_age > timeout:
        return _result(view, "RX_TIMEOUT", f"유효 Notify {effective_age:.1f}s 미수신", stale=True)
    detail = "BLE 연결·유효 Notify 확인 (수신 제한시간 비활성)" if timeout_disabled else "BLE 유효 Notify 수신 중"
    return _result(view, "NORMAL", detail, online=True)


def control_ble_health(data: object, *, now: datetime, timeout_sec: float,
                       pid_alive: Callable[[int], bool] | None = None) -> dict:
    """Validate locally received CONTROL heartbeats, independent of device control.

    The producer uses a monotonic clock. Add time since publication so a frozen
    ONLINE snapshot cannot keep the device healthy while the UI continues polling.
    No connection, command or ACK flag substitutes for a valid heartbeat.
    """
    view = _base(data, now)
    raw = view["data"]
    timestamp = raw.get("timestamp")
    publish_age = _age(timestamp, now)
    reported_age = _number(raw.get("heartbeat_age_sec"))
    timeout = _number(raw.get("heartbeat_timeout_sec", 3.0), positive=True)
    effective_age = (reported_age + publish_age
                     if reported_age is not None and publish_age is not None else None)
    view.update({"source": "control_ble", "timestamp": timestamp,
                 "published_at": timestamp, "publish_age_sec": publish_age,
                 "age_sec": effective_age, "heartbeat_age_sec": effective_age,
                 "heartbeat_at": raw.get("heartbeat_at"),
                 "heartbeat_timeout_sec": timeout, "connected": raw.get("connected") is True})
    if data is None:
        return _result(view, "NO_FILE", "CONTROL BLE 상태 파일 없음")
    reported = raw.get("state")
    if (raw.get("source") != "control_ble"
            or type(raw.get("schema_version")) is not int or raw["schema_version"] != 1
            or not isinstance(reported, str) or reported not in CONTROL_BLE_STATES
            or publish_age is None or type(raw.get("online")) is not bool
            or type(raw.get("connected")) is not bool or timeout is None):
        return _result(view, "INVALID_JSON", "CONTROL BLE 상태 형식 또는 시각 오류")
    if reported == "STOPPED":
        return _result(view, reported, "CONTROL BLE 감시 중지")
    if publish_age > timeout_sec:
        return _result(view, "STATUS_STALE", f"CONTROL 상태 게시 {publish_age:.1f}s 중단", stale=True)
    if "pid" in raw and pid_alive is not None and not _alive(raw["pid"], pid_alive):
        return _result(view, "WORKER_DEAD", "CONTROL BLE 감시 프로세스 종료 또는 PID 오류")
    if reported != "ONLINE":
        detail = {
            "SCANNING": "굴착기 ESP32 BLE 검색 중",
            "CONNECTING": "굴착기 ESP32 BLE 연결 중",
            "WAITING_HEARTBEAT": "첫 CONTROL Heartbeat 대기",
            "HEARTBEAT_TIMEOUT": "CONTROL Heartbeat 수신 중단",
            "DISCONNECTED": "굴착기 ESP32 BLE 연결 끊김",
            "ERROR": "CONTROL BLE 수신 오류",
        }[reported]
        if reported in {"DISCONNECTED", "ERROR"} and raw.get("last_error"):
            detail += " · " + str(raw["last_error"])[:160]
        return _result(view, reported, detail, stale=reported == "HEARTBEAT_TIMEOUT")
    if raw["connected"] is not True:
        return _result(view, "DISCONNECTED", "굴착기 ESP32 BLE 연결 끊김")
    if effective_age is None or _age(raw.get("heartbeat_at"), now) is None:
        return _result(view, "INVALID_JSON", "CONTROL Heartbeat 수신 근거 오류")
    if effective_age > timeout:
        return _result(view, "HEARTBEAT_TIMEOUT", f"CONTROL Heartbeat {effective_age:.1f}s 미수신", stale=True)
    if raw["online"] is not True:
        return _result(view, "ERROR", "CONTROL Heartbeat 상태와 online 값 불일치")
    return _result(view, "ONLINE", "BLE Heartbeat 수신 중", online=True)


def control_vision_health(observation: object, *, now: datetime, timeout_sec: float = 5.0,
                          heartbeat_timeout_sec: float = 3.0) -> dict:
    """Use Vision's controller report without opening a local BLE connection.

    HTTP reachability and the controller link are separate facts. A fresh HTTP
    response can report a disconnected ESP32. Conversely, a cached connected
    value cannot remain healthy after a failed poll or an expired heartbeat.
    This function never changes a hazard latch or infers command permission.
    """
    obs = observation if isinstance(observation, Mapping) else {}
    raw = dict(obs["control"]) if isinstance(obs.get("control"), Mapping) else {}
    age = _number(obs.get("age_sec"))
    received_at = obs.get("received_at")
    reported_age = _number(raw.get("heartbeat_age_sec"))
    reported_timeout = _number(raw.get("heartbeat_timeout_sec"), positive=True)
    timeout = reported_timeout or _number(heartbeat_timeout_sec, positive=True)
    effective_age = reported_age + age if reported_age is not None and age is not None else None
    view = {
        "source": "vision_http", "data": raw, "configured": True,
        "online": False, "stale": False, "timestamp": received_at,
        "published_at": received_at, "publish_age_sec": age, "age_sec": effective_age,
        "heartbeat_at": raw.get("heartbeat_at"), "heartbeat_age_sec": effective_age,
        "heartbeat_timeout_sec": timeout, "connected": raw.get("ble_connected") is True,
        "http_available": obs.get("available") is True,
        "last_fetch_ok": obs.get("last_fetch_ok") is True,
        "source_error": obs.get("poll_error") or obs.get("error"),
    }
    if obs.get("last_fetch_ok") is not True:
        detail = "Vision 상태 HTTP 수신 불가"
        if obs.get("poll_error") or obs.get("error"):
            detail += " · " + str(obs.get("poll_error") or obs.get("error"))[:160]
        return _result(view, "UNAVAILABLE", detail)
    if (obs.get("available") is not True or obs.get("fresh") is not True
            or age is None or age > timeout_sec):
        return _result(view, "STATUS_STALE", "Vision 상태 수신 지연 · CONTROL 현재 상태 미확인", stale=True)
    if _age(received_at, now) is None:
        return _result(view, "INVALID_JSON", "Vision 상태 수신 시각 오류")
    if raw.get("present") is not True:
        return _result(view, "UNKNOWN", "Vision이 CONTROL 상태를 보고하지 않음")
    if raw.get("invalid_fields") or raw.get("invalid") is True:
        return _result(view, "INVALID_JSON", "Vision CONTROL 상태 필드 형식 오류")

    def state(key):
        value = raw.get(key)
        return value.upper() if isinstance(value, str) else None

    connection, heartbeat = state("connection_state"), state("heartbeat_status")
    status, ble_status = state("status"), state("ble_status")
    if raw.get("enabled") is False:
        return _result(view, "DISABLED", "Vision의 굴착기 ESP32 감시 비활성")
    # Vision's top-level control_connected mirrors ble.online (heartbeat
    # health), whereas ble_connected is the physical BLE connection.
    if (raw.get("ble_connected") is False
            or connection in {"DISCONNECTED", "LOST", "OFFLINE"}
            or heartbeat == "DISCONNECTED"):
        detail = "Vision 보고: 굴착기 ESP32 BLE 연결 끊김"
        if raw.get("last_error"):
            detail += " · " + str(raw["last_error"])[:160]
        return _result(view, "DISCONNECTED", detail)
    if (heartbeat in {"TIMEOUT", "STALE", "HEARTBEAT_TIMEOUT", "HEARTBEAT_LOST", "RX_TIMEOUT", "COMM_LOST"}
            or (effective_age is not None and timeout is not None and effective_age >= timeout)):
        return _result(view, "HEARTBEAT_TIMEOUT", "Vision 보고: CONTROL Heartbeat 수신 중단", stale=True)
    if (raw.get("fault") is True or heartbeat == "NOTIFY_ERROR"
            or status in {"ERROR", "FAULT", "FAILED", "OFFLINE"}
            or ble_status in {"ERROR", "FAULT", "FAILED", "OFFLINE"}):
        detail = "Vision 보고: CONTROL 통신 오류"
        if raw.get("last_error"):
            detail += " · " + str(raw["last_error"])[:160]
        return _result(view, "ERROR", detail)
    if (connection in {"SCANNING", "CONNECTING", "RECONNECTING"}
            or heartbeat in {"WAITING", "WAITING_FIRST_HEARTBEAT", "WAITING_FIRST_DATA"}):
        return _result(view, "WAITING_HEARTBEAT", "Vision의 CONTROL 연결·Heartbeat 확인 대기")
    if (raw.get("online") is False or raw.get("connected") is False
            or raw.get("control_connected") is False):
        return _result(view, "ERROR", "Vision이 CONTROL 오프라인을 보고함")
    healthy_states = {"OK", "ONLINE", "NORMAL", "CONNECTED"}
    if (raw.get("connected") is not True or raw.get("ble_connected") is not True
            or raw.get("online") is not True or raw.get("enabled") is not True
            or raw.get("fault") is not False or status not in healthy_states
            or (ble_status is not None and ble_status not in healthy_states)
            or connection not in {"CONNECTED", "ONLINE"} or heartbeat != "ONLINE"
            or reported_age is None or reported_timeout is None):
        return _result(view, "UNKNOWN", "Vision CONTROL 연결·Heartbeat 확인 근거 부족")
    return _result(view, "ONLINE", "Vision 보고: CONTROL BLE 연결·Heartbeat 정상", online=True)


def control_heartbeat_health(data: object, *, control: dict, now: datetime,
                             node_timeout_sec: float,
                             pid_alive: Callable[[int], bool]) -> dict:
    """Judge the CONTROL report carried by Vision's existing TCP heartbeat.

    The receiver republishes its JSON periodically even without new packets.
    Its heartbeat age plus publication age must therefore be added to Vision's
    reported controller heartbeat age. Camera/inference failures do not make a
    freshly received controller report unavailable.
    """
    raw = dict(data) if isinstance(data, Mapping) else {}
    ctl = dict(control) if isinstance(control, Mapping) else {}
    published_at = raw.get("published_at")
    publish_age = _age(published_at, now)
    reported_age = _number(raw.get("heartbeat_age_sec"))
    receive_age = (reported_age + publish_age
                   if reported_age is not None and publish_age is not None else None)
    receiver_timeout = _number(raw.get("heartbeat_timeout_sec"), positive=True)
    reported_status = raw.get("watchdog_status")
    view = {
        "source": "vision_heartbeat", "configured": True, "data": ctl,
        "online": False, "stale": False, "connected": ctl.get("ble_connected") is True,
        "timestamp": published_at, "published_at": published_at,
        "publish_age_sec": publish_age, "age_sec": None,
        "heartbeat_at": ctl.get("heartbeat_at"), "heartbeat_age_sec": None,
        "heartbeat_timeout_sec": _number(ctl.get("heartbeat_timeout_sec"), positive=True),
        "receiver_heartbeat_age_sec": receive_age,
        "receiver_heartbeat_timeout_sec": receiver_timeout,
        "transport_last_heartbeat_at": raw.get("last_heartbeat_at"),
        "transport_status": reported_status, "transport_available": False,
        "source_error": None,
    }

    def unavailable(status, detail, *, stale=False):
        return _result(view, status, detail, stale=stale, source_error=detail)

    if data is None:
        return unavailable("UNAVAILABLE", "Vision heartbeat(8766) 수신 상태 파일 없음")
    if (not isinstance(reported_status, str) or reported_status not in VISION_STATES
            or publish_age is None or receiver_timeout is None):
        return unavailable("INVALID_JSON", "Vision heartbeat(8766) 수신 상태 형식 또는 시각 오류")
    if reported_status == "STOPPED":
        return unavailable("UNAVAILABLE", "Vision heartbeat(8766) 수신기 중지")
    if publish_age > node_timeout_sec:
        return unavailable("STATUS_STALE", f"Vision heartbeat(8766) 상태 게시 {publish_age:.1f}s 중단", stale=True)
    if not _alive(raw.get("pid"), pid_alive):
        return unavailable("UNAVAILABLE", "Vision heartbeat(8766) 수신 프로세스 종료 또는 PID 오류")
    if reported_status not in {"NORMAL", "DEVICE_FAULT"}:
        reason = str(raw.get("fault_reason") or raw.get("detail") or reported_status)[:160]
        return unavailable("UNAVAILABLE", "Vision heartbeat(8766) 수신 확인 불가 · " + reason,
                           stale=reported_status == "COMM_LOST")
    if receive_age is None:
        return unavailable("INVALID_JSON", "Vision heartbeat(8766) 수신 경과시간 오류")
    if receive_age > receiver_timeout:
        return unavailable("STATUS_STALE", f"Vision heartbeat(8766) {receive_age:.1f}s 미수신", stale=True)

    # Reuse only the controller-report judgment. All availability facts above
    # come from the TCP receiver; no HTTP request or status-file fallback occurs.
    result = control_vision_health({
        "available": True, "fresh": True, "last_fetch_ok": True,
        "age_sec": receive_age, "received_at": published_at, "control": ctl,
    }, now=now, timeout_sec=receiver_timeout)
    result.pop("http_available", None)
    result.pop("last_fetch_ok", None)
    result.update({
        "source": "vision_heartbeat", "publish_age_sec": publish_age,
        "receiver_heartbeat_age_sec": receive_age,
        "receiver_heartbeat_timeout_sec": receiver_timeout,
        "transport_last_heartbeat_at": raw.get("last_heartbeat_at"),
        "transport_status": reported_status, "transport_available": True,
    })
    result["detail"] = result["detail"].replace("Vision 보고:", "Vision heartbeat(8766) 보고:")
    return result


def telemetry_health(data: object, *, now: datetime, timeout_sec: float,
                     pid_alive: Callable[[int], bool] | None = None) -> dict:
    if isinstance(data, Mapping) and data.get("source") == "control_ble":
        return control_ble_health(data, now=now, timeout_sec=timeout_sec, pid_alive=pid_alive)
    view = _base(data, now)
    raw = view["data"]
    timestamp = raw.get("timestamp") or raw.get("last_update") or raw.get("published_at")
    age = _age(timestamp, now)
    view.update({"timestamp": timestamp, "age_sec": age,
                 "published_at": timestamp, "publish_age_sec": age})
    if data is None:
        return _result(view, "NO_FILE", "Control 상태 미구성")
    if age is None or type(raw.get("online")) is not bool:
        return _result(view, "INVALID_JSON", "Control 상태 형식 또는 시각 오류")
    if age > timeout_sec:
        return _result(view, "TIMEOUT", f"Control 상태 {age:.1f}s 미수신", stale=True)
    if not raw["online"]:
        return _result(view, "OFFLINE", "Control 연결 확인 필요")
    return _result(view, "ONLINE", "Control 상태 수신 중", online=True)
