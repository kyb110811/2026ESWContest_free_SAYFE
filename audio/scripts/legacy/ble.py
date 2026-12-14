import asyncio
from bleak import BleakScanner, BleakClient


# ======================================================
# BLE 설정
# ======================================================

DEVICE_NAME = "ESP32C3_MQ"
SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"

CHARACTERISTIC_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"


# ======================================================
# BLE 데이터 수신
# ======================================================

def notification_handler(sender, data):

    # BLE byte -> 문자열
    message = data.decode("utf-8", errors="ignore")

    print()
    print("==============================")
    print("[BLE RX]")
    print(message)

    # --------------------------------------------------
    # STATUS
    # --------------------------------------------------

    status = ""

    if "STATUS=" in message:

        status = (
            message
            .split("STATUS=")[1]
            .split(",")[0]
        )

    # --------------------------------------------------
    # MQ3
    # --------------------------------------------------

    mq = 0

    if "MQ=" in message:

        mq = int(
            message
            .split("MQ=")[1]
            .split(",")[0]
        )

    # --------------------------------------------------
    # MOTOR
    # --------------------------------------------------

    motor = 0

    if "MOTOR=" in message:

        motor = int(
            message
            .split("MOTOR=")[1]
        )

    # --------------------------------------------------
    # 결과
    # --------------------------------------------------

    print("------------------------------")
    print(f"STATUS : {status}")
    print(f"MQ    : {mq}")
    print(f"MOTOR  : {'ON' if motor == 1 else 'OFF'}")
    print("==============================")


# ======================================================
# BLE 검색
# ======================================================

async def main():

    print("==============================")
    print("BLE Scanner")
    print("==============================")

    print("BLE 장치 검색 중...")

    devices = await BleakScanner.discover(
        timeout=5
    )

    target = None

    for device in devices:

        print(
            f"FOUND: {device.name} / {device.address}"
        )

        if device.name == DEVICE_NAME:

            target = device

    # --------------------------------------------------
    # 장치 없음
    # --------------------------------------------------

    if target is None:

        print()
        print("[ERROR] ESP32C3_MQ3를 찾지 못했습니다.")

        return

    # --------------------------------------------------
    # 장치 발견
    # --------------------------------------------------

    print()
    print("==============================")
    print("ESP32C3_MQ 발견")
    print(f"ADDRESS : {target.address}")
    print("==============================")

    # --------------------------------------------------
    # 연결
    # --------------------------------------------------

    async with BleakClient(target) as client:

        print()
        print("[BLE] 연결 중...")

        if not client.is_connected:

            print("[ERROR] 연결 실패")

            return

        print("[BLE] 연결 성공!")

        # ------------------------------------------------
        # Notify 시작
        # ------------------------------------------------

        await client.start_notify(
            CHARACTERISTIC_UUID,
            notification_handler
        )

        print()
        print("==============================")
        print("BLE Receiver Ready")
        print("데이터 수신 대기 중...")
        print("==============================")

        # ------------------------------------------------
        # 계속 대기
        # ------------------------------------------------

        while True:

            await asyncio.sleep(1)


# ======================================================
# 실행
# ======================================================

if __name__ == "__main__":

    asyncio.run(main())