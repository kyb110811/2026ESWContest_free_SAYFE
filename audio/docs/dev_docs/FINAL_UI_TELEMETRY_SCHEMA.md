# SAYFE Final UI telemetry (optional integration contract)

`src/ui/safety_web_final.py`는 기존 방송 기능만으로도 실행됩니다. Vision/Gas/Control 팀 데이터가 아직 연결되지 않았으면 해당 영역은 **WAITING**으로 표시하며 가짜 수치를 만들지 않습니다.

기본 경로:

```text
~/construction_safety/output/final_ui/vision_status.json
~/construction_safety/output/final_ui/control_status.json
~/construction_safety/output/final_ui/gas_status.json
~/construction_safety/output/final_ui/events.jsonl
```

UI freshness timeout 기본값은 3초입니다.

```bash
export SAYFE_NODE_TIMEOUT_SEC=3.0
```

## vision_status.json

```json
{
  "timestamp": "2026-10-06T00:40:15+09:00",
  "online": true,
  "event": "WORKER_IN_EQUIPMENT_ZONE",
  "reason": "작업자가 장비 위험구역 판정 기준 안으로 진입",
  "confidence": 0.94,
  "person_detected": true,
  "equipment_detected": true,
  "decision_margin": -18,
  "margin_unit": "px",
  "threshold": 40,
  "threshold_unit": "px",
  "zone": "B",
  "stream_url": "http://VISION_NODE_IP:PORT/video_feed",
  "detail": "Person 1 / Excavator 1"
}
```

> 실제 Vision 로직이 meter가 아니라 pixel/margin을 사용하면 반드시 `px` 그대로 기록합니다. UI가 임의로 meter로 변환하지 않습니다.

## control_status.json

```json
{
  "timestamp": "2026-10-06T00:40:15+09:00",
  "online": true,
  "request": "STOP",
  "gate": "OFF",
  "equipment": "STOP",
  "reset_required": true,
  "detail": "Vision danger event → physical stop request"
}
```

## gas_status.json

```json
{
  "timestamp": "2026-10-06T00:40:15+09:00",
  "online": true,
  "state": "SAFE",
  "value": 312,
  "detail": "ESP32 BLE gas node"
}
```

## events.jsonl

한 줄에 JSON 하나씩 append 합니다.

```json
{"timestamp":"2026-10-06T00:40:15+09:00","level":"CRITICAL","source":"Vision","message":"WORKER_IN_EQUIPMENT_ZONE","detail":"margin=-18 px / threshold=40 px","duration":""}
{"timestamp":"2026-10-06T00:40:15.120+09:00","level":"ACTION","source":"Control","message":"Equipment STOP request","detail":"Gate OFF","duration":""}
{"timestamp":"2026-10-06T00:40:15.250+09:00","level":"INFO","source":"Audio","message":"Fast Path ZH/VI TX","detail":"Priority 0","duration":""}
```

## Vision stream URL만 따로 연결할 때

```bash
export SAYFE_VISION_STREAM_URL="http://VISION_NODE_IP:PORT/video_feed"
./run_ui_final.sh
```

브라우저에서 직접 접근 가능한 MJPEG 또는 이미지 URL이어야 합니다.

## 중요한 표시 원칙

- nRF/Auracast: 현재 UI는 **송신측 USB Audio 로컬 검출**까지만 표시합니다.
- 수신기 ACK가 없으면 `RECEIVED`라고 표시하지 않습니다.
- Vision/Gas/Control telemetry가 없으면 `WAITING` 또는 `LOCAL`로 표시합니다.
- 판정 마진은 실제 Vision 노드가 제공한 값과 단위를 그대로 표시합니다.
