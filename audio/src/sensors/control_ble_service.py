"""Receive excavator BLE heartbeats; never send equipment control commands.

An alive notification proves communication only, not command acknowledgement,
interlock release or permission to operate. A fresh publisher timestamp alone
must never make a silent BLE link healthy.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import fcntl
import json
import math
import os
from pathlib import Path
import tempfile
import threading
import time

DEVICE_NAME = "ESP32C3_EXCAVATOR"
SERVICE_UUID = "7f4a1001-8c21-4b7d-9a31-123456789001"
CHARACTERISTIC_UUID = "7f4a1002-8c21-4b7d-9a31-123456789002"
HEARTBEAT_MESSAGE = "ESP32C3_EXCAVATOR alive"
PUBLISH_INTERVAL_SEC = 0.5
SCAN_PHASE_TIMEOUT_SEC = 3.0


def _wall_iso():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _positive(value, default):
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else default
    except (TypeError, ValueError):
        return default


class BoundedScanner:
    """Bound BlueZ startup and cleanup separately from advertisement waiting.

    Bleak 0.22's convenience finder leaves its context entry/exit unbounded.
    Use the public scanner API without that context manager so a stuck D-Bus
    StartDiscovery or StopDiscovery cannot leave the monitor in SCANNING.
    """

    def __init__(self, scanner_factory, *, phase_timeout_sec=SCAN_PHASE_TIMEOUT_SEC):
        self.scanner_factory = scanner_factory
        self.phase_timeout_sec = _positive(phase_timeout_sec, SCAN_PHASE_TIMEOUT_SEC)

    async def _phase(self, awaitable, stage):
        try:
            return await asyncio.wait_for(awaitable, timeout=self.phase_timeout_sec)
        except asyncio.TimeoutError as error:
            raise TimeoutError(f"{stage} timeout after {self.phase_timeout_sec:g}s") from error

    async def find_device_by_filter(self, predicate, timeout=10.0, **kwargs):
        found = asyncio.get_running_loop().create_future()

        def detected(device, advertisement):
            if not found.done() and predicate(device, advertisement):
                found.set_result(device)

        scanner = self.scanner_factory(detection_callback=detected, **kwargs)
        try:
            await self._phase(scanner.start(), "scan_start")
            try:
                return await asyncio.wait_for(found, timeout=timeout)
            except asyncio.TimeoutError:
                return None
        finally:
            # This runs even when startup or the outer operation is cancelled.
            # In Bleak/BlueZ, stop removes callbacks before waiting on D-Bus.
            await self._phase(scanner.stop(), "scan_stop")


class ControlBleStatus:
    """Thread-safe state; old connections cannot refresh a new connection."""

    def __init__(self, *, device_name=DEVICE_NAME, address=None,
                 heartbeat_timeout_sec=3.0, mono=time.monotonic, wall=_wall_iso):
        self.device_name = device_name
        self.address = address
        self.observed_name = None
        self.timeout = _positive(heartbeat_timeout_sec, 3.0)
        self._mono, self._wall = mono, wall
        self._lock = threading.Lock()
        self._generation = 0
        self._state = "SCANNING"
        self._connected = False
        self._waiting_since = None
        self._heartbeat_mono = None
        self._heartbeat_at = None
        self._last_error = None
        self._valid_count = 0

    def _clear_connection(self):
        self._generation += 1
        self._connected = False
        self._waiting_since = None
        self._heartbeat_mono = None
        self._heartbeat_at = None

    def transition(self, state, error=None):
        with self._lock:
            if self._state == "STOPPED" and state != "STOPPED":
                return
            self._clear_connection()
            self._state = state
            if error is not None:
                self._last_error = str(error)[:500]

    def restart(self):
        with self._lock:
            self._clear_connection()
            self._state = "SCANNING"

    def begin_connection(self, address, observed_name=None):
        with self._lock:
            if self._state == "STOPPED":
                return -1
            self._clear_connection()
            self.address = address
            self.observed_name = observed_name
            self._state = "CONNECTING"
            return self._generation

    def subscribed(self, generation):
        """Allow immediate notifications while start_notify is completing."""
        with self._lock:
            if generation != self._generation:
                return False
            self._connected = True
            self._waiting_since = self._mono()
            self._state = "WAITING_HEARTBEAT"
            return True

    def disconnected(self, generation):
        with self._lock:
            if generation != self._generation:
                return
            self._clear_connection()
            self._state = "DISCONNECTED"

    def notification(self, generation, data):
        if not isinstance(data, (bytes, bytearray)) or len(data) > 256:
            return False
        try:
            message = bytes(data).decode("utf-8", errors="strict").strip()
        except UnicodeDecodeError:
            return False
        if message != HEARTBEAT_MESSAGE:
            return False
        with self._lock:
            if generation != self._generation or not self._connected:
                return False
            self._heartbeat_mono = self._mono()
            self._heartbeat_at = self._wall()
            self._state = "ONLINE"
            self._last_error = None
            self._valid_count += 1
            return True

    def snapshot(self):
        with self._lock:
            now = self._mono()
            age = None if self._heartbeat_mono is None else max(0.0, now - self._heartbeat_mono)
            state = self._state
            if self._connected:
                reference = self._heartbeat_mono if self._heartbeat_mono is not None else self._waiting_since
                if reference is not None and now - reference > self.timeout:
                    state = "HEARTBEAT_TIMEOUT"
            online = self._connected and state == "ONLINE" and age is not None and age <= self.timeout
            return {
                "source": "control_ble", "schema_version": 1,
                "timestamp": self._wall(), "pid": os.getpid(),
                "device_name": self.device_name, "address": self.address,
                "device_address": self.address,
                "observed_name": self.observed_name,
                "service_uuid": SERVICE_UUID, "characteristic_uuid": CHARACTERISTIC_UUID,
                "connected": self._connected, "online": online, "state": state,
                "heartbeat_at": self._heartbeat_at, "heartbeat_age_sec": age,
                "heartbeat_timeout_sec": self.timeout, "valid_heartbeat_count": self._valid_count,
                "last_error": self._last_error,
                "ack_verified": False, "write_operations_enabled": False,
                "control_permission": "UNKNOWN",
            }


class ControlBleService:
    """One background loop owns BLE and publishes independent heartbeat health."""

    def __init__(self, *, status_path, device_name=DEVICE_NAME, address=None,
                 adapter=None, heartbeat_timeout_sec=3.0, scan_seconds=10.0,
                 retry_seconds=3.0, scanner=None, client_factory=None,
                 mono=time.monotonic, wall=_wall_iso, scan_timeout_sec=None):
        self.status_path = Path(status_path)
        self.device_name, self.address, self.adapter = device_name, address, adapter
        self.scan_seconds = _positive(scan_seconds, 10.0)
        # Bleak's timeout covers advertisement waiting only, not D-Bus scanner
        # startup/cleanup. Bound the complete operation as well.
        self.scan_timeout_sec = _positive(scan_timeout_sec,
            self.scan_seconds + 2 * SCAN_PHASE_TIMEOUT_SEC + 1.0)
        self.retry_seconds = _positive(retry_seconds, 3.0)
        self.status = ControlBleStatus(device_name=device_name, address=address,
            heartbeat_timeout_sec=heartbeat_timeout_sec, mono=mono, wall=wall)
        self._scanner, self._client_factory = scanner, client_factory
        self._stop_event = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._publish_lock = threading.Lock()
        self._thread = None
        self._loop = None
        self._task = None
        self._owner_lock = None
        self._last_log_signature = None

    def publish_status(self):
        """Atomically replace a complete snapshot; serialize stop/publisher writes."""
        with self._publish_lock:
            payload = self.status.snapshot()
            temporary = None
            try:
                self.status_path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                        dir=self.status_path.parent, prefix=".control_status.", suffix=".tmp",
                        delete=False) as handle:
                    temporary = handle.name
                    json.dump(payload, handle, ensure_ascii=False, allow_nan=False)
                    handle.write("\n")
                os.replace(temporary, self.status_path)
                signature = (payload["state"], payload["last_error"])
                if signature != self._last_log_signature:
                    self._last_log_signature = signature
                    detail = f": {payload['last_error']}" if payload["last_error"] else ""
                    print(f"[SAY:FE CONTROL BLE] {payload['state']}{detail}", flush=True)
            finally:
                if temporary is not None:
                    Path(temporary).unlink(missing_ok=True)

    def _publish(self):
        try:
            self.publish_status()
        except OSError as error:
            # The consumer's publication timeout detects a failed publisher.
            print(f"[SAY:FE CONTROL BLE] status publish failed: {error}", flush=True)

    def _transition(self, state, error=None):
        self.status.transition(state, error)
        self._publish()

    def _match_device(self, device, advertisement):
        advertised_services = {str(value).lower() for value in
            (getattr(advertisement, "service_uuids", None) or [])}
        if SERVICE_UUID not in advertised_services:
            return False
        if self.address:
            return str(getattr(device, "address", "")).upper() == self.address.upper()
        # Advertising names may change or be omitted. The required service UUID
        # identifies candidates; GATT service/characteristic checks follow.
        return True

    @staticmethod
    def _characteristic(client):
        service = client.services.get_service(SERVICE_UUID)
        if service is None:
            raise ValueError("Expected excavator BLE service not found")
        characteristic = service.get_characteristic(CHARACTERISTIC_UUID)
        if characteristic is None:
            raise ValueError("Heartbeat characteristic not found in excavator service")
        if not {str(prop).lower() for prop in characteristic.properties} & {"notify", "indicate"}:
            raise ValueError("Heartbeat characteristic does not support notifications")
        return characteristic

    async def _attempt(self):
        if self._stop_event.is_set():
            return
        self._transition("SCANNING")
        options = {"adapter": self.adapter} if self.adapter else {}
        try:
            device = await asyncio.wait_for(
                self._scanner.find_device_by_filter(self._match_device,
                    timeout=self.scan_seconds, service_uuids=[SERVICE_UUID], **options),
                timeout=self.scan_timeout_sec)
        except asyncio.TimeoutError as error:
            # Preserve a more precise scan_start/scan_stop timeout from the
            # production scanner rather than relabelling it an outer timeout.
            if str(error):
                raise
            raise TimeoutError(f"BLE discovery start/scan/stop exceeded {self.scan_timeout_sec:g}s "
                               f"(service {SERVICE_UUID})") from error
        if self._stop_event.is_set():
            return
        if device is None:
            suffix = f" at {self.address}" if self.address else ""
            self._transition("DISCONNECTED", f"Service not found: {SERVICE_UUID}{suffix}")
            return
        generation = self.status.begin_connection(str(device.address), getattr(device, "name", None))
        self._publish()
        client = None
        try:
            client = self._client_factory(device,
                disconnected_callback=lambda _client: self.status.disconnected(generation), **options)
            await asyncio.wait_for(client.connect(), timeout=15.0)
            if self._stop_event.is_set():
                return
            characteristic = self._characteristic(client)
            if not self.status.subscribed(generation):
                return
            self._publish()
            await asyncio.wait_for(client.start_notify(characteristic,
                lambda _sender, data: self.status.notification(generation, data)), timeout=10.0)
            print(f"[SAY:FE CONTROL BLE] Notification subscribed: {device.address}", flush=True)
            while client.is_connected and not self._stop_event.is_set():
                await asyncio.sleep(PUBLISH_INTERVAL_SEC)
        finally:
            # Invalidate callback before disconnect, including cancelled connect/subscribe.
            self.status.disconnected(generation)
            self._publish()
            if client is not None:
                try:
                    await asyncio.wait_for(client.disconnect(), timeout=3.0)
                except (Exception, asyncio.CancelledError):
                    pass

    async def _publisher(self):
        while not self._stop_event.is_set():
            self._publish()
            await asyncio.sleep(PUBLISH_INTERVAL_SEC)

    async def run(self):
        """Run with injected fake BLE classes in tests; hardware imports are lazy."""
        if self._scanner is None or self._client_factory is None:
            from bleak import BleakClient, BleakScanner
            self._scanner = self._scanner or BoundedScanner(BleakScanner)
            self._client_factory = self._client_factory or BleakClient
        publisher = asyncio.create_task(self._publisher())
        try:
            while not self._stop_event.is_set():
                try:
                    await self._attempt()
                except asyncio.CancelledError:
                    raise
                except Exception as error:
                    self._transition("ERROR", f"{type(error).__name__}: {error}")
                if not self._stop_event.is_set():
                    await asyncio.sleep(self.retry_seconds)
        finally:
            publisher.cancel()
            await asyncio.gather(publisher, return_exceptions=True)

    def _thread_main(self):
        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            if not self._stop_event.is_set():
                self._task = loop.create_task(self.run())
                loop.run_until_complete(self._task)
        except asyncio.CancelledError:
            pass
        except Exception as error:
            self._transition("ERROR", f"{type(error).__name__}: {error}")
        finally:
            if self._stop_event.is_set():
                self._transition("STOPPED")
            self._task, self._loop = None, None
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.close()
            with self._lifecycle_lock:
                if self._owner_lock is not None:
                    self._owner_lock.close()
                    self._owner_lock = None

    def start(self):
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self.status_path.parent.mkdir(parents=True, exist_ok=True)
            handle = self.status_path.with_name(self.status_path.name + ".lock").open("a")
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                handle.close()
                raise RuntimeError("Another CONTROL BLE monitor owns this status file") from error
            self._owner_lock = handle
            self._stop_event.clear()
            self.status.restart()
            try:
                self.publish_status()
                self._thread = threading.Thread(target=self._thread_main,
                    name="sayfe-control-ble", daemon=True)
                self._thread.start()
            except BaseException:
                self._owner_lock.close()
                self._owner_lock = None
                raise

    def stop(self):
        with self._lifecycle_lock:
            self._stop_event.set()
            # Invalidate callbacks before cancellation, while retaining exclusive
            # ownership through the final write (a replacement must not race it).
            self.status.transition("STOPPED")
            if self._owner_lock is not None:
                self._publish()
            loop = self._loop
            thread = self._thread
        if loop is not None:
            try:
                loop.call_soon_threadsafe(self._cancel_task)
            except RuntimeError:
                pass  # The loop finished between observing it and queuing cancellation.
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=8.0)

    def _cancel_task(self):
        if self._task is not None:
            self._task.cancel()


def start_control_ble_service_from_env(status_path):
    """Start only when explicitly enabled; no side effects while disabled."""
    if os.environ.get("SAYFE_CONTROL_BLE_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
        return None
    service = ControlBleService(
        status_path=status_path,
        device_name=os.environ.get("SAYFE_CONTROL_BLE_NAME", DEVICE_NAME).strip() or DEVICE_NAME,
        address=os.environ.get("SAYFE_CONTROL_BLE_ADDRESS", "").strip() or None,
        adapter=os.environ.get("SAYFE_CONTROL_BLE_ADAPTER", "").strip() or None,
        heartbeat_timeout_sec=_positive(os.environ.get("SAYFE_CONTROL_BLE_HEARTBEAT_TIMEOUT_SEC"), 3.0),
        scan_seconds=_positive(os.environ.get("SAYFE_CONTROL_BLE_SCAN_SEC"), 10.0),
        retry_seconds=_positive(os.environ.get("SAYFE_CONTROL_BLE_RETRY_SEC"), 3.0),
    )
    service.start()
    return service
