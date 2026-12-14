# SAYFE Safe Path canonical 50 전수 진단

- 기준 결과: `benchmark/comparison/20261004_230109`
- 보조 결과 확인: `20261004_120609` (BLOCK 행의 미저장 후보를 보완하지 못함; 최신 결과와 동일)
- 범위: N01~N20, J01~J30의 ZH/VI 100개 결과
- 방식: 기존 CSV와 production 코드의 read-only 분석. benchmark/추론 재실행 없음.
- 중요한 한계: BLOCK 행은 최종 번역 문자열을 빈 값으로 저장하므로 해당 행은 저장된 raw NLLB 후보와 Guard 상태를 평가했다. N13의 fallback 후 VI 후보 텍스트는 결과 파일에 남지 않아 정확한 문구 복원이 불가능하다. 자연스러움 평가는 언어학적 desk review이며 원어민 검증 완료를 뜻하지 않는다.

## 실제 production flow

Audio/WAV → Whisper server STT raw → `recover_construction_stt` → 일반 `normalize_text` → `normalize_construction_korean` → recovered/general/construction/raw 순서의 guarded Verified lookup → 미검증 P0 field candidate fail-close → safety preprocessor 및 의미단위 분리 → NLLB ZH/VI batch → 의미단위 Guard → 실패 언어만 source-bound fallback → 의미단위 재검증 → 전체문장 Guard 및 제한형 compound/role fallback → 최종 Guard → outer unverified-field block → all_safe일 때만 ZH/VI Piper 병렬 실행 → raw PCM을 독립 queue로 즉시 stream하면서 평가용 WAV 저장 → TTS 완료.

Verified Translation은 이번 결과에서 0/50이므로 실제 50건은 NLLB/Guard/fallback 경로를 탔다. Production은 blocked/all_safe≠True이면 외국어 TTS 전에 중단한다.

## 전체 판정

| 언어 | OK | MINOR | MAJOR | REVIEW_REQUIRED | BLOCKED |
|---|---:|---:|---:|---:|---:|
| ZH | 30 | 5 | 1 | 4 | 10 |
| VI | 30 | 4 | 2 | 4 | 10 |

- Critical Safety Error: ZH 7, VI 7. 단, ZH 7건은 모두 pipeline에서 차단됐다. VI는 N10 1건이 PASS되어 실제 송출 대상이었다.
- Guard confusion: TRUE PASS 77, TRUE BLOCK 18, FALSE POSITIVE 1, FALSE NEGATIVE 4 (언어별 100판정).
- False negative: ZH N04; VI N04, N10, N13. N13은 VI Guard만 통과했지만 ZH 실패로 전체 송출은 차단됐다.
- False positive: VI J16. 금지 핵심은 전달됐으나 field semantics가 전체 문장을 차단했다.
- fallback: 31/31 전수 확인. 30건은 저장된 최종 문자열로 전후 비교했고, N13은 blocked candidate 미저장 한계를 명시했다.

## STT 핵심

47/50은 최종 processed Korean에서 의도 의미가 유지됐다. 의미 손실은 N16(`정비→전비` 미복구), J20(`바닥/들어오지` 미복구), J28(`사람` 미복구) 3건이다. 후앙·곰방·공구리·단도리·와꾸·바라시·아시바·나라시·노리비끼는 대부분 표준 의미로 정규화됐다. 하이바는 J18/J29에서 원형으로 남지만 fallback 결과에는 안전모로 반영됐다.

## 가장 중요한 발견

1. Guard PASS인데 중요한 의미가 틀린 operational 결과가 있다: N04 양 언어의 작업장 범위 축소, N10 VI의 중장비 대상 소실.
2. N13 VI는 raw 의미가 아래 구역 진입금지를 단순 하강 금지로 바꿨는데 언어별 최종 Guard가 PASS했다. 전체 차단 덕분에 송출되지는 않았다.
3. BLOCK 10건은 9건이 의미 문제를 가진 정당한 fail-close다. J16 VI만 언어 단독 기준 false positive지만 ZH가 명백한 극성 역전이라 문장 전체 차단은 정당하다.
4. fallback은 대부분 큰 폭으로 개선했으나 N04의 위치 범위, J10 VI 용어, J14의 거푸집 일반화 같은 Guard 밖 품질 문제는 남는다.
5. 평균 E2E 2.5467초 중 TTS가 1.5247초(59.9%)로 가장 크고 STT 24.4%, Translation 15.7% 순이다.

## 판정 원칙

- PASS/MINOR/FAIL/REVIEW_REQUIRED는 TARGET, ACTION, POLARITY, LOCATION_DIRECTION, CONDITION_SEQUENCE, TERMINOLOGY, NATURALNESS별로 분리했다.
- 전체 BLOCKED는 번역 품질 등급이 아니라 송출 상태다. raw 후보의 문제 여부는 별도 열과 root-cause 문서에 기록했다.
- Guard의 목적은 safety semantic 보존이므로 단순 문체 문제는 false negative로 세지 않았다. 중요한 대상·위치·조건 왜곡만 문제로 계산했다.
