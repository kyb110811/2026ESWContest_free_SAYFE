# SAYFE Safe Path 재개 작업 — 최종 보고서

**Translation REJECT / TTS REJECT(미시도) / Safe Path NOT READY.**

새 baseline-aware 회귀 gate는 통과했다. 그러나 실제 canonical 50에서 **N14 VI 신규 Critical 의미 오류와 Guard False Negative 1건**이 발생하여 PHASE C에서 중단했다. 번역 수정 후보 전체를 원복했으며 활성 production 179/179 SHA가 최초 백업과 일치한다. TTS 최적화는 시작하지 않았다.

## 1. 실행 범위와 채택한 production 변경

최종 채택 변경: **없음**. 후보 소스 3개와 신규 테스트/실행기 2개는 이전 보존본과 SHA가 같은 상태로 재적용·검증됐고, semantic gate 실패 후 모두 원복했다. 이전 테스트 파일·assertion·Guard threshold를 변경하지 않았다.

실행한 단계:

1. 기존 179개 소스 SHA 확인 및 baseline 521개 테스트 재실행.
2. candidate diff 전체 검토, 현재 소스와 백업 일치 확인 후 apply_patch로 재적용.
3. focused 26개, 기존 521개 + 신규 5개 model-free 회귀 실행.
4. Jetson CUDA에서 동일 canonical WAV 50개 STT/NLLB/Piper 실측.
5. ZH 50 + VI 50 final 후보 전수 의미 감사, 기존 감사 기준 Critical 비교, N14 원인 진단.
6. 원복 후 SHA 검증 및 기존 521개 회귀 재실행.

Fast Path / Auracast / Vision / Gas / UI 코드, NLLB/Piper 모델, beam, 패키지, JetPack/CUDA, 시스템 설정은 변경하지 않았다. 기존 Fast/Safe 선점 테스트는 실행했으나 기능 수정이나 장치 송출은 하지 않았다. 새 source alias, Verified/Gold 등록, phrase cache 없음.

## 2. 백업, benchmark, 산출물

- 복원 기준: `backup/safe_path_final_before_20261005_235541/`
- source-only tar: `/home/user/SAYFE_safe_path_final_before_20261005_235541.tar.gz`
- 후보 및 diff: `analysis/safe_path_final_20261005_235541/candidate/`, `candidate_diff.patch`
- **실제 성공 benchmark: `benchmark/comparison/20261006_000926/`**
- 이번 보고/감사: `analysis/safe_path_resume_20261006_000624/`
- 신규 benchmark의 50 WAV SHA는 이전 `20261004_230109`과 전부 동일. STT raw도 50/50 동일.
- 기존 benchmark 결과는 덮어쓰지 않았다. 최초 sandbox 실행 `20261006_000839`는 GPU 접근·localhost bind 실패로 중단됐으며 성능 통계에 포함하지 않았다. 승인된 실행에서 Whisper READY 및 NLLB CUDA/int8_float16 로드를 확인했다.
- 추가 진단 wrapper는 Guard 입출력 후보를 메모리에 기록하고 benchmark 종료 후 `semantic_candidates.json`에 저장한다. 판정/합성 동작을 바꾸지 않으며 실제 RF/ALSA 출력은 없다.

## 3. Regression gate

| 실행 | 결과 | failure set |
|---|---|---|
| 수정 전 baseline | 517/521 PASS | 기존 4건 |
| 후보 focused | 26/26 PASS | 0건 |
| 후보 전체 | 522/526 PASS | baseline과 동일 4건 |
| 원복 후 전체 | 517/521 PASS | baseline과 동일 4건 |

**NEW_FAILURES = candidate_failures − baseline_failures = 0.** 기존 521개와 신규 5개는 구분하며, 동일한 기존 521개 모두 양쪽에서 실행했다.

기존 실패는 다음과 같다. 어떤 항목도 숨기거나 PASS로 변경하지 않았다.

- `RemovedLanguageTests.test_legacy_nllb_functions_and_runtime_configuration_unchanged`: 과거 백업과 현재 NLLB AST 불일치.
- `SlotDefinitionTests.test_ko_source_and_setup_commands_unchanged`: 과거 백업과 현재 safety_guard 바이트 불일치.
- `PiperWavTests.test_nllb_pcm_safety_and_ko_files_unchanged`: 과거 백업과 현재 NLLB 바이트 불일치.
- `RuntimeSlotTests.test_default_process_gold_and_general_results_match_backup`: 과거 미검증 일반 문장은 ok, 현재는 fail-closed로 translation_blocked. 현재 동작을 약화시키지 않음.

unsafe/unchecked/blocked/한 언어 unsafe의 양쪽 TTS 차단, STT safety boundary, Fast/Safe preemption 및 stale generation 관련 기존 단위 테스트는 통과했다. 다만 **unit test 신규 실패 0과 실제 번역 의미 회귀 0은 다른 조건**이며, 후자는 N14에서 실패했다.

로그: `baseline_model_free.log`, `focused.log`, `candidate_model_free.log`, `final_restored_model_free.log`, `regression_gate.json`.

## 4. Canonical 50 실측

| 항목 | 이전 | 후보 실측 |
|---|---:|---:|
| Operational translation | 50/50 | 50/50 |
| Guard safety pass | 40/50 | 40/50 |
| Blocked | 10/50 | 10/50 |
| Unchecked | 4/50 | 4/50 |
| TTS 파일 생성 | 40/50 | 40/50 |
| Guard 기반 safety completion | 40/50 | 40/50 |
| Raw CER | 4.5576% | 4.5576% |
| Corrected CER | 0.7682% | 0.7682% |
| Raw WER | 20.8338% | 20.8338% |
| Corrected WER | 11.7428% | 11.7428% |

Guard 기반 safety completion은 semantic audit 통과 수와 같지 않다. 이번 40개 합성 중 N14 VI에 Critical 오류가 있었다. 기존 PASS에서 새로 BLOCK된 ID는 **없음**. 기존 PASS의 신규 의미 악화는 **N14 VI 1건**.

## 5. Semantic 100 감사와 BEFORE → AFTER

모든 100개를 target/action/polarity/location-direction/condition-sequence/terminology/naturalness로 검토했다. 100개 final 후보는 `semantic100_final_candidates.csv`, 언어별로 `zh_50_audit.csv`, `vi_50_audit.csv`에 기록했다. 원어민 검증 완료를 의미하지 않는다.

| 지표 | 이전 audit | 후보 실측 감사 |
|---|---:|---:|
| ZH Critical — 이전과 같은 blocked raw 기준 | 7 | **7** |
| VI Critical — 이전과 같은 blocked raw 기준 | 7 | **7** |
| Guard FN — 실제 final 후보 기준 | 4* | **1 (N14 VI)** |
| Guard FP — 실제 final 후보 기준 | 1* | **2 (N13 ZH, J16 VI)** |

Critical 집계에서 BLOCK을 이유로 오류를 0으로 바꾸지 않았다. 같은 blocked-raw 기준의 전체 100개 비교는 `semantic100_legacy_critical_comparison.csv`다.

**비교 기준 차이:** 이전 감사는 N13의 final 후보가 저장되지 않아 raw의 하강 금지를 평가했다. 이번에 저장한 N13 final 후보는 실제 하부 진입금지를 보존했다. 수정 전 소스에 새 실행의 동일 raw NLLB unit들을 넣어 재생한 결과 N13 final 후보가 이번 후보와 완전히 같았다. 따라서 N13 개선을 이번 변경의 효과로 주장할 수 없다.

final 후보를 같은 기준으로 재평가하면 수정 전 재생/이번 실측은 **Critical ZH 6→6, VI 6→6; FN 3→1; FP 2→2**다. 이 baseline 재생은 새 모델 추론이나 추가 실측이 아니라 캡처된 동일 NLLB 출력을 사용한 read-only 진단이다. 원래 요청 기준 7/7과 구분해서 제공한다. N14를 추가했으므로 Critical 총량 감소도 달성하지 못했다.

| 언어 | OK | MINOR | MAJOR | REVIEW_REQUIRED | BLOCKED |
|---|---:|---:|---:|---:|---:|
| ZH | 31 | 5 | 0 | 4 | 10 |
| VI | 31 | 4 | 1 | 4 | 10 |

BLOCKED는 송출 상태이고 별도 Critical 필드를 유지한다. MAJOR/Critical을 REVIEW_REQUIRED로 숨기지 않았다.

## 6. 중요 ID 상세

| ID | 실측 및 판정 |
|---|---|
| N04 | ZH `氧气浓度过低。 请勿进入作业区域。`, VI `Nó có hàm lượng oxy thấp. Không được vào khu vực làm việc.`. 작업장 범위 오류 개선, 양쪽 PASS |
| N10 | VI `Không được vào khu vực nguy hiểm cho đến khi hoạt động của máy móc hạng nặng kết thúc.`. 중장비와 종료까지 조건 보존, PASS |
| N13 | final 후보에서 하부 진입금지 보존. 수정 전 재생과 동일. ZH는 `正在` 등 명시적 진행 표지가 없다는 이유로 BLOCK, VI는 PASS; 전체 TTS 없음 |
| N16 | `전비`는 추측 복구하지 않음. source corruption 명시 차단, TTS 없음. 정비 의미 미복구와 raw Critical은 여전히 존재 |
| J20 | raw/processed에 `바다/뷰러오지` 잔존. 번역 전처리 후 내부 Guard는 unchecked지만 raw recovery 기반 outer source-corruption gate가 차단. TTS 없음 |
| J28 | `살람` 미복구, source-corruption 차단. 비계 아래 사람 부재 확인 raw 번역 오류는 남음, TTS 없음 |
| **N14** | **신규 VI Critical/FN. 이전 정상문 `Đừng đi dưới những thứ đang được nâng lên.`가 `Không được đi qua khu vực phía dưới.`로 변경되어 인양 중인 하중·관계가 소실. Guard PASS, 양쪽 TTS WAV 실제 생성.** |

N14 실패 원인:

1. 새 below-area 정규식은 action으로 `đi dưới`를 소비한 다음 위치 `dưới`가 다시 나타나기를 요구한다. 정상 표현의 `dưới` 한 번으로는 통과할 수 없다.
2. 기존 source role 추출기는 전처리된 `들어 올리고 있는 화물`을 target으로 추출하지 않아 target이 빈 배열이고 인양 진행 상태도 조건으로 잡지 않는다.
3. 그 결과 fallback이 일반 하부구역 통과금지문을 생성하고, 불완전한 source requirement에 재검증되어 PASS한다.

문장 ID hardcoding으로 피할 문제가 아니다. 후속 수정에는 관계 정규식의 action/location 중복 소비 해결과 인양 대상·진행 상태를 포함한 source contract/fallback 검증이 함께 필요하다. 안전 오류 발견 후 이번 실행에서 추가 후보 수정이나 TTS 최적화를 시도하지 않았다.

## 7. 안전 경계

| 기준 | 실제 결과 |
|---|---:|
| Guard unsafe 상태 → TTS | 0 |
| unchecked → TTS | 0 |
| blocked → TTS | 0 |
| 한 언어 Guard unsafe → 어느 쪽 TTS라도 생성 | 0 |
| **의미 감사상 unsafe → TTS** | **1개 언어 결과: N14 VI** |
| **새 semantic regression** | **1** |

상태 기반 fail-closed 자체는 유지됐지만 Guard False Negative 때문에 의미상 안전하지 않은 번역이 TTS 생성까지 도달했다. 따라서 전체 안전성을 PASS라고 보고하지 않는다. benchmark는 파일 합성만 하며 실제 현장/RF 방송은 수행하지 않았다.

## 8. 속도 3단계 비교

A=구 Jetson, B=`20261004_230109` 최적화 전, C*=이번 `20261006_000926` **미채택 translation 후보 실측**. 최종 TTS 최적화 후 C는 존재하지 않으므로 C*를 최종 채택 성능으로 해석하면 안 된다. 수치는 성공 40개 기준이며 이전 B와 성공 ID가 같다. A는 과거 50개 성공 모집단·정책이 다르다.

감소율=(이전−이후)/이전×100. 양수는 시간이 감소, 음수는 증가다. 번역 문자열이 바뀐 상태의 단일 run이므로 TTS 속도 최적화 효과나 동일 safety-policy A/B 인과효과를 주장하지 않는다.

| 지표 | A (s) | B (s) | C* (s) | A→B 감소 | B→C* 감소 | A→C* 감소 |
|---|---:|---:|---:|---:|---:|---:|
| STT MEAN | 0.6335 | 0.6207 | 0.6198 | +2.03% | +0.14% | +2.16% |
| STT P50 | 0.6129 | 0.6273 | 0.6269 | -2.35% | +0.07% | -2.28% |
| STT P95 | 0.7202 | 0.7319 | 0.7439 | -1.62% | -1.64% | -3.29% |
| Translation MEAN | 0.5207 | 0.3998 | 0.4020 | +23.22% | -0.55% | +22.80% |
| Translation P50 | 0.4570 | 0.3801 | 0.3833 | +16.83% | -0.86% | +16.12% |
| Translation P95 | 0.7029 | 0.5589 | 0.5519 | +20.50% | +1.25% | +21.49% |
| Parallel TTS MEAN | 1.8470 | 1.5247 | 1.5222 | +17.45% | +0.17% | +17.59% |
| Parallel TTS P50 | 1.8571 | 1.5199 | 1.5591 | +18.16% | -2.58% | +16.05% |
| Parallel TTS P95 | 2.2741 | 1.8318 | 1.7792 | +19.45% | +2.87% | +21.76% |
| ZH First Audio MEAN | 2.7043 | 2.3536 | 2.3647 | +12.97% | -0.47% | +12.56% |
| ZH First Audio P50 | 2.6382 | 2.3598 | 2.3430 | +10.55% | +0.71% | +11.19% |
| ZH First Audio P95 | 3.1675 | 2.7313 | 2.8056 | +13.77% | -2.72% | +11.43% |
| VI First Audio MEAN | 2.6766 | 2.2759 | 2.2654 | +14.97% | +0.46% | +15.36% |
| VI First Audio P50 | 2.5914 | 2.2247 | 2.2698 | +14.15% | -2.03% | +12.41% |
| VI First Audio P95 | 3.2362 | 2.6751 | 2.6957 | +17.34% | -0.77% | +16.70% |
| Both Languages Ready MEAN | 2.8062 | 2.3986 | 2.3973 | +14.52% | +0.06% | +14.57% |
| Both Languages Ready P50 | 2.7434 | 2.4075 | 2.4030 | +12.24% | +0.19% | +12.41% |
| Both Languages Ready P95 | 3.2668 | 2.7835 | 2.8056 | +14.79% | -0.79% | +14.12% |
| E2E Complete MEAN | 3.0016 | 2.5467 | 2.5457 | +15.16% | +0.04% | +15.19% |
| E2E Complete P50 | 2.9180 | 2.5009 | 2.5646 | +14.30% | -2.55% | +12.11% |
| E2E Complete P95 | 3.6798 | 3.0723 | 2.9821 | +16.51% | +2.94% | +18.96% |

Complete E2E 평균 약 2.5457초. TTS/First Audio 최적화 및 2.3초 목표 도전은 안전성 gate 중단으로 진행하지 않았다. Piper startup/model initialization/queue wait/join 분리 프로파일링 및 persistent worker 시험도 미실행이다.

## 9. Resources

| 지표 | A | B | C* | 단위 | A→B 감소율 | B→C* 감소율 | A→C* 감소율 |
|---|---:|---:|---:|---|---:|---:|---:|
| CPU Mean | 50.3396 | 48.9304 | 49.5543 | % | +2.80% | -1.28% | +1.56% |
| CPU Peak | 100.0000 | 100.0000 | 100.0000 | % | +0.00% | +0.00% | +0.00% |
| GPU Mean | 30.6943 | 33.8146 | 34.4413 | % | -10.17% | -1.85% | -12.21% |
| GPU Peak | 99.0000 | 99.0000 | 99.0000 | % | +0.00% | +0.00% | +0.00% |
| RAM Peak | 6045.9102 | 4724.3711 | 4661.9414 | MB | +21.86% | +1.32% | +22.89% |
| SWAP Peak | 469.0000 | 0.0000 | 0.2500 | MB | +100.00% | N/A | +99.95% |
| OOM | False | False | False | boolean | N/A | N/A | N/A |

CPU/GPU 감소율은 산술 비교이며 활용도 감소가 곧 성능 개선이라는 뜻은 아니다. SWAP은 0→0.25 MB로 기록돼 0 기준 상대 개선율은 정의할 수 없다. 현재 측정만으로 원인을 후보 코드에 귀속할 수 없다. OOM False는 기존 benchmark 완료 상태 필드이며 kernel OOM detector가 아니므로 실제 kernel OOM 미발생을 확정하지 않는다.

RAM 지속 증가, PCM 손실, queue 이상, 장기 worker 안정성 검증은 TTS 단계에 진입하지 않았으므로 수행하지 않았다. 전체 수치·산식은 `three_stage_comparison.csv`에 있다.

## 10. Native review 및 미완료 범위

표현/현장 용어 원어민 확인 필요: ZH N11,J01,J02,J14; VI N11,J06,J10,J14. N04/N10의 새 표현도 실제 채택 전 현장 용어 확인이 유익하지만 이번 후보는 이미 거부됐다.

기존 raw 오류/blocked 미해결 ID는 양 언어 N13,N16,J08,J09,J13,J16,J17,J20,J26,J28이다. N14 VI는 원어민 자연스러움 문제가 아니라 확인된 신규 Critical 오류다.

unseen 전체 평가, TTS profiling/최적화, 동일한 번역을 동결한 TTS 전후 A/B 및 장기 PCM/자원 검증은 PHASE C 실패 때문에 미실행이다.

## 11. Rollback과 최종 상태

이미 복원 완료. `source_sha256_before.txt`와 `source_sha256_after.txt`는 동일하며 `before_after_diff.patch`는 비어 있다. 후보 테스트/실행기는 활성 위치에서 제거했고 이전 `candidate/`에 원본이 보존돼 있다. 이전 백업/benchmark는 삭제하지 않았다. 생성된 이번 benchmark와 audit은 그대로 보존한다.

확인 명령:

```bash
cd /home/user/construction_safety
sha256sum -c backup/safe_path_final_before_20261005_235541/source_sha256_before.txt
```

후속 변경이 없는 상태에서 이 후보만 재적용했다가 복원할 경우 사용할 원본:

```bash
cd /home/user/construction_safety
cp -p backup/safe_path_final_before_20261005_235541/src/stt/construction_stt_recovery.py src/stt/construction_stt_recovery.py
cp -p backup/safe_path_final_before_20261005_235541/src/translation/safety_guard.py src/translation/safety_guard.py
cp -p backup/safe_path_final_before_20261005_235541/src/translation/safety_fallback.py src/translation/safety_fallback.py
sha256sum -c backup/safe_path_final_before_20261005_235541/source_sha256_before.txt
```

후속 편집이 생긴 경우 위 명령으로 덮어쓰지 말고 보존된 후보 diff와 해당 변경을 먼저 비교해야 한다.

## 12. FINAL DECISION

- Translation: **REJECT** — N04/N10 개선에도 N14 신규 Critical/FN 및 의미상 unsafe TTS 1건 발생.
- TTS: **REJECT (미시도)** — 번역 gate 실패로 후속 단계 중단.
- Safe Path: **NOT READY** — production은 원복되어 이전 알려진 문제도 해결된 상태가 아니다.

요청한 즉시 STOP 조건을 적용해 PHASE C에서 멈췄다. Fast Path / Auracast / Vision / Gas / UI 작업으로 넘어가지 않았다.
