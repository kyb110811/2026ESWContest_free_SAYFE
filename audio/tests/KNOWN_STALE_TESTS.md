# 단위 테스트 실행 결과와 알려진 불일치(KNOWN STALE) 테스트

2026-12-14, 이번 정리 작업에서 **공개용 사본**(`audio/`)을 격리 실행기(`bwrap`: 네트워크·장치 차단, 소스 읽기 전용, 시스템 Python 3.10 + Flask 3.0.3 복사본, 모델·torch 없음)에서
`tests/test_*.py` 73개 파일을 **파일 단위로** 실행했습니다(`python3 -m unittest discover -s tests -p <file>`; 이름이 같은 `scripts/test_*.py`와의 충돌을 피하기 위해 파일별 실행).
같은 방식으로 **원본 최종 소스**(`.../source`)도 실행해 결과를 비교했습니다.

## 요약

| 구분 | 테스트 파일 | 실행된 테스트 | 실패·오류 | 통과 파일 |
|---|---:|---:|---:|---:|
| GitHub 반영본(음원 제외 후) | 73 | 1106 | 206 | 32 |
| 원본 소스(비교용) | 73 | 1106 | — | 32 |

* 공개용 사본과 원본의 **파일별 결과가 동일**한 파일: 71/73개. 차이가 있는 파일은 아래 §3에 적었습니다.
* 이 환경에는 `torch`, `silero_vad`, `ctranslate2`, `transformers`, `bleak`, 모델·Piper·whisper 바이너리, 실제 장치가 **없습니다**. 따라서 "통과"는 **모델 없는 정적/모의 검증**이며 실제 하드웨어 동작 검증이 아닙니다.
* 런처 테스트 `workspace_launcher/test_demo_runtime.py`: 9개 중 6개 통과, 3개 실패(하위 케이스 9건).

## 1. 이 결과를 읽는 법 — 실패의 대부분은 사본 변환이 아니라 **최종 코드와 테스트의 시차**입니다

* 개발 기록상 2026-11-06 04:40(242개), 05:5x(369개) 회귀는 모두 통과였고, 이후 11-25~26에 `safety_web_final.py`, `fast_path.py`, `broadcast_view.py`, `broadcast_mode.py`, `demo_runtime.py` 등이 수정되었습니다.
* 확인된 원인(트레이스백 근거): 최종 UI가 `/api/state`의 `watchdog`·`nodes`를 더 이상 만들지 않아(`KeyError: 'watchdog'` / `'nodes'`) `test_watchdog_recovery_integration`, `test_vision_watchdog_ui`, `test_gas_watchdog_ui`, `test_final_ui_contract`, `test_ui_polling`의 해당 케이스가 실패합니다.
  최종 런처의 SOFTWARE_READY 판정에서 Vision/Gas/CONTROL 건강 조건이 제거되어 `test_demo_runtime.py`의 CONTROL 준비 판정 3개 테스트가 실패합니다.
* 그 밖의 `assertion / behaviour mismatch` 파일은 11-25~26 변경(방송 정책을 모든 출력으로 통일, building 모드 문구 등) 이후 갱신되지 않은 것으로 **추정**되나, 파일별 원인은 개별 조사하지 않았습니다.
* 요청에 따라 **핵심 코드와 테스트를 수정하지 않았습니다**(테스트를 맞춰 통과시키지 않음). 이 목록은 "최종 시연 코드가 어떤 계약을 바꿨는가"를 보여주는 근거 자료이기도 합니다.

* `FileNotFoundError: .../backup/...`, `.../output/th_replacement/...`, `.../output/gold22_live/...` 오류는 **원본 최종 소스에도 없는 과거 백업·출력 폴더**를 테스트가 요구하기 때문이며(원본 실행에서도 동일), 공개 사본에서 파일이 누락된 것이 아닙니다.

* **GitHub 반영본 추가 차이**: 배포 권한 미확인으로 `assets/fast_path/ko/worker_equipment_warning_fast.wav` 등 새 음원을 올리지 않아 `test_excavator_fast_response.py`에서 2건이 더 실패합니다(FileNotFoundError 1, 트리밍 파일 사용 단언 1). 개인 보관용 사본(음원 포함, 204건)과의 유일한 차이입니다. 원본 소스·사본 비교 결과와 그 밖의 파일별 결과는 모두 동일합니다.

## 2. 통과 파일

`test_auracast_pcm_queue.py`(8), `test_bluetooth_event_listener.py`(0), `test_control_ble_health.py`(20), `test_control_ble_service.py`(31), `test_control_heartbeat_health.py`(17), `test_control_heartbeat_receiver.py`(11), `test_control_vision_bridge.py`(11), `test_control_vision_envelope.py`(11), `test_control_vision_health.py`(18), `test_device_health.py`(25), `test_dev_runtime_paths.py`(4), `test_esp32_ble_receiver.py`(3), `test_esp32_ble_ui_service.py`(8), `test_fast_path_timing_and_recovery.py`(12), `test_gas_ble_diag.py`(9), `test_gas_status_fast_path.py`(15), `test_gas_watchdog.py`(11), `test_language_output_contract.py`(3), `test_priority1_stop_evacuate_gas_leak.py`(18), `test_safe_path_final_semantics.py`(8), `test_safety_fallback_phase2_roles.py`(9), `test_safety_fallback_phase4b_roles.py`(16), `test_safety_guard_phase1_roles.py`(8), `test_safety_guard_phase3_b1_conditions.py`(14), `test_safety_guard_phase4a_semantics.py`(22), `test_translation_history.py`(3), `test_ui_candidate_banner.py`(3), `test_ui_state_sync.py`(9), `test_vision_bridge.py`(6), `test_vision_heartbeat.py`(12), `test_vision_heartbeat_reconnect.py`(15), `test_vision_reset.py`(9)

## 3. 실패·오류가 있는 파일

| 파일 | 실행 | 실패 | 오류 | 분류(자동) | 첫 오류 줄 |
|---|---:|---:|---:|---|---|
| `test_audio_event_fast_path.py` | 30 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 'explosion_ko_warning.wav' != 'explosion_zh_warning.wav'` |
| `test_broadcast_mode.py` | 19 | 3 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: Tuples differ: ('CHINESE', 'VIETNAMESE') != ('104 CHINA', '104 VIETNAM')` |
| `test_broadcast_view.py` | 44 | 8 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: '전체 현장 작업자 접근 위험' != '208동 작업자 접근 위험'` |
| `test_building_routing.py` | 45 | 23 | 13 | assertion / behaviour mismatch (final-code drift) | `KeyError: 'zone_error'` |
| `test_construction_stt_recovery.py` | 25 | 8 | 1 | assertion / behaviour mismatch (final-code drift) | `FileNotFoundError: [Errno 2] No such file or directory: '/work/source/output/gold22_live/2` |
| `test_esp32_ble_auto_client.py` | 9 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 'AA:AA:AA:AA:AA:AA' != 'AA:BB:CC:DD:EE:02'` |
| `test_excavator_fast_response.py` | 29 | 3 | 1 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 2 != 3` |
| `test_fall_hazard_fast_path.py` | 3 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: Expected 'request_korean_fast_path' to not have been called. Called 1 time` |
| `test_fast_path_event_control.py` | 5 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: Lists differ: ['GAS[25 chars].wav', 'WORKER_IN_EQUIPMENT_ZONE.wav', 'WORKE` |
| `test_fast_path_ui_integration.py` | 34 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: Lists differ: ['explosion_ko_warning.wav', 'worker_equipment_warnin[29 cha` |
| `test_fast_path_ui_texts.py` | 15 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: None != '检测到作业人员靠近，设备停止，请立即离开危险区域。'` |
| `test_field_semantics_regression.py` | 233 | 41 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: '可以作业。' is not false` |
| `test_final_ui_contract.py` | 6 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: '"watchdog"' not found in 'from __future__ import annotations\n\nfrom flas` |
| `test_foreign_slots.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_foreign_slots` |
| `test_gas_watchdog_ui.py` | 8 | 0 | 1 | assertion / behaviour mismatch (final-code drift) | `KeyError: 'watchdog'` |
| `test_korean_auracast_preempt.py` | 6 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 199 != 0` |
| `test_offline_free_safety_regression.py` | 10 | 10 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: False is not true` |
| `test_phase3a_production_integration.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_phase3a_production_integration` |
| `test_phase3b2_full_sentence_fallback.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_phase3b2_full_sentence_fallback` |
| `test_piper_wav.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_piper_wav` |
| `test_ptt_outputs.py` | 20 | 10 | 2 | assertion / behaviour mismatch (final-code drift) | `TypeError: 'NoneType' object is not subscriptable` |
| `test_ru_th_nrf_routing.py` | 12 | 0 | 2 | env: model / binary / device / hardware gate | `FileNotFoundError: [Errno 2] No such file or directory: '/work/source/backup/ru_th_nrf_tes` |
| `test_stale_general_discard.py` | 5 | 3 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 'ok' != 'preempted_by_fast_path'` |
| `test_start_sayfe.py` | 35 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 'nac program_info "104 CHINA" 0 0' not found in ['nac stop', 'nac clear', ` |
| `test_thai_persistent_worker.py` | 15 | 0 | 2 | env: model / binary / device / hardware gate | `FileNotFoundError: [Errno 2] No such file or directory: '/work/source/backup/th_persistent` |
| `test_translation_candidates.py` | 15 | 3 | 5 | assertion / behaviour mismatch (final-code drift) | `FileNotFoundError: [Errno 2] No such file or directory: '/work/source/output/th_replacemen` |
| `test_translation_modes.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_translation_modes` |
| `test_translation_semantic_guard.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_translation_semantic_guard` |
| `test_translation_tts.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_translation_tts` |
| `test_tts_first_audio.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_tts_first_audio` |
| `test_tts_modes.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_tts_modes` |
| `test_ui_polling.py` | 1 | 0 | 1 | assertion / behaviour mismatch (final-code drift) | `KeyError: 'watchdog'` |
| `test_unchecked_fail_closed.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_unchecked_fail_closed` |
| `test_vad_stt_normalize.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_vad_stt_normalize` |
| `test_vad_stt.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_vad_stt` |
| `test_verified_site_translations.py` | 1 | 0 | 1 | env: missing package (torch/silero/ctranslate2/...) | `ImportError: Failed to import test module: test_verified_site_translations` |
| `test_vision_danger_event_fast_path.py` | 28 | 2 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 2 != 0` |
| `test_vision_risk_fast_path.py` | 29 | 1 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 1 != 0` |
| `test_vision_watchdog_ui.py` | 3 | 2 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 'NORMAL' != 'COMM_LOST'` |
| `test_voice_20261030_regression.py` | 18 | 4 | 0 | assertion / behaviour mismatch (final-code drift) | `AssertionError: 'ok' != 'translation_blocked'` |
| `test_watchdog_recovery_integration.py` | 22 | 17 | 18 | assertion / behaviour mismatch (final-code drift) | `KeyError: 'watchdog'` |

분류는 로그의 예외 종류로 자동 판정한 것이며(`env:` = 이 격리 환경에 없는 패키지/모델/장치/하드웨어 gate 때문, `assertion`= 동작·계약 불일치), 환경 문제와 코드 변경 문제를 섞어 센 숫자가 아닙니다.

### 원본과 공개본의 결과가 다른 파일

* `test_tts_first_audio.py`: 원본 1개 `===== Chinese =====` / 공개본 1개 `FAILED (errors=1)`
* `test_tts_modes.py`: 원본 1개 `===== Sequential =====` / 공개본 1개 `FAILED (errors=1)`

## 4. 런처 테스트 (`workspace_launcher/test_demo_runtime.py`)

실행 9개: 통과 6, 실패 3. 실패 테스트: `test_enabled_control_requires_live_direct_receiver`, `test_heartbeat_control_requires_receiver_file_source`, `test_vision_control_requires_selected_source_and_no_direct_ble`. 실패 원인은 위 §1(최종 `demo_runtime.py`가 CONTROL/Vision/Gas 건강을 준비 조건으로 쓰지 않음)입니다.

## 5. 재실행 방법

```bash
# 장치·모델이 없는 환경에서 파일별로 실행 (SAYFE_DEV_ENABLE_HARDWARE 는 설정하지 않음 = 하드웨어 차단)
cd audio
mkdir -p ../scratch_out
for f in tests/test_*.py; do
  PYTHONPATH=. SAYFE_OUTPUT_ROOT=$PWD/../scratch_out SAYFE_CACHE_ROOT=$PWD/../scratch_out/cache \
  python3 -m unittest discover -s tests -p "$(basename $f)"; done
```
원래 개발 때는 `RUN_ISOLATED.sh`(bubblewrap)로 실행했으며 이 스크립트는 원본 작업공간 경로를 가정합니다(`workspace_launcher/RUN_ISOLATED.sh`). UI JavaScript 시나리오(`tests/test_ui_polling.py`)는 `gjs`가 필요합니다.
