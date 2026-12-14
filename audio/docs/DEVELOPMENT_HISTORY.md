# 개발 이력 · 기존 GitHub `audio/`와 최종본의 차이

날짜는 폴더·파일 이름과 파일 수정 시각에서 확인한 값입니다. 커밋 이력이 없는 로컬 작업 복사본 기반이라 **정확한 작업 순서는 파일 시각으로만 추정**했습니다.

## 1. 기존 GitHub `main` 의 `audio/` (기준 커밋 `5966edd`)

33개 파일: Safe Path(VAD→Whisper→보정→NLLB→Guard/Fallback→Piper→Auracast), Fast Path(`fast_path.py`), BLE Gas 수신기(`esp32_ble_receiver.py`),
RFCOMM 이벤트 수신기, 구형 UI(`src/ui/safety_web.py`, 포트 5000), `run_ui_demo.sh`, 경고 음원 6개, `README.md`, `requirements.txt`.

### 최종본과의 차이 (파일 단위)

| 구분 | 내용 |
|---|---|
| 동일 | 경고 음원 6개, `data/old_test_audio/stt_test.wav`, `sayfe_header.png`, `__init__.py` 4개 |
| 수정 | 아래 표(최종 소스 기준 +추가/−삭제 행 수, `diff` 결과) |
| 최종 소스에 **없는** GitHub 파일 | `README.md`, `requirements.txt` — 이번 정리에서 새 `README.md`·`requirements.txt`로 대체하고, 기존 README 본문은 `docs/dev_docs/legacy_github_audio_README.md`로 보존 |
| GitHub에 **없던** 최종 모듈 | `src/watchdog/vision_heartbeat.py`, `src/ui/{safety_web_final,broadcast_view,device_health,vision_bridge,vision_reset,translation_history}.py`, `src/audio/{broadcast_mode,btd700_ipc,foreign_slots}.py`, `src/events/{fast_path_journal,fast_path_timing}.py`, `src/sensors/{audio_event,gas_status,vision_risk,vision_danger_event}_fast_path.py`, `esp32_ble_auto_client.py`, `esp32_ble_ui_service.py`, `control_ble_service.py`, `src/stt/construction_stt_recovery.py`, `src/translation/{command_semantics,field_semantics,language_support}.py`, `src/tts/*`, `src/runtime_paths.py`, 점검·시험 스크립트, 단위 테스트 73개 |

| 파일 (GitHub main `audio/`) | 최종본과 비교 | +추가행 | −삭제행 |
|---|---|---:|---:|
| `README.md` | GH에만 있음(최종 소스에 없음) |  |  |
| `assets/fast_path/ko/gas_ko_warning.wav` | 동일 |  |  |
| `assets/fast_path/ko/worker_equipment_warning.wav` | 동일 |  |  |
| `assets/fast_path/vi/gas_vi_warning.wav` | 동일 |  |  |
| `assets/fast_path/vi/worker_equipment_warning.wav` | 동일 |  |  |
| `assets/fast_path/zh/gas_zh_warning.wav` | 동일 |  |  |
| `assets/fast_path/zh/worker_equipment_warning.wav` | 동일 |  |  |
| `data/old_test_audio/stt_test.wav` | 동일 |  |  |
| `requirements.txt` | GH에만 있음(최종 소스에 없음) |  |  |
| `run_ui_demo.sh` | 수정 | 36 | 10 |
| `scripts/setup_auracast_zh_vi.py` | 수정 | 14 | 38 |
| `scripts/ui_gpu_worker.py` | 수정 | 368 | 142 |
| `scripts/ui_mic_controller.py` | 수정 | 119 | 56 |
| `src/audio/__init__.py` | 동일 |  |  |
| `src/audio/auracast_output.py` | 수정 | 168 | 55 |
| `src/audio/korean_auracast_output.py` | 수정 | 173 | 12 |
| `src/events/__init__.py` | 동일 |  |  |
| `src/events/bluetooth_event_listener.py` | 수정 | 33 | 7 |
| `src/safety/construction_rules.py` | 수정 | 103 | 11 |
| `src/safety/fast_path.py` | 수정 | 734 | 29 |
| `src/safety/normalizer.py` | 수정 | 58 | 6 |
| `src/sensors/esp32_ble_receiver.py` | 수정 | 386 | 10 |
| `src/stt/__init__.py` | 동일 |  |  |
| `src/stt/vad_engine.py` | 수정 | 20 | 8 |
| `src/stt/whisper_engine.py` | 수정 | 30 | 17 |
| `src/translation/nllb_engine.py` | 수정 | 265 | 46 |
| `src/translation/safety_fallback.py` | 수정 | 541 | 85 |
| `src/translation/safety_guard.py` | 수정 | 754 | 38 |
| `src/translation/safety_preprocessor.py` | 수정 | 205 | 14 |
| `src/translation/verified_site_translations.py` | 수정 | 241 | 32 |
| `src/ui/__init__.py` | 동일 |  |  |
| `src/ui/safety_web.py` | 수정 | 42 | 19 |
| `src/ui/static/sayfe_header.png` | 동일 |  |  |

## 2. 단계별 개발 이력 (파일·폴더 이름과 수정 시각 기준)

| 시기 | 확인된 작업(근거) |
|---|---|
| 2026-08-14 ~ 08-30 | STT 정규화·Safety Guard·Preprocessor 반복 수정 (`*_before_*_20260814/15/16.py` 백업 다수), Auracast 출력·Piper PCM 스트리밍·선점 도입 (`auracast_output_before_*`), Whisper 환각 가드·도메인 prompt |
| 2026-09-22 ~ 09-29 | 50문장 녹음·평가 도구(`record_50_sentences.py`, `benchmark/`), nRF Auracast ZH/VI 설정 시험 로그(`sayfe_stt_recovery_test_20260929.log`, `sayfe_cal3_retest_20260929.log`), CTranslate2·whisper.cpp Jetson 빌드(`ct2_build.log`, `whisper_build.log`) |
| 2026-10-03 ~ 10-06 | 번역 감사·벤치마크(`analysis/full_safe_path_audit_*`, `benchmark/comparison/*`, `benchmark/translation_audit`), Safe Path 최종 후보·회귀 게이트(`analysis/safe_path_*`), Gas Watchdog 후보 개발(`sayfe_workspaces/gas_watchdog_20261006`, 모델 없는 시험 통과 기록) |
| 2026-10-07 | 일반 라우팅 후보(`general_routing_20261007_*`) |
| 2026-10-27 | 자유발화 평가 설계(`SAYFE_FREE_SPEECH_EVAL_20261027`)·예비 평가(`SAYFE_PRELIM_EVAL_20261027`)·Safety Guard·KO 선점 작업 폴더 — **자유발화 평가는 완료되지 않음**(§3) |
| 2026-10-29 ~ 10-31 | 전체 백업, 최종 UI·CONTROL 대시보드 패키지(`SAYFE_FINAL_CONTROL_DASHBOARD`, `SAYFE_final_UI_20261031*`) |
| 2026-11-01 ~ 11-05 | 결선 개발본, UI 변경 백업 다수(`SAYFE_UI_BACKUP_20261105_*`: 사이트 라우팅 UI·레이아웃 v3·버튼·상태 배너·긴급 확대·장치 글꼴), 3채널 기준 보존(`SAYFE_3CH_BASELINE_PRESERVED_20261105`), building 모드(208동/104동), Fast Path 저널·BTD700 IPC·Zone routing |
| 2026-11-06 00:50 | "지금 UI를 최종"으로 지정한 스냅샷(`FINAL_SNAPSHOT_20261106_0050`) |
| 2026-11-06 | **Watchdog 정상 복구 표시** 구현·격리 검증(242개) → 실행 전환(04:55, 기존 프로세스 6개 종료·출력 167개 이관·`output_finals_20261106` 사용) → Vision 경유 CONTROL 연동(8766, 369개 회귀) → 현장 재확인(06:08~06:14). VAD 사본에서 시작 프레임 중복 저장 1줄 수정(`evidence/demo_feature_audit/vad_fix.diff`) |
| 2026-11-25 ~ 11-26 | 최종 시연 전 수정: `fast_path.py`, `broadcast_view.py`, `broadcast_mode.py`, `ui_mic_controller.py`, `ui_gpu_worker.py`, `btd700_ipc.py`, `korean_auracast_output.py`, `audio_event_fast_path.py`, `esp32_ble_auto_client.py`, `nllb_engine.py`, `safety_web_final.py`, `demo_runtime.py`, `demo.env` — **방송 정책을 이벤트·구역과 무관한 BTD700+BIG0+BIG1 전체 출력으로 통일**, UI 장치 링크 경보 승격 중단(§WATCHDOG 5). `demo_runtime.py`는 11-26 20:05 버전(`... copy` 폴더, 개인 보관)에서 20:42 최종본으로 바뀌며 **포그라운드 유지·Ctrl+C 정상 종료(`stop_demo_ui`)가 추가되고 SOFTWARE_READY 판정에서 Vision/Gas/CONTROL 건강 조건이 빠졌다**. 이 시기 변경에 대한 별도 문서나 테스트 갱신 기록은 없음 |
| 2026-12-09 ~ 12-11 | 시연 로그 기록(`events.jsonl`, `safe_path_log.csv`, `fast_path_timing.jsonl`, `gas_ble_auto.log`) — 이후 소스 변경 흔적 없음(마지막 소스 수정 2026-11-26) |

원본 대비 변경분: 2026-11-05 기준선(`SAYFE_ZONE_ROUTING_DEV_20261105`)→최종 소스의 `diff`(src/scripts/tests 20개 파일 변경)는 개인 보관 아카이브의 `analysis_out/zone_routing_to_final_src.diff`에 있습니다.
2026-11-06 개발본 변경분은 `evaluation/results/...`가 아니라 아카이브 `02_evidence/development_changes.diff`에 있습니다.

## 3. 실패 사례와 개선 과정 (기록으로 확인된 것만)

| 사례 | 근거 | 조치 |
|---|---|---|
| 번역 Safety Guard — NLLB 원시 번역의 안전 통과율이 낮음(50문장: 중국어 28 %, 베트남어 46 %, 둘 다 28 %) | `benchmark/translation/translation_metrics_summary.txt` | Safety Guard·Fallback 도입 후 같은 50문장에서 최종 안전 통과 50/50(100 %); fallback 사용 36/50(72 %) |
| STT 원시 인식 오차(50문장 낭독 기준) | `benchmark/stt/stt_metrics_summary.txt` | 현장어 보정으로 CER 4.88 % → 1.76 %, WER 18.73 % → 12.03 %(50문장 평균) |
| 가스 센서 미수신(전원 꺼짐) | `docs/project_reports/DEMO_TRANSITION_REPORT.md` | 현장 전원 투입 후 Notify NORMAL 자동 복구 확인, 과거 EOF 문자열을 장애로 오인하지 않도록 수정 |
| VAD 시작 프레임 중복 저장 | `evaluation/results/demo_feature_audit/vad_fix.diff` | 사본에서 1줄 제거, 음성 회귀 18개 통과 |
| UI가 CONTROL을 "상태 확인 불가"로만 표시(연동 누락+실제 BLE 장애 동시) | `docs/project_reports/CONTROL_STATUS_DIAGNOSIS.md` | Vision heartbeat 경유 연동(8766) 구현, 369개 회귀 |
| 격리 테스트에서 BLAS 경로·CSS 기대값·게이트 모의 불일치 | `evaluation/results/regression/initial_regression.json`, `docs/project_reports/VALIDATION_REPORT.md` | 격리 실행기·테스트 기대값 정정(CSS 자체는 변경하지 않음) |
| 자유발화 평가 `capture_exited_before_microphone_ready` 반복 실패 | 아카이브 `SAYFE_FREE_SPEECH_EVAL_20261027/auto_failures.jsonl` | 평가 미완료로 종료(공개 수치 없음) |
| 2026-11-06 이후 UI 변경으로 일부 테스트가 낡음 | `tests/KNOWN_STALE_TESTS.md` | **갱신하지 않음**(원본 보존 우선) — 목록과 원인 문서화 |
