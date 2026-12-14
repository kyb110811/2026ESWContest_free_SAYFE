# Watchdog 정상 복구 UI 개발 계획

작성일: 2026-11-06 KST  
진행 상태: **기능 구현·격리 자동 검증 완료 후, 사용자의 추가 요청으로 새 시연 작업공간에 실행 전환했다. 최초 UI 검증은 [VALIDATION_REPORT.md](VALIDATION_REPORT.md), 최신 실행·현장 결과는 [DEMO_TRANSITION_REPORT.md](DEMO_TRANSITION_REPORT.md)를 기준으로 한다.**

## 1. 목표와 완료 기준

Vision을 포함한 감시 대상이 장애 이후 실제 정상 상태로 돌아오면, 다음 유효 상태 갱신에서 UI의 현재 건강 표시도 정상으로 복귀한다. 카드·상단 표시·감시 문제 목록·Watchdog 요약에 같은 판단을 사용한다.

정상 복구에는 새롭고 유효한 관측 자료가 필요하다. 오래된 NORMAL 파일, 연결 성공만 한 BLE, 이전 USB 검출 기록으로 정상이라고 표시하지 않는다. 장애·복구 이력은 보존하고, 현재 건강 상태의 경고색을 영구 유지시키는 근거로 사용하지 않는다.

장치별 정상 표시의 범위는 실제 관측 능력에 맞춘다. Audio는 실행·대기 상태, nRF와 BTD700은 USB·ALSA 인식 상태까지이며, 수신기 청취나 Broadcast Advertising 정상까지 확대하지 않는다.

## 2. 보존과 개발 사본 — 완료

| 항목 | 위치·결과 |
|---|---|
| 보존 원본 | `/home/user/SAYFE_ZONE_ROUTING_DEV_20261105` |
| 새 개발 루트 | `/home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106` |
| 복사된 소스 | 새 개발 루트의 `source/` |
| 복사 확인 | 파일 2,085개, 디렉터리 324개, 심볼릭 링크 2개 |
| 원본 보존 확인 | 복사 전후 내용·경로 유형·권한·수정 시각 차이 0건 |
| 사본 일치 확인 | 파일 SHA-256 및 링크 대상 등을 비교한 차이 0건 |
| 기준선 | `evidence/source_baseline_manifest.json` |
| 복사 검증 결과 | `evidence/copy_verification.json` |

전체 트리를 복사했으며 원본의 과거 스냅샷·테스트 자료도 포함한다. 운영 의존성 링크는 링크 그대로 보존했으며 대상 파일을 복사하거나 수정하지 않았다.

- `source/venv_gpu` → `/home/user/construction_safety/venv_gpu`
- `source/models/nllb_tokenizer` → `/home/user/construction_safety/models/nllb_tokenizer`

기능 개발·검증 결과는 새 개발 루트에만 기록한다. 원본과 `/home/user/output_finals_20261106` 운영 상태 파일은 수정하지 않는다.

## 3. 확인된 원인과 관련 문제

1. **Vision의 현재 상태와 복구 확인 플래그가 섞여 있다.** `source/src/ui/broadcast_view.py`의 `vision_device()`는 `NORMAL + online=true`여도 `manual_reset_required` 또는 `recovery_pending`이 true이면 경고를 반환한다. `detection_problems()`도 이 카드 라벨을 사용하므로 복구된 Vision을 계속 문제 대상으로 취급한다.
2. **수신기는 이미 정상 복구를 판정한다.** `source/src/watchdog/vision_heartbeat.py`는 정상 하트비트에서 건강 상태를 NORMAL로 돌리지만, 과거 장애·재시작 플래그는 유지하고 다음 수신기 실행에서도 복원한다. 정상 표시를 위해 이 원본 플래그를 강제로 지울 필요가 없다.
3. **Gas·Control에는 기본 복구 흐름이 있다.** Gas는 새 유효 Notify를 받으면 NORMAL로 복귀한다. 구성된 Control은 최신 상태가 ONLINE이면 정상으로 표시한다. 이 경로는 기존 판정을 유지하면서 UI 전반의 일관성을 확인한다.
4. **nRF 상태 목록에 과거 감지값이 남는다.** `safety_web_final.py`의 `nodes`는 과거 `_health_last_seen['nrf_usb_audio']`가 있으면 계속 USB AUDIO라고 표시할 수 있다. 현재 검출값을 사용하는 카드·채널과 불일치한다.
5. **브라우저 조회 실패 처리가 불완전하다.** `refreshState()`에 요청 제한시간이 없고 `markUnavailable()`은 상단 표시만 바꾼다. API가 멈췄을 때 오래된 정상 카드가 남을 수 있다.

03:59 진단에서 실제 Vision·Watchdog는 NORMAL이었고 두 카메라 관측·추론도 정상인 반면, UI는 `연결 확인 필요 — 통신 복구됨 · 관리자 수동 확인 필요`를 표시했다. 이 사례를 대표 회귀 시나리오로 사용한다.

## 4. 대상별 판정과 복구 정책

| 대상 | 장애·불확실 상태의 근거 | UI 정상 복귀 조건 | 표시의 범위 |
|---|---|---|---|
| Vision | 하트비트 중단, camera/inference false, 수신기 오류, 게시 중단 | 새 유효 하트비트, 신선한 상태 게시, 필수 카메라·추론 정상 | 카드·상단 표시 `정상`; 이전 복구 플래그가 현재 건강 판정을 막지 않음 |
| ESP32 Gas BLE | DISCONNECTED, RX_TIMEOUT, ERROR, 수신 프로세스 종료, 상태 게시 중단 | 새 유효 Notify + 연결 상태 + 게시 신선도 + 수신 프로세스 생존 | 통신 건강 정상. 가스 위험 값은 별도로 유지 |
| Control 상태 | 구성된 생산자의 상태 게시 TIMEOUT/비정상 | 최신 유효 상태와 ONLINE 확인 | 상태 수신 정상. 장치 ACK·굴착기 재가동 확인을 뜻하지 않음 |
| Audio / UI | 현재 관측 가능한 Controller 종료·UI 통신 실패 | Controller 실행 확인·UI 응답 복구 | 기존 `방송 대기/송출 중` 상태를 정확히 표시. Worker·PCM 독립 감시는 추가 범위 |
| nRF USB 오디오 | 현재 USB·ALSA 미검출 | 현재 USB·ALSA 재검출 | 카드·nodes·채널을 같은 현재 검출값으로 갱신 |
| BTD700 USB 오디오 | 현재 USB·ALSA 미검출 | 현재 USB·ALSA 재검출 | 채널의 USB 인식 상태 복구 |
| 브라우저 ↔ UI API | 시간 초과, 비정상 HTTP 응답, 잘못된 상태 본문 | 새 유효 상태 응답 | 건강 카드·상단 표시를 함께 복구 |

미구성 Control, 첫 하트비트/Notify 대기, 파일 누락·손상은 정상으로 승격하지 않는다. 집계 Watchdog에는 기존 감시 범위와 실제 구성 여부를 명시한다. Audio·수신기까지 모두 보장하는 시스템 전체 정상 상태로 표현하지 않는다.

정상 복귀는 **수신기가 확인한 첫 유효 정상 상태를 다음 UI 갱신에 반영**하는 정책으로 한다. 별도의 N회 연속 정상 조건이나 추가 복구 대기시간을 기본으로 도입하지 않는다. 일부 필수 구성요소가 계속 비정상이면 장애 표시를 유지한다.

## 5. 구현 설계

### 5.1 현재 건강 상태의 공통 판정

작은 순수 판정 함수들을 `source/src/ui/device_health.py`에 모으는 방안을 우선 적용한다. 새 감시 서비스나 장치 접근 루프를 만들지 않고 기존 수신 자료와 현재 프로세스·USB 관측을 입력받는다.

- 입력: 상태값, 유효성, 게시 시각/경과시간, 수신 경과시간, 현재 연결·장치 검출 결과.
- 출력: 현재 건강 상태, 정상 여부, 현재 원인, 관측 범위. 이력은 별도 속성으로 다룬다.
- `devices`, `nodes`, `detection_problems()`가 이 판단을 공유한다. 전체 Watchdog는 기존 포함 대상의 동일한 판단을 집계한다.
- Vision의 `camera_ok`·`inference_ok=false`를 UI에서 정상으로 덮어쓰지 않는다. 구형 데이터 호환 경로는 명시적으로 다루고, 필수 근거가 없는 자료를 새 정상 증거로 취급하지 않는다.
- Gas의 예전 `last_error`는 최신 유효 정상 수신 이후 현재 장애 원인으로 재사용하지 않는다.

### 5.2 Vision 복구 표시

`source/src/ui/broadcast_view.py`에서 현재 건강 정상일 때 카드와 상단 표시를 `정상 / Heartbeat 수신 중`으로 되돌린다. `manual_reset_required`·`recovery_pending`만으로 현재 건강 경고를 만들지 않는다.

기존 JSON/API의 복구 플래그는 호환성과 이력 보존을 위해 유지한다. 필요 시 진단 상세에서 `이전 장애·재시작 이력 있음`으로 설명한다. `vision.link_detail`과 `nodes[].detail`도 현재 건강 설명과 이력 설명을 구분해, 정상 카드 옆에 현재 장애처럼 보이는 문구가 남지 않게 한다. 원본 수신 파일을 위조하거나 수동으로 덮어쓰지 않는다.

현재 1차 구현에서는 `vision_heartbeat.py`의 수신·타임아웃·복구 플래그 유지 계약을 변경하지 않는다. 과거 플래그가 다른 판단 경로에 사용되는지 다시 확인한 후 UI 표시 변경만으로 요구사항을 만족시킨다.

### 5.3 신선도와 현재 관측

- Vision 수신 경과는 음성 측 `heartbeat_age_sec`, 게시 신선도는 음성 측 `published_at`을 기준으로 판단한다. Vision의 `sent_at`과 카메라·추론 경과값의 출처를 혼동하지 않는다.
- 저장된 상태를 다시 읽을 때 이미 경과한 게시 시간을 고려해, 오래된 파일의 작은 `heartbeat_age_sec`가 계속 정상으로 보이지 않게 한다.
- 잘못된 시각, 허용 범위를 벗어난 미래 시각, 손상 JSON은 상태 확인 불가로 처리한다. mtime만 바뀐 예전 NORMAL 자료가 새 복구 증거가 되지 않게 한다.
- 기존 heartbeat/Notify 제한시간은 기본적으로 유지한다. 게시 신선도와 수신 경과시간의 의미를 테스트에서 분리한다.
- nRF와 BTD700의 현재 USB 검출값을 요청당 한 번 구하고 카드·상태 목록·채널에서 재사용한다. `_health_last_seen`은 이력 표시로만 사용한다.

### 5.4 브라우저 상태 조회

`source/src/ui/safety_web_final.py`의 `refreshState()`에 요청 제한시간, `response.ok` 및 최소 응답 구조 확인을 추가한다. 초기 제한시간 후보는 5초이며 검증 시 응답 지연과 함께 평가한다.

동시 요청 중복을 제한하고, 늦게 도착한 이전 응답이 새 상태를 덮어쓰지 못하게 한다. 시간 초과·오류 시 건강 카드와 상단 표시를 함께 `상태 확인 불가`로 바꾸고, 다음 유효 응답에 즉시 실제 상태를 반영한다. 브라우저의 조회 실패가 방송·RESET·장비 제어 명령을 실행해서는 안 된다.

### 5.5 위험·제어 상태와의 관계

건강 상태 복구는 다음 값을 해제하는 근거가 되지 않는다.

- Vision `hazard_latched`, 위험 이벤트·episode, 장비 제어 제한
- Gas의 DANGER 값 및 위험 경고
- `control_reenable_allowed=False`, `control_command=None`

관리자 RESET은 기존 `VISION_LATCH_ONLY`, `watchdog_reset=False` 계약을 유지한다. 이 기능에서 RESET API를 호출하지 않는다. 통신 건강 NORMAL과 실제 위험 LATCH/DANGER가 동시에 존재하는 화면도 검증한다.

카메라 USB 재연결 후 자동 재열기, 프로세스 자동 재시작, nRF 방송 재시작, 독립 Worker heartbeat 추가는 이 UI 복구 기능에 포함하지 않는다. 실제 입력 복구는 기존 장치·수신기의 정상화 결과로 확인한다.

## 6. 구현 순서와 산출물

| 단계 | 작업 | 완료 증거 |
|---|---|---|
| 0 — 완료 | 원본 기준선 기록, 전체 사본 생성, 해시 비교 | `evidence/`의 두 JSON |
| 1 — 완료 | 새 사본 전용 격리 실행기와 사본 운영 지침 준비 | 소스·증거 읽기 전용, scratch만 쓰기 허용, 외부 장치·네트워크 차단 확인 |
| 2 — 완료 | 현재 건강 판정과 Vision UI 복구 구현 | 오래된 복구 플래그가 있어도 신선한 NORMAL은 정상 카드로 표시 |
| 3 — 완료 | Gas·Control 회귀 확인, nRF 현재 검출 일관성 수정, Audio/BTD 표시 범위 정리 | 대상별 장애→정상 전이에서 카드·상태 목록·집계 일치 |
| 4 — 완료 | 브라우저 시간 초과·오류·재연결 표시 구현 | 정지한 응답에서 오래된 정상 표시 제거, 유효 응답 후 복구 |
| 5 — 자동 검증 완료 | 격리 API와 실제 JavaScript/DOM 대역 검증 | 242개 테스트와 12개 JS 시나리오 통과. 실제 브라우저 화면·장치 검증은 제외 |
| 6 — 완료 | 변경 diff·검증 결과·적용 및 원복 절차 정리 | 검토 가능한 개발 후보. 실제 운영 전환은 별도 단계 |

주요 변경 후보는 `src/ui/broadcast_view.py`, `src/ui/safety_web_final.py`, 신규 건강 판정 모듈, 관련 UI 테스트다. 수신기·방송·제어 코드는 우선 기존 계약을 유지하고 검증 대상으로 사용한다.

## 7. 사본 실행 격리

새 개발 루트 아래 `source/`, `scratch/output/`, `scratch/cache/`, `evidence/` 구조를 사용한다. `runtime_paths.py`의 WORKSPACE_ROOT가 소스의 부모를 사용하므로, 이번 `새 루트/source` 구조는 원본·운영 출력과 쓰기 경계를 분리한다.

다음 항목을 **구현·테스트 실행 전에** 처리한다.

1. 복사된 `source/AGENTS.md`의 옛 경로와 격리 실행기 지침을 새 사본 기준으로 갱신한다. 원본 AGENTS는 보존한다.
2. 기존 `/home/user/SAYFE_DEV_20261101/RUN_ISOLATED.sh`는 옛 프로젝트 경로가 고정돼 있어 그대로 사용하지 않는다. 새 전용 실행기는 새 source와 evidence를 읽기 전용으로 마운트하고 scratch만 쓰기 허용한다. 격리 실패 시 호스트에서 직접 실행하지 않는다.
3. 기존 `start_sayfe.sh`, `run_ui_final.sh`, `run_ui_finals.sh`를 개발 검증용으로 실행하지 않는다. `start_sayfe.env`는 hardware=1 기본값을 포함하며 운영 의존성·포트를 참조한다.
4. 전용 실행 환경은 hardware/Gas/Vision heartbeat/Vision HTTP/Fast Path를 명시적으로 끄고, 운영의 15000·8766 포트와 실제 BLE·USB·시리얼에 접근하지 않는다. 미리보기·소켓 테스트는 격리 네트워크 내부에서 수행한다.
5. 운영 venv·모델 링크 대상은 수정하거나 설치 대상으로 사용하지 않는다. 테스트는 모델·장치 없이 실행 가능한 의존성과 모의 입력으로 구성한다.

## 8. 검증 계획

단순 함수 출력뿐 아니라 **모의 입력 → 상태 구성 → `/api/state` → UI 카드·상단 표시** 전이를 검증한다. 임시 파일·가짜 시계·모의 PID/USB 검출을 사용하고 운영 상태 파일에 시험 데이터를 쓰지 않는다.

| 시나리오 | 기대 결과 |
|---|---|
| Vision COMM_LOST → 새 정상 heartbeat | 현재 건강 표시 자동 정상 복귀 |
| CAMERA/INFERENCE/복합 DEVICE_FAULT → 모두 정상 | 오류가 남는 동안 장애 유지, 완전 정상 확인 후 복귀 |
| Vision 새 boot_id, 이전 복구 플래그 true | 유효 정상 데이터 후 정상 표시, 기존 플래그와 이력 보존 |
| 중복/역행 seq, 손상·누락·오래된 NORMAL 파일 | 새 복구 증거로 인정하지 않음 |
| 수신기/게시자 종료, 잘못된 시각 | 게시 신선도 제한 초과 후 다음 관측에서 비정상 판정. PID 생존 확인 대상은 다음 생존 확인에서 종료 감지. 잘못된 시각은 정상 근거로 사용하지 않음 |
| Gas 연결만 성공, Notify 없음 | 정상 복귀 금지 |
| Gas DISCONNECTED/RX_TIMEOUT/ERROR → 새 유효 Notify | 게시 신선도·프로세스 조건을 만족하면 정상 복귀 |
| Control TIMEOUT → 최신 ONLINE, 미구성 Control | 구성된 대상만 정상 복귀; 미구성은 상태 확인 불가 |
| nRF/BTD USB 존재 → 제거 → 재검출 | 현재 인식 상태 반영, 과거 검출값 고착 금지 |
| Controller 종료 → 실행 | 관측 가능한 실행·대기 상태 복귀; 실제 오디오 전달 성공으로 확대하지 않음 |
| API 시간 초과/HTTP 오류/잘못된 JSON → 유효 응답 | 카드·상단 표시 함께 확인 불가 → 실제 상태 복귀 |
| 응답 지연·역순·반복 polling | 오래된 응답 덮어쓰기 및 중복 조회 누적 방지 |
| 건강 NORMAL + 위험 LATCH 또는 Gas DANGER | 건강 정상과 위험 경고·제어 제한을 동시에 보존 |
| UI/수신기 재시작 후 오래된 이력 로드 | 이력만으로 영구 경고 금지, 첫 정상 자료 전에는 정상 금지 |

기존 테스트에서 새 요구와 충돌하는 UI 기대값은 갱신한다.

- `tests/test_broadcast_view.py`: `test_vision_recovery_pending_is_not_plain_normal`
- `tests/test_ui_candidate_banner.py`: `test_vision_card_still_explains_the_recovery_wait`

복구 플래그 보존·장비 재가동 금지·관리자 RESET 범위를 검사하는 `test_vision_heartbeat*`, `test_vision_reset.py`, 읽기 전용 preflight 코드는 유지한다. `test_gas_watchdog*`, `test_vision_watchdog_ui.py`, `test_broadcast_view.py`, UI 계약 및 개발 경로 테스트를 변경 영향에 맞게 실행한다. 실행 결과와 범위는 검증 보고서를 기준으로 한다.

## 9. 적용과 원복

검증 완료 후 새 사본의 변경 내용과 실행 설정을 검토 가능한 형태로 제시한다. 운영 전환은 실행 중 방송·감시 상태와 전환 시간을 확인한 별도 실행 단계다. 이번 구현·검증은 운영 프로세스를 교체하지 않는다.

전환 시 코드 경로, 출력·캐시 경로, 포트, 기존 설정을 기록한다. 원복은 보존 원본과 기존 운영 설정으로 돌아가는 절차로 준비하며, 원복 과정에서 위험 래치·방송 모드·장치 설정을 초기화하지 않는다. 기존 운영 JSON을 새 기능 확인을 위해 직접 편집하지 않는다.

최종 산출물은 새 사본의 변경 코드, 검증 결과, UI 전이 시나리오, 적용·원복 절차다. 구현 상세·증거는 **[검증 보고서](VALIDATION_REPORT.md)**에 정리한다. 실제 브라우저 화면 및 하드웨어 현장 검증은 격리 자동 검증과 구분한다.
