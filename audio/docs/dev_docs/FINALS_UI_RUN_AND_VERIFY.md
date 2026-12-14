# 결선 관리자 UI 실행·검증·복구 (2026-11-05 작성, 아직 실행하지 않음)

## 1. 진입점
- UI 본체: `src/ui/safety_web_final.py` (Flask, 포트 15000), 접속 `http://<Voice Jetson IP>:15000`
- 결선용 런처: `run_ui_finals.sh` (신규). 기존 `run_ui_final.sh`와의 차이:
  | 항목 | run_ui_final.sh | run_ui_finals.sh |
  |---|---|---|
  | 상태 디렉터리 | `~/output` (운영 상태·모드·이력 덮어씀) | `~/output_finals_20261106` (분리) |
  | nRF 재설정 | `setup_auracast_zh_vi.py` 실행 → 3채널 이름으로 `nac` 재설정 + `mode=three_channel` 저장 | 실행 안 함 |
  | Vision Heartbeat | 127.0.0.1:18766 | 192.168.100.2:8766 (start_sayfe.env와 동일) |
  | 안전장치 | `SAYFE_DEV_ENABLE_HARDWARE=1` | + `SAYFE_FINALS_CONFIRM=YES` |

## 2. 시작 전 (읽기 전용)
```
cd ~/SAYFE_ZONE_ROUTING_DEV_20261105
SAYFE_OUTPUT_ROOT=$HOME/output_finals_20261106 ./start_sayfe.sh --check
```
**주의:** 2026-11-05 15:13 점검에서 Vision HTTP가 `risk=DANGER`였다. `SAYFE_VISION_RISK_FASTPATH=1`로 UI를 켜면 이 위험이 **실제 긴급방송으로 나갈 수 있다.** 시작 전 Vision 담당과 위험 상태 해제(또는 수신기 음량 0 / 방송 장치 분리)를 확인한다.

## 3. 시작 (승인 후)
```
SAYFE_DEV_ENABLE_HARDWARE=1 SAYFE_FINALS_CONFIRM=YES ./run_ui_finals.sh
```
이후 UI에서 "방송 시작"(Controller/GPU Worker 기동). 이 시점에도 nRF 이름은 바뀌지 않는다.

## 4. building 모드 + 채널명 적용 (별도 승인, 약 13초, nRF stop→clear→재설정→start)
```
curl -X POST localhost:15000/api/auracast/mode -H 'Content-Type: application/json' -d '{"mode":"building"}'
```
Fast Path 진행 중에는 409로 거절된다. 적용 후 수신기에서 해당 방송 삭제·재검색. BTD700의 `208 CHINA`는 코드로 설정할 수 없다(장치 측 설정, 미검증).

## 5. UI 확인 항목
- 화면 중앙 "출력 경로" 패널: 대기 중엔 3개 채널(`208 CHINA` / `104 CHINA` / `104 VIETNAM`)과 USB·ALSA 인식 여부, 긴급 시엔 출력별 단계(큐 등록 → ALSA 첫 쓰기). "수신기 청취 미확인"은 항상 표시되며 수신 성공으로 바뀌지 않는다.
- 폭발음·굴착기·가스 등 자동 이벤트와 관리자 마이크 모두 구역에 관계없이 BTD700·BIG0·BIG1 전체 출력.

## 6. 실방송 시험 순서 (각 단계 별도 승인)
1. `nac show`로 BIG0/1 Streaming·이름 확인 2. 폭발음·굴착기 A/B·가스·관리자 마이크 각각 BTD700/BIG0/BIG1 전체 출력 확인 3. 동시 위험 및 일반 PTT 회귀 확인

## 7. 복구
`docs/FINALS_ROLLBACK_TO_3CH.md` 따름. 요약: UI에 `kill -INT` → PCM `closed` 확인 → 운영 스택의 모드 API로 `{"mode":"three_channel","language":"ko"}` → 운영 `./start_sayfe.sh`. 결선 런처는 `~/output`을 건드리지 않으므로 상태 파일 복구는 불필요.
