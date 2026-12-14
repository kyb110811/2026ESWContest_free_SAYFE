# 시험평가 방법 · 결과 · 한계

이 문서의 **모든 수치는 저장소의 원본 결과 파일에서 가져왔고**, 새로 측정하거나 보간·추정한 값이 없습니다. 각 수치 옆에 출처 파일을 적었습니다.
측정하지 않았거나 확인할 수 없는 항목은 §6에 따로 모았습니다. 이번 정리 작업(2026-12-14)에서는 **모델·마이크·BLE·USB·nRF 장치를 실행하지 않았고**, 모델 없는 단위 테스트만 격리 환경에서 다시 실행했습니다(§5).

## 0. 시험의 종류와 신뢰 수준

| 구분 | 설명 | 이 저장소의 자료 |
|---|---|---|
| A. 오프라인 벤치마크 | 50개 문장을 **미리 녹음한 WAV**로 STT→번역→Guard→TTS를 Jetson(GPU)에서 실행해 시간·정확도 측정 | `evaluation/benchmark/**`, `evaluation/analysis/**` |
| B. 단위·통합 회귀 테스트 | 모의 파일·소켓·Flask API·GJS DOM 대역, 하드웨어 없음 | `tests/**`, `evaluation/results/regression/**` |
| C. 시연 실행 로그 | 실제 시연 구성에서 기록된 발화·Fast Path 기록 | `evaluation/results/runtime_log_summary.*` (집계만 공개, 원본은 개인 보관) |
| D. 실기기 관찰 | 2026-11-06 전환 시점에 사람이 확인한 상태(가스 센서 전원, Vision 보고 등) | `docs/project_reports/*.md` |

C·D는 통제된 벤치마크가 아닙니다. 리허설·시험 이벤트가 섞여 있습니다.

## 1. 음성 인식 (STT) — 출처 `evaluation/benchmark/stt/`, `…/comparison/20261006_000926/`

* 시험 문장: 건설현장 안전 문장 50개(일반 N01~N20, 현장 용어 J01~J30), `reference_sentences.csv`가 정답. 낭독 녹음 WAV(개인 보관 아카이브 `data/recordings`).
* 지표: CER/WER (보정 전 raw vs 현장어 보정 후 corrected).

| 실행 | Raw CER | Corrected CER | Raw WER | Corrected WER | STT 지연(평균 / p50 / p95) |
|---|---:|---:|---:|---:|---|
| 이전 기준(`stt_metrics_summary.txt`, Whisper small, 보정 도입 후) | 4.88 % | 1.76 % | 18.73 % | 12.03 % | 0.805 / 0.781 / 0.882 s (n=50) |
| 2026-10-06 최신 전체 실행(`new_jetson_summary.txt`) | 4.56 % | 0.77 % | 20.83 % | 11.74 % | 0.620 / 0.627 / 0.744 s |

일반문(N)/현장문(J) 분리(이전 기준): Corrected CER 1.02 % / 2.26 %, Corrected WER 11.57 % / 12.33 %.
해석 주의: 같은 50문장·**한 화자**의 낭독 녹음이며 최종 시연 코드(2026-11-26)로 다시 측정한 값이 아닙니다. 정답 문장 집합을 개발에 사용했으므로 일반화 성능을 뜻하지 않습니다.

## 2. 번역 · 안전 검증 (Safety Guard) — 출처 `evaluation/benchmark/translation/`, `…/comparison/20261006_000926/`, `evaluation/analysis/`

| 실행 | NLLB 원번역 Guard 통과 | fallback 사용 | 최종 안전 통과(Guard 기준) | 번역 지연(평균) |
|---|---|---:|---|---:|
| 이전 기준 | 중국어 14/50(28 %), 베트남어 23/50(46 %), 둘 다 14/50(28 %) | 36/50 | **50/50** | 0.518 s |
| 2026-10-06 최신(fail-closed 강화 후) | 초기 8/50(16 %) | 33/50 | **40/50 (80 %)**, 차단 10/50, 미판정 4/50 | 0.402 s |

중요: "최종 안전 통과"는 **Guard의 개념(금지·명령·조건 등) 보존 검사 결과**이며 원어민 검수 결과가 아닙니다.
2026-10-05 독립 감사(`evaluation/analysis/full_safe_path_audit_20261005_003240/01_overall_summary.md`, **언어학적 문서 검토, 원어민 검증 미완료**)는 2026-10-04 실행(`benchmark/comparison/20261004_230109`)의 결과 100건(ZH 50 + VI 50)에서
OK 30 / MINOR 5 / MAJOR 1~2 / REVIEW 4 / BLOCKED 10(언어별)을 보고했고, Guard 통과인데 의미가 틀린 사례(N04, N10 VI)와 Guard 오탐 1건을 지적했습니다.
2026-10-06 재개 보고(`analysis/safe_path_resume_20261006_000624/FINAL_REPORT.md`)는 **번역 수정 후보를 신규 Critical 오류(N14 VI) 때문에 REJECT하고 원복**했다고 기록합니다("Safe Path NOT READY").
즉 최종 번역 파이프라인은 "의미가 불확실하면 방송하지 않는다(translation_blocked)"는 fail-closed 정책에 의존하며, 모든 문장이 정확히 번역된다는 보증이 아닙니다.

## 3. 음성 합성 · 종단 지연 — 출처 `evaluation/benchmark/{tts,e2e,execution_modes,resources}/`, `…/comparison/20261006_000926/`

모든 E2E 값은 **녹음 WAV 입력 이후** 처리시간이며 마이크 VAD 종료 무음(900 ms)·nRF/BTD700 RF 전송 시간은 포함하지 않습니다(`e2e_summary.txt` NOTE).

| 항목 | 이전 기준(50문장) | 2026-10-06 최신(성공 40문장) |
|---|---|---|
| ZH 첫 오디오 (평균/p50/p95) | 2.704 / 2.638 / 3.168 s | 2.365 / 2.343 / 2.806 s |
| VI 첫 오디오 | 2.677 / 2.591 / 3.236 s | 2.265 / 2.270 / 2.696 s |
| 두 언어 준비 | 2.806 / 2.743 / 3.267 s | 2.397 / 2.403 / 2.806 s |
| 전체 완료 | 3.002 / 2.918 / 3.680 s | 2.546 / 2.565 / 2.982 s |
| Piper 병렬 TTS 벽시계(평균) | 1.847 s | 1.522 s |
| RAM peak / SWAP peak | 6046 MB / 469 MB | 4662 MB / 0.25 MB (OOM 없음) |

Piper 순차 대 병렬(`tts_modes_summary.txt`, 50문장): pair wall 평균 1.896 s → 1.596 s. NLLB 순차 대 배치(`execution_modes_summary.txt`): 평균 0.7315 s → 0.49 s.
모델 단계별 메모리(`resources/model_memory_summary.txt`): 기준 2386 MB → Whisper 적재 +224 MB → NLLB +1582 MB → 전체 경로 4932 MB(GPU 사용).
최신 실행 개선분은 "총 관측 변화"이며, 공정한 중간 실행이 없어 개별 변경의 단독 효과로 주장하지 않는다고 결과 파일이 명시합니다(`optimization_summary.txt`).

## 4. Fast Path(위험 경고 선점) — 출처 `evaluation/benchmark/final/`, `evaluation/results/runtime_log_summary.md`

| 시험 | 조건 | 결과 |
|---|---|---|
| Fast Path 지연 30회(`fast_path_30_summary.txt`) | `GAS_DANGER` 이벤트 진입 → 재생 워커의 **첫 PCM write** (RF 전송 제외) | ZH 평균 15.15 ms (p95 17.9, 최소 11.0, 최대 21.0), VI 평균 35.89 ms (p95 38.7), 30/30 완료 |
| 선점 지연 30회(`preemption_30_summary.txt`) | 일반 PCM이 큐에 쌓인 상태(ZH 평균 634청크, VI 538청크)에서 선점 → 경고 첫 write | ZH 평균 22.50 ms (p95 30.5), VI 평균 43.15 ms (p95 51.2), 30/30 |
| 시연 로그 집계(2026-11-05~12-11, 이벤트 `GAS_DANGER` n=38) | 큐 등록→외국어 첫 write | 평균 10.4 ms (p95 16.6), 트리거→큐 20.6 ms; 센서 수신→브리지 평균 418.7 ms (p95 621.6) |
| 시연 로그(굴착기 `WORKER_IN_EQUIPMENT_ZONE` n=153) | 큐→첫 write | 평균 9.2 ms (p95 17.4) |
| 시연 로그(폭발음 `EXPLOSION_SUSPECTED` n=34) | 큐→첫 write | 평균 8.2 ms (p95 14.9); 중복 제거 7건 |

주의: 위 지연은 **소프트웨어 큐/PCM write 시점**이며 nRF 방송·수신기 재생까지의 시간이 아닙니다. 시연 로그의 `heartbeat_to_bridge_ms`는 음수(최소 −36,563 ms)가 섞여 있어 Vision↔Audio Jetson 시계 불일치로 해석되며 지연 지표로 쓰지 않았습니다.

## 5. 시연 로그의 Safe Path 집계 — 출처 `evaluation/results/runtime_log_summary.md` (원본 `safe_path_log.csv` 개인 보관)

2026-11-05 ~ 2026-12-11 기록 144건: `ok` 114, `translation_blocked` 27, `stt_dropped` 3. `ok` 행 기준 평균: STT 0.636 s(p95 0.726), 번역 0.182 s(p95 0.480), TTS 벽시계 1.471 s(p95 1.988), 발화 후 총 처리 2.297 s(p95 3.020, 최대 7.521).
이는 시험·리허설·시연 발화가 섞인 기록이며 통제된 정확도 평가가 아닙니다(문장 정답 라벨 없음).

## 6. 단위·통합 테스트

* **2026-12-14 재실행(이번 정리 작업, 격리·모델 없음)**: 테스트 파일 73개 중 32개 통과, 실행 1106개 테스트 중 900개 통과·206개 실패/오류. 원본 최종 소스도 같은 방식으로 1106개를 실행했고 파일별 결과가 71/73개 동일합니다. 실패 목록과 원인 분류: [tests/KNOWN_STALE_TESTS.md](../tests/KNOWN_STALE_TESTS.md).
* **개발 기록(2026-11-06, 원본 evidence)**: UI/Watchdog 회귀 242개 통과(JS 12 시나리오 포함) → CONTROL(8766) 연동 후 확대 회귀 369개 통과(`evaluation/results/regression/control_heartbeat_regression.json`) → 방송·PCM·센서 294 + STT·번역 의미 408 + 기존 런처 35 = 737개 통과, 과거 fixture 19개는 통과로 세지 않고 제외(`evaluation/results/demo_feature_audit/REPORT.md`).
  이 숫자는 11-06 시점의 코드에 대한 것이며 **11-25~26에 수정된 최종 코드에 대해서는 통과가 확인되지 않았습니다**(위 재실행 참조).
* **Gas Watchdog 후보(2026-10-06, 모델 없음)**: 변경 파일 컴파일 4/4, 기존 Gas 수신기 3/3, 신규 패킷/상태/Fast Path/파일 8/8, 신규 UI Gas 상태 3/3, 슬롯 2/2, Auracast 큐/선점 인접 8/8, 집중 Safe Path 회귀 29/29 통과(개인 보관 `TEST_RESULTS.md`; 하드웨어 BLE 시험은 수행하지 않았다고 기록).
* **Safe Path 회귀 게이트(2026-10-06 후보 평가)**: 기준 517/521(기존 4건 실패 유지) → 후보 522/526 → 원복 후 517/521. 신규 실패 0건이었으나 실제 50문장에서 신규 Critical 오류로 후보를 REJECT(`evaluation/analysis/safe_path_resume_20261006_000624/FINAL_REPORT.md`).
* **정적·하드웨어 구분**: 위 모든 테스트는 모의 객체·임시 파일·로컬 소켓·Flask test client·GJS DOM 대역이며 **실제 BLE/USB/nRF/BTD700/카메라 동작을 검증하지 않습니다.**

## 7. 측정하지 않았거나 확인할 수 없는 항목

* **자유발화(비낭독) STT 정확도**: 2026-10-27 평가 설계(20문장×3회)만 있고 승인된 녹음이 1건뿐이어서 정확도 수치가 없습니다(예비 파일은 "검토되지 않은 예비" 표기).
* **최종 시연 코드(2026-11-26) 기준의 STT·번역·TTS 재측정**: 없음. 벤치마크는 2026년 8~10월 코드 기준입니다.
* **실제 장애 주입(케이블 분리·전원 차단·BLE 단절)의 반복 시험과 복구 시간 통계**: 없음. Heartbeat/Gas/CONTROL 복구는 모의 입력 테스트와 2026-11-06 관찰 기록만 있습니다.
* **장시간 연속 가동(soak) 안정성 수치(메모리 증가, 누수 등)**: 별도 측정 파일이 없습니다. 로그 기간(11-26~12-11)이 있을 뿐 분석은 하지 않았습니다.
* **nRF BIG 방송의 수신기/휴대폰 청취 성공률, 종단 RF 지연**: 측정하지 않았습니다(소프트웨어 USB 인식 수준만 확인).
* **원어민 검수 번역 품질**: 미완료(독립 감사는 문서 검토).
* **다중 화자·소음 환경의 VAD/STT 강건성**: 측정 기록 없음.
