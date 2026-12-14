SAY:FE FINAL INTEGRATED WORKING VERSION — 2026-08-31

1. 시스템 개요
관리자 한국어 음성을 VAD/Whisper/건설 문장 정규화/NLLB/Piper로 처리하여
KO BTD700 및 ZH/VI nRF5340 Auracast로 출력한다. Vision RFCOMM 및 ESP32 BLE
이벤트는 STT/번역을 건너뛰는 Fast Path 경고를 사용한다.

2. Audio Jetson 실행 위치
/home/user/construction_safety/final

3. 실행 명령
cd /home/user/construction_safety/final
./run_final_demo.sh

run_final_demo.sh는 가스 환경변수를 설정한 뒤 run_ui_demo.sh를 실행한다.
실행 전 nRF5340이 /dev/ttyACM0에 연결되어 있어야 한다.

4. 브라우저 주소
http://127.0.0.1:5000

5. 방송 시작 버튼 사용법
브라우저에서 KO/ZH/VI 언어를 선택하고 방송 시작 버튼을 누른다.
중지는 같은 화면의 방송 중지 버튼을 사용한다.

6. KO / ZH / VI 출력 구조
KO: ui_mic_controller.py가 BTD700의 유일한 owner이며 기존 aplay 1개를 유지한다.
ZH/VI: ui_gpu_worker.py가 Piper PCM을 Auracast CHINESE/VIETNAMESE로 출력한다.

7. Vision Fast Path 구조
Vision Jetson → Bluetooth RFCOMM channel 1 → ui_gpu_worker.py →
WORKER_NEAR_MOVING_EXCAVATOR → WORKER_IN_EQUIPMENT_ZONE → trigger_fast_path()
→ KO IPC / ZH / VI 사전 생성 경고음.

8. Gas Fast Path 구조
ESP32C3_MQ BLE → ui_gpu_worker.py → GAS_DANGER → trigger_fast_path()
→ KO IPC / ZH / VI 사전 생성 경고음.
SAYFE_GAS_ENABLED=1
SAYFE_GAS_MAC=AA:BB:CC:DD:EE:01
SAYFE_GAS_THRESHOLD=1000

9. Raspberry Pi 구조
Vision Jetson → Raspberry Pi RFCOMM 이벤트 → Raspberry Pi GPIO 제어.
Raspberry Pi 코드는 이 Audio Jetson 프로젝트 외부 구성이다.

10. 외부 모델 경로
상세 경로는 EXTERNAL_DEPENDENCIES.txt를 참조한다. Whisper server/model,
NLLB CTranslate2 model, Piper executable 및 ZH/VI 모델은 기존 절대경로를 사용한다.

11. ESP32 MAC / threshold
MAC: AA:BB:CC:DD:EE:01
MQ threshold: 1000

12. Vision/Audio Bluetooth MAC
Vision Jetson: AA:BB:CC:DD:EE:04
Audio Jetson: AA:BB:CC:DD:EE:03

13. BTD700 장치
plughw:CARD=B700,DEV=0
BTD700 owner는 ui_mic_controller.py 하나이며 KO Fast Path는
SAYFE_KO_FAST_PATH_FD IPC를 통해 이 owner에 WAV 경로를 전달한다.

14. 문제 발생 시 확인 명령 (읽기 전용)
ls -l /dev/ttyACM0
aplay -l
arecord -l
bluetoothctl devices
ss -ltnp | grep -E ':5000|:8080'
grep -F 'bleak==0.22.3' requirements_venv_gpu.txt
sha256sum -c SHA256SUMS.txt

주의: run_ui_demo.sh 시작 시 scripts/setup_auracast_zh_vi.py가 nRF5340의
CHINESE/VIETNAMESE 방송 구성을 수행한다. 현재 시스템을 보존해야 할 때는
검증 목적으로 실행하지 말고 bash -n 정적 검사만 수행한다.
