# 신규 building 모드 → 기존 정상 3채널 복구 준비 (실행하지 않음)

## 1. 기준
* 보존본: `~/SAYFE_3CH_BASELINE_PRESERVED_20261105` (`manifests/*.sha256`로 무결성 확인, 수정 금지). 운영 코드: `~/SAYFE_TEAM_COPY_20261103`.
* 정상 3채널 설정: `auracast_mode.json` = `{"language":"ko","mode":"three_channel"}`, nRF `BIG0=CHINESE`, `BIG1=VIETNAMESE` (프리셋 48_4_2), 경로 한국어=BTD700, 중국어=BIG0/LEFT, 베트남어=BIG1/RIGHT.
* 조사 시점(11/5 14시대) 실행 중 SAYFE 프로세스 없음, `sayfe_ui.pid`는 stale. 운영 모드 파일: `three_channel`, `nrf_state`: ok(11/4 18:49).

## 2. 전환 설계 (장치를 두 코드가 동시에 점유하지 않도록)
1. 한 번에 **하나의 UI/Controller 스택만** 실행한다. 개발본 시험 전 운영 스택이 떠 있지 않은지 `bash scripts/building_preflight_readonly.sh`로 확인(PCM `closed`, SAYFE 프로세스 0).
2. 개발본 실행은 출력 경로를 분리한다(`SAYFE_OUTPUT_ROOT` 별도 디렉터리). 안 그러면 `~/output/final_ui/auracast_mode.json`이 `building`으로 덮여, 이후 운영 스택이 그 모드를 읽는다.
3. nRF 직렬 잠금(`.nrf_serial.lock`)이 동시 설정을 막는다. 잠금 충돌 메시지가 나오면 다른 쪽이 설정 중이므로 기다린다.

## 3. 복귀 순서 (승인 후 실행)
1. 개발 UI에서 "정지" 후 `kill -INT <UI PID>` (강제 종료 금지). `aplay`와 Controller 종료, `/proc/asound/card2/pcm0p/sub0/status`와 BTD700 PCM이 `closed`인지 확인.
2. 모드 복구: 운영 스택의 모드 API로 `{"mode":"three_channel","language":"ko"}` 적용(= `nac stop → clear → 재설정(CHINESE/VIETNAMESE) → start`, 약 13초). 또는 운영 `start_sayfe.sh`가 `setup_auracast_zh_vi.py`로 동일 설정을 수행한다.
3. `~/output/final_ui/auracast_mode.json`이 `three_channel`, `nrf_state.json`이 `ok`인지 확인. 개발본이 덮어썼다면 보존본 `evidence/20261104/auracast_mode.json`(동일 내용)으로 비교.
4. 운영 스택 기동: `cd ~/SAYFE_TEAM_COPY_20261103 && ./start_sayfe.sh --check` 로 읽기 전용 확인 후 `./start_sayfe.sh` (nRF 재설정 확인 질문에 응답).
5. BTD700 이름/페어링을 시험 전 상태로 복원(변경했다면).

## 4. 복귀 후 정상 기준
* 수신기에 `CHINESE`, `VIETNAMESE`(및 BTD700 원래 이름) 표시.
* `nac show`: BIG0/1 `Streaming: true`, 이름 일치, preset `48_4_2`.
* 시험 문장: 한국어 PTT가 BTD700으로, 번역 결과 중국어가 BIG0으로, 베트남어가 BIG1로 들림. 긴급 이벤트(시험 승인 시)는 한국어·중국어·베트남어 3채널 모두.
* 운영/보존본 해시가 작업 전후 동일.
