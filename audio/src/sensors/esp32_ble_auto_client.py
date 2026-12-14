"""Receive ESP32-C3 gas telemetry over BLE without taking safety actions.

This module is intentionally separate from ``esp32_ble_receiver``'s production
threshold/Auracast path.  It reuses the established SAY:FE BLE constants and
diagnostic helpers, but only scans, connects, subscribes, parses and reports.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from src.sensors.esp32_ble_receiver import (
    BleDiagLog,
    CHARACTERISTIC_UUID,
    DEVICE_NAME,
    SERVICE_UUID,
    describe_error,
)


DEFAULT_MAC = "AA:BB:CC:DD:EE:02"
DEFAULT_SCAN_SECONDS = 5.0
DEFAULT_RETRY_SECONDS = 3.0
MAX_STREAM_BUFFER = 4096

_STATUS_START_RE = re.compile(r"STATUS\s*=", re.IGNORECASE)
_FIELD_PATTERNS = {
    "status": re.compile(r"(?:^|[,;\s])STATUS\s*=\s*([^,;\r\n\x00]+)", re.IGNORECASE),
    "mq": re.compile(r"(?:^|[,;\s])MQ\s*=\s*(-?\d+)", re.IGNORECASE),
    "motor": re.compile(r"(?:^|[,;\s])MOTOR\s*=\s*(-?\d+)", re.IGNORECASE),
}


def _wall_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _normalize_mac(value: str) -> str:
    return value.strip().replace("-", ":").upper()


@dataclass(frozen=True)
class GasTelemetry:
    """One complete notification payload from the ESP32-C3."""

    status: str
    mq: int
    motor: int
    raw: str
    received_at: str

    def as_dict(self) -> dict[str, object]:
        """Return a JSON-serializable shape for later UI integration."""
        return asdict(self)


def parse_gas_telemetry(data: bytes | bytearray | str) -> GasTelemetry | None:
    """Parse one complete payload containing ``STATUS``, ``MQ`` and ``MOTOR``.

    No local threshold or meaning is assigned to ``status`` or ``mq``.  Values
    are reported exactly as supplied by the ESP32, apart from whitespace.
    """
    if isinstance(data, (bytes, bytearray)):
        text = bytes(data).decode("utf-8", errors="replace")
    else:
        text = str(data)
    text = text.strip("\x00 \t\r\n")
    starts = list(_STATUS_START_RE.finditer(text))
    if starts:
        # The callback can receive more than one frame in a packet. Parse the
        # first frame here; GasTelemetryStreamDecoder handles all frame edges.
        text = text[starts[0].start():starts[1].start() if len(starts) > 1 else len(text)]
    fields = {name: pattern.search(text) for name, pattern in _FIELD_PATTERNS.items()}
    if any(match is None for match in fields.values()):
        return None
    raw = text.strip(" ,;\t\r\n")
    return GasTelemetry(
        status=fields["status"].group(1).strip(),
        mq=int(fields["mq"].group(1)),
        motor=int(fields["motor"].group(1)),
        raw=raw,
        received_at=_wall_iso(),
    )


class GasTelemetryStreamDecoder:
    """Reassemble BLE notification fragments and split coalesced frames."""

    def __init__(self, max_buffer: int = MAX_STREAM_BUFFER) -> None:
        self.max_buffer = max_buffer
        self._buffer = ""

    def reset(self) -> None:
        self._buffer = ""

    def feed(self, data: bytes | bytearray | str) -> list[GasTelemetry]:
        if isinstance(data, (bytes, bytearray)):
            chunk = bytes(data).decode("utf-8", errors="replace")
        else:
            chunk = str(data)
        self._buffer += chunk.replace("\x00", "")

        readings: list[GasTelemetry] = []
        starts = list(_STATUS_START_RE.finditer(self._buffer))
        if starts:
            # Ignore any bytes before the first frame marker, then parse each
            # frame independently. Keep an incomplete final frame for the next
            # BLE notification instead of dropping a fragmented payload.
            self._buffer = self._buffer[starts[0].start():]
            starts = list(_STATUS_START_RE.finditer(self._buffer))
            consumed = 0
            for index, marker in enumerate(starts):
                end = starts[index + 1].start() if index + 1 < len(starts) else len(self._buffer)
                reading = parse_gas_telemetry(self._buffer[marker.start():end])
                if reading is None:
                    if index + 1 < len(starts):
                        consumed = end
                        continue
                    break
                readings.append(reading)
                consumed = end
            if consumed:
                self._buffer = self._buffer[consumed:]

        if len(self._buffer) > self.max_buffer:
            # Keep only a possible beginning of the newest frame.
            marker = self._buffer.upper().rfind("STATUS=")
            self._buffer = self._buffer[marker:] if marker >= 0 else ""
        return readings


def choose_discovered_device(
    discovered: Mapping[str, tuple[Any, Any]],
    mac: str,
    device_name: str,
    service_uuid: str,
) -> tuple[Any | None, str | None]:
    """Select the advertised name/service first; use the remembered MAC as fallback."""
    target_mac = _normalize_mac(mac)
    service_uuid = service_uuid.lower()
    mac_match: Any | None = None
    exact_name: list[Any] = []
    name_and_service: list[Any] = []

    for device, advertisement in discovered.values():
        address = _normalize_mac(str(getattr(device, "address", "")))
        if address == target_mac:
            mac_match = device

        name = (
            getattr(advertisement, "local_name", None)
            or getattr(device, "name", None)
            or ""
        )
        if name != device_name:
            continue
        exact_name.append(device)
        advertised_uuids = {
            str(value).lower()
            for value in (getattr(advertisement, "service_uuids", None) or [])
        }
        if service_uuid in advertised_uuids:
            name_and_service.append(device)

    if name_and_service:
        return name_and_service[0], "name+service"
    if exact_name:
        return exact_name[0], "name"
    if mac_match is not None:
        return mac_match, "mac"
    return None, None


TelemetryCallback = Callable[[GasTelemetry], object]
LinkCallback = Callable[[str, Mapping[str, object]], object]


class Esp32BleAutoClient:
    """Continuously scan, connect and receive notify data from an ESP32-C3.

    ``run_forever`` re-scans after every link loss, so an ESP32 power cycle is
    recovered automatically.  Callbacks must return promptly; consumers that
    do heavier work should enqueue the event for another worker.
    """

    def __init__(
        self,
        on_telemetry: TelemetryCallback,
        *,
        on_link_state: LinkCallback | None = None,
        mac: str = DEFAULT_MAC,
        device_name: str = DEVICE_NAME,
        service_uuid: str = SERVICE_UUID,
        characteristic_uuid: str = CHARACTERISTIC_UUID,
        scan_seconds: float = DEFAULT_SCAN_SECONDS,
        retry_seconds: float = DEFAULT_RETRY_SECONDS,
        log_path: Path | str | None = None,
    ) -> None:
        if scan_seconds <= 0:
            raise ValueError("scan_seconds must be greater than zero")
        if retry_seconds < 0:
            raise ValueError("retry_seconds cannot be negative")
        self.on_telemetry = on_telemetry
        self.on_link_state = on_link_state
        self.mac = _normalize_mac(mac)
        self.device_name = device_name
        self.service_uuid = service_uuid.lower()
        self.characteristic_uuid = characteristic_uuid.lower()
        self.scan_seconds = scan_seconds
        self.retry_seconds = retry_seconds
        self.diag = BleDiagLog(log_path)
        self.decoder = GasTelemetryStreamDecoder()
        self.connected = False
        self.last_reading: GasTelemetry | None = None
        self._stop_event: asyncio.Event | None = None
        self._notification_count = 0
        self._parsed_frame_count = 0

    def request_stop(self) -> None:
        """Ask a running client to exit at the next async checkpoint."""
        if self._stop_event is not None:
            self._stop_event.set()

    def _emit(self, state: str, **details: object) -> None:
        payload = {"at": _wall_iso(), **details}
        # BleDiagLog uses ``stage`` and ``result`` as positional parameter
        # names, so preserve same-named link details under unambiguous keys.
        log_details = dict(details)
        if "stage" in log_details:
            log_details["operation_stage"] = log_details.pop("stage")
        if "result" in log_details:
            log_details["operation_result"] = log_details.pop("result")
        self.diag.event("link", state.lower(), **log_details)
        if self.on_link_state is not None:
            try:
                self.on_link_state(state, payload)
            except Exception as error:
                self.diag.event(
                    "link_callback",
                    "fail",
                    type=type(error).__name__,
                    message=str(error),
                )

    async def _scan(self, scanner_class: Any) -> Any | None:
        self._emit(
            "SCANNING",
            mac=self.mac,
            name=self.device_name,
            timeout_sec=self.scan_seconds,
        )
        discovered = await scanner_class.discover(
            timeout=self.scan_seconds,
            return_adv=True,
        )
        device, matched_by = choose_discovered_device(
            discovered,
            self.mac,
            self.device_name,
            self.service_uuid,
        )
        if device is None:
            self._emit("NOT_FOUND", retry_sec=self.retry_seconds)
            return None
        self._emit(
            "FOUND",
            address=str(getattr(device, "address", "")),
            name=str(getattr(device, "name", "") or self.device_name),
            matched_by=matched_by,
        )
        return device

    def _validate_gatt(self, client: Any) -> Sequence[str]:
        service = client.services.get_service(self.service_uuid)
        if service is None:
            raise RuntimeError(f"required service not found: {self.service_uuid}")
        characteristic = service.get_characteristic(self.characteristic_uuid)
        if characteristic is None:
            raise RuntimeError(
                f"required characteristic not found: {self.characteristic_uuid}"
            )
        properties = tuple(str(value).lower() for value in characteristic.properties)
        if "notify" not in properties:
            raise RuntimeError(
                f"characteristic does not support notify: {properties!r}"
            )
        return properties

    def _notification_handler(self, _sender: object, data: bytearray) -> None:
        self._notification_count += 1
        raw_bytes = bytes(data)
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        print(
            f"[SAY:FE GAS BLE] RX packet={self._notification_count} "
            f"bytes={len(raw_bytes)} payload={raw_text[:512]!r}",
            flush=True,
        )
        self.diag.event(
            "notify_raw",
            "received",
            count=self._notification_count,
            byte_count=len(raw_bytes),
            raw=raw_text[:512],
            hex=raw_bytes[:256].hex(),
        )
        for reading in self.decoder.feed(data):
            self._parsed_frame_count += 1
            self.last_reading = reading
            print(
                f"[SAY:FE GAS BLE] FRAME #{self._parsed_frame_count} "
                f"STATUS={reading.status} MQ={reading.mq} MOTOR={reading.motor}",
                flush=True,
            )
            self.diag.event(
                "notify_frame",
                "ok",
                count=self._parsed_frame_count,
                notification_count=self._notification_count,
                status=reading.status,
                mq=reading.mq,
                motor=reading.motor,
            )
            try:
                self.on_telemetry(reading)
            except Exception as error:
                self.diag.event(
                    "telemetry_callback",
                    "fail",
                    type=type(error).__name__,
                    message=str(error),
                )

    async def _wait_retry(self) -> None:
        if self._stop_event is None or self._stop_event.is_set():
            return
        if self.retry_seconds == 0:
            await asyncio.sleep(0)
            return
        try:
            await asyncio.wait_for(
                self._stop_event.wait(), timeout=self.retry_seconds
            )
        except asyncio.TimeoutError:
            pass

    async def run_forever(self) -> None:
        """Run until ``request_stop`` is called or this task is cancelled."""
        try:
            from bleak import BleakClient, BleakScanner
        except ImportError as error:
            self._emit("ERROR", stage="import", **describe_error(error))
            raise

        self._stop_event = asyncio.Event()
        self._emit("STARTED", wifi_used=False, write_operations=False)
        try:
            while not self._stop_event.is_set():
                stage = "scan"
                disconnected = asyncio.Event()
                try:
                    device = await self._scan(BleakScanner)
                    if device is None:
                        await self._wait_retry()
                        continue

                    loop = asyncio.get_running_loop()

                    def on_disconnect(_client: object) -> None:
                        loop.call_soon_threadsafe(disconnected.set)

                    stage = "connect"
                    self._emit(
                        "CONNECTING",
                        address=str(getattr(device, "address", self.mac)),
                    )
                    async with BleakClient(
                        device,
                        disconnected_callback=on_disconnect,
                        timeout=10.0,
                    ) as client:
                        self.connected = True
                        self.decoder.reset()
                        self._notification_count = 0
                        self._parsed_frame_count = 0
                        self._emit("CONNECTED", address=client.address)

                        stage = "gatt_validate"
                        properties = self._validate_gatt(client)
                        self._emit(
                            "GATT_READY",
                            service_uuid=self.service_uuid,
                            characteristic_uuid=self.characteristic_uuid,
                            properties=list(properties),
                        )

                        # A duration timer or signal may have fired while
                        # BlueZ was connecting or resolving services.
                        if self._stop_event.is_set():
                            continue

                        stage = "start_notify"
                        await client.start_notify(
                            self.characteristic_uuid,
                            self._notification_handler,
                        )
                        self._emit("RECEIVING", notifications=0, parsed_frames=0)
                        stage = "wait"
                        while (
                            not self._stop_event.is_set()
                            and client.is_connected
                            and not disconnected.is_set()
                        ):
                            await asyncio.sleep(0.25)

                        if client.is_connected:
                            stage = "stop_notify"
                            await client.stop_notify(self.characteristic_uuid)
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    details = describe_error(error)
                    self._emit("ERROR", stage=stage, **details)
                finally:
                    was_connected = self.connected
                    self.connected = False
                    self.decoder.reset()
                    if was_connected:
                        self._emit(
                            "DISCONNECTED",
                            notifications=self._notification_count,
                            parsed_frames=self._parsed_frame_count,
                            retry_sec=(
                                None
                                if self._stop_event.is_set()
                                else self.retry_seconds
                            ),
                        )

                if not self._stop_event.is_set():
                    await self._wait_retry()
        finally:
            self.connected = False
            self._emit("STOPPED")


__all__ = [
    "DEFAULT_MAC",
    "Esp32BleAutoClient",
    "GasTelemetry",
    "GasTelemetryStreamDecoder",
    "choose_discovered_device",
    "parse_gas_telemetry",
]
