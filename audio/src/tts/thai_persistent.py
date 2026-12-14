"""Client lifecycle and local IPC for the isolated persistent Thai TTS worker."""

from __future__ import annotations

import json
import os
from pathlib import Path
import selectors
import shutil
import socket
import subprocess
import tempfile
import threading
import time


ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "third_party/piper_th_new"
PYTHON = RUNTIME / "venv/bin/python"
MODEL = ROOT / "models/piper_th/th_TH-tsync2-medium.onnx"
WORKER_SCRIPT = ROOT / "src/tts/thai_persistent_worker.py"
MAX_RESPONSE_BYTES = 64 * 1024


class ThaiPersistentTtsClient:
    """Manage one explicitly started worker; never auto-restart in a loop."""

    def __init__(self, *, startup_timeout=15.0, synthesis_timeout=30.0):
        self.startup_timeout = float(startup_timeout)
        self.synthesis_timeout = float(synthesis_timeout)
        self.process = None
        self.socket_path = None
        self.runtime_dir = None
        self.startup_info = None
        self._lock = threading.Lock()

    @property
    def is_alive(self):
        return self.process is not None and self.process.poll() is None

    def start(self):
        with self._lock:
            if self.is_alive:
                return {"ok": True, **self.startup_info}
            self._stop_process()
            self._cleanup_runtime()
            if not PYTHON.is_file() or not MODEL.is_file() or not WORKER_SCRIPT.is_file():
                return {"ok": False, "error": "worker_runtime_unavailable"}

            self.runtime_dir = Path(tempfile.mkdtemp(prefix="sayfe-thai-worker-"))
            os.chmod(self.runtime_dir, 0o700)
            self.socket_path = self.runtime_dir / "worker.sock"
            env = os.environ.copy()
            for key in ("PYTHONPATH", "PYTHONHOME", "LD_LIBRARY_PATH", "LD_PRELOAD"):
                env.pop(key, None)
            command = [
                str(PYTHON), "-I", "-B", str(WORKER_SCRIPT),
                "--socket", str(self.socket_path), "--model", str(MODEL),
            ]
            started = time.perf_counter()
            try:
                self.process = subprocess.Popen(
                    command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, env=env, cwd=RUNTIME,
                )
                ready = self._wait_for_ready(started)
            except OSError as exc:
                self._stop_process()
                self._cleanup_runtime()
                return {"ok": False, "error": str(exc), "status": "startup_failed"}
            if not ready.get("ok"):
                self._stop_process()
                self._cleanup_runtime()
                return ready
            self.startup_info = ready
            return dict(ready)

    def _wait_for_ready(self, started):
        selector = selectors.DefaultSelector()
        selector.register(self.process.stdout, selectors.EVENT_READ)
        try:
            deadline = started + self.startup_timeout
            while True:
                if self.process.poll() is not None:
                    stderr = self.process.stderr.read()
                    return {"ok": False, "status": "worker_dead", "error": stderr.strip()}
                remaining = deadline - time.perf_counter()
                if remaining <= 0:
                    return {"ok": False, "status": "startup_timeout", "error": "startup_timeout"}
                if not selector.select(remaining):
                    return {"ok": False, "status": "startup_timeout", "error": "startup_timeout"}
                line = self.process.stdout.readline()
                if not line:
                    continue
                try:
                    ready = json.loads(line)
                except json.JSONDecodeError:
                    return {"ok": False, "status": "startup_failed", "error": "malformed_ready"}
                if ready.get("status") != "ready" or not self.socket_path.exists():
                    return {"ok": False, "status": "startup_failed", "error": "worker_not_ready"}
                ready.update(ok=True, process_start_to_ready_sec=time.perf_counter() - started,
                             pid=self.process.pid, socket_path=str(self.socket_path))
                return ready
        finally:
            selector.close()

    def synthesize_wav(self, text, output_path, *, timeout=None):
        result_base = {
            "language": "th", "ok": False, "broadcast_supported": False,
            "verified_translation_used": False, "all_safe": False,
        }
        if not isinstance(text, str) or not text.strip():
            return {**result_base, "status": "invalid_text", "error": "invalid_text"}
        output_path = Path(output_path)
        if output_path.exists():
            return {**result_base, "status": "output_exists", "error": "output_exists"}
        try:
            output_path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return {**result_base, "status": "invalid_output", "error": str(exc)}
        request_timeout = self.synthesis_timeout if timeout is None else float(timeout)
        request = {
            "text": text,
            "output_path": str(output_path.resolve()),
            "timeout_sec": request_timeout,
        }
        started = time.perf_counter()
        response = self.request(request, timeout=request_timeout + 2.0)
        response["request_wall_sec"] = time.perf_counter() - started
        if response.get("ok"):
            response.update(result_base, ok=True, status="wav_ready")
        else:
            response = {**result_base, **response, "status": response.get("status", "tts_failed")}
        return response

    def request(self, payload, *, timeout=5.0):
        with self._lock:
            if not self.is_alive:
                return {"ok": False, "status": "worker_dead", "error": "worker_dead"}
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(timeout)
                    connection.connect(str(self.socket_path))
                    wire = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
                    connection.sendall(wire.encode("utf-8") + b"\n")
                    connection.shutdown(socket.SHUT_WR)
                    with connection.makefile("rb") as response_file:
                        raw = response_file.readline(MAX_RESPONSE_BYTES + 1)
                if len(raw) > MAX_RESPONSE_BYTES:
                    return {"ok": False, "status": "protocol_error", "error": "response_too_large"}
                response = json.loads(raw)
                if not isinstance(response, dict):
                    raise ValueError("response_must_be_object")
                return response
            except socket.timeout:
                # A hard hang cannot be safely interrupted inside ONNX Runtime.
                self._stop_process()
                return {"ok": False, "status": "synthesis_timeout", "error": "synthesis_timeout"}
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                status = "worker_dead" if not self.is_alive else "protocol_error"
                return {"ok": False, "status": status, "error": str(exc) or status}

    def restart(self):
        self.shutdown()
        return self.start()

    def shutdown(self, timeout=5.0):
        with self._lock:
            response = {"ok": True, "status": "already_stopped"}
            if self.is_alive:
                try:
                    response = self._request_without_lock({"op": "shutdown"}, timeout=timeout)
                    self.process.wait(timeout=timeout)
                except (OSError, subprocess.TimeoutExpired):
                    self._stop_process()
                    response = {"ok": False, "status": "forced_shutdown"}
            self._stop_process()
            self._cleanup_runtime()
            self.startup_info = None
            return response

    def _request_without_lock(self, payload, timeout):
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(timeout)
            connection.connect(str(self.socket_path))
            connection.sendall(json.dumps(payload).encode("utf-8") + b"\n")
            connection.shutdown(socket.SHUT_WR)
            with connection.makefile("rb") as response_file:
                return json.loads(response_file.readline(MAX_RESPONSE_BYTES + 1))

    def _stop_process(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2.0)
        if self.process is not None:
            for stream in (self.process.stdout, self.process.stderr):
                if stream is not None:
                    stream.close()
        self.process = None

    def _cleanup_runtime(self):
        if self.runtime_dir is not None:
            resolved = self.runtime_dir.resolve()
            if resolved.parent == Path(tempfile.gettempdir()).resolve() and resolved.name.startswith(
                    "sayfe-thai-worker-"):
                shutil.rmtree(resolved, ignore_errors=True)
        self.socket_path = None
        self.runtime_dir = None

    def __enter__(self):
        result = self.start()
        if not result.get("ok"):
            raise RuntimeError(result)
        return self

    def __exit__(self, _exc_type, _exc_value, _traceback):
        self.shutdown()

