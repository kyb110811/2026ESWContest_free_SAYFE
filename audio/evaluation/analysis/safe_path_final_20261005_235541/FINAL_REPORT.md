# SAYFE Safe Path 최종 최적화 — 안전성 gate 중단 보고서

최종 판정: **NOT READY**. PHASE 0 백업 검증 및 PHASE 1 수정 후보 작성 후, PHASE 2의 전체 model-free regression에서 중단했다. canonical 재실행, 100개 번역 재감사, TTS 계측/최적화, A/B 재측정, unseen 전체 평가는 수행하지 않았다. 후속 성능이나 안전성 수치를 추정하여 성공으로 기록하지 않는다.

## [BACKUP]

- 백업: `backup/safe_path_final_before_20261005_235541/`
- tar: `/home/user/SAYFE_safe_path_final_before_20261005_235541.tar.gz`
- 179개 파일: 원본/복사본 SHA 및 tar 내부 파일 해시 검증 PASS.
- tar SHA256: `799e72ce41d8369de3cedf42119c2422d386545bb0e7f2643934c929696a4dff`
- `.git` 디렉터리는 비어 있으며 유효한 저장소가 아님. git init 수행하지 않음.
- 기존 audit 13개 파일을 모두 읽었고 `audit_input_sha256.txt`에 입력 해시를 기록했다.
- 최종 production은 백업과 179/179 일치. `source_sha256_before.txt`와 `source_sha256_after.txt` 동일. `before_after_diff.patch`는 빈 파일(최종 활성 소스 차이 없음).
- 미채택 수정안은 `candidate/`, `candidate_diff.patch`, `candidate_sha256.txt`에 보존.

## PHASE 1 원인 대조 및 수정 후보

| 대상 | 원인 분류 | 코드 근거 / 후보 조치 |
|---|---|---|
| N04 ZH/VI | NLLB semantic error, fallback semantic error, Guard coverage 부족 | no_entry 역할에 작업장 대상 검사가 없었음. 작업장/작업 현장의 대상 범위 검사 및 행동을 보존한 단위 fallback 추가 |
| N10 VI | terminology, Guard coverage 부족 | `_ROLE_ENTITIES`가 `công việc xây dựng lớn`를 중장비 작업으로 명시적으로 허용. 이 오역을 제거하고 중장비 작업 완료 전 진입금지 fallback 추가 |
| N13 ZH/VI | NLLB semantic error, Guard coverage 부족 | 아래 위치와 금지 행동을 같은 절 안에서 결합 검사. 전처리된 상부 표현에 대한 기존 fallback 지원을 보완 |
| N16/J20/J28 | STT source corruption | 전비/뷰러오지·바다/살람 오류를 다중 안전 문맥 anchor로 검출하여 강제 fail-closed. 원문 문장 alias 등록이나 추측 복구 없음 |
| J08/J13 | construction terminology normalization 이후 NLLB action/target loss, Guard 미검증 | 기존 unchecked fail-closed 유지. 이번 최소 수정 범위를 벗어난 의미 grammar는 확대하지 않음 |
| J09/J26 | NLLB target/location loss | 기존 block 유지. 주변/벽체 위치 관계는 후속 검증 전까지 해결됐다고 표시하지 않음 |
| J16 | ZH polarity inversion; VI Guard false positive | ZH block 유지, VI threshold/field gate 완화 없음 |
| J17 | NLLB target/action/sequence loss | 비계 이동 전 준비가 이동 명령으로 변경. 기존 block 유지 |
| N11/J01/J02/J06/J10/J14 | terminology/native naturalness | 기존 검토 필요 항목 유지. 원어민 확인을 완료했다고 표시하지 않음 |

Audit의 Critical ZH 7건(N13,N16,J08,J16,J17,J20,J28), VI 7건(N10,N13,N16,J08,J17,J20,J28), FN 4건(ZH N04; VI N04,N10,N13)을 전부 대조했다. blocked raw 후보의 Critical과 실제 송출 오류를 구분했다. raw 후보가 차단되었다는 이유만으로 Critical을 0으로 재분류하지 않았다.

수정된 production 파일은 `construction_stt_recovery.py`, `safety_guard.py`, `safety_fallback.py` 세 개뿐이며 현재 모두 복원 완료다. 모델, beam, threshold, Verified/Gold/alias 테이블, Fast Path, Auracast, Vision/Gas, UI, 시스템·패키지 설정은 수정하지 않았다. TTS phrase cache도 추가하지 않았다.

## [REGRESSION] 및 중단 원인

| 검증 | 결과 |
|---|---|
| 후보 focused | 26/26 PASS: 새 의미 테스트 5개 + 기존 production/fail-closed 21개 |
| 후보 전체 model-free | 522/526 PASS, 4 FAIL |
| 수정 전 전체 model-free | 517/521 PASS, 동일한 4 FAIL |
| canonical50 동일 WAV 재실행 | NOT RUN — gate 미충족 |
| ZH/VI 100 translation audit 재실행 | NOT RUN — gate 미충족 |
| unseen 전체 평가 | NOT RUN — PHASE 8 미진입 |

기존 model-free 실행기에 기존 phase1~4 Guard/fallback 및 production/unchecked suite를 추가하여 전체 521개를 실행했다. 후보는 새 테스트 5개를 더한 526개다. 기존 테스트를 제외하거나 assertion을 완화하지 않았다. 새로운 실패 이름은 0개지만 ALL PASS는 아니다.

동일한 실패 4개:

1. `test_translation_candidates.RemovedLanguageTests.test_legacy_nllb_functions_and_runtime_configuration_unchanged`: 과거 TH 교체 백업과 현재 NLLB 함수 AST가 다름. 현재의 full-sentence fallback 변경이 이미 기준선에 존재하며 이번 후보는 NLLB 파일을 수정하지 않았다.
2. `test_foreign_slots.RuntimeSlotTests.test_default_process_gold_and_general_results_match_backup`: 과거 백업은 일반 미검증 문장을 `ok`로 처리하나 현재는 `translation_blocked`. 현재 fail-closed를 이전 동작으로 되돌려 통과시킬 수 없다.
3. `test_foreign_slots.SlotDefinitionTests.test_ko_source_and_setup_commands_unchanged`: 과거 foreign_slots 백업과 현재 safety_guard 바이트가 다름. 수정 전에도 동일 실패.
4. `test_piper_wav.PiperWavTests.test_nllb_pcm_safety_and_ko_files_unchanged`: 과거 Piper 단계 백업과 현재 NLLB 바이트가 다름. 수정 전에도 동일 실패.

근거: `focused.log`, `model_free.log`, `baseline_model_free.log`. 최초 직접 unittest import는 CTranslate2 LD_LIBRARY_PATH 미지정으로 오류가 있었고, 정식 model-free 재실행은 기존 실행기의 dependency stubs를 재사용했다. 패키지를 설치하거나 모델을 시작하지 않았다.

이 결과는 후보로 새 동작 회귀가 생겼다는 증거는 아니지만, 사용자가 요구한 model-free ALL PASS 조건을 충족하지 않는다. 과거 단계 전용 동일성 테스트를 현재 안전 정책에 맞는 기준/행동 검사로 정비하는 후속 작업이 필요하다. 이번 실행에서는 테스트 기준을 바꿔 PASS를 만들지 않았다.

## [TRANSLATION]

재감사가 실행되지 않았으므로 개선 수치는 미확정이다. production을 복원했으므로 기존 문제도 해결된 상태로 배포되지 않았다.

| 지표 | 이전 audit | 후보 실측 AFTER |
|---|---:|---|
| ZH Critical | 7 | 미측정 |
| VI Critical | 7 | 미측정 |
| Guard FN | 4 | 미측정 |
| Guard FP | 1 | 미측정 |
| ZH OK / MINOR / MAJOR / REVIEW / BLOCKED | 30 / 5 / 1 / 4 / 10 | 미측정 |
| VI OK / MINOR / MAJOR / REVIEW / BLOCKED | 30 / 4 / 2 / 4 / 10 | 미측정 |

새 테스트에서 작업장 범위 축소, 중장비 대상 소실, 하부 위치의 잘못된 행동 결합, 불명확한 STT source 차단을 확인했다. 이것을 canonical Guard FN 4→0이나 100개 semantic audit 통과로 대체하지 않는다.

## [SAFETY]

| 경계 | focused mocked production tests | 신규 canonical 실측 |
|---|---:|---|
| unsafe → TTS | 0 | 미실행 |
| unchecked → TTS | 0 | 미실행 |
| blocked → TTS | 0 | 미실행 |
| one-language unsafe → either TTS | 0 | 미실행 |

테스트는 실제 STT/TTS 및 방송을 mock했다. 로그의 BROADCAST START 문구는 mock 테스트 출력이며 실제 송출이 아니다. 이번 실행에 실제 TTS 호출·PCM 계측은 없다.

## [SPEED] 3단계 비교

A/B는 기존 `benchmark/comparison/20261004_230109/old_vs_new_metrics.csv` 수치이며 이번 실행의 성과가 아니다. A와 B는 성공 모집단/안전 정책이 달라 순수한 동일조건 최적화 비교로 취급할 수 없다. B의 latency는 성공 40건 기준이다. C는 gate 중단으로 미측정이며 B 수치를 C 실측으로 복사하지 않았다.

| 지표(초) | A 구 Jetson Mean / P50 / P95 | B 최적화 전 Mean / P50 / P95 | C 이번 최적화 후 | A→B 평균 감소 |
|---|---|---|---|---|
| STT | 0.6335 / 0.6129 / 0.7202 | 0.6207 / 0.6273 / 0.7319 | 미측정 | 2.03% |
| Translation | 0.5207 / 0.4570 / 0.7029 | 0.3998 / 0.3801 / 0.5589 | 미측정 | 23.22% |
| Parallel TTS | 1.8470 / 1.8571 / 2.2741 | 1.5247 / 1.5199 / 1.8318 | 미측정 | 17.45% |
| ZH First Audio | 2.7043 / 2.6382 / 3.1675 | 2.3536 / 2.3598 / 2.7313 | 미측정 | 12.97% |
| VI First Audio | 2.6766 / 2.5914 / 3.2362 | 2.2759 / 2.2247 / 2.6751 | 미측정 | 14.97% |
| Both Ready | 2.8062 / 2.7434 / 3.2668 | 2.3986 / 2.4075 / 2.7835 | 미측정 | 14.52% |
| Complete E2E | 3.0016 / 2.9180 / 3.6798 | 2.5467 / 2.5009 / 3.0723 | 미측정 | 15.16% |

모든 B→C 개선율은 N/A. Mean/P50/P95 각각의 과거 A→B 개선율은 `three_stage_comparison.csv`에 보존했다. 2.3초 목표 달성 여부는 미검증이다.

## [RESOURCE]

| 지표 | A 구 Jetson | B 최적화 전 | C 이번 최적화 후 |
|---|---:|---:|---|
| CPU Mean / Peak | 50.34 / 100% | 48.93 / 100% | 미측정 |
| GPU Mean / Peak | 30.69 / 99% | 33.81 / 99% | 미측정 |
| RAM Peak | 6045.91 MB | 4724.37 MB | 미측정 |
| SWAP Peak | 469 MB | 0 MB | 미측정 |
| OOM | False* | False* | 미측정 |
| Corrected CER | 1.7640% | 0.7682% | 미측정 |

*기존 OOM 필드는 kernel detector가 아닌 완료 상태 기록이다. 신규 RAM 증가/PCM 손실/queue 이상 검증은 수행하지 않았다.

## [NATIVE REVIEW]

새 원어민 검수는 없음. 기존 audit의 미해결 검토 목록:

- ZH: N11, N13, N16, J01, J02, J08, J09, J13, J14, J16, J17, J20, J26, J28.
- VI: N11, N13, N16, J06, J08, J09, J10, J13, J14, J16, J17, J20, J26, J28.

이 목록에는 명백한 MAJOR/Critical 및 blocked도 포함된다. 원어민 검토 대상으로 나열했다는 이유로 해당 오류를 REVIEW_REQUIRED로 낮추지 않았다.

## [ROLLBACK]

이미 복원 완료: 후보 파일을 `candidate/`에 보존한 뒤 `rollback.patch`를 apply_patch로 적용했다. 신규 활성 테스트·실행기 두 파일도 후보 폴더에 보존하고 활성 위치에서 제거했다. 사용자 파일은 삭제하지 않았다. 백업/이전 benchmark는 그대로 보존했다.

현재 상태 검증:

```bash
cd /home/user/construction_safety
sha256sum -c backup/safe_path_final_before_20261005_235541/source_sha256_before.txt
```

나중에 이 후보만 다시 적용한 상태에서 원복할 때, 실행 중인 Safe Path 처리를 먼저 종료하고 아래 세 원본을 복원한 후 SHA를 검증한다. 이 명령은 이 후보 이후 추가된 변경이 없을 때에만 사용한다.

```bash
cd /home/user/construction_safety
cp -p backup/safe_path_final_before_20261005_235541/src/stt/construction_stt_recovery.py src/stt/construction_stt_recovery.py
cp -p backup/safe_path_final_before_20261005_235541/src/translation/safety_guard.py src/translation/safety_guard.py
cp -p backup/safe_path_final_before_20261005_235541/src/translation/safety_fallback.py src/translation/safety_fallback.py
sha256sum -c backup/safe_path_final_before_20261005_235541/source_sha256_before.txt
```

## [FINAL DECISION]

- Translation improvement: **REJECT** — 채택 조건 미충족. 후보 보존, production 원복.
- TTS optimization: **REJECT** — 안전성 gate 미통과로 시도하지 않음.
- Safe Path final production: **NOT READY**.

PHASE 3 이후 작업 및 Fast Path / Auracast / Vision / Gas / UI 작업으로 진행하지 않았다.
