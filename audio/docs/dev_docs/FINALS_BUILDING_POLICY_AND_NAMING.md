# 결선 building 모드 최종 정책 · 이벤트 근거 · 채널명 (2026-11-05 작성, 개발본)

## 1. 최종 배치 (이전 A=104동/B=208동 설정은 폐기)
| 구역 | 건물 | 출력 | 언어 | 수신기 표시명 |
|---|---|---|---|---|
| A | 208동 (굴착기) | BTD700 (기존 Controller의 PCM 큐) | 중국어 | `208 CHINA` (장치 측 설정, 코드로 설정 불가) |
| B | 104동 (Gas ESP32) | nRF BIG 0 (LEFT, FOREIGN_A) | 중국어 | `104 CHINA` |
| B | 104동 | nRF BIG 1 (RIGHT, FOREIGN_B) | 베트남어 | `104 VIETNAM` |

## 2. 위험 종류별 정책 (`src/safety/fast_path.py`)
| 이벤트 | 범위 | 비고 |
|---|---|---|
| `WORKER_IN_EQUIPMENT_ZONE` (굴착기) | zone A → BTD700만 / zone B → BIG0+BIG1만 / A·B 동시 → 각각 독립 | 구역 불명·모순이면 방송 없음 + `zone_error`로 FAILED 기록 |
| `EXPLOSION_SUSPECTED` | **Global**: BTD700+BIG0+BIG1 | Vision이 zone A/B를 줘도, zone이 없어도 동일 |
| `GAS_DANGER` | **Global**: BTD700+BIG0+BIG1 | zone=B·zone 없음 모두 동일 |
| `FALL_HAZARD_ZONE_ENTRY`, `SITE_SIREN_DETECTED` | 지시 없음 → 보수적으로 zone 이벤트로 유지 | 확인 필요 |

* 분류는 코드가 가진 정확한 이벤트명(`GLOBAL_EMERGENCY_EVENTS`)만 사용한다. 폭발음은 감지 브리지가 Vision의 `event` 필드(`A_EXPLOSION`/`B_EXPLOSION`)만 보고 `EXPLOSION_SUSPECTED`로 변환한다(`label` 무시, 알 수 없는 이름·`C_EXPLOSION`·소문자는 거부, 하트비트 신선도·boot_id·event_id 검증은 기존 그대로).
* 중복 제거 키 = (이벤트, 범위(A/B/ALL), 출력). 폭발음이 A·B에서 반복 와도 한 번만, 폭발음·가스·굴착기는 서로 중복 처리되지 않는다.
* 부분 실패: 성공한 출력은 `ALREADY_DELIVERED`로 유지, 실패한 출력만 재시도. 재시도 횟수·시간 제한은 기존 호출부(폭발 3회, 굴착기 danger 5회, Vision risk `RETRY_WINDOW_SEC`)가 담당.
* 우선순위/큐 정책(명시): ① Global 긴급은 시작 시점에 nRF의 **일반(Safe Path) PCM을 선점**하고 BTD700은 긴급 deque가 일반 큐보다 먼저 소비된다. ② 이미 큐에 있는 **긴급 경고는 절대 삭제하지 않는다**: 굴착기 B 방송 중 가스가 오거나, 폭발음+가스가 동시이면 나중 것이 앞선 것 **뒤에 FIFO**로 붙는다(최대 지연 ≈ 앞선 경고 길이, 약 5~7초). 긴급 간 선점(삭제)은 구현하지 않았다. ③ 긴급 중 `emergency_active("foreign")`이 참이라 Worker가 일반 중국어·베트남어를 폐기하고, 종료(예상 종료+0.5초) 후 Safe Path가 재개된다.
* nRF `stop/clear/start`는 위험 이벤트에서 호출하지 않는다(PCM enqueue만).

## 3. Vision/Gas 실제 이벤트 근거 (`~/output/final_ui/events.jsonl` 1638행, 읽기 전용)
| 항목 | 확인된 내용 |
|---|---|
| 폭발음 | `vision_event` = `A_EXPLOSION`/`B_EXPLOSION`, 필드 `zone`, `camera_id`, `score`, `event_id`, `occurred_at`. 관측 조합: A+CAM1, A+CAM2, B+CAM3 |
| 굴착기 | 출처 `Vision HTTP /api/status` (risk=DANGER, intrusion_detected=True). 관측: zone A + CAM1 / CAM2 / `CAM1,CAM2`(합성). **zone B·CAM3 굴착기 이벤트는 로그에 한 건도 없음** |
| Vision TCP `final_risk` | `{state,site_state,episode_id,event,event_id,zone,hazard_latched}`; 로그에 DANGER 실례 없음(현재 SAFE만) |
| 가스 | `GAS_DANGER`, **zone 필드 없음**(ESP32 BLE `STATUS=...,MQ=...`), 출처 `가스 센서(ESP32 BLE)`. 마지막 상태 파일은 `DISCONNECTED/NOT_FOUND` |
| 카메라→구역 | 폭발음 기록으로 CAM1·CAM2→A, CAM3→B는 **관측됨**. 굴착기 CAM3→B, A/B 동시 위험 형식(`CAM1,CAM3` 등)은 **미관측**. `audio_event_fast_path.py` 주석에는 "CAM2가 zone B로 올 수 있다"는 상충 언급이 있어, 코드는 명시된 `zone`을 우선하고 카메라 목록은 엄격 검증만 한다(알 수 없는 카메라가 하나라도 있으면 어느 구역에도 배정 안 함). **현장 리허설 때 Vision 담당과 CAM2/CAM3 매핑 확인 필요.** |
| 시작 환경 | `start_sayfe.env`: `SAYFE_VISION_HTTP_ENABLED=0`, `SAYFE_VISION_RISK_FASTPATH=1`, `SAYFE_VISION_DANGER_EVENT_FASTPATH` 미설정 → 결선 때 굴착기 이벤트 경로가 실제로 어느 브리지인지 시험 A에서 확인해야 한다 |

잘못된 설명 정리: `site_locations.json`(A=104동/B=208동, GAS 미지정) → A=208동/B=104동/GAS=B로 수정. `fast_path_journal.py`에는 건물명이 없고 `ZONE_OF_CAMERA`만 있다(그대로). UI 문구와 `ui_preview.py` 표기도 수정.

## 4. 채널명 설정 가능성
| 질문 | 답 | 근거 |
|---|---|---|
| BIG 0/1에 서로 다른 이름 | 가능(코드 준비 완료) | `nac broadcast_name/adv_name/program_info <name> <big>`을 BIG별로 설정하는 기존 `configuration_commands`; site_ab 모드가 이미 BIG별 다른 이름을 사용. 이번에 `building` → `104 CHINA`/`104 VIETNAM` (`BUILDING_BIG_NAMES`) |
| 수신기 표시에 영향 | Broadcast Name이 Auracast 표준 표시명. Advertising name·Program Info도 일부 수신기/앱이 표시 → 세 값을 모두 동일하게 설정(기존 로직) | 수신기별 실제 표시는 **미검증(시험 G)** |
| 길이 | 21자 한도(코드), 새 이름 9·11자 | `NAME_WIDTH` |
| BTD700 `208 CHINA` | **코드로 불가**. 프로젝트는 BTD700을 ALSA USB 오디오 장치로 재생만 하며 이름 설정 경로가 없음. 장치 자체(제조사 앱/버튼)에서 설정해야 하나 방법·지원 여부 미확인. **구현 완료로 보고하지 않음**. (2026-11-05 15:20 갱신: BTD700 USB 3542:3001 / card 1 B700 재인식됨; 방송명 적용은 여전히 미확인) | 읽기 전용 점검 |
| 앱에서만 바꾼 경우 | 장치 이름은 바뀌지 않을 가능성이 큼(미검증). 수신기에는 장치에 저장된 이름이 표시됨 | 미검증 |
| 구형 이름 캐시 | 가능성 높음: 수신기/폰이 Broadcast ID·주소별로 이름을 캐시할 수 있다. 대응: 수신기에서 해당 브로드캐스트 삭제·재스캔, 필요 시 Bluetooth 껐다 켬. 같은 Broadcast ID에 이름만 바꾸면 캐시가 더 남기 쉬움 | 미검증 |
| 적용 방법 | mode API(`POST /api/auracast/mode {"mode":"building"}`) = `nac stop → clear → 재설정 → start`(약 13초). **승인 전 미실행** | |
