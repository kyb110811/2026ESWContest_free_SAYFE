# SAYFE Vision heartbeat integration

The heartbeat is a health-only LAN channel:

```text
Vision Jetson 192.168.100.1
  -- TCP newline JSON, every 1.0 s -->
Audio Jetson 192.168.100.2:8766
  --> output/final_ui/vision_status.json
  --> safety_web_final.py
```

Hazard events continue to use the existing Bluetooth RFCOMM channel. The
heartbeat receiver never invokes Fast Path, Auracast, or equipment control.

## Audio Jetson

The final UI starts the receiver automatically:

```bash
cd ~/construction_safety
./run_ui_final.sh
```

Defaults:

```text
bind            192.168.100.2
port            8766
allowed peer    192.168.100.1
heartbeat       1.0 s (Vision sender)
timeout         3.5 s
```

Port 8766 is intentionally separate from the final UI and the old test
`receiver.py`, both of which use port 5000.

## Vision Jetson

The active Vision v6 source was not remotely accessible during integration.
Copy this standalone file next to the active `web_main.py`:

```text
src/watchdog/vision_heartbeat.py -> <VISION_V6>/vision_heartbeat.py
```

Add this import to `web_main.py`:

```python
from vision_heartbeat import VisionHealthProbe, VisionHeartbeatSender
```

In `VisionWorker.__init__`, after `self.state = state`, add:

```python
self.health_probe = VisionHealthProbe(component_timeout_sec=2.5)
self.heartbeat_sender = VisionHeartbeatSender(
    self.health_probe,
    target_host="192.168.100.2",
    target_port=8766,
    interval_sec=1.0,
    node_id="vision-jetson-192.168.100.1",
    telemetry_provider=self.state.snapshot,
)
```

After a camera open/read failure, record the camera fault:

```python
self.health_probe.mark_camera_fault("camera open/read failed")
```

Immediately after each successful `cap.read()`:

```python
self.health_probe.mark_camera_frame()
```

Wrap detector inference so exceptions remain distinguishable from camera and
network failures:

```python
try:
    detections = self.detector.detect(frame)
except Exception as error:
    self.health_probe.mark_inference_fault(error)
    raise
```

After a frame finishes inference and `fps`/`inference_ms` are available:

```python
self.health_probe.mark_inference_complete(
    fps=fps,
    inference_ms=inference_ms,
)
```

In `main()`, start the sender after constructing `worker`:

```python
worker.heartbeat_sender.start()
```

Stop it in the existing `finally` block:

```python
worker.heartbeat_sender.stop()
```

These insertions do not change detection, hazard latching, RFCOMM delivery, or
manual reset behavior.

## State meaning

- `WAITING_FIRST_HEARTBEAT`: receiver started but the first frame has not arrived.
- `NORMAL`: heartbeat is current and both camera and inference progress are current.
- `DEVICE_FAULT` + `CAMERA`: camera frames stopped or camera read failed.
- `DEVICE_FAULT` + `INFERENCE`: camera frames continue but inference completion stopped.
- `COMM_LOST`: no heartbeat for 3.5 seconds, including complete Vision process loss.
- `ERROR`: invalid protocol, rejected peer, or receiver bind failure.
- `STOPPED`: final UI/receiver was stopped deliberately.

Every recovery keeps `control_reenable_allowed=false`. Any future physical
equipment re-enable must use a separate manual reset/interlock decision.

## Safe rollout

1. Keep RFCOMM as the only hazard event transport.
2. Deploy and observe heartbeat on port 8766 without connecting it to control.
3. Test camera unplug, paused inference, LAN unplug, and Vision process restart.
4. Confirm UI states and manual-reset policy.
5. Only after independent validation, consider dual-sending hazard events over
   LAN with event IDs, de-duplication, ACKs, and RFCOMM fallback.
