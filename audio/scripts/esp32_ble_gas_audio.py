#!/usr/bin/env python3
"""Standalone ESP32 gas receiver using the shared SAY:FE Fast Path."""

import time

from src.safety.fast_path import trigger_fast_path
from src.runtime_paths import require_hardware_enabled
from src.sensors.esp32_ble_receiver import start_esp32_ble_gas_receiver


def main() -> None:
    require_hardware_enabled()
    receiver = start_esp32_ble_gas_receiver(
        lambda _mq: trigger_fast_path("GAS_DANGER")
    )
    if receiver is None:
        return
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        receiver.stop()


if __name__ == "__main__":
    main()
