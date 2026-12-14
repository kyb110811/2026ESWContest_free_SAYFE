# 이벤트 A/B 구역 설정과 Jetson 전송

관리자 페이지 `http://<비전-Jetson-IP>:5010/admin`에서 굴착기 위험과 CAM1, CAM2, CAM3 폭발음 구역을 각각 A 또는 B로 선택하고 **구역 저장**을 누릅니다. 값은 `zone_settings.json`에 저장되어 재시작 후에도 유지됩니다. 기본값은 굴착기 A, CAM1 A, CAM2 A, CAM3 B입니다. 변경된 값은 새 이벤트부터 적용됩니다.

비전 Jetson은 `config.json`의 `heartbeat.target_host`와 `target_port`로 TCP 연결을 만들고, 1초 간격의 `VISION_HEARTBEAT` JSON 한 줄을 보냅니다. 새 굴착기 위험 ID나 폭발음 이벤트가 생기면 주기 전송을 기다리지 않고 같은 송신 작업자를 깨웁니다. TCP 송신 성공은 상대 Jetson의 처리 완료를 뜻하지 않으며, 현재 프로토콜에는 ACK가 없습니다.

예를 들어 관리자 선택이 굴착기 **B**, CAM1 **A**, CAM2 **B**, CAM3 **A**인 상태에서 굴착기 위험과 CAM2 폭발음이 발생하면 다음과 같은 한 줄이 전송됩니다. 아래 ID, 시간, 점수는 설명용입니다.

```json
{"protocol_version":1,"type":"VISION_HEARTBEAT","node_id":"vision-jetson","boot_id":"boot-uuid","seq":42,"sent_at":"2026-11-03T14:20:30.123+09:00","health":{"camera_ok":true,"inference_ok":true},"vision":{"cameras":{},"final_risk":{"state":"DANGER","site_state":"DANGER","hazard_latched":true,"episode_id":"episode-uuid","reasons":[],"event":"DANGER","event_id":"danger-uuid","zone":"B"},"audio_events":[{"event_id":"audio-uuid","camera_id":"CAM2","zone":"B","event":"B_EXPLOSION","label":"Explosion","score":0.91,"occurred_at":"2026-11-03T05:20:29+00:00"}]},"control_command":null}
```

실제 `health`와 `vision.cameras`에는 카메라 상태와 추론 지표가 더 들어갑니다. 수신측은 `vision.final_risk.event_id`로 새 굴착기 위험을 구분하고 `zone`으로 A/B를 선택할 수 있습니다. 폭발음은 `vision.audio_events`의 각 `event_id`와 `zone`, `camera_id`를 읽으면 됩니다. 위험이 해제되면 `final_risk.event_id`와 `zone`은 `null`입니다. 오디오 이벤트는 수신 후 최대 60초 동안 heartbeat에 반복 포함되므로 수신측은 `event_id`로 중복 처리를 막아야 합니다.

설정 API도 사용할 수 있습니다. `GET /api/admin/zones`는 현재 선택값을 반환하고, `POST /api/admin/zones`는 아래 JSON 전체를 저장합니다.

```json
{"excavator":"B","CAM1":"A","CAM2":"B","CAM3":"A"}
```
