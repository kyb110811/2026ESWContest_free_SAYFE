# SAY:FE Audio — 음성 Jetson 최종 시연 소스 (Watchdog / Recovery 최종본)

건설현장 관리자의 **한국어 음성**을 실시간으로 인식·번역·합성해 한국어·중국어·베트남어로 동시 방송하고,
Vision·Gas 위험 이벤트가 오면 **사전 검수된 경고 음원을 일반 방송보다 먼저(선점) 송출**하는 음성 Jetson 시스템입니다.
이 폴더(`audio/`)는 2026-11-06 ~ 2026-11-26에 실제 최종 시연에 사용된 코드(`SAYFE_WATCHDOG_RECOVERY_DEV_20261106/source`)를 기준으로 정리했습니다.

> 이 문서는 **포트폴리오·기술 면접·시험평가 경험 설명용 보존 자료**입니다.
> 다른 Jetson에서 바로 실행되는 전체 환경 백업이 아닙니다(모델 가중치·가상환경·Piper/whisper.cpp 바이너리·nRF5340/ESP32 펌웨어는 포함하지 않습니다).

| 문서 | 내용 |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | 시스템 구성, 실행 경로, 모듈별 기능, 통신 인터페이스 |
| [docs/WATCHDOG_RECOVERY.md](docs/WATCHDOG_RECOVERY.md) | Heartbeat·Watchdog·장애 감지·자동 복구·RESET·프로세스 관리 |
| [docs/EVALUATION.md](docs/EVALUATION.md) | 시험평가 방법, 실제 측정 결과, 측정하지 않은 항목, 한계 |
| [docs/DEVELOPMENT_HISTORY.md](docs/DEVELOPMENT_HISTORY.md) | 기존 GitHub `audio/`와 최종본의 차이, 최종 시연 시점까지의 변경 이력 |
| [docs/PUBLICATION_NOTES.md](docs/PUBLICATION_NOTES.md) | 공개를 위해 **제거·치환한 항목**과 제외한 파일 |
| [THIRD_PARTY_NOTICES_AUDIO.md](THIRD_PARTY_NOTICES_AUDIO.md) | 외부 라이브러리·모델·라이선스 고지 |
| [tests/KNOWN_STALE_TESTS.md](tests/KNOWN_STALE_TESTS.md) | 단위 테스트 실행 결과와 **최종 UI 변경으로 더 이상 맞지 않는 테스트** 목록 |

> **루트 README의 `audio/run_ui_demo.sh` 링크 안내**: 그 스크립트는 이 폴더에 그대로 있으나 **레거시 경로**입니다(nRF를 재설정하고 구형 UI `safety_web.py`를 실행). 최종 시연 경로는 아래 `START_DEMO.sh`이며 차이는 [docs/LEGACY_LAUNCHERS.md](docs/LEGACY_LAUNCHERS.md)를 보십시오.

> **알려진 테스트 상태**: 단위 테스트 1,106개 중 206건이 실패·오류이며 런처 테스트 9개 중 3개가 실패합니다. 대부분 2026-11-25~26 최종 수정 이후 갱신되지 않은 테스트 때문입니다. 숨기지 않고 [tests/KNOWN_STALE_TESTS.md](tests/KNOWN_STALE_TESTS.md)에 기록했습니다.

## 1. 최종 시연 환경 (기록)

| 항목 | 값 |
|---|---|
| 하드웨어 | NVIDIA Jetson (JetPack 6, L4T 5.15 tegra, CUDA 12.6), Python 3.10 |
| 실행 방법 | `cd <WORKSPACE> && bash START_DEMO.sh` (같은 폴더의 `demo.env`를 읽음) |
| 웹 UI | `http://<UI_HOST_IP>:15000/` (시연 시 휴대폰 핫스팟 대역의 Jetson 주소, 주소는 공개 자료에서 치환) |
| Vision Jetson ↔ Audio Jetson | 유선 LAN, Audio는 `192.168.100.2:8766`(TCP 수신), Vision은 `192.168.100.1` |
| 출력 3채널 | **BTD700**(한국어 방송 USB 오디오), **nRF5340 Audio DK BIG0**(중국어), **BIG1**(베트남어) |
| Gas 센서 | ESP32-C3 `ESP32C3_MQ` (BLE Notify), 굴착기 제어 ESP32는 **Vision이 BLE로 연결**하고 Audio는 heartbeat로 상태만 수신 |

### 최종 실행 경로 (코드로 추적한 결과)

```text
START_DEMO.sh                       # source demo.env → /usr/bin/python3 -B demo_runtime.py start
 └ demo_runtime.py start            # 환경·포트 검증 → lock → UI 기동 → POST /api/start → SOFTWARE_READY 폴링 → 포그라운드 유지
    └ source/run_ui_finals.sh       # 하드웨어 gate(SAYFE_DEV_ENABLE_HARDWARE=1, SAYFE_FINALS_CONFIRM=YES), 의존성·포트 점검, RESET PIN 비움
       └ src/ui/safety_web_final.py # Flask UI(15000) + Vision heartbeat 수신기 + Gas BLE UI 서비스
          └ scripts/ui_mic_controller.py   # (POST /api/start) 마이크/VAD, BTD700 소유, GPU Worker 기동
             └ scripts/ui_gpu_worker.py    # Whisper 서버·NLLB·Piper, Fast Path 브리지 5종
```

> 공개 저장소의 폴더 구조는 `audio/` 한 겹입니다. 시연 때는 `<WORKSPACE>/source/`가 `audio/`의 내용에 해당했고,
> `START_DEMO.sh`·`CHECK_DEMO.sh`·`demo_runtime.py`·`demo.env`는 `<WORKSPACE>/` 바로 아래에 있었습니다
> (`workspace_launcher/` 참고). 아래 "재현 조건"에 배치 방법을 적었습니다.

## 2. 핵심 기능 요약 (모두 실제 코드 근거)

| 기능 | 구현 위치 |
|---|---|
| 음성 입력·VAD | `src/stt/vad_engine.py` — ALSA 16 kHz, Silero VAD(threshold 0.35, 최소 발화 600 ms, 종료 무음 900 ms, pre-roll 400 ms), 저에너지 입력 폐기 |
| 음성 인식 | `src/stt/whisper_engine.py` (whisper.cpp `whisper-server` HTTP, 환각 필터), `src/stt/construction_stt_recovery.py` (현장어 문맥 보정) |
| 정규화·번역 | `src/safety/normalizer.py`, `construction_rules.py`, `src/translation/*` — 승인 문장 매핑 → 전처리/분할 → NLLB-200(CTranslate2) → Safety Guard·Fallback |
| 음성 합성 | `src/tts/*`, `scripts/ui_gpu_worker.py` — Piper 중국어/베트남어 병렬 합성, PCM 스트리밍 |
| 오디오 출력·채널 | `src/audio/auracast_output.py`(nRF USB 스테레오 L=BIG0/R=BIG1 독립 큐), `korean_auracast_output.py`(BTD700), `btd700_ipc.py`, `broadcast_mode.py`(nRF 시리얼 `nac` 설정) |
| 위험 경고(Fast Path) | `src/safety/fast_path.py` + `src/sensors/*_fast_path.py` — 굴착기·폭발음·가스 경고 선점 방송, 중복 제거, 부분 실패 재시도, 저널 |
| Vision 통신 | `src/watchdog/vision_heartbeat.py` (TCP 8766 newline-JSON), `src/ui/vision_bridge.py` (HTTP 5010 읽기 전용), `src/events/bluetooth_event_listener.py` (구 RFCOMM 경로) |
| ESP32 / nRF5340 | `src/sensors/esp32_ble_*.py` (Gas BLE), `src/audio/broadcast_mode.py` (nRF5340 shell) |
| Watchdog·장애 복구 | `src/ui/device_health.py`, `src/watchdog/vision_heartbeat.py`, `src/sensors/esp32_ble_receiver.py`(GasLinkMonitor), `demo_runtime.py` |
| 웹 모니터링 UI | `src/ui/safety_web_final.py`, `broadcast_view.py` (단일 파일 Flask + 내장 HTML/JS) |

구현하지 않은 것/주의할 점은 [ARCHITECTURE.md §7](docs/ARCHITECTURE.md)와 [WATCHDOG_RECOVERY.md §6](docs/WATCHDOG_RECOVERY.md)에 명시했습니다.
특히 **러시아어·태국어는 번역/TTS까지만 구현되어 있고 방송 연결은 코드에서 차단**되어 있으며, **최종 시연 구성에서 Audio Jetson은 굴착기 장비 RESET/제어를 하지 않습니다**.

## 3. 디렉터리 구조

```text
audio/
├─ README.md, THIRD_PARTY_NOTICES_AUDIO.md, requirements.txt, requirements-dev.txt, .gitignore
├─ workspace_launcher/      START_DEMO.sh, CHECK_DEMO.sh, demo_runtime.py, demo.env.example, test_demo_runtime.py, RUN_ISOLATED.sh
├─ run_ui_finals.sh         최종 시연 런처 (nRF 재설정 없음)
├─ start_sayfe.env          런타임 기본값(플레이스홀더로 치환됨)
├─ run_ui_demo.sh, run_ui_final.sh, start_sayfe.sh, run_demo.sh   이전(레거시) 런처 — 시연에는 사용하지 않음 (docs/LEGACY_LAUNCHERS.md)
├─ scripts/                 ui_mic_controller.py, ui_gpu_worker.py, setup_auracast_zh_vi.py, 점검·시험 스크립트
├─ src/                     audio/ events/ safety/ sensors/ stt/ translation/ tts/ ui/ watchdog/
├─ tests/                   단위·통합 테스트 73개 파일 (+ fixtures)
├─ assets/fast_path/        기존 공개된 가스·굴착기 경고 음원 6개(ko/zh/vi). 폭발음·사이렌 후보 WAV와 추가 경고 WAV는 배포 권한 미확인으로 **이 저장소에서 제외**(assets/EXCLUDED_AUDIO_NOTE.md)
├─ data/old_test_audio/     STT 점검용 소형 WAV 1개
├─ evaluation/              benchmark/ analysis/ results/ summarize_runtime_logs.py dev_process/
└─ docs/                    ARCHITECTURE, WATCHDOG_RECOVERY, EVALUATION, DEVELOPMENT_HISTORY, PUBLICATION_NOTES, dev_docs/, project_reports/, dependencies/
```

## 4. 실행 환경 및 재현에 필요한 조건 (공개 저장소만으로는 실행되지 않음)

**하드웨어**: Jetson(JetPack 6 / CUDA 12.6), 관리자 USB 마이크(ALSA `CARD=Device`), Sennheiser BTD700(USB, ALSA `CARD=B700`),
nRF5340 Audio DK(Auracast 송신, J-Link 시리얼 shell), Gas ESP32-C3(BLE), Vision Jetson(유선 LAN).

**소프트웨어(저장소에 미포함)**: whisper.cpp `whisper-server`(CUDA 빌드)와 `ggml-small.bin`, NLLB-200-distilled-600M의 CTranslate2 int8 변환본과 tokenizer,
CTranslate2 4.4.0(CUDA), Piper 실행파일과 `zh_CN-huayan-medium`·`vi_VN-vais1000-medium` 음성, Python 3.10 가상환경([requirements.txt](requirements.txt)).
모델·바이너리의 출처와 라이선스는 [THIRD_PARTY_NOTICES_AUDIO.md](THIRD_PARTY_NOTICES_AUDIO.md)를 보십시오.

**배치(시연 시 구조 재현)**:
```bash
WORKSPACE=~/sayfe_demo                     # 임의 경로
mkdir -p "$WORKSPACE" && cp -a audio "$WORKSPACE/source"
cp audio/workspace_launcher/{START_DEMO.sh,CHECK_DEMO.sh,demo_runtime.py} "$WORKSPACE/"
cp audio/workspace_launcher/demo.env.example "$WORKSPACE/demo.env"   # <PLACEHOLDER>를 장비에 맞게 수정
# source/venv_gpu 는 모델 트리의 가상환경을 가리키는 심볼릭 링크였습니다. (런처가 source/venv_gpu/bin/python3 를 요구)
bash "$WORKSPACE/START_DEMO.sh"            # 하드웨어를 실제로 구동합니다
```
`START_DEMO.sh`는 실제 nRF BIG 설정과 방송을 시작합니다. **장비가 연결되지 않은 환경에서는 실행하지 마십시오.**

### 모델 없이 실행 가능한 검증 (장치·네트워크 불필요)
```bash
cd audio && PYTHONPATH=. SAYFE_OUTPUT_ROOT=$PWD/../out SAYFE_CACHE_ROOT=$PWD/../cache \
  python3 -m unittest discover -s tests -p 'test_vision_heartbeat.py'
```
`SAYFE_DEV_ENABLE_HARDWARE`는 설정하지 마십시오(기본 0 = 하드웨어 차단). 출력 폴더는 `runtime_paths.py`가 소스 폴더의 **상위 폴더 안**으로 제한합니다.
테스트 결과와 최종 UI 변경으로 맞지 않게 된 테스트는 [tests/KNOWN_STALE_TESTS.md](tests/KNOWN_STALE_TESTS.md)를 참고하십시오.

## 5. 공개용으로 제거·치환한 정보 (요약)

BLE MAC 주소 5종 → `AA:BB:CC:DD:EE:0x`, nRF J-Link 시리얼 → `000000000000`, 개인 홈 경로·계정·호스트명 → `/home/user`·`<HOSTNAME>`,
시연 UI 주소 → `<UI_HOST_IP>`, 개인 이메일 제거. **`demo.env`는 `workspace_launcher/demo.env.example`로만 제공합니다.**
상세는 [docs/PUBLICATION_NOTES.md](docs/PUBLICATION_NOTES.md).

## 6. 팀 기여 및 저작권

본 프로젝트는 2026 임베디드SW경진대회(자유공모) SAY:FE 팀 프로젝트이며, Vision(`vision/`, `SAYFE_FP16/`), nRF5340 펌웨어(`nrf5340/`), ESP32(`esp32_*`) 코드는 다른 팀원의 저작물로 이 폴더에 포함하지 않았습니다.
`src/watchdog/vision_heartbeat.py`의 송신부(`VisionHeartbeatSender`, `VisionHealthProbe`)는 Vision Jetson에 복사해 사용하도록 같은 파일에 함께 있습니다.
원본 소스 파일에는 저작권·작성자 헤더가 없었고(검사 결과 0건), 이 정리 과정에서 헤더를 추가하거나 삭제하지 않았습니다.
핵심 알고리즘은 변경하지 않았고 소스 변경은 §5의 식별정보 치환에 한정됩니다([PUBLICATION_NOTES.md](docs/PUBLICATION_NOTES.md)).
이 폴더에는 별도의 라이선스 파일을 새로 부여하지 않았습니다. 저장소 전체의 라이선스 정책은 저장소 루트를 따릅니다(루트에 `LICENSE` 파일이 없음을 확인함 — 공개 전 팀에서 결정 필요).
