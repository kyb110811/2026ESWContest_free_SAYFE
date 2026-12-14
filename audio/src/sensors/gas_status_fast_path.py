"""Connect the final UI's gas_status.json to Fast Path (single BLE link).

The final web UI owns the only ESP32 BLE connection and publishes
``gas_status.json`` (see ``esp32_ble_ui_service.GasUiStatus``).  That JSON
carries measurements but no hazard decision.  This bridge reads it, accepts a
reading only while the link and data are demonstrably fresh, and feeds the
reading to the existing ``GasThresholdLatch`` (same ``DEFAULT_THRESHOLD`` /
``SAYFE_GAS_THRESHOLD``, same fire-once / re-arm behaviour).  It never opens
BLE, never writes the JSON and never decides SAFE.

Anything that is not a fresh, valid, connected reading is ignored: the latch is
neither fired nor re-armed.
"""

from __future__ import annotations

import json
import math
import os
import threading
import time
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from src.events import fast_path_timing
from src.events.fast_path_journal import iso_from_epoch, journal_context, new_journal_id
from src.runtime_paths import workspace_path
from src.sensors.esp32_ble_receiver import (
    DEFAULT_STATUS_PATH,
    DEFAULT_THRESHOLD,
    GasThresholdLatch,
)

POLL_SECONDS = 0.25
MAX_DELIVERY_ATTEMPTS = 5      # failed deliveries are retried by the next fresh reading, then given up


def _epoch(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value).timestamp()
    except ValueError:
        return None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


class GasStatusFastPathBridge:
    def __init__(
        self,
        status_path: Path | str,
        on_danger: Callable[[int], object],
        threshold: int = DEFAULT_THRESHOLD,
        *,
        wall: Callable[[], float] = time.time,
    ) -> None:
        self.status_path = Path(status_path)
        self._on_danger = on_danger
        self._latch = GasThresholdLatch(threshold, self._fire)
        self._reading: dict[str, Any] = {}
        self._failed_deliveries = 0
        self._wall = wall
        self._last_key: tuple[object, object] | None = None
        self._last_reason: str | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def evaluate(self, data: Any) -> str:
        """Process one parsed JSON payload; return the reason it was used/ignored."""
        if not isinstance(data, dict):
            return "invalid_payload"
        if data.get("watchdog_status") != "NORMAL":
            return "link_not_normal"
        if data.get("ble_connected") is not True:
            return "ble_not_connected"
        mq = data.get("mq")
        if isinstance(mq, bool) or not isinstance(mq, int):
            return "no_valid_mq"
        valid_count = data.get("valid_count")
        if isinstance(valid_count, bool) or not isinstance(valid_count, int) or valid_count < 1:
            return "no_valid_count"
        # The freshness limit is the UI service's own configured RX timeout
        # (published in the JSON); no separate value is invented here.
        limit = _number(data.get("rx_timeout_sec"))
        if limit is None or limit <= 0:
            return "no_rx_timeout"
        now = self._wall()
        published = _epoch(data.get("published_at"))
        last_valid = _epoch(data.get("last_valid_rx_at"))
        since_valid = _number(data.get("seconds_since_valid_rx"))
        if published is None or last_valid is None or since_valid is None:
            return "no_timestamps"
        if now - published > limit:
            return "status_stale"
        # Age of the last valid MQ, from both of the writer's clocks.
        age = max(now - last_valid, since_valid + max(0.0, now - published))
        if age > limit:
            return "mq_stale"
        key = (data.get("pid"), valid_count, data.get("last_valid_rx_at"))
        if key == self._last_key:
            return "no_new_reading"
        self._last_key = key
        self._reading = {
            "mq": mq, "sensor_rx_at": data.get("last_valid_rx_at"),
            "status_published_at": data.get("published_at"), "bridge_seen": now,
        }
        self._latch.update(mq)
        return "used"

    def _fire(self, mq: int) -> object:
        """Latch callback: log the arrival time, deliver, and re-arm if nothing was delivered.

        The latch disarms itself before calling us.  If the delivery fails (exception, or Fast Path
        refused the request) a still-high gas level would otherwise stay silent until it dropped
        below the threshold and rose again, so the next fresh reading is allowed to retry.
        """
        reading = self._reading
        seen = reading.get("bridge_seen") or self._wall()
        journal_id = new_journal_id("GAS_DANGER")
        sensor_epoch = _epoch(reading.get("sensor_rx_at"))
        fast_path_timing.record(
            journal_id, "RECEIVED", fast_path_event="GAS_DANGER", mq=mq,
            sensor_rx_at=reading.get("sensor_rx_at"),
            status_published_at=reading.get("status_published_at"),
            bridge_seen_at=fast_path_timing.iso(seen),
            sensor_to_bridge_ms=None if sensor_epoch is None else round((seen - sensor_epoch) * 1000.0, 1),
            attempt=self._failed_deliveries + 1,
            note="sensor_rx_at = UI가 ESP32 알림을 받은 시각")
        error: str | None = None
        result: object = None
        try:
            with journal_context(
                journal_id=journal_id,
                detected_at=iso_from_epoch(sensor_epoch) if sensor_epoch is not None else None,
                origin="가스 센서(ESP32 BLE → gas_status.json)",
            ):
                result = self._on_danger(mq)
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"
        if error is None and isinstance(result, dict) and "event" not in result:
            error = str(result.get("error") or result.get("status") or "Fast Path가 요청을 거부함")
        if error is None:
            self._failed_deliveries = 0
            return result
        self._failed_deliveries += 1
        if self._failed_deliveries < MAX_DELIVERY_ATTEMPTS:
            self._latch.rearm()
            print(f"[SAY:FE GAS FASTPATH] GAS_DANGER delivery FAILED ({error}); "
                  f"retry on next fresh reading ({self._failed_deliveries}/{MAX_DELIVERY_ATTEMPTS})", flush=True)
        else:
            print(f"[SAY:FE GAS FASTPATH] GAS_DANGER delivery FAILED ({error}); giving up until "
                  "the level drops below the threshold", flush=True)
            self._failed_deliveries = 0
        fast_path_timing.record(journal_id, "FAILED", fast_path_event="GAS_DANGER", error=error[:200])
        return result

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                data = json.loads(self.status_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = None
            reason = self.evaluate(data)
            if reason not in {"used", "no_new_reading"} and reason != self._last_reason:
                print(f"[SAY:FE GAS FASTPATH] ignoring gas_status.json: {reason}", flush=True)
            if reason in {"used", "no_new_reading"} and self._last_reason not in {"used", "no_new_reading", None}:
                print("[SAY:FE GAS FASTPATH] fresh valid readings resumed", flush=True)
            self._last_reason = reason
            self._stop.wait(POLL_SECONDS)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._run, name="sayfe-gas-status-fast-path", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


def start_gas_status_fast_path(
    on_danger: Callable[[int], object],
) -> GasStatusFastPathBridge | None:
    if os.environ.get("SAYFE_GAS_FASTPATH_BRIDGE", "1").strip().lower() in {
        "0", "false", "no", "off",
    }:
        print("[SAY:FE GAS FASTPATH] bridge disabled", flush=True)
        return None
    raw_threshold = os.environ.get("SAYFE_GAS_THRESHOLD", str(DEFAULT_THRESHOLD))
    try:
        threshold = int(raw_threshold)
    except ValueError:
        print(
            f"[SAY:FE GAS FASTPATH] invalid threshold {raw_threshold!r}; "
            f"using {DEFAULT_THRESHOLD}",
            flush=True,
        )
        threshold = DEFAULT_THRESHOLD
    status_path = workspace_path(
        os.environ.get("SAYFE_GAS_STATUS_JSON", "").strip() or DEFAULT_STATUS_PATH
    )
    bridge = GasStatusFastPathBridge(status_path, on_danger, threshold)
    bridge.start()
    print(
        f"[SAY:FE GAS FASTPATH] reading {status_path} threshold={threshold}",
        flush=True,
    )
    return bridge
