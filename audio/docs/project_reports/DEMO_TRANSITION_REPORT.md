# 최종 시연 작업공간 전환·검증

전환일: 2026-11-06 KST. 사용자가 기존 코드 보존, 새 사본의 기능 검사·오류 수정, 기존 프로세스 종료와 새 작업공간 실행을 명시적으로 요청한 작업이다.

## 현재 실행

작업공간은 `/home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106`, 코드는 `source/`, UI는 `http://127.0.0.1:15000/`이다. 출력·상태·방송 이력은 이 작업공간의 `output_finals_20261106/`, 캐시는 `cache/`를 사용한다.

| 구성요소 | 새 PID | 확인 결과 |
|---|---:|---|
| UI + Vision heartbeat + Gas BLE | 48908 | 15000 및 192.168.100.2:8766 응답, 새 경로 상태 게시 |
| Controller | 48926 | 실행, 관리자 마이크 ready |
| GPU Worker | 48955 | 모델 준비 완료, Controller가 WORKER_READY 수신 |
| Whisper 서버 | 48980 | 새 작업공간 cwd, 127.0.0.1:18080 실행, 시작 시 실제 WAV warm-up 완료 |
| BTD700 PCM 소유자 | 48953 | CARD=B700 오디오 출력 열림 |

PID는 이 기록 당시 값이며 재실행하면 바뀐다. 재점검은 `bash CHECK_DEMO.sh`, 실행은 `bash START_DEMO.sh`를 사용한다. 상세 절차는 [실행 안내](DEMO_RUNBOOK.md)에 있다.

## 전환 과정과 보존

- 전환 직전 API에서 긴급방송 비활성·방송 대기, Vision SAFE를 재확인했다.
- 04:55:32~04:55:39 기존 UI·Controller·Worker·Whisper·aplay 6개 프로세스를 종료했다. 프로세스 ID·시작 시각·명령·cwd를 대조했고 다른 작업의 프로세스는 대상으로 삼지 않았다.
- 이전 출력 파일 167개를 새 작업공간으로 복사했다. mode, Vision 복구 이력, 중복 이벤트 seen 기록, CSV·JSONL·WAV 이력을 보존했다. 사본 CSV 안의 WAV 절대 경로만 새 출력 위치로 바꾸고, 복사된 잠금 파일은 재사용하지 않았다.
- 04:55:50 새 UI를 시작하고 세 출력의 방송 시스템을 준비했다. 04:56:10 마이크 ready, 04:56:14 SOFTWARE_READY 확인. 독립 재점검에서 기존 코드 경로의 프로세스는 0개다.
- nRF `stop/clear/preset/start`나 이름·모드 재설정 명령은 실행하지 않았다. building 및 `208 CHINA / 104 CHINA / 104 VIETNAM` 설정을 유지했다. Vision 원격 프로세스와 장비 제어·RESET은 조작하지 않았다.

원본 `/home/user/SAYFE_ZONE_ROUTING_DEV_20261105`는 파일·디렉터리·링크 2,411개를 기준선과 비교해 변경 0건을 확인했다. [전환 전 목록](evidence/pre_transition_processes.json), [전환 기록](evidence/runtime_transition.json), [현재 프로세스 독립 점검](evidence/live_process_audit.json), [원본 보존 검증](evidence/final_preservation.json)을 남겼다.

## 기능·UI 검증

| 검사 | 결과 |
|---|---|
| UI/Watchdog 기존 회귀 | 242개 통과, JS 12개 전이 시나리오 포함 |
| 추가 방송·PCM·센서 현재 계약 | 294개 통과 |
| 모델 없는 STT·번역 의미 검사 | 408개 통과 |
| 기존 시작 스크립트·preflight | 35개 통과 |
| 새 시연 런처 | 6개 통과, 외부 작업공간 오작동·중복 시작 차단 |
| 새 서버 API | state·최근/전체 이력·이벤트·번역 이력·HTML 모두 HTTP 200 |
| 실제 새 API → UI JavaScript | 실제 서버 응답을 포함해 12/12 시나리오 통과 |
| Vision | camera/inference 정상, 하트비트 NORMAL, 카드 `정상 / Heartbeat 수신 중` |
| Gas | 실제 BLE 연결·새 Notify 수신, NORMAL |
| nRF·BTD700 | ALSA USB 인식 및 기존 building 채널 표시 |

Vision의 `manual_reset_required`·`recovery_pending` 이력이 true여도 현재 정상 상태를 정상으로 표시한다. 제어 재허용 값은 false로 보존한다. CONTROL은 기존부터 별도 상태 생산자가 없으므로 `상태 확인 불가`를 유지한다. Watchdog NORMAL은 Vision/Gas와 구성된 Control 범위다.

후속 05:07 진단에서 Vision의 실제 제어 상태 API는 굴착기 ESP32 `DISCONNECTED / ERROR`를 보고했다. UI는 이 데이터를 연결하지 않아 확인 불가로 표시하고 있다. 실제 연결 장애와 UI 연동 누락을 구분한 [CONTROL 진단 보고서](CONTROL_STATUS_DIAGNOSIS.md)를 참고한다.

가스 센서는 전환 전 04:13 이후 미수신이었다. 현장에서 전원이 꺼져 있었다고 확인했고, 전원을 켠 뒤 04:54경 실제 Notify NORMAL로 복구됐다. 전환 후에도 새 UI가 자동 연결해 데이터를 받는다. 과거 EOF 오류 문자열을 현재 장애로 잘못 표시하지 않는다.

추가 검사에서 기존 VAD가 음성 시작 프레임을 두 번 저장하던 문제를 발견했다. 새 사본에서 중복 append 한 줄을 제거했고 pre-roll 0/400ms·종료 프레임을 포함한 기존 음성 회귀 18개가 통과했다. 원본 VAD는 변경하지 않았다. [확대 검사 증거 및 제외 목록](evidence/demo_feature_audit/REPORT.md)에 과거 fixture·구형 계약 검사 19개를 구분했으며 통과 수에 포함하지 않았다.

전환 후 로그에서 Traceback, `Data provided too slow`, `Resync`, PCM underrun 패턴은 발견하지 못했다. 이것은 관측 구간의 소프트웨어 로그 확인이며 nRF 펌웨어 시리얼 로그나 실제 무선 수신을 대신하지 않는다.

Worker의 시작 과정은 Whisper 실제 WAV 인식, NLLB `안전모를 착용하세요` 번역, 중국어·베트남어 Piper 합성을 수행한 뒤에만 WORKER_READY를 내보낸다. 새 출력 폴더의 두 warm-up WAV가 04:56:10에 새로 생성됐으며, 모델 준비 검증은 단순 PID 확인에 그치지 않았다. [전환 후 반복 준비 점검](evidence/live_readiness.json)도 SOFTWARE_READY로 통과했다.

## 현장 음성·청취 확인

사용자가 새 UI에서 관리자 마이크와 세 수신기의 시험을 진행하겠다고 응답했다. 현재 저장한 관측 구간에는 마이크 시작 요청과 새 관리자 발화 처리 결과가 아직 없으며, 현장 청취 결과도 아직 받지 않았다. 마이크는 ready로 대기한다. 준비 상태만으로 마이크 수음·무선 청취 성공을 확정하지 않는다. 현장 시험 결과가 들어오면 이 항목을 갱신한다.

- UI 데이터: [live_api_state.json](evidence/live_api_state.json)
- 마이크 시험 관측: [live_mic_test_observation.json](evidence/live_mic_test_observation.json)
- 실제 API 렌더링 검사: [live_ui_polling_result.json](evidence/live_ui_polling_result.json)

실제 브라우저 화면의 픽셀 배치 자동 검사는 수행하지 않았다. nRF BIG별 Advertising 및 휴대폰 검색은 이번 자동검사의 범위가 아니며, 현장 수신기 확인과 구분한다. 인위적인 가스·굴착기 위험 이벤트나 장비 재가동 명령은 시험하지 않았다.
