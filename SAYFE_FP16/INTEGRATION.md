# Vision 통합 인계

## 접속과 실행

```bash
ssh user@192.168.55.1
cd /home/user/SAYFE_yeongjun
source /home/user/venvs/sayfe_vision/bin/activate
bash run.sh
```

메인 CCTV: `http://192.168.55.1:5010` · 관리자/Calibration: `/admin`
정상 종료는 Ctrl+C 또는 SIGTERM이다. 이미 실행 중인 서버나 카메라를 중복 실행하지 않는다.
개발 서버는 관리자 인증 없이 사용하며 실제 ESP32·Auracast·음성 Jetson에는 송신하지 않는다.

## 판정과 설정

Person bbox → 카메라별 굴착기 확장 bbox와 겹침 판정 → UNKNOWN/SAFE/DANGER.
Person bottom-center → 카메라별 Homography → 공통 Ground XY 최근접 추적 → person ID별 두 카메라 상태 결합.
동일한 물리적 바닥 꼭짓점 D→C→B→A로 양쪽 카메라를 보정한다. 설치 방향이 반대여도 공통 좌표는 같아야 한다.
기존 모델 Person=5·machinery=8과 TensorRT 실행 구조는 유지한다.

확장 간격은 `risk.excavator_box_offset_px=23`이며 모든 굴착기 bbox의 상하좌우에 같은 23px을 더한다.
확장 bbox는 `[x1-offset, y1-offset, x2+offset, y2+offset]`이고 영상 경계에서 자른다.
Person bbox와 일부라도 겹치거나 경계에 닿으면 DANGER, 밖이면 SAFE, 굴착기 또는 해당 사람 미관측이면 UNKNOWN이다.
`tracking.max_distance_m=0.15`, `ttl_seconds=2.0`, `fallback_distance_px=80.0`으로 추적을 조절한다.
양쪽에서 2초간 미관측인 사람의 내부 추적을 보관한다. 현재 관측이 없는 사람은 결합 행을 만들지 않으며, 이후 추적·등장 순서 명단에서 제거한다.
영상의 표시용 `person_id`는 두 카메라의 Ground 위치를 연결한 공통 번호다. 반대 검출 순서와 작은 보정 좌표 오차를 고려한다.
결합 행은 이 공통 `person_id`로 묶는다. 대응 근거가 없는 관측은 번호만으로 강제 결합하지 않는다.
양쪽 UNKNOWN인 행은 숨긴다. 실제 원본 추적은 카메라별 `track_ids`로 기록하고, 위험 확인 횟수는 이 내부 구성의 키 `track_id`로 관리한다.
과거 이벤트를 새 표시 번호의 작업자에게 이어 붙이지 않는다. 카메라 보정이 크게 어긋나거나 위치가 겹치면 동일인 연결을 확정할 수 없다.
`camera_person_ids`에 각 카메라의 현재 번호를 제공한다. 결합 표의 카메라 셀에는 SAFE/DANGER/UNKNOWN만 표시한다.
카메라별 최근 이동을 예측해 전체 최소 비용의 일대일 매칭을 사용한다. 카메라별 좌표는 같은 `track_id` 안에 별도로 기억한다.
좌표가 신뢰 불가이면 영상 위치·박스 겹침으로 같은 카메라의 추적을 유지한다. 최초 카메라 간 연결은 등장 순서를 사용하며 XY 차이로 거부하지 않는다.
현재 보이는 미연결 사람을 먼저 연결하고, 잠깐 미검출이면 최근 관측된 미연결 사람을 우선한다. 사라진 임시 ID가 현재 사람을 밀어내지 않는다.
동시 등장한 여러 사람은 공통 Ground 근접도로 순서를 보조하되, 이미 연결한 ID를 다른 카메라의 좌표로 덮어쓰지 않는다.
한쪽이 계속 추적 중이면 다른 쪽의 마지막 좌표도 기억한다. 추적 전 중복 Person 박스(IoU 0.7 이상 또는 발 위치가 거의 같은 유사 크기 포함 박스)를 정리한다.
이 연결은 양쪽 카메라에 사람이 같은 순서로 처음 등장하는 운영 조건을 전제로 한다. 인원수 3명을 하드코딩하지 않는다.
현재 살아 있는 추적에 대해서만 공통 등장 순서를 보관한다. 보정이 없을 때도 초기 ID를 등장 순서로 공유하고
이후 같은 카메라에서는 픽셀로 추적한다. 근접·교차·긴 가림에서 ID 변경 가능성이 있다.

| CAM1 / CAM2 | SAFE | DANGER | UNKNOWN |
|---|---|---|---|
| SAFE | SAFE | SAFE | SAFE |
| DANGER | SAFE | DANGER | DANGER |
| UNKNOWN | SAFE | DANGER | SAFE |

`/api/status.persons`에 `person_id`, `track_id`, `camera_states`, 결합 `state`, `observations`를 제공한다.
UNKNOWN/UNKNOWN인 사람은 결합 `state=SAFE`, `judged=true`로 제공하지만 작업자별 판정 표에서는 숨긴다. 카메라 상태는 UNKNOWN으로 표시한다.
판정된 사람 중 하나라도 DANGER면 SITE DANGER, 나머지가 모두 SAFE면 SITE SAFE다.
작업자 행이 하나도 없으면 현재 `site_state=SAFE`이며 위험 LATCH가 없다면 최종 `risk=SAFE`다.
카메라별 UNKNOWN은 표시하며 결합 시 다른 쪽의 유효 상태를 따른다.

기본 `risk.enter_confirm_frames=1`로 첫 유효 결합 DANGER부터 LATCH를 설정한다.
`site_state`는 현재 판정이고 `risk`는 LATCH가 반영된 최종 판정이다.
위험 LATCH 중에는 현재 SITE가 SAFE로 바뀌어도 최종 `risk=DANGER`, `restriction_required=true`를 유지한다.
작업자 행이 없어도 현재 `site_state=SAFE`이며 LATCH가 없다면 최종 `risk=SAFE`다.

메인·관리자 RESET은 현재 위험 LATCH가 있고 SITE가 SAFE이면 활성화된다. 카메라 관측이나 BLE 연결 상태는 별도 RESET 조건으로 사용하지 않는다.
이탈 확인란을 체크하고 `POST /api/admin/reset`에
`{"episode_id":"현재값","confirm_all_workers_safe":true}`를 전달하면
현재 episode와 SITE SAFE를 다시 검사한다.
BLE 쓰기 완료와 안전 재검사 후 Vision LATCH를 해제한다. ACK·실제 ESP32 제한 해제는 미검증이다.

## 외부 이벤트 조회

```text
GET /api/vision/events?after=0
GET /api/vision/events?after=<latest_sequence>&run_id=<run_id>
```

외부 수신자가 주기적으로 조회한다. 응답 `events`에는 `hazard_latched`, `hazard_reset`만 포함한다.
조회 API 자체는 장치 ACK를 제공하지 않는다. 굴착기 BLE 전송은 별도 작업자가 담당하며,
느린 수신자나 미접속 상태가 추론을 대기시키지 않는다. 설정과 전송 문자열은 README의 굴착기 BLE 항목을 참고한다.

```json
{
  "event": "hazard_latched",
  "source": "vision",
  "site_state": "DANGER",
  "reason": "PERSON_IN_EXCAVATOR_DANGER_BOX",
  "episode_id": "episode-uuid",
  "event_id": "episode-uuid",
  "record_id": "record-uuid",
  "timestamp": "2026-10-30T15:00:00+09:00",
  "run_id": "run-id",
  "sequence": 1,
  "schema_version": 1
}
```

굴착기 확장 박스 위험 사유는 `PERSON_IN_EXCAVATOR_DANGER_BOX`다. 보조 사유는 `FUSED_PERSON_DANGER`를 사용한다.
`hazard_reset`은 `site_state=SAFE`, `reason=MANUAL_RESET`을 사용한다.
기존 event_id는 episode 단위 식별자이며 같은 episode의 latch/reset에서 동일하다.
개별 이벤트 중복 처리는 `(run_id, sequence)` 또는 `record_id`로 구분한다. `timestamp_ns`는 프로세스의 monotonic 시각이다.

메모리에 최근 100개를 보관하며 GET은 소비하거나 삭제하지 않는다. 수신 완료 후 `latest_sequence`를 커서로 저장한다.
`gap=true`는 보관 범위를 넘어선 누락, `reset_required=true`는 실행 변경 또는 잘못된 미래 커서를 의미한다.
최초 접속·실행 변경·누락 시 `/api/status`로 현재 latch/episode/관측 상태를 다시 동기화한다.
재시작하면 메모리 latch·이벤트 버퍼·sequence가 초기화된다. 영속 기록은 실행별 `runs/<run_id>/events.jsonl`에 남는다.
이 API는 영구 메시지 큐나 장치 적용 보장이 아니다. `/api/status.recording`으로 기록 장애도 확인한다.

## 담당 코드와 단독 확인

| 통합 지점 | 파일 |
|---|---|
| 읽기 전용 이벤트 API | `web_app.py:vision_events` |
| 이벤트 버퍼·payload·커서 | `state.py:event`, `integration_snapshot` |
| confirmation·latch·RESET | `risk.py:RiskEngine` |
| 외부 전송 Mock | `manual_events.py` |
| 굴착기 DANGER·RESET BLE 전송·Heartbeat 수신 | `ble_excavator.py`, `excavator_heartbeat.py`, `state.py:event` |

굴착기 ESP32는 최종 DANGER와 승인된 관리자 RESET을 BLE로 받는다. Auracast 명령·장치 ACK·방송 처리는 외부 통합 대상이다.
기존 Vision Heartbeat(`192.168.100.2:8766`)의 `vision.final_risk`는 최종 DANGER 상태를 전달한다.
`vision.final_risk.event_id`는 SAFE→DANGER마다 새로 발급하며, DANGER가 유지되는 동안 동일하다.
`episode_id`는 관리자 RESET까지 유지하는 위험 LATCH ID이므로 두 ID는 구분한다.
`vision.audio_events`는 CAM1·CAM2를 A구역, CAM3을 B구역으로 매핑하여
`A_EXPLOSION`, `B_EXPLOSION` 감지 시작 이벤트만 전달한다. 사이렌은 점수만 추론하고 위험 이벤트로 전달하지 않는다.
각 이벤트의 `event_id`로 중복을 제거한다. Vision 위험은 기존
`vision.final_risk.event="DANGER"`로 전달한다.
기본 `run.sh` 통합 실행에서는 구역별 음향 이벤트가 같은 프로세스의 Vision 상태로 직접 전달된 뒤
Heartbeat TCP 연결로 나간다. AudioDetection 단독 실행은 로컬 Vision API를 이용한다.
직렬·BLE·음성 I/O를 detector/추론 작업자에 추가하지 않는다. Mock 수동 이벤트는 실제 위험 이벤트와 분리된다.

```bash
python -s -B -m unittest discover -s tests
node --test tests/test_admin.mjs tests/test_dashboard.mjs
curl 'http://127.0.0.1:5010/api/vision/events?after=0'
```

실물 확인 순서: Person 없음 → 확장 박스 밖 → 안 유지 → 결합 SAFE 복귀와 이전 이력 유지 → 수동 RESET → 재진입.
카메라별 person ID·Ground XY·사람별 카메라 상태·결합 판정와 machinery bbox를 확인한다.
Person 미검출은 UNKNOWN이며 작업자가 없다는 증명이 아니다. CAM1은 설치 각도/거리와 목업 방향을 별도 조정해야 한다.
C270 약 15FPS 및 MJPG 경고는 알려진 제한이다. EfficientAT·장치 ACK 확인·systemd 자동실행은 아직 포함하지 않는다.
