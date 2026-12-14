# 최종 시연 작업공간 실행

작업공간: `/home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106`  
코드: `source/`  
실행 데이터: `output_finals_20261106/`  
캐시: `cache/`

## 실행과 점검

```bash
bash /home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/START_DEMO.sh --wait 300
bash /home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/CHECK_DEMO.sh
```

START는 포그라운드에서 UI와 Controller/GPU Worker를 실행하고 BTD700·BIG0·BIG1 세 출력을 선택한다. 준비 상태를 출력한 뒤에도 터미널 명령이 계속 실행되며, Ctrl+C를 누르면 방송과 UI를 정상 종료한다. 같은 작업공간이 이미 실행 중이면 기존 인스턴스에 연결한다. `--ui-only`는 Controller/GPU Worker를 시작하지 않고 UI만 유지한다. `--wait`는 준비 상태를 기다리는 시간이며 기본값은 300초다.

CHECK는 GET·프로세스·포트·상태 경로만 확인한다. 준비 판정은 building 모드, USB 검출, 현재 작업공간의 Controller/Worker/Whisper/BTD700 실행 및 Worker 준비 상태를 확인한다. Vision/Gas/CONTROL 링크 건강은 시작·준비 판정 조건이 아니다. GAS BLE와 Vision 이벤트의 입력 시각·유효성 검사는 오래된 이벤트의 방송을 막기 위해 이벤트 경로 안에서 유지한다.

UI: `http://127.0.0.1:15000/`  
로그: `output_finals_20261106/final_ui/demo_ui.log`  
UI PID 참고 파일: `output_finals_20261106/final_ui/demo_ui.pid`

`SOFTWARE_READY`는 소프트웨어 준비 확인이다. 휴대폰 Auracast 검색·수신기 청취, nRF BIG별 Advertising의 실제 성공을 보장하지 않는다. CHECK는 시험 위험 이벤트나 마이크 방송을 만들지 않는다.

## 유지되는 설정

`demo.env`는 전환 전 UI 프로세스의 설정을 기준으로 한다. Vision heartbeat는 `192.168.100.2:8766`, UI는 15000, Whisper는 18080이다. Gas 자동 수신, Vision HTTP 위험 브리지, 폭발음 이벤트 및 A/B 라우팅, Fast Path 이력을 유지한다. Siren 이벤트와 Vision danger event 대체 브리지는 기존과 같이 비활성이다. UI의 별도 Vision HTTP 뷰도 기존 설정인 비활성 상태다. 모델·venv 의존성은 `/home/user/construction_safety`에서 읽고 변경하지 않는다.

실행 진입점은 `source/run_ui_finals.sh`이다. 이 경로는 nRF 재설정을 실행하지 않는다. 기존 mode·nRF 상태·위험 이력·중복 이벤트 기록과 방송 이력의 이관은 전환 작업에서 처리하며, 반복 START는 이를 초기화하지 않는다. 위험 래치·장비 RESET 명령도 보내지 않는다.

## Vision을 통한 CONTROL 감시

`demo.env`는 `SAYFE_CONTROL_STATUS_SOURCE=vision_heartbeat`, `SAYFE_CONTROL_BLE_ENABLED=0`으로 설정한다. 연결 구성은 **굴착기 ESP32 → Vision Jetson → TCP heartbeat(8766) → vision_status.json → 음성 Jetson UI**다. Vision이 굴착기 BLE 연결을 담당하며, 음성 Jetson은 CONTROL 장치를 직접 검색하거나 연결하지 않는다. Gas BLE 수신은 기존대로 유지한다.

Vision `192.168.100.1`이 음성 Jetson `192.168.100.2:8766`으로 보내는 TCP newline JSON 메시지의 `vision.excavator_ble`을 사용한다. 기존 수신기가 검증한 메시지에서 CONTROL 정보를 `output_finals_20261106/final_ui/vision_status.json`의 `vision` 항목에 보존한다. CONTROL용 HTTP 조회는 실행하지 않는다. 기존 Worker의 별도 위험 이벤트 HTTP 경로는 유지한다.

`excavator_ble`의 물리 연결·online·heartbeat·fault를 구분해 검사한다. 선택적으로 전달되는 `control_connected`는 BLE `online`을 반영하므로 물리 연결만을 뜻하지 않는다. 수신기 종료·TCP 하트비트 중단·필수 필드 누락은 상태 확인 불가, Vision이 보고하는 연결 끊김·하트비트 중단·오류는 장치 장애로 표시한다. CONTROL 경과시간에는 Vision의 BLE 경과시간과 마지막 TCP 수신 후 경과시간을 합산한다. 상태 파일이 계속 게시되어도 이전 정상값이 유지되지 않는다. 새 정상 상태를 받으면 자동 복구하며, 새 메시지에서 CONTROL 필드가 빠지면 과거 값을 재사용하지 않는다. 과거 `control_status.json`이나 HTTP 응답으로 대체하지 않는다.

`command`, `pending`, `episode_id`, `last_sent`, `heartbeat_count`, ACK와 선택적 래치 정보는 별도로 전달한다. `command=DANGER`, `ack_verified=false`인 상태에서도 연결·하트비트 자체는 정상일 수 있다. 정상 표시는 장비 조작 허용이나 명령 적용 확인을 뜻하지 않으며 RESET·장비 제어 명령을 보내지 않는다. 실제 수신 결과는 UI `/api/state`에서 control.source=`vision_heartbeat`, input_path=`vision.excavator_ble`, direct_ble_enabled=false로 확인할 수 있다.

설정 변경에는 UI 재시작이 필요하다. UI가 기존 Controller를 인계하지 않으므로 UI만 재시작해 기존 Controller를 남겨두지 않는다. 긴급방송·마이크 처리 중인지 확인한 뒤 기존 UI의 정상 정지 경로로 Controller/Worker를 정리하고, 잔존 프로세스가 없음을 확인한 후 START를 사용한다. `START_DEMO.sh`를 다시 실행하는 것만으로 이미 실행 중인 UI 코드가 교체되지는 않는다.

**복사된 `source/start_sayfe.sh`나 `source/run_ui_final.sh`를 기본 실행 명령으로 사용하지 않는다.** 이 레거시 경로에는 송신기 설정을 다시 실행하는 동작이 있다. 시연에서는 위 START/CHECK 진입점을 사용한다.

다른 작업공간이 15000 또는 시작 전 heartbeat 포트를 사용하면 START는 거절한다. 기존 프로세스를 임의로 종료하거나 그 UI에 방송 시작 명령을 보내지 않는다. 실제 운영 전환은 원본 보존과 실행 중 긴급방송 확인을 포함한 별도 전환 도구가 담당한다.

## 검증 범위

8766 CONTROL 연동 회귀 테스트 369개와 런처 격리 모의 테스트 9개가 통과했다. TCP 수신·파일 보존·오래된 데이터·필드 누락·장치 장애·정상 복구·직접 BLE 비활성화와 기존 UI/방송 동작을 검증했다. 테스트는 전용 `RUN_ISOLATED.sh` 안에서 실행했다. 증거는 `evidence/control_heartbeat_regression.json`이다.

이전 HTTP 방식의 실기 결과는 `evidence/control_vision_live_verification.json`에 보존한다. 현재 8766 방식의 실기 결과는 `evidence/control_heartbeat_live_verification.json`을 기준으로 한다.

2026-11-06 06:08 KST 확인: 8766 하트비트 순번 2407→2408→2410이 정상 수신됐지만 CONTROL 필드가 없어 `vision`은 `{}`였다. UI는 정확히 상태 확인 불가로 표시했다. Vision 송신 디스크 코드에는 필드가 추가돼 있으나 현재 프로세스 시작이 수정 전이어서 새 송신 코드 적용이 남아 있다. 원격 Vision 프로세스는 이번 작업에서 변경하거나 재시작하지 않았다. 음성 쪽 수신·표시 구현과 모의 정상 복구 검증은 완료했다.

06:11 KST 재확인: 현장 재시작 이후 `vision.excavator_ble`이 실제 하트비트로 수신되는 것을 확인했다. UI의 CONTROL 카드도 해당 값을 사용한다. 현재 Vision은 굴착기 ESP32 `DISCONNECTED/ERROR`와 MAC/이름 미발견을 보고하며 UI는 장애로 표시한다. Vision/Gas 통신과 마이크 준비는 정상이다. 최신 증거는 `evidence/control_heartbeat_live_after_sender_restart.json`이며, 위 06:08의 송신 필드 미수신 문제는 해소됐다.
