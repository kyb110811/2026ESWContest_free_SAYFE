# 시연 전 기존 기능 확대 검증

2026-11-06 KST. 기존 242개 UI/Watchdog 검증 외에, 현재 계약을 검사하는 **737개 테스트가 통과**했다. 실제 모델·마이크·장치 없이 전용 RUN_ISOLATED.sh에서 수행한 결과다.

| 묶음 | 통과 | 범위 |
|---|---:|---|
| 방송·PCM·센서 | 294 | building A/B, BTD700/BIG0/BIG1 PTT 선택, 독립 PCM 큐, 긴급 우선순위, 중복 억제, 실패 출력만 재시도, BLE 재연결, 오디오 이벤트, Vision danger/HTTP fast path, 굴착기·폭발·가스 전역 라우팅 |
| STT·번역 의미 | 408 | 현장어 복구, 승인 문장, 의미 누락 차단, 역할·순서·부정·조건 보존, 안전 문장 fallback, VAD 프레임 경계 |
| 기존 런처·preflight | 35 | 가짜 HTTP/USB/PID 자료에서 읽기 전용 점검·실행 guard·준비 상태·중복 런처·포트 충돌 처리 |

VAD에 기존 결함이 있어 사본에서 수정했다. `record_one_utterance()`의 start 프레임은 이미 `pre_roll`에 들어 있는데, 추가로 `append(raw)`하여 중복 저장했다. 이 한 줄을 제거했고 preroll 0/400ms 및 종료 프레임 검사를 포함한 음성 회귀 18개가 통과했다. 변경은 [vad_fix.diff](vad_fix.diff)에 있다. 원본 VAD는 수정하지 않았다.

과거 fixture가 원본에도 누락되었거나 현재 11월 동작에 맞지 않는 9월 byte 동일성/구형 AST·gate 대역을 사용하는 **19개 검사는 통과로 세지 않고 제외**했다. 초기 실패와 정확한 제외 목록을 보존했다. 오디오 비교용 과거 snapshot은 construction_safety에서 scratch로 읽기 복사한 실제 자료이며, BACKUP 경로만 테스트 AST 메모리에서 대체했다. 제품/테스트 파일을 과거 동작으로 바꾸지 않았다. 관련 방송·모델 처리 제품 파일 11개는 보존 원본과 SHA-256이 같음을 확인했다.

증거:

- [최종 묶음 요약](summary.json)
- [방송·센서 최종 결과 및 제외 목록](current_audio.json), [로그](current_audio.log)
- [의미 검증 최종 결과 및 제외 목록](semantics_result.json), [로그](semantics_run.log)
- [런처 결과](start_sayfe_regression.log)
- [관련 제품 파일 원본 동등성](current_product_proof.json)
- [과거 snapshot 출처·해시](reference_provenance.json)
- [초기 방송 실행 결과](audio.json), [과거 계약 결과](legacy_contracts.json), [초기 의미 결과](semantics_initial_result.json)

실제 GPU 추론, 마이크 입력, BLE·USB 연결, Broadcast Advertising, 수신기 청취 검증은 이 결과에 포함하지 않는다. 운영 전환 후 실행 상태 검증은 상위 작업에서 별도로 수행한다.

재실행 스크립트는 개발 루트의 `scratch/verify_demo_current_audio.py`, `scratch/verify_demo_semantics.py`이며 각각 전용 실행기의 `/work/scratch/` 경로로 실행한다. 원본 `start_sayfe.sh` 테스트는 `python3 -m unittest discover -s /work/source/tests -p test_start_sayfe.py -v`로 실행했다.
