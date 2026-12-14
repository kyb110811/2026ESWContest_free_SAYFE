# Watchdog 정상 복구 표시 구현·검증

> 이 문서는 04:40 기준 최초 격리 검증 기록이다. 이후 사용자의 실행 전환 요청에 따라 04:55에 새 작업공간에서 운영 프로세스를 시작했다. 최신 실행 상태와 현장 검증은 [전환 보고서](DEMO_TRANSITION_REPORT.md)를 기준으로 한다.

2026-11-06 KST. 개발 소스는 `/home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/source`이다. 기존 `/home/user/SAYFE_ZONE_ROUTING_DEV_20261105`와 운영 상태 파일에는 쓰지 않았으며, 운영 프로세스도 중단하거나 교체하지 않았다.

## 구현 결과

Vision은 새 정상 하트비트·카메라·추론 상태를 확인하면 카드와 상단 표시가 `정상 / Heartbeat 수신 중`으로 복귀한다. `manual_reset_required`, `recovery_pending`은 원본 상태 파일과 API에 보존하며 `recovery_history`, `history_note`로 이력임을 명시한다. 현재 건강 설명에는 과거의 수동 확인 경고를 재사용하지 않는다.

공통 판정 모듈 `src/ui/device_health.py`는 로컬 게시 시각과 게시 이후 경과시간을 이용한다. Vision의 원격 `sent_at`은 로컬 통신 신선도를 결정하지 않는다. 저장된 수신 경과시간에 게시 이후 경과시간을 더하므로, 정지한 파일의 작은 수신 경과시간이 영구 정상으로 남지 않는다. 잘못된 형식, 부적절한 미래 시각, 필수 상태 누락은 정상으로 판정하지 않는다. 시계 비교와 파일 읽기 사이의 작은 차이를 고려해 미래 게시 시각은 최대 1초까지만 허용한다.

Gas는 연결·유효 Notify·게시·PID 조건을 사용한다. 구성된 Control은 최신 명시적 ONLINE 상태가 있어야 정상이다. nRF와 BTD700의 USB 검출은 요청마다 각각 한 번 확인하며 카드·채널·nodes에서 같은 결과를 사용한다. nRF의 과거 검출 기록으로 현재 미검출을 숨기던 문제를 수정했다. Audio는 실제 확인 범위인 Controller 실행 상태로 설명한다.

브라우저는 `/api/state` 요청과 본문 읽기에 5초 제한시간을 적용한다. HTTP·JSON 구조를 검사한 후 표시를 갱신하며, 실패하면 장치 카드 5개와 상단 표시 4개가 모두 `상태 확인 불가`로 바뀐다. 다음 유효 응답에서 복구한다. 늦은 이전 응답은 새 상태를 덮어쓰지 않는다. 오류 중 위험 표시를 보존하고, 오래된 상태로 관리자 RESET을 허용하지 않는다.

## 검증

최종 실행: **2026-11-06 04:40:48 KST, 19개 테스트 묶음·242개 테스트 통과, 실패·오류·건너뜀 0개**. 이 중 JavaScript 실행 테스트는 GJS에서 12개 전이 시나리오와 실제 API/생산 코드가 만든 7가지 응답 형태를 검증했다. 임시 파일→Flask API 통합 테스트는 14개, 건강 판정 단위 테스트는 25개다.

증거: [Python 회귀 결과](evidence/python_regression.json), [실행 로그](evidence/python_regression.log), [JavaScript 시나리오 결과](evidence/ui_polling_result.json), [검증에 사용한 API 예시](evidence/ui_polling_api_fixtures.json).

| 경로 | 확인 내용 |
|---|---|
| 건강 판정 단위 테스트 | 게시·수신 만료, PID 종료, 카메라·추론 장애, malformed/future 값, 복구 이력, 선택적 Gas timeout 계약 |
| 임시 상태 파일 → Flask `/api/state` | Vision 통신/장치 장애→복구→재발, 부분 복구, 파일 누락/손상/정지, Gas 재연결과 Notify 구분, Control 복구, USB 제거/재검출, Controller 종료/복구 |
| 실제 UI JavaScript → GJS DOM 대역 | 오류·timeout·hung body·늦은 응답·반복 polling·정상 복구·잘못된 응답에서 위험 표시 보존 |
| 기존 기능 회귀 | Vision 수신·재연결·seq/restart, Gas 수신, 위험 LATCH·관리자 RESET 범위, Fast Path 표시, UI 계약, 경로 격리 |
| 쓰기·제어 차단 | API 조회 전후 임시 상태 파일 bytes/mtime 불변, subprocess/장치 명령/signal/상태 쓰기 미호출 |

건강이 NORMAL이어도 Vision 위험 LATCH, Gas DANGER, `control_reenable_allowed=False`, `control_command=None`을 유지하는 경우를 검증했다. 이 구현은 수신기 코드를 변경하거나 장비 재가동을 승인하지 않는다.

초기 종합 실행에서 기존 CSS와 테스트 기대값 불일치, 격리 환경의 BLAS 라이브러리 경로 누락을 발견했다. 원본과 사본 CSS 전체 SHA-256 일치를 먼저 확인한 뒤 사본 테스트 기대값을 현행 레이아웃으로 정정했다. CSS는 변경하지 않았다. BLAS 경로는 격리 실행기에만 추가했고 시스템 패키지를 설치·변경하지 않았다. [초기 결과](evidence/initial_regression.json), [CSS 기준선 증거](evidence/baseline_ui_css_proof.json)를 보존한다.

기존 Controller 상태 동기화 테스트 두 개는 격리 환경의 하드웨어 비활성 gate에서 403으로 차단됐다. 해당 동작 검증에서는 gate만 모의 처리하고 프로세스·signal도 계속 대역을 사용하도록 사본 테스트를 정정했다. 별도 테스트는 실제 비활성 gate가 start/mic 요청을 403으로 거부하고 명령을 실행하지 않는지 확인한다. 운영 gate 코드는 변경하지 않았다.

## 실행 격리와 원본 보존

전용 `RUN_ISOLATED.sh`는 source·evidence·dependencies를 읽기 전용으로 마운트하고 scratch에만 영속 쓰기를 허용한다. 네트워크/PID/IPC 네임스페이스를 분리하며 운영 `/home` 경로, USB·시리얼·ALSA 장치를 노출하지 않는다. 테스트 소켓은 격리 내부 loopback만 사용한다. GJS의 가상 주소 예약을 위해 주소 공간 한도는 8GiB이며, 측정한 GJS 테스트 실제 최대 RSS는 약 25.5MiB였다. CPU·전체 실행 제한시간도 유지한다.

원본 보존은 최초 기준선과 모든 파일 SHA-256, 경로 유형, 권한, 수정 시각, 링크 대상을 비교했다. **2,411개 항목(파일 2,085개·디렉터리 324개·링크 2개), 변경 0건**이다. 결과는 [최종 보존 검증](evidence/final_preservation.json)에 있고, 개발 사본 변경은 [변경 diff](evidence/development_changes.diff)에 있다. 별도 복사한 테스트 의존성은 [의존성 기록](evidence/offline_dependencies.json)에 남겼다.

재실행:

```bash
bash /home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/RUN_ISOLATED.sh python3 /work/source/scripts/verify_watchdog_recovery.py
python3 -B /home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106/verify_preservation.py
```

## 확인 범위와 적용

- 운영 15000 UI에는 아직 적용하지 않았다. 현재 실행 화면은 기존 코드 동작을 유지한다.
- GJS에서 실제 소스의 JavaScript를 실행했지만 실제 브라우저의 렌더링·시각 배치 테스트는 수행하지 않았다. 장치 건강의 실제 입력은 임시 파일/PID/USB 대역으로 검증했다.
- nRF는 공통 ALSA USB 오디오 검출이다. BIG 0/1 각각의 Broadcast Advertising, 실제 휴대폰 검색·수신·청취를 검증한 결과가 아니다. BTD700 역시 USB 검출 범위다.
- Audio는 Controller 실행 및 기존 처리 기록 범위이며 Worker/PCM을 독립적으로 감시하지 않는다.
- Gas의 명시적 `rx_timeout_sec:null`은 기존 수신기 정책대로 수신 제한시간을 비활성화한다. 이 경우 오래된 Notify만으로 장애를 선언하지 않으며 API의 `rx_timeout_enabled=False`로 구분한다. 게시·PID·연결·유효 수신 이력 검증은 유지한다.
- PID 없는 기존 Vision 상태는 게시·하트비트 만료로 종료를 감지한다. 명시된 PID가 있으면 생존 여부도 검사한다.
- 불완전한 구형 Vision 파일을 bare `online=true`만으로 정상 표시하지 않는다. 최신 생산자의 `published_at`, 수신 경과시간, 카메라·추론 상태가 필요하다. Control은 명시적 시각과 boolean `online`이 필요하다.

운영 적용은 실행 중 긴급방송 여부와 현재 런처·포트·출력 설정을 확인한 뒤 진행한다. 새 사본의 `runtime_paths.py`는 새 개발 루트 밖의 출력·상태 경로를 거부하므로, 기존 운영 출력 경로를 환경변수로 지정하는 것만으로 전환할 수 없다. UI와 상태 생산자의 경로를 함께 검토하고 데이터 이력·위험 상태를 보존하는 실행 구성이 먼저 필요하다. 운영 JSON을 시험용으로 편집하거나 위험 래치·방송 이름·모드를 초기화하지 않는다. 원복은 보존 원본 코드와 기록해 둔 기존 실행 설정으로 돌아가는 방식이다. 이번 작업에서는 운영 전환·원복 명령을 실행하지 않았다.
