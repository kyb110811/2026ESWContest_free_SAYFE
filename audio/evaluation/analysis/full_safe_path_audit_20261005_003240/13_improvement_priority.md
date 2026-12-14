# 개선 우선순위

이번 문서는 수정 제안만 하며 production 변경을 수행하지 않았다.

| 우선순위 | 수정 대상 | 기대효과 | 위험성 / regression | 난이도 |
|---|---|---|---|---|
| P0 | Guard가 놓친 target/location 관계: N04 작업장, N10 VI 중장비, N13 VI 하부구역 | 위험 주체·금지 범위가 달라진 PASS 차단 | 키워드 강화만 하면 정상 번역 과차단 가능; role/relationship 단위 회귀시험 필요 | 높음 |
| P0 | STT 미복구 N16/J20/J28의 문맥 제한형 복구 또는 fail-close | 번역 전에 잘못된 source가 들어가는 것을 방지 | canonical hardcoding/과잉치환 위험; 관찰 변형과 다중 anchor로 제한해야 함 | 중간 |
| P1 | J16과 같은 polarity inversion 및 J08/J17/J20/J28 action/sequence loss | critical 후보를 더 설명 가능하고 일관되게 차단 | 현재 fail-close를 느슨하게 만들면 안 됨 | 중간 |
| P2 | 언어별 Guard 결과와 전체 block 사유/후보를 결과에 보존 | N13처럼 fallback candidate 미저장 문제 제거, false positive/negative 분석 향상 | 로그에 unsafe 번역이 남는 운영 보안정책 검토 필요; 송출과 저장을 분리 | 낮음 |
| P2 | J16 VI 등 language-local false positive 정밀화 | 안전한 언어의 불필요한 block 사유 감소 | 현재는 두 언어 동시 송출이므로 한쪽만 허용하면 UX/정책 변경 가능 | 높음 |
| P3 | ZH 空气器/空气设备/框架 및 VI đánh bê tông/khung 등 native terminology 검수 | 현장 즉시 이해성과 신뢰도 향상 | 원어민/현장 검수 없이 자동 치환하면 지역별 용례 regression 가능 | 중간 |
| P4 | Piper persistent process/model preload 가능성 측정 후 검토 | 전체 평균의 59.9%인 TTS 구간 단축 | 메모리 증가, process 복구·언어 동시성 복잡도, 음성 품질 회귀 | 높음 |
| P5 | 어순·주어·문체 MINOR 정리 | 자연스러움 향상 | 안전 의미 변경 위험이 있으므로 낮은 우선순위 | 낮음 |

## 먼저 고칠 문제 TOP 5

1. VI N10의 `중장비→대규모 건설 작업` Guard PASS.
2. N04 양 언어의 `작업장→작업실/사무실` 범위 왜곡 Guard PASS.
3. N16/J20/J28의 processed Korean까지 남는 STT 의미 손실.
4. N13 VI의 location/action 왜곡을 언어별 Guard가 PASS한 문제와 blocked candidate 미저장.
5. 매 발화 Piper spawn/model 초기화로 추정되는 TTS first-audio 병목.

## production 수정 권고

**YES.** 특히 P0 Guard false negative와 STT source corruption은 수정 권고 대상이다. 다만 이번 작업에서는 어떤 코드·threshold·fallback·verified translation도 변경하지 않았다.

