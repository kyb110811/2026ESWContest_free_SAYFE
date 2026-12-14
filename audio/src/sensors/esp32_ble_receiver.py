"""Restartable ESP32-C3 BLE gas receiver for the SAY:FE GPU worker."""

from __future__ import annotations

import asyncio
import json
import logging
import logging.handlers
import os
import re
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from src.runtime_paths import OUTPUT_ROOT, workspace_path


DEVICE_NAME = "ESP32C3_MQ"
DEFAULT_MAC = "AA:BB:CC:DD:EE:01"
SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"
DEFAULT_THRESHOLD = 1000
RETRY_SECONDS = 5.0
MQ_PATTERN = re.compile(r"(?:^|,)\s*MQ\s*=\s*(-?\d+)")
WATCHDOG_TICK_SECONDS = 1.0
DEFAULT_STATUS_PATH = (
    OUTPUT_ROOT / "final_ui" / "gas_status.json"
)

# Watchdog (link) states. These never feed the gas decision (see gas_state).
WAITING_FIRST_DATA = "WAITING_FIRST_DATA"
NORMAL = "NORMAL"
DISCONNECTED = "DISCONNECTED"
RX_TIMEOUT = "RX_TIMEOUT"
ERROR = "ERROR"
STOPPED = "STOPPED"


def parse_mq(data: bytes | str) -> int | None:
    """Extract an MQ integer from one ESP32 notification."""
    message = (
        data.decode("utf-8", errors="ignore")
        if isinstance(data, bytes)
        else data
    )
    match = MQ_PATTERN.search(message)
    return int(match.group(1)) if match else None


class GasThresholdLatch:
    """Fire once above threshold, then re-arm at or below it."""

    def __init__(
        self,
        threshold: int = DEFAULT_THRESHOLD,
        on_danger: Callable[[int], object] | None = None,
    ) -> None:
        self.threshold = threshold
        self.on_danger = on_danger
        self._armed = True

    def rearm(self) -> None:
        """Let the next over-threshold reading fire again (used after a failed delivery)."""
        self._armed = True

    def update(self, mq: int) -> bool:
        if mq > self.threshold:
            if not self._armed:
                return False
            self._armed = False
            print(f"[SAY:FE GAS] MQ={mq} > {self.threshold}", flush=True)
            if self.on_danger is not None:
                try:
                    self.on_danger(mq)
                except Exception as error:
                    # One audio-path failure must not kill BLE reconnect/notify.
                    print(
                        f"[SAY:FE GAS] GAS_DANGER trigger failed ({error})",
                        flush=True,
                    )
            return True

        if not self._armed:
            self._armed = True
            print(f"[SAY:FE GAS] MQ={mq} re-armed", flush=True)
        return False


def _wall_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


_ATT_RE = re.compile(r"ATT error:?\s*(0x[0-9a-fA-F]+)")
_HCI_RE = re.compile(r"HCI[^0-9]*?(0x[0-9a-fA-F]+)")
_DBUS_RE = re.compile(r"(org\.bluez\.Error\.\w+)")


def describe_error(error: BaseException) -> dict:
    """Describe an exception even when its message is empty.

    error_kind is derived only from the text Bleak/BlueZ gave us (ATT code,
    HCI code, BlueZ D-Bus error name, timeout). It names the layer the error
    was reported at, not who initiated a disconnect.
    """
    text = str(error)
    att = _ATT_RE.search(text)
    hci = _HCI_RE.search(text)
    dbus = _DBUS_RE.search(text)
    if att:
        kind = "ATT"
    elif hci:
        kind = "HCI"
    elif isinstance(error, (asyncio.TimeoutError, TimeoutError)):
        kind = "TIMEOUT"
    elif dbus:
        kind = "BLUEZ"
    else:
        kind = "OTHER"
    return {
        "type": type(error).__name__,
        "repr": repr(error),
        "message": text,
        "kind": kind,
        "att_code": att.group(1) if att else None,
        "hci_code": hci.group(1) if hci else None,
        "bluez_error": dbus.group(1) if dbus else None,
    }


class BleDiagLog:
    """Rotating stage log (gas_ble.log). Never raises into the receiver."""

    def __init__(self, path: Path | str | None) -> None:
        self._logger: logging.Logger | None = None
        if not path:
            return
        try:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            logger = logging.getLogger(f"sayfe.gas_ble.{path}")
            logger.setLevel(logging.INFO)
            logger.propagate = False
            if not logger.handlers:
                handler = logging.handlers.RotatingFileHandler(
                    path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
                )
                handler.setFormatter(logging.Formatter("%(message)s"))
                logger.addHandler(handler)
            self._logger = logger
        except Exception as error:
            print(f"[SAY:FE GAS] ble diag log disabled ({error})", flush=True)

    def event(self, stage: str, result: str, **fields: object) -> None:
        if self._logger is None:
            return
        try:
            record = {"at": _wall_iso(), "stage": stage, "result": result}
            record.update(fields)
            self._logger.info(json.dumps(record, ensure_ascii=False, default=str))
        except Exception:
            pass


def write_status_atomic(path: Path, payload: dict) -> None:
    """Replace the status JSON atomically so readers never see a partial file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


class GasLinkMonitor:
    """Track ESP32 link health separately from the gas decision.

    watchdog_status describes communication only; gas_state describes the last
    valid reading only. A communication fault never produces SAFE or DANGER.
    Elapsed time uses time.monotonic(); wall-clock strings are for display.
    rx_timeout_sec=None disables RX_TIMEOUT (used until the ESP32 notify
    period is verified).
    """

    def __init__(
        self,
        threshold: int = DEFAULT_THRESHOLD,
        rx_timeout_sec: float | None = None,
        mono: Callable[[], float] = time.monotonic,
        wall: Callable[[], str] = _wall_iso,
    ) -> None:
        self.threshold = threshold
        self.rx_timeout_sec = rx_timeout_sec
        self._mono = mono
        self._wall = wall
        self._lock = threading.Lock()
        self._stopped = False
        self._connected = False
        self._had_link = False
        self._awaiting_valid = False  # no valid MQ since last (re)connect/fault
        self._last_valid_mono: float | None = None
        self._last_valid_wall: str | None = None
        self._last_mq: int | None = None
        self._last_error: str | None = None
        self._last_error_wall: str | None = None
        self._last_error_detail: dict = {}
        self._in_error = False
        self._invalid_count = 0
        self._valid_count = 0

    def on_connected(self) -> None:
        with self._lock:
            self._connected = True
            self._had_link = True
            self._awaiting_valid = True

    def on_disconnected(self) -> None:
        with self._lock:
            if self._connected:
                self._had_link = True
            self._connected = False
            self._awaiting_valid = True

    def on_error(
        self,
        message: str,
        stage: str | None = None,
        detail: dict | None = None,
    ) -> None:
        with self._lock:
            self._set_error(message)
            self._last_error_detail = {"stage": stage, **(detail or {})}

    def on_invalid(self, message: str = "invalid MQ message") -> None:
        with self._lock:
            self._invalid_count += 1
            self._set_error(message)
            self._last_error_detail = {"stage": "notify", "kind": "INVALID"}

    def on_valid_mq(self, mq: int) -> None:
        with self._lock:
            self._last_mq = mq
            self._last_valid_mono = self._mono()
            self._last_valid_wall = self._wall()
            self._valid_count += 1
            self._awaiting_valid = False
            self._in_error = False

    def on_stopped(self) -> None:
        with self._lock:
            self._stopped = True
            self._connected = False

    def _set_error(self, message: str) -> None:
        self._last_error = message
        self._last_error_wall = self._wall()
        self._in_error = True

    def _status_locked(self, now: float) -> str:
        if self._stopped:
            return STOPPED
        if self._in_error:
            return ERROR
        if not self._connected:
            return DISCONNECTED if self._had_link else WAITING_FIRST_DATA
        if self._last_valid_mono is None:
            return WAITING_FIRST_DATA
        if self._awaiting_valid:
            # Reconnected but no new valid MQ yet: not recovered.
            return DISCONNECTED
        if (
            self.rx_timeout_sec is not None
            and now - self._last_valid_mono > self.rx_timeout_sec
        ):
            return RX_TIMEOUT
        return NORMAL

    def snapshot(self) -> dict:
        with self._lock:
            now = self._mono()
            status = self._status_locked(now)
            elapsed = (
                None
                if self._last_valid_mono is None
                else round(max(0.0, now - self._last_valid_mono), 3)
            )
            if self._last_mq is None:
                gas_state = "UNKNOWN"
            elif self._last_mq > self.threshold:
                gas_state = "DANGER"
            elif status == NORMAL:
                gas_state = "SAFE"
            else:
                # Link is not healthy: last SAFE reading is not trustworthy.
                gas_state = "UNKNOWN"
            return {
                "watchdog_status": status,
                "gas_state": gas_state,
                "mq": self._last_mq,
                "threshold": self.threshold,
                "last_valid_rx_at": self._last_valid_wall,
                "seconds_since_valid_rx": elapsed,
                "rx_timeout_sec": self.rx_timeout_sec,
                "ble_connected": self._connected,
                "last_error": self._last_error,
                "last_error_at": self._last_error_wall,
                "last_error_stage": self._last_error_detail.get("stage"),
                "last_error_type": self._last_error_detail.get("type"),
                "last_error_repr": self._last_error_detail.get("repr"),
                "last_error_kind": self._last_error_detail.get("kind"),
                "last_error_att_code": self._last_error_detail.get("att_code"),
                "last_error_hci_code": self._last_error_detail.get("hci_code"),
                "valid_count": self._valid_count,
                "invalid_count": self._invalid_count,
                "pid": os.getpid(),
                "published_at": self._wall(),
            }


class Esp32BleGasReceiver:
    """Run Bleak in a daemon thread and reconnect without blocking Safe Path."""

    def __init__(
        self,
        on_danger: Callable[[int], object],
        mac: str = DEFAULT_MAC,
        threshold: int = DEFAULT_THRESHOLD,
        retry_seconds: float = RETRY_SECONDS,
        status_path: Path | str | None = DEFAULT_STATUS_PATH,
        rx_timeout_sec: float | None = None,
        ble_log_path: Path | str | None = None,
    ) -> None:
        self.mac = mac
        self.threshold = threshold
        self.retry_seconds = retry_seconds
        self._latch = GasThresholdLatch(threshold, on_danger)
        self.monitor = GasLinkMonitor(threshold, rx_timeout_sec)
        self.status_path = Path(status_path) if status_path else None
        if ble_log_path is None and self.status_path is not None:
            ble_log_path = self.status_path.with_name("gas_ble.log")
        self.diag = BleDiagLog(ble_log_path)
        self._notify_count = 0
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None

    def publish_status(self) -> None:
        """Write the current snapshot; a write failure must not stop gas input."""
        if self.status_path is None:
            return
        try:
            write_status_atomic(self.status_path, self.monitor.snapshot())
        except Exception as error:
            print(f"[SAY:FE GAS] status publish failed ({error})", flush=True)

    def _watchdog_main(self) -> None:
        # Independent of BLE callbacks, so a silent link is still re-evaluated.
        while not self._stop_event.is_set():
            self.publish_status()
            self._stop_event.wait(WATCHDOG_TICK_SECONDS)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._thread_main,
            name="sayfe-esp32-gas-ble",
            daemon=True,
        )
        self._thread.start()
        if self.status_path is not None:
            self._watchdog_thread = threading.Thread(
                target=self._watchdog_main,
                name="sayfe-esp32-gas-watchdog",
                daemon=True,
            )
            self._watchdog_thread.start()
        print("[SAY:FE GAS] BLE receiver started", flush=True)
        print(
            f"[SAY:FE GAS] target={self.mac} threshold={self.threshold}",
            flush=True,
        )

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=3.0)
        if self._watchdog_thread is not None:
            self._watchdog_thread.join(timeout=3.0)
        self.monitor.on_stopped()
        self.publish_status()

    def _thread_main(self) -> None:
        try:
            asyncio.run(self._run())
        except Exception as error:
            self.monitor.on_error(
                f"thread: {type(error).__name__}: {error!r}",
                stage="thread",
                detail=describe_error(error),
            )
            print(
                f"[SAY:FE GAS] ESP32 unavailable; system continues ({error})",
                flush=True,
            )

    async def _run(self) -> None:
        try:
            from bleak import BleakClient
        except ImportError as error:
            self.monitor.on_error(
                f"import: {type(error).__name__}: {error!r}",
                stage="import",
                detail=describe_error(error),
            )
            print(
                f"[SAY:FE GAS] ESP32 unavailable; system continues ({error})",
                flush=True,
            )
            return

        first_attempt = True
        while not self._stop_event.is_set():
            disconnected = asyncio.Event()
            stage = "connect"
            link_up_at: float | None = None
            self._notify_count = 0

            def on_disconnect(_client: object) -> None:
                disconnected.set()

            self.diag.event("connect", "start", mac=self.mac)
            try:
                async with BleakClient(
                    self.mac,
                    disconnected_callback=on_disconnect,
                    timeout=10.0,
                ) as client:
                    first_attempt = False
                    link_up_at = time.monotonic()
                    self.monitor.on_connected()
                    self.diag.event("connect", "ok")
                    print(f"[SAY:FE GAS] connected {DEVICE_NAME}", flush=True)
                    stage = "start_notify"
                    await client.start_notify(
                        CHARACTERISTIC_UUID,
                        self._notification_handler,
                    )
                    self.diag.event("start_notify", "ok")
                    stage = "wait"
                    while (
                        not self._stop_event.is_set()
                        and client.is_connected
                        and not disconnected.is_set()
                    ):
                        await asyncio.sleep(0.5)
                    # Facts only: which signal ended the wait. Who initiated
                    # the disconnect is not knowable from here.
                    self.diag.event(
                        "wait",
                        "ended",
                        disconnected_callback=disconnected.is_set(),
                        client_is_connected=client.is_connected,
                        stop_requested=self._stop_event.is_set(),
                        connected_seconds=round(time.monotonic() - link_up_at, 3),
                        notifications=self._notify_count,
                    )
                    if client.is_connected:
                        stage = "stop_notify"
                        await client.stop_notify(CHARACTERISTIC_UUID)
                        self.diag.event("stop_notify", "ok")
                    stage = "disconnect"
            except Exception as error:
                detail = describe_error(error)
                self.monitor.on_error(
                    f"{stage}: {detail['type']}: {detail['repr']}",
                    stage=stage,
                    detail=detail,
                )
                self.diag.event(
                    stage,
                    "fail",
                    connected_seconds=(
                        None if link_up_at is None
                        else round(time.monotonic() - link_up_at, 3)
                    ),
                    notifications=self._notify_count,
                    **detail,
                )
                if first_attempt:
                    print(
                        "[SAY:FE GAS] ESP32 unavailable; system continues "
                        f"({detail['type']}: {detail['repr']})",
                        flush=True,
                    )
                    first_attempt = False

            self.monitor.on_disconnected()
            self.diag.event("disconnect", "done")
            if not self._stop_event.is_set():
                print("[SAY:FE GAS] disconnected; retrying", flush=True)
                await self._wait_for_retry()

    async def _wait_for_retry(self) -> None:
        waited = 0.0
        while waited < self.retry_seconds and not self._stop_event.is_set():
            interval = min(0.5, self.retry_seconds - waited)
            await asyncio.sleep(interval)
            waited += interval

    def _notification_handler(self, _sender: object, data: bytearray) -> None:
        self.handle_message(bytes(data))

    def handle_message(self, data: bytes | str) -> None:
        mq = parse_mq(data)
        if mq is None:
            self.monitor.on_invalid()
            return
        self._notify_count += 1
        if self._notify_count == 1:
            self.diag.event("notify", "first_valid_mq_on_link", mq=mq)
        self.monitor.on_valid_mq(mq)
        self._latch.update(mq)


def _enabled_from_environment() -> bool:
    return os.environ.get("SAYFE_GAS_ENABLED", "1").strip().lower() not in {
        "0", "false", "no", "off",
    }


def _rx_timeout_from_environment() -> float | None:
    """RX_TIMEOUT stays off until the ESP32 notify period is verified."""
    raw = os.environ.get("SAYFE_GAS_RX_TIMEOUT_SEC", "").strip()
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        print(f"[SAY:FE GAS] invalid rx timeout {raw!r}; disabled", flush=True)
        return None
    return value if value > 0 else None


def start_esp32_ble_gas_receiver(
    on_danger: Callable[[int], object],
) -> Esp32BleGasReceiver | None:
    """Start the optional receiver; invalid configuration cannot stop startup."""
    if not _enabled_from_environment():
        print("[SAY:FE GAS] BLE receiver disabled", flush=True)
        return None

    mac = os.environ.get("SAYFE_GAS_MAC", DEFAULT_MAC).strip() or DEFAULT_MAC
    raw_threshold = os.environ.get("SAYFE_GAS_THRESHOLD", str(DEFAULT_THRESHOLD))
    try:
        threshold = int(raw_threshold)
    except ValueError:
        print(
            f"[SAY:FE GAS] invalid threshold {raw_threshold!r}; "
            f"using {DEFAULT_THRESHOLD}",
            flush=True,
        )
        threshold = DEFAULT_THRESHOLD

    status_path = workspace_path(os.environ.get("SAYFE_GAS_STATUS_JSON", "").strip() or DEFAULT_STATUS_PATH)
    receiver = Esp32BleGasReceiver(
        on_danger,
        mac=mac,
        threshold=threshold,
        status_path=status_path,
        rx_timeout_sec=_rx_timeout_from_environment(),
    )
    receiver.start()
    return receiver


async def main() -> None:
    """Compatibility entry point for manually observing threshold crossings."""
    receiver = Esp32BleGasReceiver(
        lambda mq: print(f"[SAY:FE GAS] danger callback MQ={mq}", flush=True)
    )
    receiver.start()
    try:
        while True:
            await asyncio.sleep(1)
    finally:
        receiver.stop()


if __name__ == "__main__":
    asyncio.run(main())
