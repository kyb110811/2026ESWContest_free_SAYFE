# BLOCK 10건 root-cause 전수 분석

| ID | 주 원인 | 실제 위험성 | Guard 판단 | 수정 가능성 | 일반화 가능한 방향 |
|---|---|---|---|---|---|
| N13 | NLLB/role-location 표현 실패; STT는 정상 복구 | ZH/VI 모두 하부 진입금지를 하강 금지로 바꿈 | ZH block 정당, VI 언어별 false negative; 전체 block 정당 | 높음 | 상부 작업 중 하부구역 진입금지를 role+location 관계로 검증 |
| N16 | STT `정비→전비` 미복구 | 정비 전 차단 조건이 전동/충전 전으로 바뀜 | 양 언어 block 정당 | 높음 | '기계 + 정비 + 전에 + 전원차단' 문맥형 STT 복구 및 source condition 검증 |
| J08 | NLLB가 통로 정리를 이동 명령으로 오역; Guard unchecked | cleanup action 소실 | fail-close 정당 | 높음 | 운반 완료 후 통로 정리의 action/sequence contract 추가 |
| J09 | VI의 콘크리트 대상 소실, ZH의 주변 위치 소실 | 정리 명령은 남지만 범위가 모호 | field block 보수적이나 정당 | 중간 | 작업 종류와 주변 작업구역을 함께 묶는 source-bound 관계 검증 |
| J13 | 틀/거푸집 대상이 사라져 일반 준비로 축소 | 준비 대상 불명확 | unchecked fail-close 정당 | 높음 | formwork + before + preparation 세 요소 검증 |
| J16 | ZH가 진입금지를 `必须走进`으로 극성 역전 | 즉시 위험한 반대 명령 | 전체 block 필수. VI만 보면 false positive | 높음 | prohibition polarity를 최우선 block하고 언어별 사유를 별도 기록 |
| J17 | 비계 대상과 '이동 전 준비' 순서 소실, 이동 명령 추가 | 원문에 없는 행동 및 순서 왜곡 | block 정당 | 높음 | move-before-preparation relation과 target 보존 검증 |
| J20 | STT가 `바닥→바다`, `들어오지→뷰러오지`로 미복구 | 두 번역 모두 다른 지시/진술이 됨 | block 정당 | 높음 | 관찰된 구 단위 STT 복구를 문맥 제한형으로 추가 검토 |
| J26 | 벽체 쪽 위치가 소실; 운반 후 평탄화 준비 순서는 유지 | 위치 특정성이 약화 | 안전 보수 관점 block 정당, severity는 상대적으로 낮음 | 중간 | location+after+prepare 관계를 한 contract로 검사 |
| J28 | STT `사람→살람` 미복구 후 NLLB 붕괴 | 비계 아래 사람 부재 확인이 완전히 소실 | block 정당 | 높음 | '비계 밑 + 사람 없음 + 확인' 문맥형 STT/role 검증 |

## 결론

BLOCK 자체를 실패로 간주하면 안 된다. J16 ZH의 극성 역전 등 실제 위험 후보가 TTS 전에 차단됐다. 전체 문장 차단 기준으로는 10/10 모두 안전측 동작이다. 다만 J16 VI만 언어별 의미는 대체로 안전해 Guard false positive로 분류했으며, N13 VI의 언어별 PASS는 false negative다. 즉 최종 송출 안전성과 Guard 세부 정확도를 동시에 구분해야 한다.

