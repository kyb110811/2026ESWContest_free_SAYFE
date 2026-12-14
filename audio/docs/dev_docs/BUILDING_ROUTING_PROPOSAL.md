# 건물별 자동 방송 라우팅 — 조사 결과와 최소 수정안 (승인 대기)

작성일 2026-11-05 · 상태: **조사만 수행, 라우팅 코드·nRF·방송 모드 파일은 변경하지 않음**

## 목표 구성
- 104동(중국인만) → 중국어 수신기에만 중국어 경고
- 208동(중국인+베트남인) → 중국어·베트남어 경고, 104동에는 들리지 않을 것
- 수동 모드 전환 없이 시작 때부터 고정

## 코드로 확인한 현재 동작
| 항목 | 근거 | 결과 |
|---|---|---|
| 이벤트의 위치 정보 | Vision 굴착기: `zone_of_cameras` CAM1·CAM2→A, CAM3→B / 폭발: 이벤트명·zone·camera / **가스: zone 없음**(`gas_status_fast_path.py`는 `trigger_fast_path`에 zone을 넘기지 않음) | 건물 정보는 어디에도 없고 A/B만 존재. 가스는 위치 불명 |
| zone이 방송 경로에 쓰이는 조건 | `vision_risk_fast_path.py:276`, `vision_danger_event_fast_path.py:228`, `audio_event_fast_path.py:306` | **mode=SITE_AB로 저장된 경우에만** zone 전달. 현재 `auracast_mode.json`=`three_channel` → zone 미전달 → 모든 이벤트가 KO+ZH+VI 전체 송출 |
| SITE_AB 동작 | `fast_path.py::_trigger_site_fast_path_core`, `broadcast_mode.site_route` | **전역 단일 언어 1개**를 SITE A→BIG0, SITE B→BIG1 로 송출. 구역마다 다른 언어(A=중국어, B=중국어+베트남어)는 불가 |
| 출력 구조 | `auracast_output.py` | nRF5340 USB 스테레오 1줄: LEFT=FOREIGN_A=BIG0, RIGHT=FOREIGN_B=BIG1, 각 BIG은 BIS 1개(모노). 한국어는 별도 BTD700 |
| 슬롯 언어 | `foreign_slots.py` | `require_default`: A=ZH / B=VI 만 허용 |
| BIG 개수 | `broadcast_mode.BIG_INDEXES=(0,1)`, 명령 `nac num_bises 1 0 0 / 1 1 0` | **BIG 2개 고정**. 3개 이상은 펌웨어·USB 채널 수 변경 필요(미검증, 변경 금지 대상) |

## 결론
**현재 코드와 하드웨어로는 "104동=중국어, 208동=중국어+베트남어" 자동 분배가 불가능합니다.**
- 모드 파일이 three_channel이면 모든 건물이 3언어를 동시에 듣습니다.
- SITE_AB여도 두 건물에 같은 단일 언어만 나갑니다.
- 가스 이벤트는 어떤 모드에서도 건물을 구분하지 못합니다.
- 필요한 스트림은 3개(104 중국어 / 208 중국어 / 208 베트남어)인데 BIG은 2개입니다.
  중국어 스트림 하나를 공유하면 두 건물이 서로의 중국어 경고를 듣습니다.

## 최소 수정안 (BIG 2개 유지, 펌웨어 변경 없음)
**BIG0 = 104동(중국어 전용), BIG1 = 208동(중국어 → 베트남어 순차 방송)**

1. `broadcast_mode.py`: 모드 `building`(BIG 이름 예: `104 CHINESE`, `208 ZH+VI`) 추가. 기존 두 모드·인터록·nRF 잠금은 그대로.
2. `fast_path.py`: zone A → FOREIGN_A 슬롯에 중국어 WAV만, zone B → FOREIGN_B 슬롯에 중국어 WAV 후 베트남어 WAV를 순서대로 enqueue. 한국어(BTD700)는 요청하지 않음. 기존 3언어/SITE_AB 경로는 `building` 모드가 아닐 때 바이트 단위로 동일하게 유지.
3. 세 이벤트 브리지(굴착기·폭발·가스): `building` 모드에서도 zone을 전달. 가스는 센서 설치 구역을 `site_locations.json`의 `event_sites.GAS`(A/B)로 지정.
4. 한계(수용 필요): 208동 근로자는 한 BIG을 듣기 때문에 **중국어 근로자도 베트남어 방송을, 베트남어 근로자도 중국어 방송을 순차로 듣습니다.** 언어별 완전 분리는 BIG 3개가 필요해 이 수정안으로는 불가.
5. 적용 시 필요한 하드웨어 작업(승인 필요): `auracast_mode.json` 저장 + nRF 방송 이름 재설정(약 13초), 수신기에서 BIG 선택 확인.

## 검증 계획 (적용 전/후)
- 단위: zone별 enqueue 대상 슬롯·순서·KO 미요청, 기존 모드 회귀(`test_explosion_zone_routing`, `test_fast_path_*`, `test_broadcast_mode`).
- 하드웨어(승인 후): 104동 이벤트 시 BIG1 무음 / 208동 이벤트 시 BIG0 무음을 수신기 2대로 실청 확인, 선점·복귀·nRF 잠금 동작 확인.

## 지금 UI가 하는 일
UI는 위 계획을 `site_locations.json`의 "송출 계획"으로 표시하고, 실제 큐 등록 결과(`ko_requested`, `zh_chunks`, `vi_chunks`)와 비교해
**일치하지 않으면 "건물별 라우팅 미적용" 경고**를 메인 카드에 띄웁니다. 라우팅 자체는 바꾸지 않습니다.
