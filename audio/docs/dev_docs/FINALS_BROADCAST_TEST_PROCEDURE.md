# 결선 building 모드 실방송 시험 절차 (준비 문서 · 아직 실행하지 않음)

**전제(차단 사항, 시험 전 해결 필요)**
1. **(2026-11-05 15:20 갱신: BTD700 재인식됨 — USB 3542:3001, card 1 B700. 아래는 이전 기록)** **BTD700이 지금 커널에 없다.** `lsusb`·`aplay -l`·`/proc/asound/cards` 어디에도 BTD700(`CARD=B700`)이 없고, 보이는 USB 오디오는 nRF5340(card 2)과 입력 전용 Generalplus 마이크(card 0)뿐이다. 케이블/전원/페어링 확인 후 `bash scripts/building_preflight_readonly.sh`가 PASS여야 시험 A·C·D·E·F를 할 수 있다.
2. **(갱신: `run_ui_finals.sh`는 `~/output_finals_20261106`을 쓰고 nRF를 재설정하지 않음. 최신 절차는 FINALS_RUNBOOK_20261106.md)** **실행 출력 경로가 운영과 겹친다(run_ui_final.sh 한정).** 개발본 `run_ui_final.sh`는 `SAYFE_OUTPUT_ROOT=$PROJECT/../output`(= `~/output`, 운영 `auracast_mode.json`·`nrf_state.json`·이벤트 로그가 있는 곳)을 쓴다. 실방송 시험 전에 별도 경로(예: `~/SAYFE_ZONE_ROUTING_DEV_20261105/output_live`)를 지정하고, 복구 문서 3절을 먼저 읽을 것. 또한 이 스크립트는 시작 때 `setup_auracast_zh_vi.py`로 nRF를 재설정한다.
3. **시험용 이벤트 주입기는 아직 만들지 않았다.** 위험 이벤트는 Vision Jetson(TCP 하트비트 `192.168.100.1→:8766`)·Gas ESP32(BLE)에서만 들어오며, 이 저장소 밖이다. 아래 4절의 방식 중 하나를 승인받아야 한다. 실제 굴착기 정지/ESP32 릴레이·팬·경광등은 Vision/ESP32 쪽 로직이므로, **음성 Jetson으로 직접 보내는 시험 이벤트는 그 물리 제어에 닿지 않는다**(Fast Path는 오디오만 만든다). 실제 Vision에서 위험을 만들면 물리 제어도 동작하므로 금지.
4. **승인 필요 작업(미실행):** building 모드 적용(`POST /api/auracast/mode` = nac stop/clear/start), 개발 UI 기동, BTD700 이름 변경, 수신기 청취.

## 1. 계층별 판정 (Mock 성공 ≠ 방송 성공)
| 계층 | 증거 위치 | 의미 |
|---|---|---|
| L1 이벤트 수신 | `events.jsonl` `DETECTED`(kind, zone, camera_id) | 이벤트 도착 |
| L2 라우팅 | `QUEUED.outputs` / `output_targets`, 콘솔 `[FAST PATH BUILDING]` | 어느 출력에 보냈나 |
| L3 PCM/IPC 큐 | `outputs`=`IPC_ACCEPTED`/`PCM_QUEUED`, `fast_path_timing.jsonl` `BTD700_IPC_RECEIVED`·`BTD700_QUEUE_ACCEPTED` | 큐 등록 |
| L4 ALSA write | `BTD700_PCM_WRITE`(BTD700), `FOREIGN_FIRST_WRITE`(nRF), `OUTPUT_DRAINED` | 장치에 쓴 시각(수신기 재생 아님) |
| L5 BIG Streaming | `nac show`의 `Streaming: true`(승인된 상태 확인) · UI `nrf_state` | 송신기가 방송 중 |
| L6 실제 청취 | **사람이 수신기로 확인** | 이것이 있어야 PASS |

**PASS = L1~L6 모두 충족. L1~L5만 되면 "큐/송신 PASS, 청취 미확인".**

## 2. 시험 항목
| 시험 | 입력(승인된 시험 이벤트) | 기대 | 청취 기준 |
|---|---|---|---|
| A 208동 굴착기 | 굴착기 이벤트 zone=A (CAM1) | `output_targets=[BTD700]`, BIG에 PCM 0 | `208 CHINA` 수신기에서 중국어 굴착기 경고, `104 CHINA`·`104 VIETNAM`은 무음 |
| B 104동 굴착기 | 굴착기 zone=B (CAM3 — **미관측 매핑, 이때 확인**) | `[BIG0,BIG1]`, BTD700 IPC 0 | `104 CHINA` 중국어, `104 VIETNAM` 베트남어, `208 CHINA` 무음 |
| C 폭발음 | `A_EXPLOSION`(zone A), `B_EXPLOSION`(zone B), zone 없는 것 각각 1회 | 3출력 모두, 총 방송 1회씩 | 세 수신기 모두 해당 언어 폭발 경고 |
| D 가스 | `GAS_DANGER` (zone 없음) | 3출력 모두 | 세 수신기 모두 가스 경고 |
| E A/B 동시 굴착기 | A·B 동시 | BTD700 + BIG0 + BIG1 각각 1건, 상호 중복제거 없음 | 세 수신기 모두 |
| F 일반방송 중 긴급 | 관리자 PTT/Safe Path 재생 중 폭발음 또는 가스 | 일반 PCM 폐기, 3출력 긴급 재생, 종료 후 오래된 PCM 미재생 | 긴급 문장 뒤에 이전 일반 문장 조각이 들리지 않음. 이후 새 PTT는 정상 |
| G 방송명 | 수신기 목록 | `208 CHINA`, `104 CHINA`, `104 VIETNAM` | 구형 `CHINESE`/`VIETNAMESE`가 남으면 캐시 삭제 후 재스캔 |

각 시험 후 `OUTPUT_DRAINED`와 `emergency_active()` 종료(예상 종료 +0.5초) 확인 → 다음 시험. 시험 간 간격은 최소 30초(중복 제거 창).

## 3. 사전 점검(읽기 전용, 지금 실행 가능)
`bash scripts/building_preflight_readonly.sh` — nRF/BTD700 카드, 직렬 노드, PCM 소유 여부, 운영 프로세스, 저장된 모드를 출력한다. 장치를 열지 않는다.

## 4. 시험 이벤트 경로 후보 (승인 필요)
a) Vision 팀의 시험 이벤트 기능(시험 표식이 있는 `event_id`, 물리 제어 비연동)을 사용.
b) 음성 Jetson 쪽 시험 전용 주입(예: 워커 안에서만 동작하는 가드된 훅, `SAYFE_TEST_INJECT=1` 및 시험 WAV 전용)을 별도 승인 후 구현.
c) 가스는 ESP32에 실제 신호를 주지 말고 b)의 훅으로만.
금지: 실제 위험 상황 유발, 운영 이벤트 로그에 시험 표식 없이 기록.

## 5. 중단 기준
임의 출력에서 예상 밖 방송이 나오면(예: 시험 A에서 BIG가 울림) 즉시 중단하고 복구 문서의 3채널 복귀를 수행한다.
