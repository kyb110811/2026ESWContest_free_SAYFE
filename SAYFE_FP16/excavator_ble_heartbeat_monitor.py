import asyncio
import time

from bleak import BleakClient, BleakScanner

    
# ======================================================
# BLE 설정
# ======================================================

DEVICE_NAME = "ESP32C3_EXCAVATOR"

SERVICE_UUID = "7f4a1001-8c21-4b7d-9a31-123456789001"

CHARACTERISTIC_UUID = "7f4a1002-8c21-4b7d-9a31-123456789002"


# ======================================================
# Heartbeat 설정
# ======================================================

HEARTBEAT_TIMEOUT = 3.0

last_heartbeat = 0

device_alive = False


# ======================================================
# BLE Notification Callback
# ======================================================

def notification_handler(sender, data):

    global last_heartbeat
    global device_alive

    message = data.decode("utf-8", errors="ignore").strip()

    print(f"[BLE RX] {message}")

    if message == "ESP32C3_EXCAVATOR alive":

        last_heartbeat = time.monotonic()

        if not device_alive:
            print("[SYSTEM] ESP32-C3 ONLINE")

        device_alive = True


# ======================================================
# Heartbeat 감시
# ======================================================

async def heartbeat_monitor():

    global device_alive

    while True:

        await asyncio.sleep(0.5)

        if last_heartbeat == 0:
            continue

        elapsed = time.monotonic() - last_heartbeat

        if elapsed > HEARTBEAT_TIMEOUT:

            if device_alive:

                print()
                print("================================")
                print("[WARNING] ESP32-C3 HEARTBEAT LOST")
                print("[SYSTEM] DEVICE COMMUNICATION ERROR")
                print("================================")

            device_alive = False


# ======================================================
# BLE 연결 및 수신
# ======================================================

async def connect_esp32():

    while True:

        try:

            print()
            print("[BLE] Searching ESP32-C3...")

            device = await BleakScanner.find_device_by_name(
                DEVICE_NAME,
                timeout=10.0
            )

            if device is None:

                print("[BLE] Device not found")
                await asyncio.sleep(3)
                continue

            print(f"[BLE] Found: {device.name}")

            async with BleakClient(device) as client:

                print("[BLE] Connected!")

                global last_heartbeat
                global device_alive

                last_heartbeat = 0
                device_alive = False

                await client.start_notify(
                    CHARACTERISTIC_UUID,
                    notification_handler
                )

                print("[BLE] Notification Subscribed")
                print("[SYSTEM] Waiting for heartbeat...")

                while client.is_connected:

                    await asyncio.sleep(1)

        except Exception as e:

            print(f"[BLE ERROR] {e}")

        finally:

            device_alive = False
            last_heartbeat = 0

            print("[BLE] Disconnected")
            print("[BLE] Reconnecting in 3 seconds...")

            await asyncio.sleep(3)


# ======================================================
# Main
# ======================================================

async def main():

    print("====================================")
    print("   EXCAVATOR BLE MONITOR")
    print("====================================")

    monitor_task = asyncio.create_task(
        heartbeat_monitor()
    )

    try:

        await connect_esp32()

    finally:

        monitor_task.cancel()


if __name__ == "__main__":
    raise SystemExit("독립 BLE 연결은 사용하지 않습니다. Vision main.py의 상태 API를 확인하세요.")
