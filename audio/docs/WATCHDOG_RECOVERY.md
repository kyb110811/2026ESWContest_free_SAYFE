# Watchdog · Heartbeat · 장애 감지 / 자동 복구 구조

실제 코드(`src/watchdog/vision_heartbeat.py`, `src/ui/device_health.py`, `src/sensors/esp32_ble_*.py`, `src/ui/safety_web_final.py`, `demo_runtime.py`)에서 확인한 동작입니다.
"검증" 항목은 [EVALUATION.md](EVALUATION.md)의 격리 단위·통합 테스트(모의 파일·소켓·Flask API·GJS DOM 대역)이며 **실제 장애 주입 하드웨어 시험이 아닙니다.**

## 1. 설계 원칙

1. **감시와 제어를 분리**한다: heartbeat 수신기는 Fast Path·Auracast·장비 제어를 호출하지 않는다(모듈 docstring).
2. **건강 판정은 로컬 시계 기준**: Vision의 원격 `sent_at`은 신선도 판단에 쓰지 않고, 로컬 게시 시각과 게시 후 경과시간을 합산한다(`device_health.py`). 시각 불일치는 허용 오차 1 s(`FUTURE_SKEW_SEC`)로만 허용.
3. **fail-safe**: 잘못된 형식·미래 시각·필수 상태 누락·정지한 파일은 정상으로 판정하지 않는다. 정상으로 돌아오려면 **새 유효 데이터**가 필요하다.
4. **이력과 현재 상태 분리**: 과거 장애 플래그(`manual_reset_required`, `recovery_pending`)는 이력으로 보존하고 현재 건강 설명에 재사용하지 않는다. 위험 LATCH와 장비 제어 재허용(`control_reenable_allowed=False`)은 건강이 NORMAL이어도 풀지 않는다.
5. 쓰기는 모두 **원자적 교체**(`.<name>.<pid>.<tid>.tmp` → `os.replace`)로 부분 JSON을 노출하지 않는다.

## 2. Vision Heartbeat (TCP 8766)

| 항목 | 값 / 동작 |
|---|---|
| 전송 | Vision→Audio TCP, newline JSON, 약 1.0 s 주기(`DEFAULT_HEARTBEAT_INTERVAL_SEC`), ACK 없음 |
| 수신기 | Audio가 `192.168.100.2:8766`에 바인드, 허용 peer `192.168.100.1`만, 한 줄 ≤ 64 KiB, `listen(4)` |
| 검증 | `protocol_version==1`, `type=="VISION_HEARTBEAT"`, `seq`(양의 정수, **같은 `boot_id`에서 반드시 증가**), `boot_id`, `health.camera_ok/inference_ok`(bool) |
| 상태값 | `WAITING_FIRST_HEARTBEAT`, `NORMAL`, `COMM_LOST`, `DEVICE_FAULT`, `ERROR`, `STOPPED` |
| 타임아웃 | heartbeat 3.5 s(`DEFAULT_HEARTBEAT_TIMEOUT_SEC`) 초과 → `COMM_LOST`. 무응답 연결은 timeout+1 s(4.5 s)에 **닫아서** 반쯤 열린 연결(케이블 제거·전원 차단)이 새 연결을 막지 않도록 함 |
| 장치 장애 | `camera_ok=false`/`inference_ok=false` → `DEVICE_FAULT`(구성요소 `CAMERA`/`INFERENCE` 표기) |
| 재시작 감지 | `boot_id`가 바뀌면 Vision 재시작으로 보고 `manual_reset_required`·`recovery_pending`을 세움(이력). 수신기(Audio) 재시작은 이력 플래그를 마지막 게시 파일에서 승계(재시작을 RESET으로 오인하지 않음) |
| 복구 | 새 유효 heartbeat가 오면 `NORMAL`로 자동 복귀(재연결 허용: 연결당 오류는 해당 연결만 종료하고 accept 루프는 계속) |
| 게시 | 0.5 s마다 `vision_status.json` 원자적 게시. 같은 파일이 UI·Worker 브리지의 단일 입력 |
| 패스스루 | `vision.audio_events`(최대 32건), `vision.final_risk`, `vision.excavator_ble`(CONTROL) |

Vision 쪽 송신 클래스(`VisionHealthProbe`, `VisionHeartbeatSender`)도 같은 파일에 있으며 Vision Jetson에 복사해 사용합니다(`docs/dev_docs/VISION_HEARTBEAT_INTEGRATION.md`).

## 3. Gas ESP32-C3 링크 감시

* UI 프로세스가 **유일한 BLE 링크**를 소유(`esp32_ble_ui_service.py`, 스캔 5 s·재시도 3 s, `SAYFE_GAS_SCAN_SEC`·`SAYFE_GAS_RETRY_SEC`). Controller 환경에서는 `SAYFE_GAS_ENABLED=0`으로 고정되어 Worker는 두 번째 BLE 링크를 만들지 않고 `gas_status.json`을 읽는다(`gas_status_fast_path.py`).
* 상태: `WAITING_FIRST_DATA → NORMAL → DISCONNECTED / RX_TIMEOUT(기본 3.0 s) / ERROR / STOPPED`. **재연결 직후에도 새 완전 Notify payload가 올 때까지 정상이 아님.** 오래된 EOF 등 과거 오류 문자열을 현재 장애로 표시하지 않음(회귀 테스트로 확인).
* 위험 판단: `GasThresholdLatch` — `MQ > 1000`(기본, `SAYFE_GAS_THRESHOLD`)에서 1회 발화, 임계 이하로 내려오면 재무장. 전달 실패 시 `rearm()`.
* Worker 브리지는 링크·데이터가 **입증 가능하게 신선할 때만** 값을 받아들임. BLE 진단은 `gas_ble_auto.log`(회전 보관 `.1~.3`).
* 최종 시연 구성에서 UI는 장치 상태를 "이벤트 입력"으로 표시하며 링크 건강 경보를 승격하지 않음(§5).

## 4. CONTROL(굴착기 제어 ESP32) 상태

Audio Jetson은 CONTROL을 **직접 BLE로 연결하지 않는다**(`SAYFE_CONTROL_BLE_ENABLED=0`). Vision이 BLE를 담당하고 heartbeat의 `vision.excavator_ble`로 상태를 전달한다.
`device_health.control_heartbeat_health()`가 TCP 수신 장애("상태 확인 불가")와 Vision이 보고하는 장치 장애(연결 끊김·heartbeat 중단·오류)를 구분하고, 경과시간 = Vision의 BLE 경과 + 마지막 TCP 수신 후 경과.
정상 표시는 **장비 조작 허용·명령 적용 확인이 아니다**(`command`, `pending`, `ack_verified`는 별도 전달). 새 메시지에서 CONTROL 필드가 빠지면 과거 값을 재사용하지 않는다.
과거 `control_status.json`·HTTP 조회 대체는 이 구성에서 사용하지 않는다. 진단 과정은 `docs/project_reports/CONTROL_STATUS_DIAGNOSIS.md`.

## 5. UI 쪽 감시와 최종 시연에서의 변경점 (중요)

**2026-11-06 구현본(242/369개 회귀 테스트 기준)**: `/api/state`가 `nodes`(Vision/Gas/Control 카드)와 집계 `watchdog{status, stale_nodes}`를 제공하고 UI가 `정상 / Heartbeat 수신 중`, `상태 확인 불가`, 장애 카드를 표시했다.
브라우저 폴링은 요청·본문 5초 제한, HTTP·JSON 구조 검사 후 갱신, 실패 시 장치 카드 5개·상단 표시 4개를 `상태 확인 불가`로 전환하고 다음 유효 응답에서 복구, 늦은 응답은 새 상태를 덮지 않음, 오류 중 위험 표시 보존·RESET 금지.

**최종 소스(2026-11-26 수정)**: `safety_web_final.py`는 장치 링크 신선도를 **UI watchdog 경보로 승격하지 않는다**(`problems=[]`, 코드 주석 "Device link freshness is no longer promoted to a UI watchdog alarm"). 장치 카드는 `이벤트 입력`/`Vision 경유` 고정 표시이며 집계 `watchdog`·`nodes` 키는 `/api/state`에서 제거되었다.
heartbeat 수신기·`device_health.py`·Gas 링크 모니터·`vision_status.json`/`gas_status.json` 게시, 이벤트 경로 안의 신선도·유효성 검사(오래된 이벤트 방송 차단)는 그대로 동작한다.
이 변경 이후 `tests/test_watchdog_recovery_integration.py` 등 일부 테스트가 새 동작을 반영하도록 갱신되지 않았으므로 실패한다 → [tests/KNOWN_STALE_TESTS.md](../tests/KNOWN_STALE_TESTS.md).
(정확한 적용 시각은 로그로 확인되지 않았다. 후보 `ui_candidates/20261106_no_device_card`는 개인 보관 아카이브에 있다.)

## 6. 프로세스 상태 관리 · 기동/종료 · 재연결

| 대상 | 동작 |
|---|---|
| 중복 기동 방지 | `demo_runtime.py`: `.demo_start.lock` flock, 포트 15000/8766 점유 시 소유자 검사 후 거부, Whisper 18080이 점유되어 있고 Controller가 없으면 중복 시작 거부 |
| 소유 확인 | `/proc/<pid>/cwd`·cmdline이 이 작업공간(`source/`)과 일치하는 프로세스만 "소유"로 인정; 다른 작업공간 프로세스는 건드리지 않음 |
| Controller 감시 | UI가 `process.poll()`로 종료를 감지하고 `running=false`·마이크 상태 정리(`_controller_running`) |
| 종료 | `POST /api/stop`: 프로세스 그룹에 SIGINT → 8 s 후 SIGTERM → 3 s 후 SIGKILL, 종료 후 `admin_mic_state.json`을 `stopped`로 기록. Ctrl+C(START_DEMO)도 같은 경로, 긴급 방송 중이면 알림 후 정지. UI 비정상 종료 시 Controller에 SIGINT |
| nRF 모드 변경 | `exclusive_nrf_control`(시리얼 잠금) 하에서만; Fast Path 활성 중에는 변경 차단(상태 확인 실패 시에도 fail-closed); `nac stop` 후 `nac show`로 실제 BIG 상태 검증 |
| SOFTWARE_READY | `CHECK_DEMO.sh`: building 모드·USB 3출력·Controller·Worker·Whisper 포트/프로세스·BTD700 `aplay` 소유를 확인(읽기 전용, 위험 이벤트·마이크 방송을 만들지 않음). Vision/Gas/CONTROL 링크 건강은 준비 판정 조건이 아님 |
| Worker 준비 | Whisper 실제 WAV 인식·NLLB 번역·ZH/VI Piper 합성을 마친 뒤 `WORKER_READY` |
| 재연결 | Vision: 연결이 끊겨도 서버는 계속 accept. Gas: 스캔→접속→Notify 구독 재시도 루프. BTD700/nRF: USB 재열거를 고려해 ALSA 카드 **ID**(번호 아님)와 시리얼 by-id 경로 사용 |

## 7. RESET 처리 (정확한 범위)

* UI에는 **Vision 위험 LATCH 관리자 RESET** 패널(`POST /api/vision/admin/reset`, `src/ui/vision_reset.py`)이 구현되어 있다. 범위는 Vision의 위험 이력 LATCH에 한정(`scope: VISION_LATCH_ONLY`)이며
  서버가 최신 Vision SITE SAFE·양쪽 카메라·에피소드 ID를 재확인하고 확인 체크와 PIN(6자 이상)을 요구한다. 최신 상태를 확인할 수 없으면 RESET은 금지된다.
* **최종 시연 런처는 `SAYFE_VISION_RESET_PIN`을 빈 값으로 고정**하고 Vision HTTP 조회도 꺼져 있다(`demo.env`). 따라서 시연 구성에서 이 RESET은 비활성(503 "PIN not configured")이며, **Audio Jetson은 굴착기 장비 RESET·제어 명령을 보내지 않는다.**
* 이 저장소에는 PIN 값이 없다(코드·테스트에 실제 PIN 없음 — 검사 완료).

## 8. 검증되지 않은 것

* 실제 케이블 제거·전원 차단·BLE 단절 등 **물리 장애 주입 반복 시험 결과는 이 자료에 없다**(격리 테스트와 2026-11-06 실기기 상태 관찰 기록만 존재: `docs/project_reports/DEMO_TRANSITION_REPORT.md`, `CONTROL_STATUS_DIAGNOSIS.md`).
* `rx_timeout_sec`(Gas 3.0 s)의 값은 ESP32 Notify 주기 실측으로 확정되지 않았다(`gas_watchdog` 후보 단계에서 "반복 하드웨어 시험 필요"로 기록).
* Worker/PCM 파이프라인의 독립 watchdog은 없다(Controller 실행 여부로 대체).
