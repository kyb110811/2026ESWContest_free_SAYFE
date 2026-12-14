# SAYFE Vision — 듀얼 카메라 기반 굴착기 주변 작업자 위험 감지 (Jetson)

SAYFE 프로젝트의 **비전 Jetson** 소스코드입니다. 학교에 장비를 반납하기 전에 최종 실행본(`SAYFE_yeongjun_FP16`)을 정리해 보존한 저장소입니다.
같은 프로젝트의 음성 Jetson, ESP32, nRF5340 코드는 이 저장소에 없습니다.

> 이 저장소는 **기록 보존과 포트폴리오** 용도입니다. 모델 가중치, TensorRT 엔진, 가상환경, 실행 기록은 넣지 않았으므로 그대로 실행되지 않습니다.
> 아래 내용은 모두 소스코드와 함께 남아 있는 문서를 근거로 작성했습니다.

## 시스템 개요

```text
CAM1 / CAM2 (USB, MJPG 640×480)
  → YOLO26m TensorRT FP16 엔진 1개를 공유해 카메라별 최신 프레임을 순차 추론 (Person, machinery)
  → 굴착기 bbox를 사방 23px 확장한 위험 박스와 사람 bbox의 겹침으로 카메라별 SAFE / DANGER / UNKNOWN 판정
  → 사람 bbox 하단 중앙점을 Homography로 공통 바닥 좌표(m)로 변환해 두 카메라의 사람 ID 연결
  → 사람별로 두 카메라 판정 결합 → 현장(SITE) 판정 → 위험 LATCH → 관리자 RESET
  → 출력: 웹 UI, 굴착기 ESP32 BLE 전송, TCP Heartbeat, 실행 기록
마이크 3개 (CAM1·CAM2·CAM3) → PretrainedSED 음향 이벤트 탐지 → 폭발음 이벤트를 구역(A/B)별로 Heartbeat에 포함
```

실행 명령은 `./run.sh`입니다. Vision과 AudioDetection이 같은 Python 프로세스에서 함께 시작됩니다(`main.py`).

## 구현 기능과 근거 코드

| 기능 | 구현 내용 | 파일 |
|---|---|---|
| 객체 탐지 | Ultralytics YOLO + TensorRT FP16 엔진. 입력 480×640, conf 0.25, IoU 0.7. 같은 후보에서 Person과 machinery 점수를 모두 남기는 multi-label NMS 후처리. 화면 면적 2.5% 미만인 굴착기 박스, 중복 Person, 굴착기 운전석 안의 약한 Person 검출을 제거. 화면 높이 33% 이상이거나 면적 2.5% 이상인 Person은 화면에는 표시하되 ID·위험 판정에서 제외 | `detector.py`, `multilabel_predictor.py` |
| 카메라 입력과 추론 배분 | 카메라별 독립 캡처 스레드가 최신 프레임만 보관. 단일 모델로 두 카메라에 추론 기회를 배분(가중치 기본 1 = 균등) | `camera.py`, `scheduler.py`, `pipeline.py` |
| Homography | 바닥의 공통 기준점 4개(D→C→B→A, 0.84×0.60m)로 카메라별 변환 행렬 계산. 웹 관리자 화면에서 보정·저장·검증. 사람 발 위치를 Ground XY로 변환 | `ground.py`, `calibration/`, `web_app.py`, `static/admin.js` |
| 객체 추적 | Ground XY 기반 최근접 일대일 매칭(최대 0.15m, 이동 방향 예측). Ground를 쓸 수 없으면 영상 좌표 80px 이내로 추적. 두 카메라 간 공통 `person_id` 부여. ReID 모델은 쓰지 않음 | `tracking.py` |
| 위험 판정 | 굴착기 확장 박스 판정, 사람별 3×3 결합표, 카메라 상태 1초 유지(debounce), SITE 판정, 위험 LATCH. 일부 조건에서 Ground 거리로 보정 | `risk.py`, `state.py`, `observations.py` |
| RESET | 현재 SITE가 SAFE이고 작업자 이탈을 확인한 경우에만 LATCH 해제. BLE가 연결돼 있으면 `reset` 전송 시도. episode와 revision을 서버에서 다시 검증 | `risk.py`, `state.py`, `web_app.py`, `AudioDetection/zone_web.py` |
| BLE 통신 | `bleak`로 `ESP32C3_EXCAVATOR`에 연결. DANGER 시 `excavator_danger`(write-without-response), RESET 시 `reset`(write-with-response). 재연결 시 현재 DANGER를 다시 전송. 수동 점검 도구와 장치 잠금 포함 | `ble_excavator.py`, `excavator_ble*.py`, `excavator_bridge.py` |
| 굴착기 Heartbeat 감시 | ESP32의 `ESP32C3_EXCAVATOR alive` Notification을 감시. 3초 기준으로 `ONLINE` / `TIMEOUT` / `HEARTBEAT_LOST` / `DISCONNECTED` 상태 판정 | `excavator_heartbeat.py` |
| Vision Heartbeat | 1초 주기 TCP JSON(`VISION_HEARTBEAT`) 전송. 카메라 캡처·추론 진행 상태(2.5초 기준), 최종 위험 상태, 폭발음 이벤트 포함. 새 DANGER가 생기면 즉시 전송 | `vision_heartbeat.py` |
| 장애 감시(Watchdog 성격) | 이름이 Watchdog인 독립 모듈은 없습니다. 다음 기능들이 그 역할을 나눠 맡습니다: 카메라 입력 stale·스레드 생존 감시(`camera.py`), Heartbeat의 구성요소 timeout(`vision_heartbeat.py`), BLE Heartbeat timeout(`excavator_heartbeat.py`), 추론 스레드 종료 감지(`main.py`), 웹 UI의 서버 연결 끊김 감지 타이머(`static/dashboard.js`, `static/admin.js`) | 각 파일 |
| 음향 탐지 | PretrainedSED `frame_mn06_strong_1`(AudioSet Strong 447 클래스)로 마이크 3개를 실시간 추론. 폭발음(Explosion)만 위험 이벤트로 사용하고, 사이렌은 점수를 표시만 함. 이벤트는 마이크 설치 구역 기준(음원 위치 추정 아님) | `AudioDetection/` |
| 웹 UI | Flask. 5010: CCTV·사람별 결합표·관리자(Calibration, RESET)·진단. 5011: 음향 클래스 점수. 5012: A/B 구역 화면. 5014: 확대 구역 화면(세 카메라 영상, 구역 상태, RESET) | `web_app.py`, `templates/`, `static/`, `AudioDetection/web.py`, `AudioDetection/zone_web.py` |
| 실행 기록 | 실행마다 metadata, timing(스키마 6), events, 자원 사용량(benchmark 모드), summary를 비동기로 저장 | `metrics.py`, `tools/check_environment.py` |

알고리즘의 세부 규칙, 결합표, API 필드는 [원본 기술 문서](docs/original/README_vision_original.md), [INTEGRATION.md](INTEGRATION.md), [AudioDetection/README.md](AudioDetection/README.md), `docs/`에 정리돼 있습니다.

## 디렉터리 구성

```text
.                     최종 실행본 소스 (Jetson의 SAYFE_yeongjun_FP16, 공개용 마스킹 외에는 원본과 동일)
├─ AudioDetection/    음향 이벤트 탐지 (vendor/, .deps/, 가중치 제외)
├─ calibration/       CAM1·CAM2 Homography 보정 결과
├─ docs/              개발·연동·시험 문서, 실행 환경 스냅샷, 원본 README
├─ tests/             Python 단위 테스트 (9개 파일, 30개 테스트)
├─ evaluation/        프로젝트 폴더 밖에 있던 판정 로직 시험평가 코드와 결과 요약
└─ related/model_test/ Homography 초기 검증 코드와 config.json이 참조하는 legacy 보정 파일
```

## 시험평가 기록

- **단위 테스트:** `tests/` 아래 30개 테스트. 이 정리본에서 Jetson 가상환경으로 실행해 모두 통과했습니다(2026-12-14).
  ```bash
  python -s -B -m unittest discover -s tests
  ```
- **판정 로직 합성 시뮬레이션:** `evaluation/`. 무작위 Ground XY 장면을 만들고, 그 장면에서 합성한 바운딩 박스를 프로젝트의 `expanded_excavator_boxes`, `assess_camera`, `RiskEngine.project`에 넣어 TP/FN/FP/TN을 집계했습니다. 실제 카메라 영상이나 YOLO 추론 결과가 **아닙니다**. 자세한 내용은 [evaluation/README.md](evaluation/README.md)를 보세요.
- **FP32 / FP16 / INT8 추론 속도 비교:** `evaluation/int8_speed_compare/`. 저장된 카메라 프레임 8장으로 측정했고, 측정 중 다른 서비스가 GPU를 쓰고 있었습니다. 조건과 한계는 해당 README에 적혀 있습니다.
- **BLE 연동 시험:** [docs/excavator_ble_test_report.md](docs/excavator_ble_test_report.md)

이 저장소는 실제 현장 탐지 정확도나 안전 성능을 검증했다고 주장하지 않습니다.

## 실행 환경 (기록)

Jetson Orin Nano(JetPack L4T R36.5), Python 3.10, Ultralytics 8.4.173, PyTorch 2.8.0, TensorRT 10.3.0, OpenCV, Flask, bleak 등. 전체 목록은 [docs/environment_snapshot.md](docs/environment_snapshot.md)에 있습니다.
`run.sh`와 `main.py`는 `~/venvs/sayfe_vision` 가상환경과 `models/yolo26m_480x640_fp16.engine`(SHA-256이 `config.json`에 기록됨)을 요구합니다. 이 파일들은 저장소에 포함되지 않습니다.

## 알려진 제약

- 웹 서버는 관리자 인증이 없는 개발용 서버입니다(동일 Origin·JSON·revision 검사만 적용).
- BLE 전송 완료는 장치 ACK나 실제 제어 적용을 확인했다는 뜻이 아닙니다. 펌웨어 ACK 프로토콜은 구현되지 않았습니다.
- 위험 LATCH는 프로세스 메모리에만 있어 재시작하면 초기화됩니다.
- Person이 검출되지 않으면 UNKNOWN이며, 사람이 없다는 증명이 아닙니다.
- 음성 Jetson과 Auracast 제어는 이 코드와 연결돼 있지 않습니다.

## 공개용 마스킹

공개 저장소에 올리기 위해 장치 식별정보만 아래처럼 치환했습니다. 알고리즘과 로직은 바꾸지 않았고, 같은 값은 모든 파일에서 같은 문자열로 바꿨기 때문에 설정과 보정 파일 사이의 장치 ID 일치 검사는 그대로 성립합니다. 실제 장비에서 실행하려면 원래 값으로 되돌려야 합니다.

| 원래 정보 | 공개본 값 | 위치 |
|---|---|---|
| 굴착기 ESP32 BLE MAC 주소 | `XX:XX:XX:XX:XX:XX` (잠금 파일 이름은 `xxxxxxxxxxxx`) | `ble_excavator.py`, `excavator_ble.py`, `excavator_ble_manual.py`, BLE 문서 |
| CAM1 / CAM2 USB 카메라 시리얼 | `XXXXXXX1` / `XXXXXXX2` | `config.json`, `calibration/`, `related/model_test/` |
| Jetson 계정 경로와 이름 | `/home/user`, `user` | 문서, 평가 기록, `related/model_test/ground_xy_test.py` |

## 라이선스와 출처

이 프로젝트 자체의 라이선스는 아직 정하지 않았습니다. 외부 구성요소의 라이선스는 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)에 정리했습니다. 특히 Ultralytics는 AGPL-3.0입니다.
