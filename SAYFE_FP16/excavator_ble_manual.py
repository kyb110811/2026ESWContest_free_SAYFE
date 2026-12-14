import asyncio
import fcntl
from pathlib import Path
from bleak import BleakScanner, BleakClient


# ======================================================
# ESP32-C3 BLE 설정
# ======================================================

DEVICE_NAME = "ESP32C3_EXCAVATOR"
DEVICE_ADDRESS = "XX:XX:XX:XX:XX:XX"
DEVICE_LOCK = Path(__file__).resolve().parent / '.locks' / 'excavator-xxxxxxxxxxxx.lock'

CHARACTERISTIC_UUID = (
    "7f4a1002-8c21-4b7d-9a31-123456789002"
)


# ======================================================
# ESP32 찾기
# ======================================================

async def find_device():

    print("[BLE] ESP32-C3 검색 중...")

    devices = await BleakScanner.discover(
        timeout=5.0
    )

    for device in devices:

        print(
            f"  {device.name} | "
            f"{device.address}"
        )

        if device.name == DEVICE_NAME and device.address.upper() == DEVICE_ADDRESS:

            print()
            print("[BLE] ESP32-C3 발견")
            print(f"[BLE] Address = {device.address}")

            return device

    return None


# ======================================================
# 메인
# ======================================================

async def _main():

    print()
    print("==============================")
    print("EXCAVATOR BLE CONTROLLER")
    print("==============================")


    # ==================================================
    # ESP32 검색
    # ==================================================

    device = await find_device()

    if device is None:

        print()
        print("[ERROR] ESP32-C3를 찾을 수 없습니다.")

        return


    # ==================================================
    # BLE 연결
    # ==================================================

    print()
    print("[BLE] 연결 중...")

    async with BleakClient(device) as client:

        print("[BLE] 연결 성공")
        print("[BLE] 연결 유지 중")
        print()


        # ==============================================
        # 이벤트 메뉴
        # ==============================================

        while True:

            print("------------------------------")
            print("1. excavator_danger")
            print("2. reset")
            print("0. 종료")
            print("------------------------------")

            command = input("선택: ").strip()


            # ------------------------------------------
            # 종료
            # ------------------------------------------

            if command == "0":

                print("[SYSTEM] 프로그램 종료")

                break


            # ------------------------------------------
            # 굴착기 위험
            # ------------------------------------------

            elif command == "1":

                event = "excavator_danger"

                print(
                    f"[BLE TX] {event}"
                )

                await client.write_gatt_char(
                    CHARACTERISTIC_UUID,
                    event.encode("utf-8"),
                    response=False
                )

                print("[BLE] 전송 완료")


            # ------------------------------------------
            # RESET
            # ------------------------------------------

            elif command == "2":

                event = "reset"

                print(
                    f"[BLE TX] {event}"
                )

                await client.write_gatt_char(
                    CHARACTERISTIC_UUID,
                    event.encode("utf-8"),
                    response=False
                )

                print("[BLE] 전송 완료")


            else:

                print("[ERROR] 잘못된 선택입니다.")


    print("[BLE] 연결 종료")


async def main():
    DEVICE_LOCK.parent.mkdir(exist_ok=True)
    with DEVICE_LOCK.open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('굴착기 BLE는 Vision 또는 브리지가 이미 사용 중입니다') from exc
        await _main()


# ======================================================
# 실행
# ======================================================

if __name__ == "__main__":

    asyncio.run(main())
