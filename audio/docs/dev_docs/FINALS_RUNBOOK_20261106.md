# SAYFE 결선 런북 (2026-11-05 작성 · 개발본 · 아직 장치/방송 실행 없음)

표기: **[승인 필요]** = 장치·방송·프로세스에 영향. 승인 전에는 실행하지 않는다. 시험 PASS는 "실제 수신기 청취"가 있어야만 쓴다.

## 1. 2026-11-05 15:20~15:35 읽기 전용 점검 결과
| 항목 | 결과 |
|---|---|
| SAYFE 프로세스 / 포트 15000 | 없음 / 비어 있음 |
| BTD700 | USB `3542:3001`, ALSA card 1 `B700`, `plughw:CARD=B700,DEV=0`. `/proc/asound/card1/stream0`: Playback `Stop`, S16_LE 2ch 48 kHz 지원, PCM `closed`(점유 프로세스 없음). 장치를 열지 않았으므로 "PCM 스트림 실제 생성"은 **미확인** |
| nRF5340 | USB `1915:530a`, card 2, PCM `closed`. 직렬 `/dev/serial/by-id/usb-SEGGER_J-Link_000000000000-if00`(현재 ttyACM0). 읽기 전용 `nac show` 응답: **BIG 설정 없음**(재부팅 후 빈 상태). 따라서 지금 nRF는 어떤 이름으로도 방송하지 않는다 |
| 오디오 서버 | `pulseaudio`(PID 1864)가 controlC 장치만 열고 있음(PCM 아님) |
| Vision | 핑 OK(192.168.100.1). **HTTP 5010 연결 거부** → 위험 상태를 지금 읽을 수 없음. 15:13의 `risk=DANGER`가 실제였는지 과거였는지 확인 불가(§2). 8766은 Vision→이쪽 접속이라 이쪽이 안 떠 있으면 거부가 정상 |
| 결선 출력 `~/output_finals_20261106` | 아직 없음 (런처가 만들 것) |
| 보존본 `SAYFE_3CH_BASELINE_PRESERVED_20261105` | manifests 4종 sha256 전부 OK (source 19, evidence 7, pre_20261104 2, 운영 핵심 6) |
| 운영본 `SAYFE_TEAM_COPY_20261103` | 오디오 핵심 파일 해시 일치. 단 UI 관련 9개 파일(`src/ui/*`, 일부 tests/docs)이 11/5 10:16~12:33에 수정되어 있음(이번 세션 이전 작업, 이번에 손대지 않음). 필요하면 3채널 복구는 이 운영본 UI를 쓰므로 이 사실을 인지할 것 |

> **15:40~15:50 갱신: §1·§2의 'Vision 5010 거부'는 해소됨. 최신 Vision/Voice 상태는 §9 참조.**

## 2. Vision DANGER 점검 (읽기 전용, 15:20 시점 기록)
1. 현재 상태: 조회 불가(5010 거부). 마지막 보고 15:13 `risk=DANGER`. **강제로 NORMAL로 바꾸거나 우회하지 않았다.**
2. UI 시작 직후 자동 긴급방송 가능성 — 코드 근거(`vision_risk_fast_path.py` `process()`): 브리지는 `armed=False`로 시작하고 `risk=SAFE & intrusion=False`가 `rearm_sec` 이상 연속된 뒤에야 armed. 시작 시점에 DANGER이면 `danger_ignored`(테스트 `test_vision_risk_fast_path.py:101`). → **시작만으로는 방송되지 않는다.** 단, ① Vision이 SAFE→DANGER로 전이하면 정상적으로 방송된다. ② 이 브리지는 GPU Worker 안에서 돌므로 UI만 켜고 "방송 시작"을 누르지 않으면 Fast Path 자체가 꺼져 있다.
3. 굴착기 이벤트 실제 경로: Vision `GET http://192.168.100.1:5010/api/status` 폴링(`SAYFE_VISION_RISK_FASTPATH=1`). 5010이 닫혀 있으면 **내일 굴착기 Fast Path는 동작하지 않는다**(UI엔 "Vision 데이터 사용 불가"). 폭발음은 Bluetooth RFCOMM(`audio_event_fast_path`), 가스는 UI의 `gas_status.json`. `SAYFE_VISION_DANGER_EVENT_FASTPATH`는 꺼짐.
4. **Vision 담당자 확인 목록**: ① 5010 API가 왜 내려가 있는가/내일 켜지는가 ② 15:13 DANGER가 실제 침입이었나, 어느 카메라(CAM1/2/3)·어느 구역이었나 ③ `camera_states`/`cameras[].risk` 필드가 DANGER 카메라를 주는가 ④ CAM1·CAM2→A(208동), CAM3→B(104동) 맞는가(굴착기 B/CAM3와 A·B 동시 형식은 로그에 한 번도 없음; `audio_event_fast_path.py` 주석엔 CAM2가 B일 수 있다는 상충 언급) ⑤ 시험용 이벤트 모드(물리 제어 비연동, 시험 표식) 존재 여부 ⑥ 하트비트가 `192.168.100.2:8766`으로 오는가.
5. 안전한 실행 조치: Vision 상태가 SAFE로 확인될 때까지 "방송 시작"을 누르지 않거나, 수신기 음량 0 / 방송 장치 분리 상태에서 시작한다.

## 3. 방송명 — 코드 설정 vs 장치 설정 vs 수신기 표시
| 채널 | 이름을 바꾸는 곳 | 이번 개발본 | 검증 방법 |
|---|---|---|---|
| nRF BIG 0 `104 CHINA` / BIG 1 `104 VIETNAM` | nRF 셸 명령(코드가 실행) | `BUILDING_BIG_NAMES`, 모드 API `building` | ① `nac show`의 `Broadcast name/Advertising name/Program info` ② **수신기 스캔 화면(최종 판정)** |
| BTD700 `208 CHINA` | **Jetson 코드로 설정 불가**(ALSA 재생만 함). 장치 쪽(제조사 앱/버튼) | UI는 "설정값 · 수신기 표시명 미검증"만 표시 | 수신기/폰의 Auracast 스캔에서 `208 CHINA` 확인. USB 이름 `BTD 700`은 Auracast 이름과 별개이므로 lsusb/aplay로는 확인 불가 |
UI에 이름이 보이는 것은 설정값일 뿐 방송명 적용 증거가 아니다. BTD700은 USB PCM이 열려 오디오가 흐를 때만 방송을 시작하는 기종일 수 있다(미확인) → 시험 G는 BTD700 PCM 재생 중에 한다. 수신기 캐시: 목록에서 해당 방송 삭제/Bluetooth 껐다 켜기 후 재스캔.

### nRF 이름 적용 (**[승인 필요]**, 아직 실행 안 함)
- 명령: UI 시작·"방송 시작" 후 `curl -X POST localhost:15000/api/auracast/mode -H 'Content-Type: application/json' -d '{"mode":"building"}'` (UI 시작과 별개 작업)
- 내부 순서(`broadcast_mode.transmitter_commands`): `nac stop` → `nac clear` → `nac preset 48_4_2 0/1` → `nac num_bises 1 0 0 / 1 1 0` → `nac program_info "104 CHINA" 0 0`, `"104 VIETNAM" 1 0` → `nac adv_name … 0/1` → `nac broadcast_name "104 CHINA…(21자 패딩)" 0`, `"104 VIETNAM…" 1` → `nac start` → `nac show`로 BIG 0/1 `Streaming: true`·이름 검증. 약 13초. 성공 후에만 `auracast_mode.json={"mode":"building","language":"ko"}` 저장.
- 영향: 두 BIG이 약 13초 끊긴다(현재는 BIG이 비어 있어 끊길 방송 없음 — 오히려 이 단계가 **nRF 방송을 처음 켜는 단계**). Fast Path 진행 중이면 409로 거절. Broadcast ID가 바뀌는지는 미확인 → 수신기 재검색 필요. Controller/Worker는 재시작되지 않음.
- 현재 설정 보존: `nac show`=BIG 없음, `auracast_mode.json`(운영 `~/output`)=`three_channel/ko`, 결선 출력엔 파일 없음(=기본 three_channel).
- 실패 시: 모드 파일은 저장되지 않음(nRF가 반쯤 설정됐을 수 있음) → 같은 API 재시도, 안 되면 §7 복구.

## 4. 결선 실행 순서 (각 단계 **[승인 필요]**)
0. 사전(읽기 전용, 지금 가능): `SAYFE_FINALS_DRYRUN=1 SAYFE_DEV_ENABLE_HARDWARE=1 SAYFE_FINALS_CONFIRM=YES ./run_ui_finals.sh` — 의존성·포트·경로·nRF 포트를 출력하고 아무것도 시작하지 않음(확인 완료, rc=0). `bash scripts/building_preflight_readonly.sh`.
1. Vision 담당과 §2 확인. 수신기 음량/장치 상태 결정.
2. UI 시작: `SAYFE_DEV_ENABLE_HARDWARE=1 SAYFE_FINALS_CONFIRM=YES ./run_ui_finals.sh` — Flask UI(0.0.0.0:15000), Vision 하트비트 수신기(8766), **Gas ESP32 BLE UI 서비스(ESP32C3_MQ에 BLE 접속해 `gas_status.json` 기록 — 읽기 전용 모니터링이지만 ESP32와 실제로 연결됨; 운영 UI나 다른 BLE 클라이언트가 같은 ESP32를 잡고 있으면 충돌)** 만 시작. Controller/GPU Worker는 **시작하지 않음**(UI "방송 시작"에서). nRF 재설정 없음. 출력 `~/output_finals_20261106`(UI·Controller·Worker·Fast Path 모두 `SAYFE_OUTPUT_ROOT`를 상속, 하드코딩 경로 없음 → 같은 `auracast_mode.json` 참조).
3. "방송 시작"(모델 로드, BTD700 열기, Fast Path 브리지 기동).
4. 모드 적용(§3). 5. `nac show`·수신기 스캔으로 이름 확인(시험 G).
6. 시험 A→F. 시험 사이 최소 30초.
- 중복 실행 방지: 포트 15000 점유 시 런처 중단. 운영 `start_sayfe.sh`는 `run_ui_final.sh`(운영 출력, nRF 재설정)를 쓰므로 **같은 시간에 실행 금지**; nRF 직렬 잠금은 결선 출력 폴더에 별도 생성되므로 두 스택 간 잠금이 공유되지 않음 → 반드시 한 번에 한 스택만.
- 런처 수정(이번 작업): 개발본에 모델/Piper/CTranslate2가 없어 기존 `run_ui_finals.sh`는 exit 69로 실패했음 → `start_sayfe.env`(운영본 읽기 전용 참조 기본값)를 게이트 통과 뒤 로드, nRF by-id 포트 고정, `SAYFE_FINALS_DRYRUN=1` 추가.

## 5. 실방송 시험 (PASS 기준)
계층: ① 이벤트 수신(`DETECTED`) ② 구역 판정(`zone`/`scope`) ③ Fast Path 라우팅(`outputs`/`output_targets`) ④ PCM/IPC 큐(`PCM_QUEUED`/`IPC_ACCEPTED`) ⑤ ALSA write(`BTD700_PCM_WRITE`/`FOREIGN_FIRST_WRITE`) ⑥ BIG Streaming(`nac show Streaming: true`) ⑦ **수신기 청취(사람)** ⑧ 비대상 출력 무음. ①~⑥은 UI 출력 경로 패널·`events.jsonl`·`fast_path_timing.jsonl`로 확인. ⑦⑧ 없이는 "큐/송신 OK, 청취 미확인".
| 시험 | 입력 | 기대 | PASS(청취) |
|---|---|---|---|
| 모든 구역 | 폭발음·굴착기·가스 자동 이벤트 및 관리자 마이크 | BTD700+BIG0+BIG1 | BTD700/BIG0 중국어, BIG1 베트남어 |
| C | `A_EXPLOSION`, `B_EXPLOSION` 각각 | 3출력 전체(zone 무관), UI "전체 긴급" | 3채널 모두, 반복 시 1회만 |
| D | `GAS_DANGER` | 3출력 전체 | 3채널 모두 |
| E | A+B 동시 굴착기 | 3출력 독립 | 3채널 각각 |
| F | PTT/일반방송 중 긴급 | 일반 PCM 폐기, 긴급 재생, 종료 후 Safe Path 복귀, 옛 조각 없음 | 긴급 뒤에 이전 문장 조각 없음, 새 PTT 정상 |
| G | 수신기 목록 | `208 CHINA`/`104 CHINA`/`104 VIETNAM` | 구형 `CHINESE`/`VIETNAMESE` 없음(캐시 삭제 후) |
- **시험 이벤트 주입 경로는 아직 없다(결정 필요).** 모든 Fast Path 브리지가 GPU Worker 안에 있고 입력은 외부(Vision HTTP/RFCOMM, `gas_status.json`)다. `gas_status.json`을 위조하면 가짜 센서값이 되므로 하지 않는다. 선택지: (a) Vision 팀 시험 이벤트(물리 제어 비연동 확인 필수) (b) 승인 후 Worker 내부 가드 훅(`SAYFE_TEST_INJECT=1`, 시험 WAV 전용, ESP32 쓰기 없음) 구현 (c) 실제 가스 시험은 ESP32 릴레이·팬·경광등이 **실제로 동작**하므로 현장 승인 필요.
- 시험 이벤트는 오디오 Fast Path만 만들며 굴착기 제한 제어/ESP32 릴레이/팬/경광등은 Vision·ESP32 쪽 로직이라 Jetson 음성 쪽 주입은 전파되지 않는다. Vision 쪽에서 위험을 만들면 전파되므로 금지.

## 6. Global Emergency 우선순위 분석 (코드 변경 없음)
- 일반방송 중 폭발/가스: nRF는 시작 시 일반 PCM 선점(`playback.preempt()`), BTD700은 긴급 deque 우선, `emergency_active("foreign")` 동안 Worker가 일반 중/베 폐기, 종료+0.5초 후 Safe Path 재개.
- 굴착기 경고 재생/대기 중 폭발·가스: **삭제하지 않고 뒤에 FIFO**. 최대 추가 지연 = 앞선 경고 길이(실측 WAV: 폭발 zh 6.13 s, vi 5.88 s, ko 8.29 s; 사이렌 6.4~7.2 s) + 0.5 s ≈ **6~7 s**(BTD700 ko 경로 8.8 s). 폭발+가스 동시: 둘 다 전달, 나중 것이 앞의 것 뒤. 필수 경고 누락 없음, 단 최대 약 7초 지연 가능.
- 긴급 간 선점(앞선 경고 중단)은 구현하지 않았다: 재생 중 PCM 삭제는 경고 문장 중간 절단 위험이 있고 기존 테스트(`test_gas_during_b_excavator_never_deletes_the_running_warning`)가 삭제 금지를 고정. **결정 요청**: 7초 지연이 시연에 문제면 "대기 중인(아직 시작 안 한) 굴착기 경고만 건너뛰고 Global을 앞에 삽입"하는 최소 변경을 별도 승인 후 진행.

## 7. 기존 3채널 복구
1. 결선 UI: 정지 후 `kill -INT <PID>`(강제 종료 금지), `/proc/asound/card{1,2}/pcm0p/sub0/status`가 `closed`인지 확인.
2. nRF를 3채널로: 먼저 운영 UI를 `~/SAYFE_TEAM_COPY_20261103/start_sayfe.sh`로 시작하면 `setup_auracast_zh_vi.py`가 `CHINESE`/`VIETNAMESE`(프리셋 48_4_2)로 재설정. 또는 결선 UI가 떠 있을 때 `curl … -d '{"mode":"three_channel","language":"ko"}'`.
3. `nac show`로 BIG0/1 `Streaming: true`, 이름 `CHINESE`/`VIETNAMESE` 확인. 수신기 캐시 삭제 후 재스캔.
4. BTD700 이름을 바꿨다면 시험 전 이름으로 복원(원래 이름 기록 필요 — **현재 BTD700 Auracast 이름은 확인된 바 없음**, 변경 전에 사용자가 기록해 둘 것).
5. `~/output`(운영 출력)은 결선 런처가 건드리지 않음. 보존본 무결성: `cd ~/SAYFE_3CH_BASELINE_PRESERVED_20261105 && sha256sum -c manifests/*.txt`.

## 8. 검증 도구
`scripts/ui_js_check/` — `scen.py`(실제 `describe_group` 출력 생성) + `render.js`(gjs 스텁 DOM에서 실제 UI JS의 `renderMain/renderOutputs` 실행) + `syn.js`(JS 문법). 실제 브라우저 레이아웃/시각 확인은 대체하지 못한다.

## 9. D-1 Vision ↔ Voice 통합 점검 (2026-11-05 15:40~15:50, 읽기 전용)
### 연결 구조 (코드+실측)
| 경로 | 방향/포트 | 내용 | 현재(실측) |
|---|---|---|---|
| Vision HTTP | Voice → Vision `GET :5010/api/status` | 굴착기 `risk`/`intrusion_detected`/`camera_states` → `vision_risk_fast_path`(Worker) | **응답함** (Vision은 15:30:44에 시작된 run `20261105T153044…`, v0.3.1) |
| Heartbeat | Vision → Voice TCP `192.168.100.2:8766`, 1 Hz | 건강 상태, `final_risk`(표시용), **`audio_events`(폭발음 A_/B_EXPLOSION)** → `vision_heartbeat`(UI) → `audio_event_fast_path`(Worker) | 임시 수동 리스너로 확인: **Vision이 0.7초 만에 접속, seq 755, 1 Hz**. `audio_events: []` (폭발 없음) |
| 폭발음 감지기 | Vision `:5011` "SAYFE Audio Detection" | CAM1 마이크 폭발 점수 0.001, `danger:false` | 정상 감시 중 |
| Bluetooth RFCOMM | Vision → Voice ch.1 | 레거시 굴착기 이벤트 `WORKER_NEAR_MOVING_EXCAVATOR`(+zone) → `bluetooth_event_listener` (SAYFE_BT_ENABLED=1) | 어댑터 hci0 UP. 이번 시연의 주 경로는 아님 |
| Gas | Gas ESP32 BLE → Voice UI | `ESP32C3_MQ` → `gas_status.json` → `gas_status_fast_path` | **광고 중(MAC AA:BB:CC:DD:EE:02, RSSI -39)**, 현재 아무도 접속 안 함. 저장된 운영 gas_status는 11/4 22:53(DISCONNECTED) |
### Vision 현재 상태 (실제 값)
- 카메라 **2대만** 관측(CAM1, CAM2), `zones = {CAM1:A, CAM2:A, CAM3:B, excavator:A}`. **CAM3 없음 → Vision이 B(104동) 굴착기 위험을 만들 수 없다.** B 구역 방송은 Vision 굴착기 이벤트로는 시연 불가(폭발음·가스 Global로만 104동 방송).
- `risk=DANGER`, `intrusion=true`, `hazard_latched=true`, 위험 카메라 CAM1·CAM2(`PERSON_IN_EXCAVATOR_BOX`), `danger_streak` CAM2 8832·CAM1 387프레임 → **장면에 사람(또는 사람처럼 보이는 것)이 굴착기 박스 안에 계속 있다**. `reset_allowed=false (SITE_DANGER)`. 강제 변경/우회하지 않음.
- 굴착기 제어 ESP32(Vision의 BLE): `DISCONNECTED`, `fault=true`, "지정된 굴착기 ESP32 MAC/이름을 찾을 수 없습니다", `control_status=ERROR`. Voice에서 본 BLE 목록(9초)에도 굴착기 ESP32로 식별되는 이름 없음(익명 주소 다수). **Vision 담당자 조치 사항이며 Voice에서 고칠 수 없다.**
- SSH: Vision은 비밀번호/키 필요(`Permission denied (publickey,password)`) → 프로세스 목록·기동 명령은 조사하지 못함. 5010이 15:20엔 닫혀 있다가 15:30:44에 Vision이 (재)시작되며 열린 것으로 보임(원인은 Vision 측 기록 없음). 포트 신규 개설/프로그램 중복 실행 안 함.
### 위험 이벤트 종류별 처리 (코드 근거)
1. 상태 폴링(0.25 s)과 2. Heartbeat 수신은 **방송을 만들지 않는다**(표시·Watchdog 전용).
3. 새 굴착기 위험 = 브리지가 **SAFE 기준선(2 s)을 본 뒤 SAFE→DANGER 전이**일 때만 1회 발사, 위험 지속 중 10 s마다 반복 경고(`repeat`), 구역은 `danger_cameras`→`zone_of_cameras`.
4. 폭발음 = heartbeat `audio_events`의 `(boot_id,event_id)` 1회, `occurred_at`이 같은 heartbeat `sent_at`보다 10 s 이상 오래되면 폐기, 본 이벤트 ID는 `audio_event_seen.json`에 저장되어 Worker 재시작 때 재방송 안 함.
5. 위험 해제 = SAFE+무침입이 되면 브리지가 다시 armed(2 s), 반복 중단.
6. 반복/캐시 = 5 s 넘는 데이터 공백이면 disarm(재접속 후 SAFE 기준선 필요 → **연결 재개 직후 남아 있는 DANGER는 새 위험으로 재방송되지 않음**), COMM_LOST(3.5 s)/ERROR/STOPPED 상태의 heartbeat 이벤트는 발사 안 함.
### 시연 직결 문제
- **현재 Vision이 DANGER+래치 상태라서, 이대로 Worker를 시작하면 브리지는 disarmed 상태로 시작하고 Vision이 SAFE로 돌아올 때까지 A 굴착기 방송은 발사되지 않는다.** 시연 전에 현장(굴착기 박스 안의 사람/물체)을 치우고 Vision 관리자 RESET으로 래치를 해제해야 한다(Vision 담당자). 그 뒤 2초 SAFE → armed → 다음 DANGER에서 방송.
- 굴착기 제한 제어용 ESP32가 Vision에서 미연결이므로 실제 제어 연동 시연은 불가.

## 11. 정정 (16:10) — 역할 분리 확정: 굴착기 제어/RESET은 Vision 전용
**Voice는 굴착기 제한·RESET·ESP32 제어를 하지 않는다.** 아래 10절 중 RESET/PIN/굴착기 제한 표시(10.3~10.6, 10.2의 1단계 재시작 안내, 10.4의 신규 UI·런처 변경)는 **폐기**한다. 개발본에서 되돌린 것: `vision_bridge.py`(운영 소스와 바이트 동일로 복원), `tests/test_vision_bridge.py`(복원), `safety_web_final.py`의 굴착기 제어 한 줄/함수, `run_ui_finals.sh`의 PIN 필수·`ALLOW_NO_RESET`·HTTP 기본값 변경. 런처는 이제 `SAYFE_VISION_RESET_PIN`을 항상 비워 **RESET이 구조적으로 불가능**(기존 오래된 UI 경로 `/api/vision/admin/reset`은 운영 소스에 원래 있던 것이라 삭제하지 않았고, PIN 없음→503, 자동 호출하는 코드 없음, 버튼 클릭 시에만 JS가 호출). `SAYFE_VISION_HTTP_ENABLED` 기본은 원래대로 0(환경변수로 1 가능, 읽기 전용 GET). 현재 실행 중인 UI도 같은 상태(HTTP 0, PIN 없음)라 **재시작 불필요**. 
nRF 방송 켜기 = §10.2 3~5단계(모드 API)만 필요. 

## 10. (일부 폐기 — 위 11절 참조) 긴급 점검 (15:50~16:00): Auracast 채널 미표시 · 굴착기 RESET

### 10.1 Auracast가 수신기에 안 보이는 원인 (실측)
| 질문 | 결과 | 근거 |
|---|---|---|
| nRF BIG 0/1 존재? | **없음.** `nac show`에 BIG 0건 (15:52 재확인) | 읽기 전용 `nac show` |
| nRF Streaming? | 해당 없음(BIG 자체가 없음) → **nRF는 아무 방송도 송신하지 않음** | 〃 |
| 이름이 장치에 적용됨? | 아니오. 결선 런처는 의도적으로 nRF를 설정하지 않음(`building` 적용은 별도 단계). 현재 `auracast_mode.json`은 결선 출력에 아직 없음 → UI는 기본 `three_channel`(CHINESE/VIETNAMESE)로 *표시*하지만 nRF에는 적용돼 있지 않음 | 파일/`/api/state` |
| Controller 없이 채널 검색 가능? | nRF는 `nac start`만으로 BIG을 송신(코드가 `nac show Streaming: true`로 검증). Controller는 nRF 설정을 하지 않고 PCM만 공급 | `broadcast_mode.py`, `ui_mic_controller.py`(nRF 코드 없음) |
| BTD700 송신 중? | **Jetson에서 관측 불가.** 16:00 현재 Controller가 BTD700 PCM을 열어 재생 중(`state: RUNNING`). 동글의 Auracast 송신 on/off·실제 방송명은 USB 오디오로 보이지 않음(USB 이름 `BTD 700`은 방송명과 별개). 동글에 HID 인터페이스 3개가 있으나 제조사 프로토콜 미확인이라 열지 않음 | `/proc/asound`, lsusb |
| nRF PCM | `closed`(재생 큐가 아직 안 열림) | `/proc/asound/card2` |
**결론:** 104 CHINA / 104 VIETNAM이 안 보이는 것은 **송신기 쪽 원인(BIG 미생성)이 확정**이며 수신기 캐시 문제가 아니다. `208 CHINA`는 동글 쪽 설정(Auracast 모드 ON, 이름)을 동글/제조사 앱에서 확인해야 하고, 수신기로만 판정 가능. 캐시는 BIG 생성 *후*에만 의미가 있다(삭제·재스캔).

### 10.2 이름을 수신기에 띄우는 순서 (각 단계 [승인 필요])
현재 **UI·Controller·GPU Worker가 이미 실행 중**(사용자가 15:53 시작, 구 설정: `Vision HTTP disabled`, RESET 비활성). 순서:
1. (선택·권장) 새 설정(RESET PIN, Vision HTTP)을 쓰려면 재시작: UI에서 "정지" → `kill -INT <UI PID>`(강제 종료 금지) → `/proc/asound/card{1,2}/pcm0p/sub0/status`가 `closed` 확인 →
   `SAYFE_VISION_RESET_PIN='<6자 이상, 운영자 지정>' SAYFE_DEV_ENABLE_HARDWARE=1 SAYFE_FINALS_CONFIRM=YES ./run_ui_finals.sh` (PIN 없으면 런처가 거부; RESET 없이 시작하려면 `SAYFE_FINALS_ALLOW_NO_RESET=1`).
2. UI 접속 확인 → "방송 시작"(Controller/Worker).
3. **모드 적용** `curl -X POST localhost:15000/api/auracast/mode -H 'Content-Type: application/json' -d '{"mode":"building"}'`
   실행 명령(순서): `nac stop` → `nac clear` → `nac preset 48_4_2 0`/`1` → `nac num_bises 1 0 0`/`1 1 0` → `nac program_info "104 CHINA" 0 0`, `"104 VIETNAM" 1 0` → `nac adv_name "104 CHINA" 0`, `"104 VIETNAM" 1` → `nac broadcast_name "104 CHINA…" 0`, `"104 VIETNAM…" 1`(21자 패딩) → `nac start` → `nac show` 검증. 현재 BIG이 없어 끊길 방송은 없음. 약 13초. 오디오 연결은 기존 그대로 BIG0=LEFT(FOREIGN_A, 중국어), BIG1=RIGHT(FOREIGN_B, 베트남어). Fast Path 진행 중이면 409.
4. 확인: `nac show`(읽기 전용)에서 BIG 0/1 `Streaming: true`, 이름 `104 CHINA`/`104 VIETNAM` → 수신기에서 Auracast 검색(캐시 삭제 후) → 이름 표시(시험 G) → 중/베 청취(시험 B).
5. 실패 시 복구: 같은 API 재시도 → 안 되면 `-d '{"mode":"three_channel","language":"ko"}'`(CHINESE/VIETNAMESE로 복원) → `nac show` 확인. (nRF 설정은 휘발성: 전원 재투입 시 다시 BIG 없음 상태가 되므로 재부팅 후엔 반드시 모드 API를 다시 적용.)
검증한 순서(런처→UI 확인→모드 적용→방송 시작→nRF 확인→수신기 검색→청취)는 코드상 안전: 모드 API는 Controller를 건드리지 않고, Fast Path는 이벤트마다 `auracast_mode.json`을 읽으므로 **모드 적용을 방송/시험 이벤트보다 먼저** 해야 한다(미적용이면 기본 3채널 라우팅으로 동작).

### 10.3 굴착기 DANGER → 제한 → RESET 체인 (코드 근거: Vision `state.py`/`web_app.py`, 펌웨어 `sketch_aug19a.ino`, Voice `vision_reset.py`)
1. Vision이 DANGER 판정 → `hazard_latched`(에피소드 ID) → Vision의 `excavator_ble`가 ESP32C3 `ESP32C3_EXCAVATOR`에 `excavator_danger` 쓰기 → 펌웨어가 GPIO2~5를 HIGH(릴레이로 조작 제한).
2. **제한 유지**: 펌웨어는 타임아웃·워치독이 없고 BLE가 끊겨도 GPIO 상태 유지. 단 **전원 재투입/리셋 시 GPIO는 LOW로 초기화(제한 소실)**. 장치 ACK 프로토콜이 없어 Vision은 `ack_verified=false`, `control_applied=UNVERIFIED`로만 보고 → *제한이 실제 적용됐는지 소프트웨어로 증명 불가, 릴레이/굴착기에서 직접 확인해야 함*.
3. **자동 해제 없음**: 위험이 사라져도 래치 유지(`risk`는 래치 포함, `site_state`가 현재). 해제는 관리자 RESET 뿐. Voice 쪽 Watchdog는 `control_reenable_allowed=false`를 항상 유지하고 어떤 코드도 `manual_reset_required`를 지우지 않는다(표시 전용, 재가동 권한 없음).
4. **RESET 진입점(이미 구현)**: Vision `POST :5010/api/admin/reset {episode_id, confirm_all_workers_safe:true}`, Voice UI 프록시 `POST /api/vision/admin/reset`(같은 Origin 필수, PIN ≥6자, 작업자 이탈 체크, Vision에서 최신 `site_state=SAFE`·양쪽 카메라 `observation_valid`·`reset_allowed=true`·에피소드 일치를 재확인). Vision은 RESET 시: 현재 `release_check` 통과 필요 → BLE 연결돼 있으면 ESP32에 `reset` 쓰기 후 래치 해제(`VISION_RELEASED_CONTROL_UNVERIFIED`), **BLE 미연결이면 ESP32에 아무것도 보내지 않고 Vision 래치만 해제(`VISION_RELEASED_NO_BLE`)**. 새 DANGER가 RESET 대기 중 오면 중단·제한 유지(`RESTRICTION_RETAINED`).
5. `reset_allowed`가 true가 되는 조건: Voice는 `site_state=SAFE`+양 카메라 유효 관측을 요구(그 이상의 유지 시간 등 세부는 Vision `risk.release_check`에 있고 그 소스는 이 장비에 없어 **미확인**). 현재 `SITE_DANGER`로 false.
6. 재위험: RESET 뒤 새 DANGER → Vision이 다시 `excavator_danger` 전송, Voice 브리지는 SAFE 기준선 2초 후 armed → 새 전이에서 재방송.
### 10.4 Voice UI 상태 (실제 코드 사용, 신규 버튼 없음)
- 기존 RESET 패널 유지(래치 시 표시, 체크박스+PIN+버튼, 서버 재확인, 성공/실패 문구). **발견한 결함 2건 수정**: ① 결선 런처가 `SAYFE_VISION_HTTP_ENABLED=0`이라 패널 자체가 안 뜸 → 결선 기본 1(읽기 전용 상태 폴링+카메라 릴레이; 이벤트 송신/제어 없음). ② PIN 미설정 시 시연 중에야 알게 됨 → 런처가 PIN 없으면 시작 거부(`SAYFE_FINALS_ALLOW_NO_RESET=1`로 명시 해제).
- 추가(읽기 전용): 패널에 "굴착기 ESP32 연결/미연결(사유) · Vision: 조작 제한 필요 · 장치 적용 미검증(펌웨어 ACK 없음) · 최근 RESET 결과 · 미연결 상태의 RESET은 Vision 래치만 해제" 한 줄 (`vision_bridge._summarize_control`, Vision이 주지 않은 값은 '미확인'). 테스트 3개 추가.
- **현재 실행 중인 UI는 구 코드**(재시작 전까지 위 수정 미반영).
### 10.5 현재 실제 상태
- 굴착기 ESP32: Vision이 "MAC/이름을 찾을 수 없음", Voice 스캔에도 `ESP32C3_EXCAVATOR` 광고 없음 → **꺼져 있거나 다른 BLE 클라이언트가 점유 중**. 이 상태에선 DANGER가 와도 제한 명령이 전달되지 않는다(`control_status=ERROR`).
- Vision: DANGER+래치, `reset_allowed=false`. Gas BLE: UI가 접속해 `RECEIVING`. 하트비트 NORMAL.
- 왜 UI 시작 때 이미 DANGER면 방송이 무시되나: 브리지는 `risk=SAFE`(래치 해제 포함) 기준선 뒤에 armed → **시연에서는 먼저 RESET으로 SAFE를 만든 뒤** 새 위험을 만들어야 방송된다.
### 10.6 시험 절차 (통제된 모형, 실제 위험 임의 생성 금지) — A~H
A 채널 3개 표시: §10.2 4단계. B 언어: 104 CHINA=중국어, 104 VIETNAM=베트남어, 208 CHINA=중국어.
C 제한: 모형 굴착기 위험 시 Vision 로그 `excavator_ble` 상태·**릴레이 출력/모형 굴착기 정지를 사람이 직접 확인**(ACK 없음). D 자동 해제 없음: 모형을 치운 뒤에도 `hazard_latched`·제한 유지, UI 패널 계속 표시. E RESET: SAFE+양 카메라 유효 → UI에서 체크+PIN+RESET → 결과 문구와 `admin_reset_status` 확인, 릴레이 해제 직접 확인. F 재위험: RESET 뒤 다시 위험 → 제한 재적용·방송 재발생. G 제한 중 방송: 래치 중에도 새 에피소드/반복 경고가 `events.jsonl`에 기록되고 해당 출력으로 재생. H 폭발음/가스 Global: 3채널 청취.
모형 위험 생성 방법(CAM1/CAM2 구역 A의 굴착기 박스에 모형 사람)은 Vision 담당과 합의 필요. 가스/폭발음 주입 경로 결정 사항은 §5 참조.

## 12. 모드 단일화 (16:30~16:50): building이 유일한 모드
**요청**: 3채널·SITE A/B 모드와 모드 전환을 없애고, 시작부터 building(A=208동, B=104동)만 사용.
### 변경 (개발본 소스만, 실행 중 프로세스는 재시작하지 않음 — 코드는 다음 시작부터 적용)
- `src/audio/broadcast_mode.py`: `THREE_CHANNEL`/`SITE_AB`/`SITE_SLOTS`/`site_route`/`explicit_three_channel` 삭제, `SUPPORTED_MODES={building}`, 기본값 building. `load_mode()`는 **항상 (building, True)**: 파일이 없거나 깨졌거나 옛 값(three_channel/site_ab)이어도 building. `POST /api/auracast/mode`는 building만 허용(`{}`도 building, 다른 값은 400). 이 API는 전환 버튼이 아니라 **nRF 재적용(전원 재투입 후 등)용**으로만 남김.
- `src/safety/fast_path.py`: 사이트 A/B 코어 `_trigger_site_fast_path_core`(86줄)와 분기 삭제, `trigger_fast_path`는 항상 building 코어. `resolve_routes`의 3채널 분기 삭제. 건물 코어에 `nrf_config_state`(nRF 설정이 ok가 아니면 결과·이력에 표시) 이식.
- `vision_risk_fast_path.py`, `vision_danger_event_fast_path.py`, `audio_event_fast_path.py`: SITE_AB/3채널 분기 삭제.
- `safety_web_final.py`: 모드별 안내문 분기 삭제(항상 building 문구). **UI에는 원래 모드 전환 버튼이 없었음**(API만 있었음) → 지울 버튼 없음.
- `fast_path_journal.py`: 이력 문구 "ALL구역" → "전체 현장"(폭발음/가스).
- 남은 사항: `_trigger_fast_path_core` 안의 구 3언어 본문은 도달 불가(죽은 코드)로 남아 있음(삭제 위험 대비 보류). `start_sayfe.env`의 `SAYFE_EXPLOSION_ZONE_ROUTING`도 무효.
- `scripts/setup_auracast_zh_vi.py`(구 런처·start_sayfe가 호출)는 이제 **104 CHINA / 104 VIETNAM**으로 nRF를 설정한다.
### 테스트
- 수정: 건물 모드 전제에 맞게 픽스처 보정(DANGER 샘플에 카메라/구역, 목 트리거 `zone=`), A구역 기대값(BTD700 중국어만, nRF 미사용), 폭발/가스 기대값(BTD700=중국어 파일), nRF 직렬 절차 테스트는 building 이름으로.
- 삭제: `test_explosion_zone_routing.py`(구 환경변수 폭발 구역 라우팅; 최종 정책과 모순) → `docs/removed_tests/*.txt`에 보존, `test_broadcast_mode`의 SITE/3채널 라우팅 클래스, `test_building_routing`의 3채널/사이트AB 2건.
- 결과: 모드·Fast Path·UI·Vision·Gas·Watchdog 관련 모듈 전부 OK. 남은 실패는 이전과 동일한 환경 원인(모델/WAV/백업 부재 등)뿐이며 새 실패 없음.
### 복구 경로 변경
- 개발본에는 더 이상 3채널 모드가 없다. 기존 3채널(CHINESE/VIETNAMESE)로 되돌려야 하면 **운영 스택**(`~/SAYFE_TEAM_COPY_20261103/start_sayfe.sh`, 미수정)을 쓴다. §10.2 5단계의 `three_channel` API 복구는 폐기.

## 13. 관리자 PTT = 실제 3채널 (17:05~17:15)
**체크박스**: `208 CHINA(BTD700)` / `104 CHINA(BIG0)` / `104 VIETNAM(BIG1)` (기존 KOREAN/CHINESE/VIETNAMESE 대체). 모드 선택 UI는 원래 없었음(확인).
**PTT 경로** (관리자 한국어 음성 → STT → 번역 → TTS → 선택 채널):
| 선택 | 번역/TTS | 출력 |
|---|---|---|
| 208 CHINA(BTD700) | 중국어 | Piper WAV → Controller의 BTD700 IPC(`general:true`, 일반 우선순위) → BTD700 |
| 104 CHINA(BIG0) | 중국어 | Piper PCM 스트리밍 → FOREIGN_A(LEFT) → BIG 0 |
| 104 VIETNAM(BIG1) | 베트남어 | Piper PCM 스트리밍 → FOREIGN_B(RIGHT) → BIG 1 |
- 중국어는 BTD700·BIG0 둘 다 선택해도 **한 번만 번역/합성**. BTD700만 선택하면 nRF에는 아무것도 쓰지 않음.
- **한국어 원음은 더 이상 어디로도 방송되지 않음**(Controller의 원음 → BTD700 전달 삭제).
- 긴급 중 동작: 선택한 *모든* 출력이 긴급이면 발화 폐기, 일부만 긴급이면 나머지로 송출(예: A구역 굴착기 중 BTD700 제외하고 BIG로 송출, B구역 중 BIG 제외하고 BTD700로 송출). BTD700 일반 요청은 긴급 중엔 IPC 단에서도 한 번 더 버려지고, 긴급 경고보다 앞서지 않음.
- **자동 긴급방송은 변경 없음**. 단 BTD700 재생기는 이제 체크박스와 무관하게 **항상 열림**(긴급 경고가 BTD700로 나가므로). BTD700이 없으면 Controller는 경고만 남기고 nRF PTT는 계속 동작.
- 변경 파일: `src/ui/safety_web_final.py`(체크박스·`/api/start`), `scripts/ui_mic_controller.py`, `scripts/ui_gpu_worker.py`, `src/audio/btd700_ipc.py`. `/api/start`는 `{"outputs":[...]}`를 받으며 옛 `{"languages":[...]}`도 ko→BTD700, zh→BIG0, vi→BIG1로 매핑해 받음.
- 테스트: `tests/test_ptt_outputs.py` 20개(API 매핑, IPC, Worker 출력 조합·긴급 상호작용) 신규, 기존 하네스에 새 전역 공급, 낡은 단언 2건(구 `_busy_until`, 소스 문자열) 갱신. 40/60 모듈 OK, 나머지 20개는 이전과 동일한 환경 원인 실패 — 새 실패 없음.
- 미검증: 실제 Whisper/NLLB/Piper와 BTD700으로의 실제 송출·청취(격리 환경에서 불가).
### 실행 중 UI에 적용하는 안전한 재시작 (nRF·BTD700 재설정 없음)
UI(16:56 시작)는 이 수정 이전 코드. 방송은 정지 상태(`running:false`)인 지금이 가장 안전.
1. `curl -s localhost:15000/api/state` 로 `running:false`, `fast_path.active:false` 확인(긴급/방송 중이면 대기).
2. UI가 떠 있는 터미널에서 **Ctrl+C**(= SIGINT; 또는 `kill -INT <UI PID>`). `kill -9` 금지.
3. 종료 확인: `ss -ltnp | grep -E ':15000|:8766'` 가 비어야 함, `/proc/asound/card{1,2}/pcm0p/sub0/status` 가 `closed`.
4. 같은 명령으로 재시작: `SAYFE_DEV_ENABLE_HARDWARE=1 SAYFE_FINALS_CONFIRM=YES ./run_ui_finals.sh` (모드 API는 **호출하지 않음** — nRF는 이미 104 CHINA/104 VIETNAM, 전원이 유지되는 한 그대로. 확인만: `nac show` 읽기 전용).
5. 페이지 새로고침(Ctrl+F5) 후 체크박스 3개 이름 확인 → "방송 시작" → 콘솔에 `BTD700 (208 CHINA) channel enabled`, `WORKER_READY`.
6. 첫 PTT는 한 채널만(예: 208 CHINA만) 선택해 확인 → `[BTD700 PTT] ZH speech requested…`, `[KO FAST PATH IPC] queued_general`.
영향: 재시작 동안(수 초~수십 초) UI·Gas BLE 접속·Vision 하트비트 수신이 끊김(Vision은 자동 재접속, 상태 표시가 잠시 COMM_LOST/대기일 수 있음 — 방송 로직 영향 없음). nRF/BTD700 송신은 유지. 실패 시: 같은 명령 재실행; 모드/이름은 건드리지 않았으므로 복구 불필요.

## 14. 문장 잘림 수정 + 갤럭시에서 104 채널이 반복해서 사라지는 문제 (18:00~18:30, 읽기 전용 조사)
### 14.1 UI 문장 잘림 (수정 완료, UI 재시작 시 반영)
- 원인: `.app{height:100vh}` + 보드 행 `minmax(0,1fr)` + 빨간 패널 `.main-card{overflow:hidden}` + 문장영역 `flex:0 0 36%` + 글자 `clamp(18px,4.4vh,50px)`(1080p 약 47px) + JS `fitText`(15px까지만 축소).
- 수정(`safety_web_final.py`만): 글자 `clamp(16px, min(2.7vh,1.55vw), 32px)`·줄간격 1.5, 페이지/문장영역/카드는 내용 높이에 맞춰 늘어남, `.main-card` `overflow:visible`(모서리 둥글림은 자식으로 이동), `.lang-text` 스크롤/숨김 제거, JS `fitAll/fitText`는 크기를 건드리지 않음.
- 검증(실제 WebKit 렌더, `scripts/ui_render_check/`): 수정 전 90개 문장 상자 중 **28개 잘림**(1366×768, 1280×720에서 38~89px, `mainCard:hidden`), 수정 후 6개 화면 크기(1920×1080~390×844) × 5개 시나리오(2배 길이 스트레스 포함) **잘림 0건**. 문장이 길면 화면 아래로 페이지 스크롤(1080p 기준 약 110~240px).
### 14.2 갤럭시 104 채널 소실 (원인 확정 단계, 장치 설정은 변경하지 않음)
- **Broadcast ID 중복 아님**: 공중 실측 `104 CHINA`=0x577b52, `104 VIETNAM`=0xa4dc07. `nac show`가 같은 값을 보이는 것은 펌웨어 `broadcast_source_id_get()`가 BIG 인덱스를 무시하고 전역 `stored_broadcast_id`를 돌려주는 표시 버그.
- 광고 세트: 두 세트 모두 SID=0(`CONFIG_BLE_ACL_ADV_SID` 기본), 세트0=identity 주소, 세트1=별도 주소. ext adv 30~40 ms, periodic 150~200 ms.
- Jetson 수동 스캔 70 s: BTD700 94회(최대 공백 2.5 s) vs `104 CHINA` 17회(9.6 s) / `104 VIETNAM` 13회(14.1 s).
- **nRF 펌웨어 로그(3분)**: 약 30초마다 정확히 반복 "Audio tx called with interval of ~378 ms… Resync with controller / Data provided too slow"(두 BIG 동시, 6주기).
- **Jetson 쪽 원인**: `AuracastPlaybackQueue._consume()`(`auracast_output.py:490`)가 "20 ms 쓰고 `wait(20 ms)`"로 페이싱 → 처리시간만큼 공급이 느려져 nRF ALSA 버퍼 잔량이 약 −10 ms/s(≈1% 부족)로 줄어 0 근처에서 언더런, 약 440 ms로 재충전되는 **약 31초 톱니**(`/proc/asound/card2` 65초 실측). Phase 4B(2026-10-01)는 수 초 단위 시험이라 이 장기 드리프트를 보지 못함.
- BTD700 경로도 같은 구조(−2.6 ms/s, 약 3분 주기 추정)이나 이번 증상 범위 밖.
### 14.3 제안(승인 대기, 아직 적용 안 함)
1. **(근본) 페이싱 수정**: `_consume`을 monotonic 마감시각 기준(`next += 0.020`, 지연 > 100 ms면 재동기화)으로 교체. nRF·BIG 설정 변경 없음. 적용 = "방송 정지 → 시작"(Worker 재시작).
2. (선택) BIG별 고정 Broadcast ID(`nac broadcast_id fixed <BIG> <hex>`)를 `configuration_commands`의 `nac clear` 뒤에 추가 + 모드 API 재적용(두 BIG 약 13초 중단).
3. (최후) 펌웨어 재빌드: 광고 세트별 SID 분리(`ext_adv_param.sid = index`).
검증: nRF 로그 stall 건수(수정 전 3분 6회 → 0회 기대), Jetson 스캔 공백, 갤럭시 5분 이상 3채널 반복 검색·청취.
