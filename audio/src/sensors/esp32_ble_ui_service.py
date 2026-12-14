"""Background ESP32-C3 BLE telemetry publisher for the SAYFE final UI.

This service is receive-only.  It deliberately does not evaluate an MQ danger
threshold, trigger Fast Path audio, or write to the ESP32 characteristic.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

from src.sensors.esp32_ble_auto_client import (
    DEFAULT_MAC,
    Esp32BleAutoClient,
    GasTelemetry,
)
from src.runtime_paths import workspace_path
from src.sensors.esp32_ble_receiver import (
    CHARACTERISTIC_UUID,
    DEFAULT_STATUS_PATH,
    DEVICE_NAME,
    SERVICE_UUID,
    describe_error,
    write_status_atomic,
)


DEFAULT_RX_TIMEOUT_SECONDS = 3.0
STATUS_PUBLISH_SECONDS = 0.5

WAITING_FIRST_DATA = "WAITING_FIRST_DATA"
NORMAL = "NORMAL"
DISCONNECTED = "DISCONNECTED"
RX_TIMEOUT = "RX_TIMEOUT"
ERROR = "ERROR"
STOPPED = "STOPPED"


def _wall_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _positive_float(value: str, default: float, *, allow_zero: bool = False) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if parsed > 0 or (allow_zero and parsed == 0):
        return parsed
    return default


class GasUiStatus:
    """Thread-safe UI status that never turns telemetry into a gas decision."""

    def __init__(
        self,
        *,
        mac: str = DEFAULT_MAC,
        device_name: str = DEVICE_NAME,
        rx_timeout_sec: float = DEFAULT_RX_TIMEOUT_SECONDS,
        mono=time.monotonic,
        wall=_wall_iso,
    ) -> None:
        self.mac = mac
        self.device_name = device_name
        self.rx_timeout_sec = rx_timeout_sec
        self._mono = mono
        self._wall = wall
        self._lock = threading.Lock()
        self._watchdog_status = WAITING_FIRST_DATA
        self._link_state = "STARTING"
        self._ble_connected = False
        self._had_valid_data = False
        self._last_valid_mono: float | None = None
        self._last_valid_at: str | None = None
        self._last_link_change_at = self._wall()
        self._last_error: str | None = None
        self._last_error_at: str | None = None
        self._last_error_stage: str | None = None
        self._esp_status: str | None = None
        self._mq: int | None = None
        self._motor: int | None = None
        self._raw: str | None = None
        self._valid_count = 0
        self._notify_intervals: list[float] = []

    def on_link_state(self, state: str, details: Mapping[str, object]) -> None:
        state = state.strip().upper()
        with self._lock:
            self._link_state = state
            self._last_link_change_at = str(details.get("at") or self._wall())

            if state in {"CONNECTED", "GATT_READY", "RECEIVING"}:
                self._ble_connected = True
                # A reconnect is not healthy until a new complete payload is
                # received on this connection.
                self._watchdog_status = (
                    DISCONNECTED if self._had_valid_data else WAITING_FIRST_DATA
                )
            elif state == "ERROR":
                self._ble_connected = False
                self._watchdog_status = ERROR
                error_type = str(details.get("type") or "Error")
                error_message = str(details.get("message") or details.get("repr") or "")
                self._last_error_stage = str(details.get("stage") or "unknown")
                self._last_error = (
                    f"{self._last_error_stage}: {error_type}: {error_message}"
                ).rstrip(": ")
                self._last_error_at = self._last_link_change_at
            elif state == "DISCONNECTED":
                self._ble_connected = False
                self._watchdog_status = DISCONNECTED
            elif state == "STOPPED":
                self._ble_connected = False
                self._watchdog_status = STOPPED
            elif state in {"SCANNING", "NOT_FOUND", "FOUND", "CONNECTING"}:
                self._ble_connected = False
                self._watchdog_status = (
                    DISCONNECTED if self._had_valid_data else WAITING_FIRST_DATA
                )

    def on_telemetry(self, reading: GasTelemetry) -> None:
        with self._lock:
            now = self._mono()
            if self._last_valid_mono is not None:
                interval = max(0.0, now - self._last_valid_mono)
                self._notify_intervals.append(interval)
                # Recent bounded evidence is enough for timeout calibration
                # and avoids unbounded growth during long deployments.
                self._notify_intervals = self._notify_intervals[-256:]
            self._esp_status = reading.status
            self._mq = reading.mq
            self._motor = reading.motor
            self._raw = reading.raw
            self._last_valid_mono = now
            self._last_valid_at = reading.received_at
            self._valid_count += 1
            self._had_valid_data = True
            self._ble_connected = True
            self._watchdog_status = NORMAL

    def on_internal_error(self, stage: str, error: BaseException) -> None:
        detail = describe_error(error)
        self.on_link_state(
            "ERROR",
            {
                "at": self._wall(),
                "stage": stage,
                **detail,
            },
        )

    def on_stopped(self) -> None:
        self.on_link_state("STOPPED", {"at": self._wall()})

    def snapshot(self) -> dict[str, object]:
        with self._lock:
            now = self._mono()
            elapsed = (
                None
                if self._last_valid_mono is None
                else round(max(0.0, now - self._last_valid_mono), 3)
            )
            status = self._watchdog_status
            if status == NORMAL:
                if not self._ble_connected:
                    status = DISCONNECTED
                elif elapsed is None:
                    status = WAITING_FIRST_DATA
                elif elapsed > self.rx_timeout_sec:
                    status = RX_TIMEOUT

            intervals = sorted(self._notify_intervals)
            interval_count = len(intervals)
            interval_mean = (
                None if not intervals else sum(intervals) / interval_count
            )
            interval_p95 = (
                None
                if not intervals
                else intervals[max(0, min(interval_count - 1, int(interval_count * 0.95 + 0.999) - 1))]
            )

            return {
                "watchdog_status": status,
                "ble_link_state": self._link_state,
                "ble_connected": self._ble_connected,
                "device_name": self.device_name,
                "mac": self.mac,
                "esp_status": self._esp_status,
                "mq": self._mq,
                "motor": self._motor,
                "raw": self._raw,
                "last_valid_rx_at": self._last_valid_at,
                "seconds_since_valid_rx": elapsed,
                "rx_timeout_sec": self.rx_timeout_sec,
                "last_link_change_at": self._last_link_change_at,
                "last_error": self._last_error,
                "last_error_at": self._last_error_at,
                "last_error_stage": self._last_error_stage,
                "valid_count": self._valid_count,
                "notify_interval_sample_count": interval_count,
                "notify_interval_last_sec": (
                    None if not intervals else round(self._notify_intervals[-1], 3)
                ),
                "notify_interval_mean_sec": (
                    None if interval_mean is None else round(interval_mean, 3)
                ),
                "notify_interval_p95_sec": (
                    None if interval_p95 is None else round(interval_p95, 3)
                ),
                "notify_interval_max_sec": (
                    None if not intervals else round(intervals[-1], 3)
                ),
                "timeout_to_mean_ratio": (
                    None
                    if not interval_mean or interval_mean <= 0
                    else round(self.rx_timeout_sec / interval_mean, 2)
                ),
                "pid": os.getpid(),
                "published_at": self._wall(),
                # Explicitly separate ESP telemetry from a future, approved
                # site-specific hazard decision.
                "gas_state": "UNKNOWN",
                "threshold": None,
                "danger_evaluation_enabled": False,
                "write_operations_enabled": False,
            }


class Esp32BleUiService:
    """Own the async BLE client in a thread and publish fresh UI JSON."""

    def __init__(
        self,
        *,
        mac: str = DEFAULT_MAC,
        device_name: str = DEVICE_NAME,
        service_uuid: str = SERVICE_UUID,
        characteristic_uuid: str = CHARACTERISTIC_UUID,
        scan_seconds: float = 5.0,
        retry_seconds: float = 3.0,
        rx_timeout_sec: float = DEFAULT_RX_TIMEOUT_SECONDS,
        status_path: Path | str = DEFAULT_STATUS_PATH,
        log_path: Path | str | None = None,
    ) -> None:
        self.status_path = Path(status_path)
        self.status = GasUiStatus(
            mac=mac,
            device_name=device_name,
            rx_timeout_sec=rx_timeout_sec,
        )
        self.client = Esp32BleAutoClient(
            self.status.on_telemetry,
            on_link_state=self._on_link_state,
            mac=mac,
            device_name=device_name,
            service_uuid=service_uuid,
            characteristic_uuid=characteristic_uuid,
            scan_seconds=scan_seconds,
            retry_seconds=retry_seconds,
            log_path=log_path,
        )
        self._stop_event = threading.Event()
        # BLE callbacks and the periodic publisher can fire concurrently.
        # The shared atomic writer uses one PID-based temp name, so serialize
        # writes within this process to prevent one replace racing another.
        self._publish_lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._publisher_thread: threading.Thread | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _on_link_state(self, state: str, details: Mapping[str, object]) -> None:
        self.status.on_link_state(state, details)
        extra = ""
        if state == "ERROR":
            extra = f" stage={details.get('stage')} error={details.get('message') or details.get('repr')}"
        elif details.get("address"):
            extra = f" address={details.get('address')}"
        print(f"[SAY:FE GAS UI] {state}{extra}", flush=True)
        self.publish_status()

    def publish_status(self) -> None:
        try:
            with self._publish_lock:
                write_status_atomic(self.status_path, self.status.snapshot())
        except Exception as error:
            print(f"[SAY:FE GAS UI] status publish failed ({error})", flush=True)

    def _publisher_main(self) -> None:
        while not self._stop_event.is_set():
            self.publish_status()
            self._stop_event.wait(STATUS_PUBLISH_SECONDS)

    def _ble_main(self) -> None:
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            if not self._stop_event.is_set():
                loop.run_until_complete(self.client.run_forever())
        except Exception as error:
            self.status.on_internal_error("ble_thread", error)
            self.publish_status()
            print(f"[SAY:FE GAS UI] BLE thread error ({error})", flush=True)
        finally:
            self._loop = None
            loop.close()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self.publish_status()
        self._publisher_thread = threading.Thread(
            target=self._publisher_main,
            name="sayfe-gas-ui-publisher",
            daemon=True,
        )
        self._thread = threading.Thread(
            target=self._ble_main,
            name="sayfe-gas-ui-ble",
            daemon=True,
        )
        self._publisher_thread.start()
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        loop = self._loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self.client.request_stop)
        if self._thread is not None:
            self._thread.join(timeout=8.0)
        if self._publisher_thread is not None:
            self._publisher_thread.join(timeout=2.0)
        self.status.on_stopped()
        self.publish_status()


def _enabled_from_environment() -> bool:
    return os.environ.get("SAYFE_GAS_ENABLED", "1").strip().lower() not in {
        "0", "false", "no", "off",
    }


def start_esp32_ble_ui_service() -> Esp32BleUiService | None:
    """Create the final-UI BLE service from environment configuration."""
    if not _enabled_from_environment():
        print("[SAY:FE GAS UI] receiver disabled", flush=True)
        return None

    status_path = workspace_path(
        os.environ.get("SAYFE_GAS_STATUS_JSON", "").strip()
        or DEFAULT_STATUS_PATH
    )
    log_path = workspace_path(
        os.environ.get("SAYFE_GAS_AUTO_LOG", "").strip()
        or status_path.with_name("gas_ble_auto.log")
    )
    service = Esp32BleUiService(
        mac=os.environ.get("SAYFE_GAS_MAC", DEFAULT_MAC).strip() or DEFAULT_MAC,
        device_name=os.environ.get("SAYFE_GAS_NAME", DEVICE_NAME).strip() or DEVICE_NAME,
        scan_seconds=_positive_float(
            os.environ.get("SAYFE_GAS_SCAN_SEC", "5.0"), 5.0
        ),
        retry_seconds=_positive_float(
            os.environ.get("SAYFE_GAS_RETRY_SEC", "3.0"), 3.0, allow_zero=True
        ),
        rx_timeout_sec=_positive_float(
            os.environ.get(
                "SAYFE_GAS_RX_TIMEOUT_SEC", str(DEFAULT_RX_TIMEOUT_SECONDS)
            ),
            DEFAULT_RX_TIMEOUT_SECONDS,
        ),
        status_path=status_path,
        log_path=log_path,
    )
    service.start()
    return service


__all__ = [
    "Esp32BleUiService",
    "GasUiStatus",
    "start_esp32_ble_ui_service",
]
