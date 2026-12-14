# SAYFE Vision

Jetson 기반 듀얼 카메라 작업자 감지 및 사람별 굴착기 위험판정 시스템.
YOLO26m TensorRT FP16 모델 하나를 공유하며 카메라별 최신 프레임을 순차 추론한다.

`run.sh`는 Vision과 [AudioDetection](AudioDetection/README.md)을 같은 Python 프로세스에서 시작한다.
오디오의 전체 클래스 점수와 폭발음 위험 이벤트는 5011 포트에서 확인한다. 사이렌 점수는 추론·표시하지만 위험 이벤트로 사용하지 않는다.

```text
CAM1 / CAM2 → YOLO Person + Excavator → 굴착기 확장 박스별 Person 판정
→ Person bottom-center → Homography → 공통 Ground XY 최근접 추적
→ person ID별 두 카메라 UNKNOWN / SAFE / DANGER 결합 → SITE
→ 연속 확인 → 소프트웨어 latch → 이벤트 / 수동 RESET
```

## 구성

| 파일 | 역할 |
|---|---|
| camera.py | 독립 캡처·latest-frame·입력 장애 감시 |
| detector.py / scheduler.py | 단일 모델 추론·카메라 실행 배분 |
| ground.py | Calibration·Person Ground 변환·위치 유효성 |
| observations.py | 불변 Frame/Person 관측 데이터 |
| risk.py / tracking.py | 굴착기 확장 박스·사람 ID 추적·상태 결합·latch·RESET |
| pipeline.py / state.py | 프레임 처리·상태 게시·유효기간 검사 |
| web_app.py / static / templates | CCTV·관리자·Calibration·RESET UI |
| metrics.py | 실행별 비동기 기록·선택적 자원 수집 |
| manual_events.py | 독립 Mock 이벤트 수신함 |
| ble_excavator.py | 최종 DANGER BLE 전송·굴착기 Heartbeat 수신 |

단일 YOLO 작업자 외에 별도 AI 모델을 로드하지 않는다. 전처리·TensorRT 추론·YOLO 후처리 일부는
CUDA를 사용하며, Ground 변환·최근접 추적·박스 판정·상태 관리·JPEG 인코딩은 CPU에서 실행한다.
카메라별 CPU 처리 작업자 두 개가 한 모델을 중복 로드하지 않는다.

## 실행 환경

Jetson Orin Nano, 기존 `sayfe_vision` 가상환경과 JetPack의 CUDA/TensorRT를 사용한다.
주요 의존성은 Ultralytics, PyTorch, TensorRT, OpenCV, NumPy, Flask, psutil이다.
실제 버전·모델 해시는 실행별 `metadata.json`에 기록된다.

```bash
cp config.example.json config.json
bash run.sh --mode normal
```

기존 `config.json`이 있으면 유지한다. 모델·카메라 장치 경로와 Calibration은 장비에 맞게 구성해야 한다.
기본 주소는 `http://<Jetson-IP>:5010`, 관리자 화면은 `/admin`이다.
Ctrl+C 또는 SIGTERM으로 정상 종료하면 요약을 저장한다. 중복 카메라 점유·포트 충돌은 실행 오류로 처리한다.

기본 모델은 `models/yolo26m_480x640_fp16.engine`, 입력은 `[1,3,480,640]`, confidence는 0.25,
NMS IoU는 0.7이다. Person=5와 machinery=8을 검출·표시하며 11클래스 엔진 자체는 변경하지 않는다.
굴착기 bbox는 위험영역 생성에, Person Ground 좌표는 공통 ID 추적에 사용한다.
카메라는 MJPG 640×480 30FPS를 요청한다. C270의 실제 약 15FPS 및 MJPG 경고는 알려진 입력 제한이다.

## 굴착기 확장 박스와 사람별 결합

각 카메라의 굴착기 bbox 상하좌우에 `risk.excavator_box_offset_px`만큼 같은 픽셀 간격을 더한다.
기본값은 각 방향 23px이며 영상 경계에서 자른다. 즉 `[x1-23, y1-23, x2+23, y2+23]`이다.
굴착기 크기·종횡비와 관계없이 같은 offset을 사용한다. 굴착기마다 원본 박스와 주황색 확장 박스를 표시한다.
사람 bbox가 확장 박스 하나라도 일부 겹치거나 경계에 닿으면 해당 카메라에서 DANGER,
모든 확장 박스 밖이면 SAFE다. 그 사람이 미검출이거나 해당 카메라의 굴착기가 미검출·관측 만료·입력 장애이면 카메라별 판정은 UNKNOWN이다.
굴착기가 두 카메라 모두에서 현재 검출되지 않으면 사람별 상태와 SITE 최종 판정은 UNKNOWN이다.
Ground 거리 보정에는 각 카메라의 보정점 D→C가 영상에서 가로로 보이는 카메라의 X와 세로로 보이는 카메라의 Y를 결합한다. 현재 보정에서는 CAM1이 X, CAM2가 Y다. 두 카메라가 같은 방향으로 보이거나 보정점 방향을 알 수 없으면 Ground 거리 보정은 적용하지 않는다. 한쪽 굴착기만 검출되면 보이지 않는 쪽 축의 마지막 유효 좌표를 재검출 전까지 사용한다. 두 카메라 모두 보이지 않으면 저장된 좌표로 판정하지 않으며, Calibration 변경 시 해당 카메라의 저장 좌표를 버린다.
화면 높이의 33% 이상이거나 화면 면적의 2.5% 이상인 person 박스는 사람 ID와 위험 판정에서 제외하고, 회색 박스에 `person`만 표시한다. 두 비율은 `risk.max_person_height_ratio`, `risk.max_person_area_ratio`로 조정할 수 있다.
카메라별 person 판정이 바뀌면 새 프레임에서 같은 판정이 1초 유지된 뒤 결합 판정에 반영한다. 관측 장애는 즉시 무효 처리한다. 유지 시간은 `risk.camera_state_hold_seconds`로 조정한다.
고정 Ground polygon은 위험판정에 사용하지 않는다.

같은 사람에 대해 다음 표로 결합한다. 다른 사람의 SAFE는 해당 사람의 DANGER를 해제하지 않는다.

| CAM1 / CAM2 | SAFE | DANGER | UNKNOWN |
|---|---|---|---|
| SAFE | SAFE | SAFE | SAFE |
| DANGER | SAFE | DANGER | DANGER |
| UNKNOWN | SAFE | DANGER | SAFE |

굴착기가 한쪽 이상 보이는 동안 UNKNOWN/UNKNOWN인 사람은 결합 SAFE로 판정해 SITE 집계에 포함하지만 작업자별 판정 표에서는 숨긴다. 카메라 상태는 `UNKNOWN`으로 표시한다.
판정된 사람 중 한 명이라도 DANGER면 SITE DANGER, 나머지가 모두 SAFE면 SITE SAFE다.
작업자 행이 하나도 없고 굴착기가 한쪽 이상 보이면 현재 SITE와 최종 위험 상태를 `SAFE`로 판정한다.
카메라별 UNKNOWN은 화면에 표시하며, 한쪽만 UNKNOWN일 때는 다른 쪽의 유효 상태를 따른다.

```json
"risk": {"enter_confirm_frames": 1, "excavator_box_offset_px": 23, "camera_state_hold_seconds": 1.0, "max_person_height_ratio": 0.33, "max_person_area_ratio": 0.025},
"tracking": {"max_distance_m": 0.15, "ttl_seconds": 2.0, "fallback_distance_px": 80.0}
```

사람의 원본 실수 bbox bottom-center `((x1+x2)/2,y2)`를 기존 호모그래피로 공통 바닥 좌표(m)로 변환한다.
처음 관측된 순서로 안정적인 내부 `track_id`를 부여한다. 다음 프레임에는 최근 이동 방향으로 예측한 Ground 위치와
최대 0.15m 안에서 일대일 최적 매칭한다. 여러 사람의 전체 거리 합을 고려해 한 사람의 연결이 다른 사람의 유일한 후보를 빼앗지 않도록 한다.
Ground가 신뢰 불가이면 같은 카메라의 영상 기준점으로 최대 80px 안에서 추적한다.
Ground가 크게 뛰더라도 영상 박스가 50% 이상 겹치고 기준점 이동이 80px 이내이면 영상 위치로 기존 ID를 유지할 수 있다.
다른 카메라의 새 사람은 현재 보이는 미연결 사람의 등장 순서에 연결한다. 카메라 간 XY 차이만으로 별도 ID를 만들지 않는다.
이미 사라진 임시 검출보다 현재 보이는 사람을 우선한다. 다른 쪽이 잠깐 미검출이면 최근 관측된 미연결 사람을 우선한다.
한 프레임에 여러 새 사람이 동시에 검출돼 시간 순서가 없으면 공통 Ground 근접도를 보조적으로 사용한다.
한 번 연결한 뒤에는 `track_id`별로 각 카메라의 좌표·이동을 따로 기억한다. 다른 카메라의 좌표로 기존 연결을 덮어쓰지 않는다.
한쪽 카메라가 계속 추적 중이면 잠깐 사라진 반대 카메라의 마지막 위치도 보관해 재등장 시 연결한다.
한 카메라의 한 프레임에서 ID를 중복 사용하지 않는다. 겹침 IoU 0.7 이상인 중복 Person 박스와 발 위치가 거의 같은 포함 박스는
추적 전에 높은 신뢰도의 박스 하나로 줄인다. 작은 사람을 포함하는 큰 박스는 크기 차이만으로 제거하지 않는다.

현재 시험 인원은 최대 3명이지만 코드에서 3명으로 제한하지 않는다.
양쪽에서 2초간 미관측인 사람의 내부 추적을 보관한다. 현재 관측이 없는 사람은 결합 표에 행을 만들지 않으며, 이후 추적과 등장 순서 명단에서 제거한다.
카메라 영상의 `person_id`는 두 카메라의 Ground 위치 관계로 연결한 공통 표시 번호다.
두 사람이 반대 순서로 검출돼도 위치 순서와 두 카메라 사이의 보정 오차를 이용해 같은 사람에게 같은 번호를 붙인다.
한쪽 카메라에서 한 사람이 잠시 빠져도 이전 연결 번호를 유지한다. 연결 근거가 없으면 번호만 같다는 이유로 서로 다른 관측을 결합하지 않는다.
결합 표는 이 공통 `person_id`별로 묶으며, 영상과 좌표 표도 같은 번호를 표시한다.
카메라별 내부 `track_id`는 유지하고 `track_ids`에 원본 연결을 기록한다. 위험 확인 횟수는 내부 추적 구성별로 관리한다.
따라서 새 작업자에게 person1 표시를 재사용해도 이전 구성의 위험 확인 횟수를 이어받지 않는다.
각 카메라의 영상·관리자 화면·현재 관측 API는 공통 표시 매핑을 사용하며, 이미 기록된 과거 이벤트는 변경하지 않는다.
결합 표의 카메라 셀은 SAFE/DANGER/UNKNOWN만 표시한다. `person2 · DANGER`처럼 추가 번호를 붙이지 않는다.
각 행에는 같은 표시 번호의 현재 카메라 관측만 들어간다. 사라진 작업자의 이전 SAFE/DANGER는 사용하지 않는다.
보정이 크게 틀리거나 사람이 겹쳐 위치 관계가 불명확하면 별도 행으로 남을 수 있다. 이 경우 관리자 화면에서 같은 물리적 바닥 꼭짓점으로 재보정해야 한다.
사이트 전체의 위험 LATCH는 사람별 현재 판정과 별도이므로, 남은 사람들의 현재 표가 모두 SAFE여도 RESET 전에는 최종 DANGER가 유지된다.
위험 원인에는 LATCH 발생 당시의 카메라별 상태와 당시 번호→현재 번호를 표시한다.
당시 사람이 이미 사라졌으면 '현재 추적 종료'로 표시하며, 같은 표시 번호를 재사용한 다른 사람에게 과거 위험을 연결하지 않는다.
상태 조회와 RESET 응답이 겹치면 같은 실행의 `revision`과 판정 시각을 비교해 오래된 응답을 제외한다.
따라서 RESET 성공 후 늦게 도착한 해제 전 상태 조회가 과거 DANGER를 화면에 다시 덮어쓰지 않는다.
보정 변경 시 그 카메라의 이전 좌표를 폐기한다.

두 카메라는 남·북에서 같은 현장을 보더라도 **동일한 물리적 바닥 꼭짓점**으로 보정해야 한다.
호모그래피가 없으면 같은 카메라에서 최대 80px 최근접 연결을 사용하며, 최초 카메라 간 ID는 공통 등장 순서로 연결한다.
등장 순서 매칭은 양쪽에서 같은 순서로 처음 관측하는 조건을 전제로 한다. 여러 명의 첫 동시 관측은 검출 순서만으로 동일인을 보장할 수 없다.
위치 신뢰도는 Ground 정보에 계속 기록하지만 영상 bbox의 위험 판정과는 별개다.
좌표·영상 위치·이동 예측 기반 추적이며 별도 ReID 모델은 사용하지 않는다.
완전히 겹치거나 장시간 가려지는 경우에는 같은 사람인지 확정할 수 없다.

`/api/status.persons`에 영상과 같은 `person_id`, 결합 구성 키 `track_id`, 카메라별 원본 `track_ids`, `camera_states`, `camera_person_ids`, 결합 `state`, 원본 `observations`를 제공하고,
`fusion_table`에 9개 결합 규칙을 제공한다. CCTV에는 ID와 카메라 판정, 대시보드에는 사람별 결합 표를 표시한다.
`ground_details_json`, `risk_details_json`에도 ID와 근거를 기록한다.

기본 `risk.enter_confirm_frames=1`로 카메라별 1초 유지가 끝난 첫 유효 결합 DANGER에서 `hazard_latched`를 설정한다.
`site_state`는 현재 판정이고, `risk`는 LATCH를 반영한 최종 판정이다.
LATCH 후에는 SITE가 SAFE로 바뀌어도 최종 DANGER와 제한 필요 상태를 유지한다.
작업자 행이 없어도 현재 SITE와 최종 위험 상태는 `SAFE`로 표시한다. UNKNOWN/UNKNOWN 작업자는 결합 SAFE로 판정하지만 작업자별 표에서 숨긴다.

메인·관리자 RESET은 위험 LATCH가 있고 현재 SITE가 SAFE이면 활성화된다.
현재 SITE가 DANGER이면 버튼과 확인란을 비활성화한다. 버튼은 상태 설명 아래에 배치한다.
작업자 이탈 확인란을 체크하면 서버가 현재 episode와 SITE SAFE를 다시 검사한다.
BLE 연결이 있으면 reset 전송을 시도하고, 연결이 없으면 Vision LATCH를 바로 해제한다. ESP32 ACK와 실제 제한 해제는 확인되지 않는다.
조회·같은 프레임 반복으로 위험 확인을 누적하지 않으며, 이벤트 종류는
`risk_candidate`, `hazard_latched`, `vision_risk_changed`, `hazard_reset`을 유지한다.

기본 `scheduler.priority_weight=1`은 카메라 개별 DANGER/SAFE 차이와 관계없이 추론 기회를 균등 배정한다.
가중치를 1보다 크게 설정한 경우에만 위험 카메라 우선 배정을 사용한다. 기본 MJPEG 갱신 상한은 15FPS다.
화면의 추론 FPS는 완료 프레임 기준이며 카메라 캡처 FPS·영상 갱신 상한과 구분한다.

## Calibration

공통 좌표는 D=(0,0), C=(0.84,0), B=(0.84,0.60), A=(0,0.60)m이다.
관리자 화면에서 고정 프레임의 같은 물리적 꼭짓점을 D→C→B→A로 선택해 미리보기 후 저장한다.
저장 JSON의 내부 순서는 A/B/C/D다. 카메라·작업판·줌 변경 후에는 재보정해야 한다.

활성 보정은 `calibration/<camera_id>.json`에 저장된다. 장치 식별자·해상도·좌표계를 검증하고
행렬은 기존 방식으로 재계산한다. legacy 원본은 읽기 전용이며 재설정된 보정은 자동 복구하지 않는다.
READY는 수학적 유효성으로, 실제 바닥 정렬이나 품질 승인을 의미하지 않는다.

기존 version 3 다점 profile 저장·조회·오차 평가 API는 Calibration 자산 관리용으로 유지한다.
`calibration/profiles/<camera_id>/<profile_id>.json`의 profile은 활성 보정을 자동 교체하지 않는다.
추정점과 독립 검증점의 잔차·평균·RMSE·최대 오차를 분리하며 품질은 자동 승인하지 않는다.

## 기록과 테스트

실행마다 `runs/<run_id>/metadata.json`, `timing.csv`, `events.jsonl`, `resources.csv`, 종료 시 `summary.json`을 저장한다.
기존 로그는 덮어쓰지 않는다. timing 스키마 6은 `homography_ms`, `zone_ms`, `site_ms`, `capture_to_decision_ms`를 기록한다.
추론 FPS는 추론 완료 프레임 기준이며 캡처·웹 FPS와 다르다. 정상 모드는 자원을 추가 수집하지 않고,
`--mode benchmark`에서만 기존 자원 모니터를 활성화한다.

```bash
~/venvs/sayfe_vision/bin/python -s -B -m unittest discover -s tests
node --test tests/test_admin.mjs tests/test_dashboard.mjs
```

## 외부 인터페이스와 제약

외부 통합 절차와 이벤트 계약은 [INTEGRATION.md](INTEGRATION.md)에 정리한다.
`GET /api/vision/events`는 최근 100개 latch/reset 이벤트를 실행 ID·sequence 커서로 제공한다.

Vision Heartbeat(`192.168.100.2:8766`)의 기존 `VISION_HEARTBEAT` JSON 줄에
`vision.final_risk`를 포함한다. 최종 위험 상태가 DANGER이면 `state`와 `event`가 모두
`DANGER`이며 `site_state`, `hazard_latched`, `episode_id`, `event_id`, `reasons`도 보낸다.
`event_id`는 SAFE→DANGER 때마다 새로 만들고 같은 DANGER 동안 유지한다. SAFE일 때는 `null`이다.
`episode_id`는 별도의 위험 LATCH ID로, RESET 전 SAFE→DANGER가 다시 일어나도 유지된다.
새 DANGER `event_id`가 확정되면 기존 TCP 송신 스레드를 깨워 같은 연결로 Heartbeat를 즉시 전송한다.
기존 1초 주기 전송도 계속하며, 즉시 전송과 주기 전송 모두 `seq`를 순서대로 증가시킨다.
같은 프로세스의 AudioDetection Explosion 시작 이벤트는 Vision 상태로 직접 전달된다.
같은 Heartbeat 연결의 `vision.audio_events`에는 A구역(CAM1·CAM2), B구역(CAM3)의 폭발음 감지 시작을
`A_EXPLOSION`, `B_EXPLOSION`으로 담는다. 각 항목은
`event_id`, `camera_id`, `zone`, `event`, `label`, `score`, `occurred_at`을 포함하고 60초 동안 반복 전송된다.
수신 서버는 `event_id`로 중복을 구별해야 한다. 기존 Heartbeat 수신기는 이 추가 필드를
받아 보관할 수 있지만, DANGER·Explosion을 별도 동작에 사용하려면 수신측 처리가 필요하다.

굴착기 ESP32 BLE 연결은 `config.json` 및 `config.yuyv.json`에서 활성화되어 있다.
음성 Jetson·Auracast 제어는 미연결이다. `restriction_required`는 비전의 제한 필요 상태이며
장치에 제한이 적용됐다는 뜻이 아니다. BLE 전송 완료도 장치 ACK·제어 적용 확인을 뜻하지 않는다.
프로세스 재시작 시 메모리 latch는 초기화된다.

### 굴착기 BLE

`main.py` 실행 시 별도 `ble_excavator.py` 작업자가 `ESP32C3_EXCAVATOR`를 검색하고 연결한다.
최종 `risk`가 DANGER가 되면 기존 ESP32 프로토콜인 `excavator_danger`를 UTF-8로 전송한다.
관리자 RESET은 현재 SITE가 SAFE이면 가능하다. BLE 연결이 있으면 UTF-8 `reset`을 한 번 전송한다.
같은 위험의 매 프레임 중복 전송은 생략하고, 연결이 끊겼다가 복구되면 현재 DANGER를 다시 전송한다.
전송 실패 시 DANGER는 재연결 후 재전송한다. BLE reset 전송 실패 시에도 SITE가 SAFE이면 Vision LATCH를 해제하고 미전송 상태를 표시한다.
새 DANGER가 생기면 대기 중인 RESET을 중단하고 위험 제한을 우선한다.
프로그램 종료 시 RESET을 보내지 않는다.

실행 가상환경에 `bleak`가 필요하다. 설치하지 않았다면 다음 명령으로 준비한다.

```bash
~/venvs/sayfe_vision/bin/python -m pip install bleak
bash run.sh --mode normal
```

`excavator_ble.enabled=false`로 통신을 끌 수 있다. 예제 설정은 기본 비활성이다.
펌웨어가 대문자 `DANGER`를 요구한다면 `danger_message`를 변경한다.
기본 characteristic UUID는 `7f4a1002-8c21-4b7d-9a31-123456789002`이다.
DANGER는 write-without-response, RESET은 GATT write-with-response를 사용한다.
`/api/status`의 `excavator_ble`에서 BLE 연결, `heartbeat_status`, `online`,
`last_heartbeat_at`, `heartbeat_age_sec`, `fault`, 전송 대기와 오류를 확인한다.
`ONLINE`은 동일 BleakClient에서 정확히 `ESP32C3_EXCAVATOR alive` Notification을 수신한 뒤에만 표시한다.
최초 3초 초과 미수신은 `TIMEOUT`, 수신 후 3초 중단은 `HEARTBEAT_LOST`, 링크 해제는
`DISCONNECTED`다. Heartbeat는 제어 명령 ACK가 아니다.
`events.jsonl`의 `excavator_ble_sent`는 GATT 쓰기 완료 기록이며 장치 적용 확인은 아니다.
`admin_reset_requested`, `admin_reset_validation`, `admin_reset_transmission`,
`admin_reset_ack`, `admin_reset_release_result`가 요청부터 결과까지 기록한다.
펌웨어 ACK 프로토콜과 실제 제한 해제 상태 피드백은 아직 없어 전체 해제 성공을 표시하지 않는다.
전송 대기는 프로세스 메모리에만 유지된다.
수동 점검 메뉴는 `python ble_excavator.py` 또는 `python excavator_ble_manual.py`로 실행할 수 있다.
Vision 직접 BLE, 수동 메뉴, 독립 브리지는 같은 장치 잠금을 사용하므로 동시에 연결하지 못한다.
독립 Heartbeat 모니터의 직접 실행은 비활성화되어 있다.

관리자 화면의 `/api/admin/events`는 `MANUAL_TEST`·`MOCK` 이벤트를 내부 수신함에 전달하고 기록한다.
Mock 전달은 장치 ACK·실제 제어·음성 출력을 의미하지 않으며 비전 판정에 영향을 주지 않는다.
번역·방송 영역은 외부 연결 대기 UI로 유지한다. 개발 서버는 관리자 인증 없이 사용하며 동일 Origin·JSON·revision 검사를 유지한다.

Person 미검출은 UNKNOWN이며 현장에 사람이 없다는 증명이 아니다. 가림·검출 누락·접지·Calibration 오차에 대한
실제 안전성, 검출 정확도와 위험판정 정확도는 별도 검증 대상이다.

## 저장소와 출처

모델·가상환경·로컬 설정·Calibration·실험 로그·백업·자격정보는 `.gitignore`에서 제외한다.
이미 추적된 파일은 ignore만으로 제거되지 않는다.
Ground 변환은 `model_test/ground_xy_test.py`의 검증된 기하 함수를 기반으로 한다.
Ultralytics·TensorRT·OpenCV 등 외부 의존성의 라이선스와 저작권 고지는 각 배포본을 따른다.
기존 엔진 및 체크포인트의 Ultralytics 라이선스 표기는 원본에 보존한다.
프로젝트 자체의 배포 라이선스는 아직 지정되지 않았다.
