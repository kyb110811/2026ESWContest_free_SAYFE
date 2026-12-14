# 시스템 아키텍처 · 모듈 · 통신 인터페이스

모든 내용은 최종 시연 소스(`SAYFE_WATCHDOG_RECOVERY_DEV_20261106/source`, 마지막 수정 2026-11-26)의 실제 코드를 추적해 작성했습니다.
"확인" 표시가 없는 하드웨어 동작(무선 수신, 청취 등)은 코드 구조의 설명이며 실측 보증이 아닙니다.

## 1. 전체 구성

```text
 관리자 USB 마이크 ─arecord→ Silero VAD ─WAV→ [Controller] ──stdin(경로)──▶ [GPU Worker]
                                                  │ ▲ BTD700 소유(PCM 큐)          │ Whisper(HTTP 18080) → 현장어 보정 → 정규화
                                  KO 원음 WAV pipe ┘ │                              │ 승인문장 매핑 / 전처리 → NLLB → Safety Guard·Fallback
                                                    │                              │ Piper ZH ∥ VI (병렬, PCM 스트리밍)
                                        ┌───────────┘                              ▼
  BTD700 (USB, ALSA CARD=B700) ◀──── 한국어 PCM                          nRF5340 Audio DK (USB 스테레오 S16_LE)
                                                                         L = BIG0 (중국어) · R = BIG1 (베트남어)
 Gas ESP32-C3 ──BLE Notify──▶ [UI: esp32_ble_ui_service] ─gas_status.json─▶ [Worker: gas_status_fast_path] ─▶ Fast Path
 Vision Jetson ──TCP 8766 heartbeat(+audio_events, final_risk, excavator_ble)──▶ [UI: vision_heartbeat] ─vision_status.json─▶
                                       [Worker: audio_event_fast_path / vision_danger_event_fast_path] ─▶ Fast Path
 Vision Jetson ──HTTP 5010 /api/status(읽기 전용)──▶ [Worker: vision_risk_fast_path] ─▶ Fast Path (굴착기 위험)
                                                      Fast Path: 일반 PCM 선점 → 사전 검수 경고 WAV(ko/zh/vi) 송출
 [UI: Flask 15000] ◀── /api/state(1초 폴링) ── 브라우저(관리자 화면)   ·  /api/start|stop|mic/start → Controller 제어
```

프로세스는 **3개**입니다(+ 자식).

| 프로세스 | 진입점 | 역할 |
|---|---|---|
| UI | `src/ui/safety_web_final.py` | Flask 서버(15000), Vision heartbeat 수신기·Gas BLE 서비스 스레드, 상태 JSON 읽기·판정, Controller 기동/중지 |
| Controller | `scripts/ui_mic_controller.py` | 마이크 1회 캡처 루프(SIGUSR1), BTD700 오디오 소유, GPU Worker 기동·표준입출력 연결 |
| GPU Worker | `scripts/ui_gpu_worker.py` | 모델 로드(Whisper 서버·NLLB·Piper)·워밍업, Safe Path 처리, Fast Path 브리지 스레드 |
| (자식) | `whisper-server`, `piper`, `aplay` | STT 서버(18080), TTS, BTD700 PCM 출력 |

## 2. 실행 흐름 (START_DEMO.sh부터)

1. `START_DEMO.sh` — `demo.env`를 source하고 `/usr/bin/python3 -B demo_runtime.py start`를 `exec`.
2. `demo_runtime.py start` — (a) `validate_environment()`로 `demo.env`가 로드되었는지·소스/출력 폴더가 외부 심볼릭 링크가 아닌지 확인,
   (b) 15000 포트가 이미 사용 중이면 **이 작업공간의 UI인지**(`/proc/<pid>/cwd`와 cmdline) 검사해 아니면 거부, 8766 포트 점유 시 거부,
   (c) `.demo_start.lock`(flock)으로 중복 시작 방지, (d) `source/run_ui_finals.sh`를 새 세션으로 기동하고 로그를 `demo_ui.log`에 저장(최대 60초 대기),
   (e) `/api/state`의 텔레메트리 경로가 이 작업공간 `final_ui/`인지 검증, (f) 컨트롤러가 없으면 `POST /api/start {"outputs":["BTD700","BIG0","BIG1"]}`(최대 90초 — nRF 시리얼 설정 포함),
   (g) 최대 `--wait`(기본 300초)초 동안 `SOFTWARE_READY`(building 모드·USB 3출력·Controller·Worker·Whisper 포트·BTD700 `aplay` 소유 확인) 폴링,
   (h) 포그라운드에서 유지하다 Ctrl+C 시 `POST /api/stop` → Controller SIGINT → UI SIGINT 순으로 정리(긴급 방송 중이면 알리고 정지).
3. `run_ui_finals.sh` — `SAYFE_DEV_ENABLE_HARDWARE=1`·`SAYFE_FINALS_CONFIRM=YES`가 없으면 종료(78), 운영 `output/` 사용 금지,
   `start_sayfe.env` 기본값 로드(이미 export된 값 우선), 필수 의존성(venv python, whisper-server, 모델, tokenizer, libctranslate2, piper) 검사(없으면 69),
   포트 점유 검사, **`SAYFE_VISION_RESET_PIN`을 빈 값으로 고정**, nRF 시리얼 by-id 경로 고정, 그다음 UI를 `exec`. **nRF를 재설정하지 않습니다**(`setup_auracast_zh_vi.py`는 의도적으로 실행하지 않음).
4. UI가 `POST /api/start`를 받으면 Controller를 새 프로세스 그룹으로 기동하고, Controller가 GPU Worker를 띄웁니다. Worker가 `WORKER_READY`를 출력하면 마이크 상태가 `ready`가 됩니다.
   Worker는 Whisper 서버 기동 → NLLB 로드 → 실제 WAV 워밍업(STT·번역·Piper) 후에만 `WORKER_READY`를 냅니다.

## 3. Safe Path (관리자 음성 → 3개 언어 방송)

| 단계 | 모듈 | 실제 동작 |
|---|---|---|
| 입력·VAD | `src/stt/vad_engine.py` | `arecord` 16 kHz mono, Silero VAD(`THRESHOLD=0.35`), 최소 발화 600 ms, 종료 무음 900 ms, pre-roll 400 ms, 저에너지 입력 `LOW ENERGY INPUT - DROP`. 캡처 장치 `plughw:CARD=Device,DEV=0`(ALSA ID 고정, 번호 비의존) |
| 마이크 상태 | `scripts/ui_mic_controller.py` | UI가 `SIGUSR1`을 보내면 1회 캡처(`starting→ready→requested→listening→processing`), 상태를 `admin_mic_state.json`에 원자적 기록 |
| STT | `src/stt/whisper_engine.py` | whisper.cpp `whisper-server`에 multipart POST, 건설현장 도메인 prompt, 환각/저가치 단문 필터(`is_hallucination_text`, `is_low_value_short_transcript`) |
| 현장어 보정 | `src/stt/construction_stt_recovery.py` | 관측된 오인식만, 주변 문맥이 일치할 때만 복구(`recover_construction_stt`), 미검증 현장문 차단 판정 |
| 정규화 | `src/safety/normalizer.py`, `construction_rules.py` | 은어·현장용어 정규화(예: "나라시" → "표면 평탄화/바닥 고르기") |
| 승인 문장 | `src/translation/verified_site_translations.py` | 사전 검수된 문장은 의미 충돌 검사 후 승인 번역을 우선 사용 |
| 전처리 | `src/translation/safety_preprocessor.py` | 안전 지시 단위 분할 |
| 번역 | `src/translation/nllb_engine.py` | NLLB-200 600M(CTranslate2 int8, CUDA) 중국어·베트남어 (배치 번역) |
| 안전 검증 | `src/translation/safety_guard.py`, `safety_fallback.py`, `command_semantics.py`, `field_semantics.py` | 원문 요구사항(금지·명령·조건·장소·역할) 보존 여부 검증, 실패 시 역할 보존 fallback 문장, 그래도 불가하면 `translation_blocked`로 **방송하지 않음** |
| TTS | `scripts/ui_gpu_worker.py`, `src/tts/piper_wav.py` | Piper ZH·VI를 스레드풀로 병렬 합성, nRF 출력 언어는 Piper stdout을 BIG별 PCM 큐로 **스트리밍**(WAV 완료를 기다리지 않음), WAV는 평가용 저장 |
| 출력 | `src/audio/auracast_output.py` | nRF USB 오디오(S16_LE 스테레오) — 왼쪽=FOREIGN_A(zh)=BIG0, 오른쪽=FOREIGN_B(vi)=BIG1, 슬롯별 독립 큐·한쪽만 있을 때 반대쪽 무음 |
| BTD700 | `korean_auracast_output.py`, `btd700_ipc.py` | 관리자 **원본 한국어 음성**을 그대로 BTD700 큐에 투입(번역 대기 없음). 항상 무음 PCM을 공급해 방송 유지 |

PTT 출력 선택(`BTD700`/`BIG0`/`BIG1`)과 언어 선택은 UI 체크박스·환경변수(`SAYFE_PTT_OUTPUTS`, `SAYFE_LANGUAGES`)로 전달됩니다. 처리 결과는 `realtime_safe_path/safe_path_log.csv`에 행 단위(STT 원문·보정문·번역·단계별 시간·상태)로 남습니다.

**구현 범위 주의**: `ru`(러시아어)·`th`(태국어)는 번역·Piper 합성(독립 WAV)까지 구현되어 있으나 `language_support.BROADCAST_DISABLED_LANGUAGES`로 **방송 연결이 차단**되어 있습니다(`broadcast_pending`). 최종 시연 슬롯은 `FOREIGN_A=zh`, `FOREIGN_B=vi`만 허용됩니다.

## 4. Fast Path (위험 이벤트 → 경고 선점 방송)

`src/safety/fast_path.py`의 `trigger_fast_path(event, zone=None)`가 공통 진입점입니다. 이벤트 입력원:

| 입력원 | 모듈 | 최종 시연 설정(`demo.env`) |
|---|---|---|
| Gas ESP32-C3 BLE (MQ > 1000, 1회 발화 후 임계 이하에서 재무장) | `gas_status_fast_path.py`(UI의 `gas_status.json` 읽기, 단일 BLE 링크) | 활성(`SAYFE_GAS_ENABLED=1`) |
| Vision 굴착기 위험 (`risk=DANGER`+`intrusion_detected`, HTTP 5010 `GET /api/status`) | `vision_risk_fast_path.py` (읽기 전용, 0.25 s/0.1 s 폴링, 반복 10 s) | 활성(`SAYFE_VISION_RISK_FASTPATH=1`) |
| Vision 폭발음 `audio_events` (heartbeat 경유) | `audio_event_fast_path.py` | 활성(`SAYFE_AUDIO_EVENT_FASTPATH=1`), 사이렌은 비활성 |
| Vision `final_risk` event_id | `vision_danger_event_fast_path.py` | 비활성(`SAYFE_VISION_DANGER_EVENT_FASTPATH=0`) — 켜면 HTTP 브리지 대신 단일 굴착기 소스가 됨 |
| 구 RFCOMM 수신 | `src/events/bluetooth_event_listener.py` | 코드는 Worker에서 기동되나 최종 구성의 주 경로는 아님(이전 단계 설명) |

동작 규칙(코드·테스트 근거):
* 이벤트 종류와 구역에 관계없이 **BTD700 + BIG0 + BIG1 전체**로 송출(`resolve_routes` → `ALL_ROUTES`; 구역별 폭발음 라우팅은 `SAYFE_EXPLOSION_ZONE_ROUTING=0`으로 꺼져 있음).
* 일반(Safe Path) PCM을 **선점**(큐 삭제)하고, 긴급 경고 큐는 삭제하지 않으며 긴급끼리는 FIFO.
* 중복 제거(이벤트·범위·출력 키), 부분 실패 시 성공 출력은 `ALREADY_DELIVERED` 유지·실패 출력만 재시도.
* 단계별 저널(`DETECTED/RECEIVED/TRIGGER_START/QUEUED/…_FIRST_WRITE`)을 `events.jsonl`·`fast_path_timing.jsonl`에 기록 — 단계는 "큐 등록"이며 **수신기 재생 성공을 주장하지 않습니다**.
* 경고 음원: `assets/fast_path/{ko,zh,vi}/`(가스·굴착기, 검수 완료), `assets/fast_path_candidates/`(폭발음·사이렌, **후보·초안, 검수 미완료**).
* BTD700은 Worker가 직접 열지 않고 Controller가 소유하며, Worker→Controller 단방향 pipe(`SAYFE_KO_FAST_PATH_FD`)로 `btd700_ipc` 요청(JSON: `wav_path, language, zone, request_id`)을 전달합니다.

## 5. 통신 인터페이스

| 구간 | 방식 | 내용 | 코드 |
|---|---|---|---|
| Vision → Audio | TCP 8766, newline-delimited JSON, 약 1 s 주기, ACK 없음 | `VISION_HEARTBEAT`: `protocol_version=1`, `seq`, `boot_id`, `health{camera_ok, inference_ok}`, `vision{audio_events, final_risk, excavator_ble}` | `src/watchdog/vision_heartbeat.py` (허용 peer 192.168.100.1, 한 줄 최대 64 KiB) |
| Audio → Vision(읽기) | HTTP GET 5010 `/api/status`, MJPEG 릴레이 | Vision 위험 상태·카메라(읽기 전용, 이벤트 소비 API는 호출하지 않음) | `vision_bridge.py`, `vision_risk_fast_path.py` |
| Gas ESP32-C3 → Audio | BLE Notify (서비스 UUID `4fafc201-…`, 특성 `beb5483e-…`) | `STATUS=…,MQ=…,MOTOR=…` 텍스트 | `esp32_ble_auto_client.py`(스캔·재접속), `esp32_ble_ui_service.py`(UI 소유 단일 링크), `esp32_ble_receiver.py` |
| Audio → nRF5340 | USB 시리얼 shell(115200), `nac …` 명령 | `stop/clear/preset/num_bises/program_info/adv_name/broadcast_name/start/show` — 모드 API에서만 실행, 시리얼 잠금(`.nrf_serial.lock`) | `src/audio/broadcast_mode.py` |
| Audio → nRF5340 | USB Audio Class | 스테레오 S16_LE PCM(L=BIG0, R=BIG1) | `auracast_output.py` |
| Audio → BTD700 | ALSA USB(`CARD=B700`) `aplay` | 한국어 PCM | `korean_auracast_output.py` |
| 프로세스 간 | 파일(원자적 교체 JSON) / stdin·stdout / pipe / signal | `vision_status.json`, `gas_status.json`, `admin_mic_state.json`, `nrf_state.json`, `auracast_mode.json`, `events.jsonl` … | 각 모듈 |
| 브라우저 ↔ UI | HTTP | `GET /`, `GET /api/state`, `GET /api/history|events|records|records/recent|translation/history`, `POST /api/start|stop|mic/start`, `POST /api/auracast/mode`, `GET /api/vision/stream/<cam>`, `POST /api/vision/admin/reset` | `safety_web_final.py` |

굴착기 제어 ESP32는 Audio Jetson이 직접 BLE로 연결하지 않습니다(`SAYFE_CONTROL_BLE_ENABLED=0`). Vision이 연결하고, 그 상태가 heartbeat의 `vision.excavator_ble`로 전달되어 UI에 표시됩니다
(`SAYFE_CONTROL_STATUS_SOURCE=vision_heartbeat`). CONTROL 코드(`control_ble_service.py`, `control_status.json`)는 소스에 남아 있으나 최종 구성에서는 사용하지 않습니다.

## 6. 웹 모니터링 UI

단일 파일 Flask 앱(`safety_web_final.py`, 내장 HTML/CSS/JS)과 `broadcast_view.py`(상태 조립)입니다. 브라우저는 `/api/state`를 폴링하고(요청·본문 읽기 5초 제한, 늦은 응답이 새 상태를 덮어쓰지 않음),
출력 채널(BTD700/BIG0/BIG1) 상태, 마이크 상태, Vision·Gas·CONTROL 카드, Fast Path 진행 표시, 방송·번역 이력(모달), 관리자 마이크 시작/종료 버튼을 보여줍니다.
UI 후보 변형(콤팩트/균형/이력 모달 등)은 개인 보관 아카이브의 `ui_candidates/`에 있습니다.

## 7. 구현하지 않았거나 한계가 있는 항목

* nRF BIG별 Advertising 성공, 휴대폰/수신기 청취는 소프트웨어가 독립적으로 검증하지 않습니다(USB 인식 수준). BTD700의 방송명 설정 기능도 코드에 없습니다(장치 자체 설정).
* Audio 상태는 Controller 실행 여부 중심이며 Worker/PCM 파이프라인을 독립 감시하지 않습니다(문서 `VALIDATION_REPORT.md` 명시).
* 긴급 간 선점(삭제)은 구현하지 않았고 FIFO입니다.
* 폭발음·사이렌 경고 음원은 검수 전 후보입니다.
* ru/th 방송 연결, 센서값 단독 위험 판단(Jetson 내부 임의 임계 외)은 구현하지 않았습니다.

## 8. 프로젝트 외부 의존성 (시연 장비에서 확인한 항목)

| 종류 | 내용 |
|---|---|
| 심볼릭 링크 2개 | `source/venv_gpu` → 모델 트리의 `venv_gpu`, `source/models/nllb_tokenizer` → 모델 트리의 `models/nllb_tokenizer` (공개본에는 링크 자체를 포함하지 않음) |
| 모델 트리(읽기 전용 참조) | `demo.env`의 `SAYFE_PIPER_DIR`, `SAYFE_PIPER_MODEL_ROOT`, `SAYFE_CTRANSLATE2_ROOT`, `CONSTRUCTION_SAFETY_NLLB_MODEL`, `…_NLLB_TOKENIZER`, `…_WHISPER_MODEL`, `…_WHISPER_SERVER`가 프로젝트 밖의 모델 트리(`<MODEL_TREE>`)를 가리킴: `ggml-small.bin`, `nllb_600m_ct2_int8`, `nllb_tokenizer`, CTranslate2 4.4.0 CUDA 설치본, whisper.cpp CUDA 빌드(`whisper-server`), Piper 실행파일·ONNX 음성 |
| CUDA | `LD_LIBRARY_PATH`에 `<CTRANSLATE2_ROOT>/lib`, `/usr/local/cuda-12.6/lib64` |
| 시스템 Python | `START_DEMO.sh`가 `/usr/bin/python3 -B demo_runtime.py` 실행(표준 라이브러리만 사용), UI·Controller·Worker는 `venv_gpu/bin/python3` |
| 시스템 도구 | `lsof`, `arecord`, `aplay`, ALSA, BlueZ(BLE), `bwrap`(격리 테스트), `gjs`(UI JS 시험) |
| 장치 | ALSA 입력 `CARD=Device`(관리자 USB 마이크), 출력 `CARD=B700`(BTD700), nRF5340 USB 오디오, nRF 시리얼 `/dev/serial/by-id/usb-SEGGER_J-Link_<serial>-if00`, Gas ESP32C3_MQ(BLE) |
| 네트워크 | 유선 LAN 프로필 `SAYFE-LAN`(인터페이스 `enP8p1s0`), 사설 대역 `192.168.100.0/24`(Audio .2, Vision .1) — `start_sayfe.sh`·`sayfe_preflight.py`가 점검 |
| systemd | `/etc/systemd/system/sayfe-audio.service` 존재하나 **disabled·inactive**이고 `ExecStart`가 이전 운영 트리의 `run_ui_final.sh`를 가리킴 — 최종 시연 경로(`START_DEMO.sh`)와 무관 (개인 보관 아카이브에 사본) |
| 다른 팀원 코드 | Vision Jetson(`vision/`·`SAYFE_FP16/`), nRF5340 Audio DK 펌웨어(`nrf5340/`), ESP32 펌웨어(`esp32_*`) — 인터페이스만 사용 |
| 레거시 런처 | `start_sayfe.sh`, `run_ui_final.sh`, `run_ui_demo.sh`는 nRF를 다시 설정하는 동작이 있어 최종 시연에서는 사용하지 않음(`DEMO_RUNBOOK.md` 명시) |
