#!/usr/bin/env python3
"""Jetson RFCOMM receive diagnostic; prints JSON without playing audio."""

from __future__ import annotations

import os
import signal
import time

from src.events.bluetooth_event_listener import BluetoothEventListener


def show_event(data):
    print("[BLUETOOTH TEST] JSON RX:", data, flush=True)


def raise_keyboard_interrupt(*_args) -> None:
    raise KeyboardInterrupt


def main() -> None:
    channel = int(os.environ.get("SAYFE_BT_CHANNEL", "1"))
    listener = BluetoothEventListener(channel=channel, on_event=show_event)
    listener.start()
    print(f"RFCOMM receiver test running on channel {channel}; Ctrl+C to stop")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        listener.stop()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, raise_keyboard_interrupt)
    main()
