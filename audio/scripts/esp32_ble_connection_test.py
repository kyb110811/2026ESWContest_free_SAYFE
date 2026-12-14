#!/usr/bin/env python3
"""Terminal-only ESP32-C3 BLE receive/reconnect test (no safety actions)."""

from __future__ import annotations

import argparse
import asyncio
import signal
from pathlib import Path
from typing import Mapping

from src.sensors.esp32_ble_auto_client import (
    DEFAULT_MAC,
    Esp32BleAutoClient,
    GasTelemetry,
)
from src.sensors.esp32_ble_receiver import (
    CHARACTERISTIC_UUID,
    DEVICE_NAME,
    SERVICE_UUID,
)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Scan, connect and monitor ESP32-C3 gas telemetry over BLE only. "
            "No threshold, broadcast or motor command is executed."
        )
    )
    parser.add_argument("--mac", default=DEFAULT_MAC)
    parser.add_argument("--name", default=DEVICE_NAME)
    parser.add_argument("--service-uuid", default=SERVICE_UUID)
    parser.add_argument("--characteristic-uuid", default=CHARACTERISTIC_UUID)
    parser.add_argument("--scan-seconds", type=float, default=5.0)
    parser.add_argument("--retry-seconds", type=float, default=3.0)
    parser.add_argument(
        "--duration",
        type=float,
        default=0.0,
        help="stop after this many seconds; 0 runs until Ctrl+C",
    )
    parser.add_argument(
        "--log",
        type=Path,
        default=None,
        help="optional rotating JSON-lines diagnostic log",
    )
    return parser


def _compact_details(details: Mapping[str, object]) -> str:
    hidden = {"at", "repr"}
    return " ".join(
        f"{key}={value}"
        for key, value in details.items()
        if key not in hidden and value not in (None, "", [], False)
    )


async def _main(args: argparse.Namespace) -> None:
    receive_count = 0

    def on_link(state: str, details: Mapping[str, object]) -> None:
        suffix = _compact_details(details)
        print(f"[{details['at']}] [BLE] {state} {suffix}".rstrip(), flush=True)

    def on_telemetry(reading: GasTelemetry) -> None:
        nonlocal receive_count
        receive_count += 1
        motor_label = "ON" if reading.motor == 1 else "OFF" if reading.motor == 0 else "UNKNOWN"
        print(
            f"[{reading.received_at}] [RX #{receive_count}] "
            f"STATUS={reading.status} MQ={reading.mq} "
            f"MOTOR={reading.motor} ({motor_label})",
            flush=True,
        )

    client = Esp32BleAutoClient(
        on_telemetry,
        on_link_state=on_link,
        mac=args.mac,
        device_name=args.name,
        service_uuid=args.service_uuid,
        characteristic_uuid=args.characteristic_uuid,
        scan_seconds=args.scan_seconds,
        retry_seconds=args.retry_seconds,
        log_path=args.log,
    )

    loop = asyncio.get_running_loop()
    for signal_number in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_number, client.request_stop)
        except NotImplementedError:
            pass

    print("SAY:FE ESP32-C3 BLE receive-only test", flush=True)
    print(
        "No local DANGER threshold / no Auracast broadcast / no motor write / no Wi-Fi",
        flush=True,
    )
    if args.duration > 0:
        loop.call_later(args.duration, client.request_stop)
    await client.run_forever()


if __name__ == "__main__":
    asyncio.run(_main(_parser().parse_args()))
