# 공개용 정리 내용 (제거·치환·제외)

공개 저장소(`audio/`)를 만들기 위해 **원본 소스 트리는 수정하지 않고** 별도 작업 디렉터리에서 복사본을 만든 뒤 아래 항목만 처리했습니다.
치환이 일어난 파일 목록과 원본/공개본 SHA-256은 개인 보관 아카이브의 `PUBLIC_SANITIZATION_REPORT.json`에 기록했습니다.

## 1. 치환한 항목 (텍스트 파일 한정, 알고리즘 변경 없음)

| 원본 값 종류 | 공개본 값 | 이유 |
|---|---|---|
| BLE MAC 주소 5종(Gas ESP32-C3 기본값 2종, 문서에 등장한 기타 장치 3종) | `AA:BB:CC:DD:EE:01` ~ `:05` | 장치 식별정보 |
| nRF J-Link 시리얼(`/dev/serial/by-id/usb-SEGGER_J-Link_<번호>-if00`) | `000000000000` (`demo.env.example`에서는 `<JLINK_SERIAL>`) | 장치 식별정보 |
| `/home/<개인계정>/…`, 이전 계정 경로 | `/home/user/…` | 개인 계정 종속 절대 경로 |
| 사용자명·호스트명 | `user`, `<HOSTNAME>` | 개인 정보 |
| 시연 중 UI 접속 주소 | `<UI_HOST_IP>` | 시연 환경 설정 |
| 개인 이메일 | `<owner-email-removed>` | 개인 정보 |
| `demo.env` | `workspace_launcher/demo.env.example` (모델 트리 경로는 `<MODEL_TREE>`) | 시연 환경 설정 — 실제 `demo.env`는 개인 보관 아카이브에만 있음 |

**동작에 미치는 영향**: `esp32_ble_receiver.DEFAULT_MAC`(레거시 Worker 수신기와 UI의 `esp32_ble_ui_service`가 함께 사용)와 `esp32_ble_auto_client.DEFAULT_MAC`의 기본값이 placeholder이므로, 실제 장치에서 쓰려면 환경변수(`SAYFE_GAS_MAC`)
또는 코드 기본값을 자신의 ESP32 주소로 바꿔야 합니다. 장치 **이름** `ESP32C3_MQ`·UUID는 그대로이므로 이름 기반 스캔 경로는 영향이 없습니다. 테스트가 쓰는 MAC 값은 같은 placeholder로 일관 치환했습니다.
nRF 시리얼 by-id의 기본값도 placeholder이므로 실제 `/dev/serial/by-id/…` 경로를 `SAYFE_NRF_SERIAL_BYID`에 지정해야 합니다.

## 2. 사용하지 않았고 검사만 한 항목 (공개본에 없음)

API 키·토큰·비밀번호·SSH 개인키·Wi-Fi 비밀번호·RESET PIN 값 — 공개 대상 파일 전체를 정규식으로 검사했고 **발견되지 않았습니다**(`tests/test_vision_reset.py`의 `badpin` 같은 시험용 문자열 제외).
`~/.ssh`, `.bash_history`, `~/.config`, `~/.claude`, `~/.codex` 등 인증정보가 있을 수 있는 개인 설정 폴더는 **열람·복사하지 않았습니다**.
`SAYFE-LAN`(LAN 프로필 이름)과 `192.168.100.x`(사설 LAN 주소)는 비밀 정보가 아닌 구성 설명이라 그대로 두었습니다. 필요하면 공개 전 `192.168.100.*`를 일괄 치환하십시오.

## 3. 제외한 파일

| 제외 | 이유 |
|---|---|
| `venv_gpu`(링크), `models/`, `dependencies/python`, `cache/`, `__pycache__`, `*.pyc` | 가상환경·모델·설치 패키지·캐시 |
| `*_before_*.py`, `*.bak*`, `*_success_*.py`, `*_CORRUPTED*`, `safety_guard_triple_*`, `construction_rules_backup.py` 등 날짜별 백업 | 중복 파일(개인 보관 아카이브에 보존) |
| `ui_candidates/`(18 MB), `FINAL_SNAPSHOT_20261106_0050/`, `review_docs/`, `.isolated_scratch/`(61 MB), `scripts/ui_render_check/`, `run_model_readonly.sh`, `run_auracast_wav_approved.sh` | 후보·스냅샷·중복·개발 샌드박스 경로 |
| `data/recordings`(50문장 낭독 녹음 WAV), `data/vad_*`, `output_finals_20261106/**/*.wav`(음성 518개), 실행 로그(`demo_ui.log` 등) | 음성 녹음(개인 음성)·대용량·불필요 로그 |
| `evidence/` 중 실기기 프로세스·네트워크·원격 소스 덤프(`live_*`, `*_remote_*`, `pre_transition_*`, `runtime_transition.json` 등) | 환경 식별 정보 포함 가능 — 개인 보관 아카이브에만 있음 |
| `start_sayfe.sh`의 실제 하드웨어 설정은 **포함**(레거시, 경고 문구 유지) | 코드 보존 |

## 4. 소스 변경 범위

공개본은 원본 파일을 복사하되 위 §1 치환만 수행했습니다(치환이 없는 파일은 원본과 바이트 동일). 파일별 원본/공개본 SHA-256과 치환 여부는
개인 보관 아카이브의 `PUBLIC_SANITIZATION_REPORT.json`에 있습니다.
