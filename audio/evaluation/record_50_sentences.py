from pathlib import Path
import shutil

from src.stt.vad_engine import record_one_utterance


SENTENCES = [
    ("N01", "작업 전에 산소와 유해가스 농도를 측정해 주세요."),
    ("N02", "유해가스가 감지되었습니다. 즉시 작업을 중단하세요."),
    ("N03", "밀폐공간에 들어가기 전에 충분히 환기해 주세요."),
    ("N04", "산소 농도가 낮습니다. 작업장에 들어가지 마세요."),
    ("N05", "가스 누출이 의심됩니다. 안전구역으로 대피하세요."),
    ("N06", "굴착기가 이동 중입니다. 작업 반경 안으로 들어가지 마세요."),
    ("N07", "굴착기 후방에는 접근하지 마세요."),
    ("N08", "작업자가 장비 이동 경로에 있습니다. 장비를 정지하세요."),
    ("N09", "장비와 작업자 사이의 안전거리를 확보하세요."),
    ("N10", "중장비 작업이 끝날 때까지 위험구역에 들어가지 마세요."),
    ("N11", "고소 작업자는 안전대를 착용하세요."),
    ("N12", "안전난간이 없는 구역에 접근하지 마세요."),
    ("N13", "상부에서 작업 중입니다. 아래쪽으로 들어가지 마세요."),
    ("N14", "인양 중인 하중 아래로 지나가지 마세요."),
    ("N15", "기계가 작동 중입니다. 위험부에 손을 넣지 마세요."),
    ("N16", "기계를 정비하기 전에 전원을 차단하세요."),
    ("N17", "용접 작업 전에 주변 가연물을 제거하세요."),
    ("N18", "화재가 발생했습니다. 작업을 중단하고 대피하세요."),
    ("N19", "감전 위험이 있습니다. 전원을 차단한 후 작업하세요."),
    ("N20", "허가받지 않은 작업자는 장비를 조작하지 마세요."),

    ("J01", "작업 들어가기 전에 후앙부터 돌려주세요."),
    ("J02", "안에 들어가기 전에 후앙 작동하는지 확인하세요."),
    ("J03", "후앙 끄지 말고 계속 환기하세요."),
    ("J04", "가스 위험 있으니까 후앙 먼저 켜주세요."),
    ("J05", "작업 끝날 때까지 후앙 계속 돌려주세요."),
    ("J06", "벽돌 곰방 시작하니까 통로 비워주세요."),
    ("J07", "저쪽 가베 쪽으로 곰방해 주세요."),
    ("J08", "곰방 끝나면 통로 정리해 주세요."),
    ("J09", "오늘 공구리 작업 있으니까 주변 정리하세요."),
    ("J10", "공구리 치는 곳에는 들어가지 마세요."),
    ("J11", "공구리 작업 전에 단도리하세요."),
    ("J12", "곰방하는 구간에 자재 쌓아두지 마세요."),
    ("J13", "와꾸 작업 전에 단도리부터 하세요."),
    ("J14", "와꾸 주변에 사람 있는지 확인하세요."),
    ("J15", "바라시 시작하니까 아래쪽 비워주세요."),
    ("J16", "위에서 바라시 중이니까 들어가지 마세요."),
    ("J17", "아시바 옮길 단도리하세요."),
    ("J18", "아시바 올라가기 전에 하이바 확인하세요."),
    ("J19", "아시바 밑에는 자재 두지 마세요."),
    ("J20", "바닥 나라시 작업 중이니까 들어오지 마세요."),
    ("J21", "나라시 끝날 때까지 이쪽으로 다니지 마세요."),
    ("J22", "공구리 치고 나라시 들어갑니다."),
    ("J23", "나라시 하기 전에 바닥 확인하세요."),
    ("J24", "벽체 노리비끼 작업 시작합니다."),
    ("J25", "노리비끼 중이니까 벽면 건드리지 마세요."),
    ("J26", "가베 쪽 곰방 끝나면 나라시 작업 준비하세요."),
    ("J27", "공구리 치기 전에 와꾸 단도리 다시 확인하세요."),
    ("J28", "바라시 들어가니까 아시바 밑에 사람 없는지 확인하세요."),
    ("J29", "곰방하는 사람들은 하이바 쓰고 통로로 이동하세요."),
    ("J30", "후앙 돌리고 단도리 끝나면 작업 시작하세요."),
]


OUTPUT_DIR = Path("data/recordings")
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def record_sentence(sentence_id: str, sentence: str) -> bool:
    while True:
        print("\n" + "=" * 72)
        print(f"{sentence_id}")
        print(sentence)
        print("=" * 72)

        command = input(
            "Enter = 녹음 시작 / s = 건너뛰기 / q = 종료: "
        ).strip().lower()

        if command == "q":
            return False

        if command == "s":
            return True

        try:
            temp_path = record_one_utterance()

            final_path = OUTPUT_DIR / f"{sentence_id}.wav"

            shutil.move(
                str(temp_path),
                str(final_path),
            )

            print(f"\n임시 저장 완료: {final_path}")

        except Exception as error:
            print(f"\n녹음 실패: {error}")
            print("같은 문장을 다시 녹음합니다.")
            continue

        while True:
            choice = input(
                "이 녹음을 사용할까요? "
                "[Enter=저장 / r=재녹음 / q=종료]: "
            ).strip().lower()

            if choice == "":
                print(f"최종 저장: {final_path}")
                return True

            if choice == "r":
                print("같은 문장을 다시 녹음합니다.")
                break

            if choice == "q":
                return False

            print("Enter, r, q 중 하나를 입력하세요.")


print("=" * 72)
print("건설안전 Safe Path 평가용 50문장 녹음")
print("Silero VAD가 발화 시작/종료를 자동 감지합니다.")
print("문장을 말한 뒤 약 1초 정도 조용히 있어 주세요.")
print("=" * 72)


for index, (sentence_id, sentence) in enumerate(
    SENTENCES,
    start=1,
):
    final_path = OUTPUT_DIR / f"{sentence_id}.wav"

    print(
        f"\n진행률: {index}/50 "
        f"({index * 2}%)"
    )

    if final_path.exists():
        print(f"{sentence_id}.wav가 이미 존재합니다.")

        choice = input(
            "Enter=기존 파일 유지 / r=다시 녹음 / q=종료: "
        ).strip().lower()

        if choice == "q":
            break

        if choice != "r":
            continue

    keep_going = record_sentence(
        sentence_id,
        sentence,
    )

    if not keep_going:
        break


print("\n" + "=" * 72)
print("녹음 현황")
print("=" * 72)

saved = 0

for sentence_id, _ in SENTENCES:
    path = OUTPUT_DIR / f"{sentence_id}.wav"

    if path.exists():
        print(f"{sentence_id}: OK")
        saved += 1
    else:
        print(f"{sentence_id}: --")

print(f"\n총 {saved}/50 문장 저장 완료")
print(f"저장 폴더: {OUTPUT_DIR.resolve()}")
