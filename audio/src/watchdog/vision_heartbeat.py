"""Receive-only Vision heartbeat channel for the SAYFE audio Jetson.

Hazard events remain on the proven RFCOMM path.  This TCP channel carries only
health telemetry and never calls equipment control, Fast Path, or Auracast.
"""

from __future__ import annotations

import json
import os
import socket
import threading
import time
import uuid
from collections.abc import Callable, Mapping
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from src.runtime_paths import OUTPUT_ROOT, workspace_path
from typing import Any

PROTOCOL_VERSION = 1
MESSAGE_TYPE = "VISION_HEARTBEAT"
DEFAULT_HEARTBEAT_INTERVAL_SEC = 1.0
DEFAULT_HEARTBEAT_TIMEOUT_SEC = 3.5
DEFAULT_COMPONENT_TIMEOUT_SEC = 2.5
DEFAULT_BIND_HOST = "192.168.100.2"
DEFAULT_PORT = 8766
DEFAULT_ALLOWED_PEER = "192.168.100.1"
DEFAULT_STATUS_PATH = (
    OUTPUT_ROOT / "final_ui" / "vision_status.json"
)
PUBLISH_INTERVAL_SEC = 0.5
MAX_LINE_BYTES = 64 * 1024
# A connection that has delivered no bytes for ``timeout + margin`` is dead for our
# purposes (4.5 s with the default 3.5 s COMM_LOST timeout).  It is closed so that a
# half-open connection (cable pulled, host powered off) cannot keep a new Vision
# connection waiting in the listen backlog.  COMM_LOST itself is still evaluated from
# the last heartbeat age only and is not affected.
DEFAULT_IDLE_MARGIN_SEC = 1.0

WAITING_FIRST_HEARTBEAT = "WAITING_FIRST_HEARTBEAT"
NORMAL = "NORMAL"
COMM_LOST = "COMM_LOST"
DEVICE_FAULT = "DEVICE_FAULT"
ERROR = "ERROR"
STOPPED = "STOPPED"


def _wall_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _write_json_atomic(path: Path, payload: Mapping[str, object]) -> None:
    """Publish one JSON object without exposing partial content to the UI."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(
        f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, path)


def _read_json_object(path: Path) -> dict[str, object]:
    """Read the last published watchdog state without trusting malformed data."""
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def _positive_float(value: object, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _valid_port(value: object, default: int = DEFAULT_PORT) -> int:
    try:
        port = int(value)
    except (TypeError, ValueError):
        return default
    return port if 0 <= port <= 65535 else default


class NewlineJsonDecoder:
    """Incrementally decode bounded newline-delimited JSON objects."""

    def __init__(self, max_line_bytes: int = MAX_LINE_BYTES) -> None:
        self.max_line_bytes = max_line_bytes
        self._buffer = b""

    def feed(self, chunk: bytes) -> list[dict[str, Any]]:
        self._buffer += chunk
        if len(self._buffer) > self.max_line_bytes and b"\n" not in self._buffer:
            self._buffer = b""
            raise ValueError("heartbeat frame exceeds maximum size")

        messages: list[dict[str, Any]] = []
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            if not line.strip():
                continue
            if len(line) > self.max_line_bytes:
                raise ValueError("heartbeat frame exceeds maximum size")
            try:
                value = json.loads(line.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as error:
                raise ValueError(f"invalid heartbeat JSON: {error}") from error
            if not isinstance(value, dict):
                raise ValueError("heartbeat must be a JSON object")
            messages.append(value)
        return messages


MAX_AUDIO_EVENTS = 32


def _audio_events_passthrough(vision: Mapping[str, object]) -> list[dict[str, Any]]:
    """Forward ``vision.audio_events`` untouched for the worker-side Fast Path bridge.

    The health receiver never interprets these events and never calls Fast Path;
    it only republishes the last heartbeat's list (bounded, objects only).
    """
    events = vision.get("audio_events")
    if not isinstance(events, list):
        return []
    return [dict(item) for item in events[:MAX_AUDIO_EVENTS] if isinstance(item, dict)]


_FINAL_RISK_TEXT_KEYS = ("state", "site_state", "episode_id", "event", "event_id", "zone")


def _final_risk_passthrough(vision: Mapping[str, object]) -> dict[str, Any] | None:
    """Forward ``vision.final_risk`` (state / event_id ...) for the worker-side danger bridge.

    Read-only view with fixed keys and bounded values; nothing here is interpreted by the
    health receiver and nothing is ever sent back to Vision.
    """
    risk = vision.get("final_risk")
    if not isinstance(risk, dict):
        return None
    view: dict[str, Any] = {}
    for key in _FINAL_RISK_TEXT_KEYS:
        value = risk.get(key)
        view[key] = value[:80] if isinstance(value, str) else None
    latched = risk.get("hazard_latched")
    view["hazard_latched"] = latched if isinstance(latched, bool) else None
    return view


_CONTROL_VISION_KEYS = (
    "excavator_ble", "control_connected", "control_status",
    "hazard_latched", "restriction_required",
)


def _control_vision_passthrough(vision: Mapping[str, object]) -> dict[str, Any]:
    """Preserve the accepted heartbeat's CONTROL report without interpreting it.

    Keep malformed values visible to the UI validator; do not replace them with
    a previously healthy report. The incoming JSON frame is already size-bounded.
    Detached copies prevent callers or snapshot consumers from changing evidence.
    """
    return {key: deepcopy(vision[key]) for key in _CONTROL_VISION_KEYS if key in vision}


class VisionHealthProbe:
    """Track camera and inference progress inside the Vision process.

    The heartbeat thread remains independent of the inference loop.  If that
    loop stalls, ``last_inference_age_sec`` grows and inference becomes false
    even while the process and TCP connection remain alive.
    """

    def __init__(
        self,
        component_timeout_sec: float = DEFAULT_COMPONENT_TIMEOUT_SEC,
        *,
        mono: Callable[[], float] = time.monotonic,
    ) -> None:
        self.component_timeout_sec = component_timeout_sec
        self._mono = mono
        self._lock = threading.Lock()
        self._last_camera_mono: float | None = None
        self._last_inference_mono: float | None = None
        self._camera_error: str | None = None
        self._inference_error: str | None = None
        self._frame_seq = 0
        self._fps: float | None = None
        self._inference_ms: float | None = None

    def mark_camera_frame(self) -> None:
        with self._lock:
            self._last_camera_mono = self._mono()
            self._camera_error = None

    def mark_camera_fault(self, reason: object = "camera frame unavailable") -> None:
        with self._lock:
            self._camera_error = str(reason)

    def mark_inference_complete(
        self,
        *,
        fps: float | None = None,
        inference_ms: float | None = None,
    ) -> None:
        with self._lock:
            self._last_inference_mono = self._mono()
            self._inference_error = None
            self._frame_seq += 1
            self._fps = None if fps is None else float(fps)
            self._inference_ms = (
                None if inference_ms is None else float(inference_ms)
            )

    def mark_inference_fault(self, reason: object = "inference failed") -> None:
        with self._lock:
            self._inference_error = str(reason)

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            now = self._mono()
            camera_age = (
                None
                if self._last_camera_mono is None
                else max(0.0, now - self._last_camera_mono)
            )
            inference_age = (
                None
                if self._last_inference_mono is None
                else max(0.0, now - self._last_inference_mono)
            )
            camera_ok = (
                camera_age is not None
                and camera_age <= self.component_timeout_sec
                and self._camera_error is None
            )
            inference_ok = (
                inference_age is not None
                and inference_age <= self.component_timeout_sec
                and self._inference_error is None
            )
            return {
                "camera_ok": camera_ok,
                "inference_ok": inference_ok,
                "camera_age_sec": None if camera_age is None else round(camera_age, 3),
                "inference_age_sec": (
                    None if inference_age is None else round(inference_age, 3)
                ),
                "camera_error": self._camera_error,
                "inference_error": self._inference_error,
                "frame_seq": self._frame_seq,
                "fps": self._fps,
                "inference_ms": self._inference_ms,
                "component_timeout_sec": self.component_timeout_sec,
            }


class VisionHeartbeatSender:
    """Send health-only heartbeat frames from Vision to the audio Jetson."""

    def __init__(
        self,
        probe: VisionHealthProbe,
        *,
        target_host: str = "192.168.100.2",
        target_port: int = DEFAULT_PORT,
        interval_sec: float = DEFAULT_HEARTBEAT_INTERVAL_SEC,
        node_id: str = "vision-jetson",
        telemetry_provider: Callable[[], Mapping[str, object]] | None = None,
        connect_timeout_sec: float = 2.0,
    ) -> None:
        self.probe = probe
        self.target_host = target_host
        self.target_port = target_port
        self.interval_sec = interval_sec
        self.node_id = node_id
        self.telemetry_provider = telemetry_provider
        self.connect_timeout_sec = connect_timeout_sec
        self.boot_id = str(uuid.uuid4())
        self._sequence = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._socket: socket.socket | None = None
        self._socket_lock = threading.Lock()

    def _close_socket(self) -> None:
        with self._socket_lock:
            connection, self._socket = self._socket, None
        if connection is not None:
            try:
                connection.close()
            except OSError:
                pass

    def _connection(self) -> socket.socket:
        with self._socket_lock:
            if self._socket is not None:
                return self._socket
            connection = socket.create_connection(
                (self.target_host, self.target_port),
                timeout=self.connect_timeout_sec,
            )
            connection.settimeout(self.connect_timeout_sec)
            self._socket = connection
            return connection

    def _payload(self) -> dict[str, object]:
        self._sequence += 1
        telemetry: dict[str, object] = {}
        if self.telemetry_provider is not None:
            try:
                value = self.telemetry_provider()
                if isinstance(value, Mapping):
                    telemetry = dict(value)
            except Exception as error:
                telemetry = {"telemetry_error": str(error)}
        return {
            "protocol_version": PROTOCOL_VERSION,
            "type": MESSAGE_TYPE,
            "node_id": self.node_id,
            "boot_id": self.boot_id,
            "seq": self._sequence,
            "sent_at": _wall_iso(),
            "health": self.probe.snapshot(),
            "vision": telemetry,
            "control_command": None,
        }

    def send_once(self) -> None:
        data = (json.dumps(self._payload(), ensure_ascii=False) + "\n").encode()
        try:
            self._connection().sendall(data)
        except OSError:
            self._close_socket()
            raise

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.send_once()
            except OSError as error:
                print(f"[SAY:FE VISION HB] send failed ({error})", flush=True)
            self._stop_event.wait(self.interval_sec)
        self._close_socket()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="sayfe-vision-heartbeat-sender",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._close_socket()
        if self._thread is not None:
            self._thread.join(timeout=3.0)


class VisionHeartbeatStatus:
    """Evaluate heartbeat health without authorizing any control action."""

    def __init__(
        self,
        timeout_sec: float = DEFAULT_HEARTBEAT_TIMEOUT_SEC,
        *,
        mono: Callable[[], float] = time.monotonic,
        wall: Callable[[], str] = _wall_iso,
        initial_snapshot: Mapping[str, object] | None = None,
    ) -> None:
        previous = initial_snapshot or {}
        self.timeout_sec = timeout_sec
        self._mono = mono
        self._wall = wall
        self._lock = threading.Lock()
        self._started_mono = self._mono()
        self._status = WAITING_FIRST_HEARTBEAT
        self._last_heartbeat_mono: float | None = None
        self._last_heartbeat_at: str | None = None
        self._last_peer: str | None = None
        self._last_seq: int | None = None
        previous_boot_id = previous.get("boot_id")
        self._last_boot_id: str | None = (
            previous_boot_id if isinstance(previous_boot_id, str) and previous_boot_id else None
        )
        self._last_payload: dict[str, Any] = {}
        self._control_vision: dict[str, Any] = {}
        self._heartbeat_count = 0
        self._last_error: str | None = None
        self._last_error_at: str | None = None
        # A process restart is not a manual RESET.  Preserve an already-latched
        # watchdog recovery requirement from the last atomically published state.
        self._manual_reset_required = previous.get("manual_reset_required") is True
        self._recovery_pending = previous.get("recovery_pending") is True
        self._fault_component: str | None = None
        self._fault_reason: str | None = None
        self._stopped = False

    @staticmethod
    def _validate(payload: Mapping[str, object]) -> tuple[int, str, dict, dict]:
        if payload.get("protocol_version") != PROTOCOL_VERSION:
            raise ValueError("unsupported heartbeat protocol version")
        if payload.get("type") != MESSAGE_TYPE:
            raise ValueError("unexpected heartbeat type")
        seq = payload.get("seq")
        if not isinstance(seq, int) or seq < 1:
            raise ValueError("heartbeat seq must be a positive integer")
        boot_id = payload.get("boot_id")
        if not isinstance(boot_id, str) or not boot_id:
            raise ValueError("heartbeat boot_id is required")
        health = payload.get("health")
        if not isinstance(health, dict):
            raise ValueError("heartbeat health object is required")
        for field in ("camera_ok", "inference_ok"):
            if not isinstance(health.get(field), bool):
                raise ValueError(f"heartbeat {field} must be boolean")
        vision = payload.get("vision")
        if not isinstance(vision, dict):
            vision = {}
        return seq, boot_id, health, vision

    def on_heartbeat(self, payload: Mapping[str, object], peer: str) -> None:
        seq, boot_id, health, _vision = self._validate(payload)
        with self._lock:
            if (
                self._last_boot_id == boot_id
                and self._last_seq is not None
                and seq <= self._last_seq
            ):
                raise ValueError(
                    f"heartbeat seq did not advance: {seq} <= {self._last_seq}"
                )
            previous_status = self._status
            restarted = (
                self._last_boot_id is not None and boot_id != self._last_boot_id
            )
            if restarted:
                self._manual_reset_required = True
                self._recovery_pending = True

            camera_ok = bool(health["camera_ok"])
            inference_ok = bool(health["inference_ok"])
            if not camera_ok or not inference_ok:
                self._status = DEVICE_FAULT
                components = []
                reasons = []
                if not camera_ok:
                    components.append("CAMERA")
                    reasons.append(str(health.get("camera_error") or "camera heartbeat stale"))
                if not inference_ok:
                    components.append("INFERENCE")
                    reasons.append(str(health.get("inference_error") or "inference heartbeat stale"))
                self._fault_component = "+".join(components)
                self._fault_reason = "; ".join(reasons)
                self._manual_reset_required = True
            else:
                self._status = NORMAL
                self._fault_component = None
                self._fault_reason = None
                if previous_status in {COMM_LOST, DEVICE_FAULT, ERROR}:
                    self._manual_reset_required = True
                    self._recovery_pending = True

            self._last_heartbeat_mono = self._mono()
            self._last_heartbeat_at = str(payload.get("sent_at") or self._wall())
            self._last_peer = peer
            self._last_seq = seq
            self._last_boot_id = boot_id
            self._last_payload = dict(payload)
            self._control_vision = _control_vision_passthrough(_vision)
            self._heartbeat_count += 1
            self._last_error = None
            self._stopped = False

    def on_protocol_error(self, error: BaseException) -> None:
        with self._lock:
            self._last_error = f"{type(error).__name__}: {error}"
            self._last_error_at = self._wall()
            if self._last_heartbeat_mono is None:
                self._status = ERROR

    def on_stopped(self) -> None:
        with self._lock:
            self._stopped = True
            self._status = STOPPED

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            now = self._mono()
            age = (
                None
                if self._last_heartbeat_mono is None
                else round(max(0.0, now - self._last_heartbeat_mono), 3)
            )
            status = self._status
            fault_component = self._fault_component
            fault_reason = self._fault_reason
            if not self._stopped and age is not None and age > self.timeout_sec:
                status = COMM_LOST
                fault_component = "COMMUNICATION"
                fault_reason = (
                    f"no heartbeat for {age:.1f}s (timeout {self.timeout_sec:.1f}s)"
                )
                self._status = COMM_LOST
                self._manual_reset_required = True
                self._fault_component = fault_component
                self._fault_reason = fault_reason
            elif (
                not self._stopped
                and age is None
                and status == WAITING_FIRST_HEARTBEAT
                and now - self._started_mono > self.timeout_sec
            ):
                status = COMM_LOST
                fault_component = "COMMUNICATION"
                fault_reason = (
                    f"no initial heartbeat within {self.timeout_sec:.1f}s"
                )
                self._status = COMM_LOST
                self._manual_reset_required = True
                self._fault_component = fault_component
                self._fault_reason = fault_reason

            health = self._last_payload.get("health")
            health = health if isinstance(health, dict) else {}
            vision = self._last_payload.get("vision")
            vision = vision if isinstance(vision, dict) else {}
            last_event = vision.get("last_event")
            hazard_latched = vision.get("status") == "DANGER"
            event_name = (
                (
                    last_event.get("event")
                    if isinstance(last_event, dict)
                    else vision.get("event")
                )
                if hazard_latched
                else "NONE"
            )
            detail = fault_reason or (
                "Vision recovered · MANUAL RESET REQUIRED"
                if status == NORMAL and self._recovery_pending
                else "Vision heartbeat normal"
                if status == NORMAL
                else status
            )
            return {
                "watchdog_status": status,
                "online": status == NORMAL,
                "timestamp": self._last_heartbeat_at,
                "last_heartbeat_at": self._last_heartbeat_at,
                "heartbeat_age_sec": age,
                "heartbeat_timeout_sec": self.timeout_sec,
                "heartbeat_count": self._heartbeat_count,
                "heartbeat_seq": self._last_seq,
                "remote_ip": self._last_peer,
                "boot_id": self._last_boot_id,
                "camera_ok": health.get("camera_ok"),
                "camera_age_sec": health.get("camera_age_sec"),
                "inference_ok": health.get("inference_ok"),
                "inference_age_sec": health.get("inference_age_sec"),
                "frame_seq": health.get("frame_seq"),
                "fps": health.get("fps", vision.get("fps")),
                "inference_ms": health.get(
                    "inference_ms", vision.get("inference_ms")
                ),
                "fault_component": fault_component,
                "fault_reason": fault_reason,
                "reason": detail,
                "detail": detail,
                "event": event_name or "NONE",
                "hazard_latched": hazard_latched,
                "person_detected": vision.get("person_detected"),
                "equipment_detected": vision.get("excavator_detected"),
                "confidence": vision.get("person_confidence"),
                "stream_url": vision.get("stream_url"),
                "audio_events": _audio_events_passthrough(vision),
                "final_risk": _final_risk_passthrough(vision),
                "vision": deepcopy(self._control_vision),
                "last_error": self._last_error,
                "last_error_at": self._last_error_at,
                "manual_reset_required": self._manual_reset_required,
                "recovery_pending": self._recovery_pending,
                "control_reenable_allowed": False,
                "control_command": None,
                "pid": os.getpid(),
                "published_at": self._wall(),
            }


class VisionHeartbeatReceiverService:
    """LAN heartbeat server and atomic ``vision_status.json`` publisher."""

    def __init__(
        self,
        *,
        bind_host: str = DEFAULT_BIND_HOST,
        port: int = DEFAULT_PORT,
        allowed_peer: str = DEFAULT_ALLOWED_PEER,
        timeout_sec: float = DEFAULT_HEARTBEAT_TIMEOUT_SEC,
        status_path: Path | str = DEFAULT_STATUS_PATH,
        idle_timeout_sec: float | None = None,
    ) -> None:
        self.bind_host = bind_host
        self.port = port
        self.allowed_peer = allowed_peer
        self.status_path = Path(status_path)
        self.status = VisionHeartbeatStatus(
            timeout_sec,
            initial_snapshot=_read_json_object(self.status_path),
        )
        # Never shorter than the COMM_LOST timeout; default = timeout + 1 s (4.5 s).
        self.idle_timeout_sec = max(
            timeout_sec,
            _positive_float(idle_timeout_sec, timeout_sec + DEFAULT_IDLE_MARGIN_SEC),
        )
        self.bound_port: int | None = None
        self.ready_event = threading.Event()
        self._stop_event = threading.Event()
        self._server: socket.socket | None = None
        self._server_thread: threading.Thread | None = None
        self._publisher_thread: threading.Thread | None = None
        self._publish_lock = threading.Lock()

    def publish_status(self) -> None:
        try:
            with self._publish_lock:
                _write_json_atomic(self.status_path, self.status.snapshot())
        except Exception as error:
            print(f"[SAY:FE VISION HB] status publish failed ({error})", flush=True)

    def _publisher_main(self) -> None:
        while not self._stop_event.is_set():
            self.publish_status()
            self._stop_event.wait(PUBLISH_INTERVAL_SEC)

    def _receive_client(self, client: socket.socket, peer: str) -> None:
        decoder = NewlineJsonDecoder()
        client.settimeout(0.5)
        last_data = time.monotonic()
        while not self._stop_event.is_set():
            try:
                chunk = client.recv(4096)
            except socket.timeout:
                if time.monotonic() - last_data > self.idle_timeout_sec:
                    # Not a protocol error: just stop serving a connection that has
                    # gone silent so the accept loop can take the next one.
                    print(
                        f"[SAY:FE VISION HB] idle connection from {peer} closed "
                        f"after {self.idle_timeout_sec:.1f}s without data",
                        flush=True,
                    )
                    return
                continue
            except OSError as error:
                # RST / network error on THIS connection must not stop the receiver.
                print(
                    f"[SAY:FE VISION HB] connection from {peer} ended "
                    f"({type(error).__name__}); waiting for a new connection",
                    flush=True,
                )
                return
            if not chunk:
                return
            last_data = time.monotonic()
            try:
                messages = decoder.feed(chunk)
                for payload in messages:
                    self.status.on_heartbeat(payload, peer)
                    self.publish_status()
            except ValueError as error:
                self.status.on_protocol_error(error)
                self.publish_status()
                return

    def _server_main(self) -> None:
        server: socket.socket | None = None
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((self.bind_host, self.port))
            server.listen(4)
            server.settimeout(0.5)
            self._server = server
            self.bound_port = int(server.getsockname()[1])
            self.ready_event.set()
            print(
                f"[SAY:FE VISION HB] listening {self.bind_host}:{self.bound_port} "
                f"peer={self.allowed_peer}",
                flush=True,
            )
            while not self._stop_event.is_set():
                try:
                    client, address = server.accept()
                except socket.timeout:
                    continue
                except ConnectionError:
                    # A client that reset before we accepted it (e.g. ECONNABORTED).
                    continue
                except OSError:
                    if self._stop_event.is_set():
                        break
                    raise
                peer = str(address[0])
                if self.allowed_peer and peer != self.allowed_peer:
                    self.status.on_protocol_error(
                        PermissionError(f"heartbeat peer rejected: {peer}")
                    )
                    client.close()
                    continue
                try:
                    self._receive_client(client, peer)
                finally:
                    try:
                        client.close()
                    except OSError:
                        pass
        except Exception as error:
            self.status.on_protocol_error(error)
            self.publish_status()
            self.ready_event.set()
            print(f"[SAY:FE VISION HB] receiver error ({error})", flush=True)
        finally:
            if server is not None:
                try:
                    server.close()
                except OSError:
                    pass
            self._server = None

    def start(self) -> None:
        if self._server_thread is not None and self._server_thread.is_alive():
            return
        self._stop_event.clear()
        self.publish_status()
        self._publisher_thread = threading.Thread(
            target=self._publisher_main,
            name="sayfe-vision-heartbeat-publisher",
            daemon=True,
        )
        self._server_thread = threading.Thread(
            target=self._server_main,
            name="sayfe-vision-heartbeat-receiver",
            daemon=True,
        )
        self._publisher_thread.start()
        self._server_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        server = self._server
        if server is not None:
            try:
                server.close()
            except OSError:
                pass
        if self._server_thread is not None:
            self._server_thread.join(timeout=2.0)
        if self._publisher_thread is not None:
            self._publisher_thread.join(timeout=2.0)
        self.status.on_stopped()
        self.publish_status()


def _enabled_from_environment() -> bool:
    return os.environ.get("SAYFE_VISION_HEARTBEAT_ENABLED", "1").strip().lower() not in {
        "0", "false", "no", "off",
    }


def start_vision_heartbeat_receiver() -> VisionHeartbeatReceiverService | None:
    if not _enabled_from_environment():
        print("[SAY:FE VISION HB] receiver disabled", flush=True)
        return None
    service = VisionHeartbeatReceiverService(
        bind_host=os.environ.get(
            "SAYFE_VISION_HEARTBEAT_BIND", DEFAULT_BIND_HOST
        ).strip() or DEFAULT_BIND_HOST,
        port=_valid_port(os.environ.get("SAYFE_VISION_HEARTBEAT_PORT"), DEFAULT_PORT),
        allowed_peer=os.environ.get(
            "SAYFE_VISION_HEARTBEAT_PEER", DEFAULT_ALLOWED_PEER
        ).strip(),
        timeout_sec=_positive_float(
            os.environ.get("SAYFE_VISION_HEARTBEAT_TIMEOUT_SEC"),
            DEFAULT_HEARTBEAT_TIMEOUT_SEC,
        ),
        status_path=workspace_path(os.environ.get("SAYFE_VISION_STATUS_JSON", "").strip()
        or DEFAULT_STATUS_PATH),
    )
    service.start()
    return service


__all__ = [
    "COMM_LOST",
    "DEVICE_FAULT",
    "NORMAL",
    "VisionHealthProbe",
    "VisionHeartbeatReceiverService",
    "VisionHeartbeatSender",
    "VisionHeartbeatStatus",
    "start_vision_heartbeat_receiver",
]
