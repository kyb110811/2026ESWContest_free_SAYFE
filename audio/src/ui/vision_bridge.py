"""Read-only bridge from the active SAYFE Vision HTTP dashboard.

Do not fetch /api/vision/events: it has consumer/cursor semantics. Never
send a danger event, admin reset, broadcast command, or equipment control.
Only fixed, preconfigured LAN host and allowlisted read-only endpoints are used.
"""
from __future__ import annotations

import json
import math
import threading
import time
from datetime import datetime, timezone
from urllib.request import ProxyHandler, Request, build_opener


_ALLOWED_CAMERAS = frozenset(("CAM1", "CAM2"))
_MAX_STATUS_BYTES = 2 * 1024 * 1024
_MAX_FRAME_BYTES = 2 * 1024 * 1024
_OPENER = build_opener(ProxyHandler({}))  # Direct LAN, never an HTTP proxy.


def _bool(value):
    return value is True


def _state(value):
    return value if value in ("SAFE", "DANGER", "UNKNOWN") else "UNKNOWN"


def summarize_control_status(raw: dict) -> dict:
    """Keep Vision's reported controller evidence without inventing health.

    Top-level connection, BLE connection and BLE online are independent fields:
    contradictions remain visible to the health consumer. An absent/invalid
    value is unknown, never a successful connection or acknowledgement.
    """
    invalid = []
    input_path = "excavator_ble"
    # Accept the Vision envelope as well as the direct /api/status object.
    # Explicit root evidence always wins, including false/malformed reports;
    # never replace a root fault with a healthy nested observation.
    if not any(key in raw for key in ("excavator_ble", "control_connected", "control_status")) and "vision" in raw:
        input_path = "vision.excavator_ble"
        nested = raw.get("vision")
        if isinstance(nested, dict):
            raw = nested
        else:
            invalid.append("vision")
            raw = {}
    reported_ble = raw.get("excavator_ble")
    if reported_ble is not None and not isinstance(reported_ble, dict):
        invalid.append("excavator_ble")
    ble = reported_ble if isinstance(reported_ble, dict) else {}

    def boolean(source, key, path):
        value = source.get(key)
        if value is None or type(value) is bool:
            return value
        invalid.append(path)
        return None

    def text(source, key, path, limit=120):
        value = source.get(key)
        if value is None:
            return None
        if not isinstance(value, str):
            invalid.append(path)
            return None
        return value.strip()[:limit] or None

    def number(key, *, positive=False):
        value = ble.get(key)
        if value is None:
            return None
        try:
            valid = (type(value) in (int, float) and math.isfinite(value)
                     and (value > 0 if positive else value >= 0))
        except (TypeError, OverflowError):
            valid = False
        if not valid:
            invalid.append("excavator_ble." + key)
            return None
        return value

    aggregate_connected = boolean(raw, "control_connected", "control_connected")
    ble_connected = boolean(ble, "connected", "excavator_ble.connected")
    aggregate_status = text(raw, "control_status", "control_status", 40)
    ble_status = text(ble, "status", "excavator_ble.status", 40)
    name_key = "device_name" if "device_name" in ble else "name"
    address_key = "device_address" if "device_address" in ble else "address"
    result = {
        "input_path": input_path,
        "present": reported_ble is not None or "control_connected" in raw or "control_status" in raw,
        "control_connected": aggregate_connected,
        "connected": aggregate_connected if "control_connected" in raw else ble_connected,
        "ble_connected": ble_connected,
        "online": boolean(ble, "online", "excavator_ble.online"),
        "status": aggregate_status if "control_status" in raw else ble_status,
        "ble_status": ble_status,
        "connection_state": text(ble, "connection_state", "excavator_ble.connection_state", 40),
        "heartbeat_status": text(ble, "heartbeat_status", "excavator_ble.heartbeat_status", 40),
        "heartbeat_age_sec": number("heartbeat_age_sec"),
        "heartbeat_count": number("heartbeat_count"),
        "heartbeat_timeout_sec": number("heartbeat_timeout_sec", positive=True),
        "heartbeat_at": text(ble, "last_heartbeat_at", "excavator_ble.last_heartbeat_at", 80),
        "fault": boolean(ble, "fault", "excavator_ble.fault"),
        "enabled": boolean(ble, "enabled", "excavator_ble.enabled"),
        "last_error": text(ble, "last_error", "excavator_ble.last_error", 240),
        "last_heartbeat_error": text(ble, "last_heartbeat_error", "excavator_ble.last_heartbeat_error", 240),
        "device_name": text(ble, name_key, "excavator_ble." + name_key, 80),
        "device_address": text(ble, address_key, "excavator_ble." + address_key, 80),
        "last_sent": text(ble, "last_sent", "excavator_ble.last_sent", 80),
        "command": text(ble, "command", "excavator_ble.command", 80),
        "pending": boolean(ble, "pending", "excavator_ble.pending"),
        "episode_id": text(ble, "episode_id", "excavator_ble.episode_id", 160),
        "ack_verified": boolean(ble, "ack_verified", "excavator_ble.ack_verified"),
        "hazard_latched": boolean(raw, "hazard_latched", "hazard_latched"),
        "restriction_required": boolean(raw, "restriction_required", "restriction_required"),
    }
    result.update({"invalid_fields": invalid, "invalid": bool(invalid)})
    return result


def summarize_vision_status(raw: dict) -> dict:
    """Preserve Vision's *actual* site, latched, camera and fused semantics.

    No judged person is UNKNOWN, not SAFE. Camera DANGER is not the same as
    fused site DANGER. Do not manufacture a control/broadcast confirmation.
    """
    if not isinstance(raw, dict):
        raise ValueError("Vision API status must be a JSON object")
    cameras = {}
    for item in raw.get("cameras", []):
        if not isinstance(item, dict) or item.get("id") not in _ALLOWED_CAMERAS:
            continue
        cid = item["id"]
        cameras[cid] = {
            "risk": _state(item.get("risk")),
            "observation_valid": _bool(item.get("observation_valid")),
            "health": str(item.get("health") or "UNKNOWN")[:80],
            "risk_reasons": [str(r)[:120] for r in (item.get("risk_reasons") or [])[:6]],
            "inference_fps": item.get("inference_fps"),
            "capture_age_ms": item.get("capture_age_ms"),
            "result_age_ms": item.get("result_age_ms"),
        }
    for cid in _ALLOWED_CAMERAS:
        cameras.setdefault(cid, {"risk": "UNKNOWN", "observation_valid": False,
                                 "health": "UNKNOWN", "risk_reasons": [],
                                 "inference_fps": None, "capture_age_ms": None,
                                 "result_age_ms": None})
    persons = []
    for item in raw.get("persons", [])[:25]:
        if not isinstance(item, dict):
            continue
        per_camera = item.get("camera_states") or {}
        persons.append({
            "person_id": str(item.get("person_id") or "-")[:40],
            "state": _state(item.get("state")),
            "camera_states": {cid: _state(per_camera.get(cid)) for cid in _ALLOWED_CAMERAS},
            "judged": _bool(item.get("judged")),
        })
    return {
        "site_state": _state(raw.get("site_state")),
        "risk": _state(raw.get("risk")),  # final site state, includes LATCH
        "hazard_latched": _bool(raw.get("hazard_latched")),
        "reset_allowed": _bool(raw.get("reset_allowed")),
        "release_candidate": _bool(raw.get("release_candidate")),
        "episode_id": str(raw.get("episode_id") or "")[:80],
        "observation": str(raw.get("observation") or "UNAVAILABLE")[:40],
        "observation_fault": _bool(raw.get("observation_fault")),
        "inference_alive": _bool(raw.get("inference_alive")),
        "running": _bool(raw.get("running")),
        "total_inference_fps": raw.get("total_inference_fps"),
        "reasons": [str(r)[:160] for r in (raw.get("reasons") or [])[:8]],
        "risk_method": str(raw.get("risk_method") or "")[:100],
        "persons": persons,
        "cameras": cameras,
        "external": {str(k)[:30]: str(v)[:60] for k, v in
                     (raw.get("external") or {}).items()},
        "control": summarize_control_status(raw),
        "source": "Vision Jetson /api/status (READ ONLY)",
    }


class VisionStatusBridge:
    """A single bounded background GET, shared by all UI clients."""
    def __init__(self, *, host="192.168.100.1", port=5010, interval_sec=1.5,
                 timeout_sec=1.5, stale_sec=5.0, fetch=None, mono=None):
        self.host = host
        self.port = int(port)
        self.interval_sec = max(0.5, float(interval_sec))
        self.timeout_sec = float(timeout_sec)
        self.stale_sec = float(stale_sec)
        self._fetch = fetch or self._http_fetch
        self._mono = mono or time.monotonic
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self._last = None
        self._last_at = None
        self._received_at = None
        self._last_fetch_ok = None
        self._error = None

    def _http_fetch(self):
        url = f"http://{self.host}:{self.port}/api/status"
        with _OPENER.open(Request(url, headers={"Accept": "application/json"}),
                          timeout=self.timeout_sec) as response:
            data = response.read(_MAX_STATUS_BYTES + 1)
            if len(data) > _MAX_STATUS_BYTES:
                raise ValueError("Vision status payload too large")
            return json.loads(data.decode("utf-8"))

    def poll_once(self):
        try:
            status = summarize_vision_status(self._fetch())
        except Exception as exc:
            with self._lock:
                self._error = f"{type(exc).__name__}: {str(exc)[:150]}"
                self._last_fetch_ok = False
            return False
        with self._lock:
            self._last = status
            self._last_at = self._mono()
            self._received_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
            self._last_fetch_ok = True
            self._error = None
        return True

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="sayfe-vision-http-status", daemon=True)
        self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            self.poll_once()
            self._stop.wait(self.interval_sec)

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=self.timeout_sec + 1)

    def snapshot(self):
        with self._lock:
            last, last_at, error = self._last, self._last_at, self._error
            received_at, last_fetch_ok = self._received_at, self._last_fetch_ok
        age = None if last_at is None else max(0.0, self._mono() - last_at)
        transport = {"received_at": received_at, "last_fetch_ok": last_fetch_ok,
                     "poll_error": error}
        fresh = last is not None and age is not None and age <= self.stale_sec
        if fresh:
            return {**last, **transport, "available": True, "fresh": True,
                    "age_sec": round(age, 2), "error": None}
        # Never keep a stale SAFE or DANGER claim under the current status.
        return {
            **transport,
            "available": False, "fresh": False, "age_sec": round(age, 2) if age is not None else None,
            "error": error or "Vision HTTP 상태 수신 대기/지연",
            "risk": "UNKNOWN", "site_state": "UNKNOWN", "hazard_latched": None,
            "reset_allowed": False, "observation": "UNAVAILABLE", "persons": [],
            "cameras": {cid: {"risk": "UNKNOWN", "observation_valid": False,
                              "inference_fps": None, "health": "UNKNOWN"} for cid in _ALLOWED_CAMERAS},
            "last_known_risk": last.get("risk") if last else None,
            "source": "Vision Jetson /api/status (READ ONLY)",
        }


class VisionMJPEGRelay:
    """One upstream MJPEG connection per camera, shared across UI browsers.

    Stops upstream when viewers leave. Limited frame size, fixed camera IDs,
    read timeout, reconnection. It never encodes frames or runs inference.
    """
    def __init__(self, *, host="192.168.100.1", port=5010, timeout_sec=4.0,
                 opener=None, mono=None):
        self.host, self.port = host, int(port)
        self.timeout_sec = float(timeout_sec)
        self._opener = opener or _OPENER
        self._mono = mono or time.monotonic
        self._stop = threading.Event()
        self._condition = threading.Condition()
        self._cam = {cid: {"frame": None, "seq": 0, "clients": 0,
                           "thread": None, "last_at": None, "error": None}
                     for cid in _ALLOWED_CAMERAS}

    def _update(self, cid, *, frame=None, error=None):
        with self._condition:
            item = self._cam[cid]
            if frame is not None:
                item["frame"] = frame
                item["seq"] += 1
                item["last_at"] = self._mono()
                item["error"] = None
            else:
                item["error"] = error
            self._condition.notify_all()

    def _worker(self, cid):
        while not self._stop.is_set():
            with self._condition:
                if self._cam[cid]["clients"] <= 0:
                    return
            url = f"http://{self.host}:{self.port}/video_feed/{cid}"
            try:
                with self._opener.open(Request(url, headers={"Accept": "multipart/x-mixed-replace"}),
                                       timeout=self.timeout_sec) as response:
                    buffer = bytearray()
                    read = getattr(response, "read1", None) or response.read
                    while not self._stop.is_set():
                        with self._condition:
                            if self._cam[cid]["clients"] <= 0:
                                return
                        chunk = read(8192)
                        if not chunk:
                            raise ConnectionError("Vision stream ended")
                        buffer.extend(chunk)
                        while True:
                            start = buffer.find(b"\xff\xd8")
                            if start < 0:
                                if len(buffer) > _MAX_FRAME_BYTES:
                                    del buffer[:-1]
                                break
                            end = buffer.find(b"\xff\xd9", start + 2)
                            if end < 0:
                                if start:
                                    del buffer[:start]
                                if len(buffer) > _MAX_FRAME_BYTES:
                                    raise ValueError("Vision JPEG frame too large")
                                break
                            jpg = bytes(buffer[start:end + 2])
                            del buffer[:end + 2]
                            if len(jpg) <= _MAX_FRAME_BYTES:
                                self._update(cid, frame=jpg)
            except Exception as exc:
                self._update(cid, error=f"{type(exc).__name__}: {str(exc)[:100]}")
                self._stop.wait(1.0)

    def frames(self, cid):
        if cid not in _ALLOWED_CAMERAS:
            raise ValueError("Unknown camera")
        with self._condition:
            item = self._cam[cid]
            item["clients"] += 1
            start_thread = item["thread"] is None or not item["thread"].is_alive()
            if start_thread:
                item["thread"] = threading.Thread(target=self._worker, args=(cid,),
                                                  name=f"sayfe-vision-stream-{cid}", daemon=True)
                item["thread"].start()
            seen = item["seq"]
        try:
            while not self._stop.is_set():
                with self._condition:
                    self._condition.wait_for(lambda: self._stop.is_set() or
                        self._cam[cid]["seq"] != seen, timeout=2.0)
                    item = self._cam[cid]
                    if self._stop.is_set():
                        return
                    if item["seq"] == seen:
                        # End stale client stream so img.onerror can reconnect.
                        if item["last_at"] is None or self._mono() - item["last_at"] > 8.0:
                            return
                        continue
                    seen, frame = item["seq"], item["frame"]
                yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: " + \
                      str(len(frame)).encode("ascii") + b"\r\n\r\n" + frame + b"\r\n"
        finally:
            with self._condition:
                self._cam[cid]["clients"] -= 1
                self._condition.notify_all()

    def snapshot(self):
        with self._condition:
            output = {}
            for cid, item in self._cam.items():
                age = None if item["last_at"] is None else max(0.0, self._mono() - item["last_at"])
                output[cid] = {"clients": item["clients"], "frame_age_sec": None if age is None else round(age, 2),
                               "online": item["clients"] > 0 and age is not None and age <= 4.0,
                               "error": item["error"]}
            return output

    def stop(self):
        self._stop.set()
        with self._condition:
            self._condition.notify_all()
