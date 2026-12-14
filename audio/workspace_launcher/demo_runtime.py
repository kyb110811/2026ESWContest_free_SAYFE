"""Start/check this demo only. Never stop another stack or configure a transmitter."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "source"
OUTPUT = ROOT / "output_finals_20261106"
STATUS = OUTPUT / "final_ui"
BASE_URL = "http://127.0.0.1:15000"
READY_MIC_STATES = {"ready", "requested", "listening", "processing"}


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def listening_pids(port):
    result = subprocess.run(
        ["lsof", "-nP", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
        capture_output=True, text=True, timeout=5, check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"Cannot identify port {port} owner")
    return {int(value) for value in result.stdout.split() if value.isdigit()}


def process_info(pid):
    folder = Path("/proc") / str(pid)
    try:
        args = [item.decode(errors="replace") for item in (folder / "cmdline").read_bytes().split(b"\0") if item]
        cwd = (folder / "cwd").resolve(strict=True)
        return {"pid": int(pid), "cwd": str(cwd), "args": args}
    except (OSError, ValueError):
        return None


def demo_processes():
    rows = []
    for folder in Path("/proc").iterdir():
        if folder.name.isdigit():
            row = process_info(folder.name)
            if row and row["cwd"] == str(SOURCE):
                rows.append(row)
    return sorted(rows, key=lambda row: row["pid"])


def owns_ui(pid):
    row = process_info(pid)
    return bool(row and row["cwd"] == str(SOURCE)
                and str(SOURCE / "src/ui/safety_web_final.py") in row["args"])


def require_own_ui():
    pids = listening_pids(15000)
    if len(pids) != 1 or not all(owns_ui(pid) for pid in pids):
        raise RuntimeError("Port 15000 is not owned by this demo UI; no commands sent")
    return next(iter(pids))


def controller_pids():
    target = str(SOURCE / "scripts/ui_mic_controller.py")
    return [row["pid"] for row in demo_processes() if target in row["args"]]


def _wait_for_exit(pid, process=None, timeout=15.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process is not None:
            process.poll()
        if not Path(f"/proc/{pid}").exists():
            return True
        time.sleep(0.2)
    return not Path(f"/proc/{pid}").exists()


def stop_demo_ui(pid, process=None):
    """Stop this demo's broadcast stack first, then its UI, on terminal exit."""
    if not owns_ui(pid):
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT)
            try:
                process.wait(timeout=15.0)
            except subprocess.TimeoutExpired:
                print("Demo launcher did not exit after SIGINT; it may still be starting.",
                      file=sys.stderr, flush=True)
        return

    active_state = {}
    try:
        active_state = request_json("/api/state")
    except (OSError, HTTPError, URLError, ValueError) as error:
        print(f"Could not read final demo state before shutdown: {error}", file=sys.stderr, flush=True)

    fast_path = active_state.get("fast_path", {})
    broadcast = active_state.get("broadcast", {})
    emergency_active = bool(
        (isinstance(fast_path, dict) and fast_path.get("active"))
        or (isinstance(broadcast, dict) and broadcast.get("mode") == "emergency")
    )
    if emergency_active:
        print("Emergency broadcast is active; stopping it because Ctrl+C was requested.", flush=True)

    controllers = controller_pids()
    if active_state.get("running") is True or controllers:
        try:
            reply = request_json("/api/stop", {})
            if reply.get("ok") is not True:
                print(f"Broadcast stop API did not confirm shutdown: {reply}", file=sys.stderr, flush=True)
        except (OSError, HTTPError, URLError, ValueError) as error:
            print(f"Broadcast stop API failed: {error}; sending SIGINT to this demo controller.",
                  file=sys.stderr, flush=True)

        # The API normally waits for this graceful stop. If the controller is an
        # orphan from a previous UI session, stop only the exact process in this copy.
        for controller_pid in controller_pids():
            row = process_info(controller_pid)
            target = str(SOURCE / "scripts/ui_mic_controller.py")
            if row and row["cwd"] == str(SOURCE) and target in row["args"]:
                try:
                    os.kill(controller_pid, signal.SIGINT)
                except ProcessLookupError:
                    pass
        for controller_pid in controllers:
            _wait_for_exit(controller_pid, timeout=15.0)

    if owns_ui(pid):
        try:
            os.kill(pid, signal.SIGINT)
        except ProcessLookupError:
            pass
    _wait_for_exit(pid, process=process, timeout=15.0)


def request_json(path, payload=None, *, timeout=8):
    data = None if payload is None else json.dumps(payload).encode()
    request = Request(BASE_URL + path, data=data,
                      headers={"Content-Type": "application/json"} if data else {})
    with urlopen(request, timeout=timeout) as reply:
        return json.load(reply)


def validate_state_paths(state):
    telemetry = state.get("telemetry", {})
    required = ("vision_status_json", "gas_status_json", "control_status_json", "events_jsonl")
    for key in required:
        value = telemetry.get(key)
        if not isinstance(value, str) or Path(value).parent != STATUS:
            raise RuntimeError(f"UI has unexpected telemetry path: {key}")


def report(ui_only=False):
    pid = require_own_ui()
    state = request_json("/api/state")
    validate_state_paths(state)
    rows = demo_processes()
    args = [row["args"] for row in rows]
    checks = {"ui_workspace": True, "state_paths": True,
              "building_mode": state.get("broadcast_mode", {}).get("mode") == "building"}
    channels = state.get("channels", [])
    checks["usb_three_outputs"] = len(channels) == 3 and all(row.get("usb_ok") is True for row in channels)
    if not ui_only:
        checks.update({
            "controller": state.get("running") is True and any(str(SOURCE / "scripts/ui_mic_controller.py") in row for row in args),
            "worker_process": any(str(SOURCE / "scripts/ui_gpu_worker.py") in row for row in args),
            "worker_ready": state.get("mic", {}).get("status") in READY_MIC_STATES,
            "whisper": port_open(18080) and any(row and Path(row[0]).name == "whisper-server" for row in args),
            "btd700_pcm_owner": any(row and Path(row[0]).name == "aplay" and any("CARD=B700" in arg for arg in row) for row in args),
        })
    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "result": "SOFTWARE_READY" if all(checks.values()) else "NOT_READY",
        "ui_pid": pid, "url": BASE_URL, "source": str(SOURCE), "output": str(OUTPUT),
        "checks": checks, "mic": state.get("mic"),
        "devices": state.get("devices"), "processes": rows,
        "broadcast": {key: state.get("broadcast", {}).get(key) for key in ("mode", "title", "pulse", "status_text")},
        "limits": ["nRF USB presence is not independent BIG advertising or receiver playback verification",
                   "Control health is Vision's reported communication state, not command ACK or operation permission",
                   "No artificial hazard or microphone broadcast is injected by this check"],
    }


def validate_environment():
    expected = {"SAYFE_PROJECT_ROOT": str(SOURCE), "SAYFE_OUTPUT_ROOT": str(OUTPUT),
                "SAYFE_FINALS_OUTPUT_ROOT": str(OUTPUT), "SAYFE_CACHE_ROOT": str(ROOT / "cache"),
                "SAYFE_DEV_ENABLE_HARDWARE": "1", "SAYFE_FINALS_CONFIRM": "YES", "SAYFE_UI_PORT": "15000"}
    if any(os.environ.get(key) != value for key, value in expected.items()):
        raise RuntimeError("Use START_DEMO.sh / CHECK_DEMO.sh to load demo.env")
    if SOURCE.is_symlink() or OUTPUT.is_symlink():
        raise RuntimeError("Demo source/output must not be external symlinks")


def start(ui_only, wait):
    validate_environment()
    # Fail before touching logs when another workspace owns a required UI port.
    if port_open(15000):
        require_own_ui()
    elif listening_pids(8766):
        raise RuntimeError("Vision heartbeat port 8766 is occupied; stop the previous stack first")
    STATUS.mkdir(parents=True, exist_ok=True)
    lock = (STATUS / ".demo_start.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError as error:
        lock.close()
        raise RuntimeError("Another demo start is in progress") from error
    process = None
    pid = None
    try:
        with lock:
            if port_open(15000):
                pid = require_own_ui()
            else:
                launcher = SOURCE / "run_ui_finals.sh"
                log_path = STATUS / "demo_ui.log"
                with log_path.open("ab", buffering=0) as log:
                    log.write(("\n=== demo start " + datetime.now(timezone.utc).isoformat() + " ===\n").encode())
                    process = subprocess.Popen(["bash", str(launcher)], cwd=SOURCE,
                        stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                        start_new_session=True, close_fds=True)
                pid = process.pid
                (STATUS / "demo_ui.pid").write_text(str(pid) + "\n")
                deadline = time.monotonic() + 60
                while not port_open(15000):
                    if process.poll() is not None:
                        raise RuntimeError(f"UI launcher exited {process.returncode}; inspect {log_path}")
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"UI did not listen within 60s; inspect {log_path}")
                    time.sleep(0.5)
                pid = require_own_ui()
            state = request_json("/api/state")
            validate_state_paths(state)
            if not ui_only and not state.get("running"):
                if port_open(18080):
                    raise RuntimeError("Whisper port 18080 is occupied with no active controller; refusing duplicate start")
                # /api/start configures both nRF BIG outputs over serial before
                # returning. That command sequence can legitimately take longer
                # than the short health/status request timeout.
                reply = request_json(
                    "/api/start", {"outputs": ["BTD700", "BIG0", "BIG1"]}, timeout=90
                )
                if reply.get("ok") is not True:
                    raise RuntimeError(f"Broadcast start was not accepted: {reply}")

        print(f"Demo UI PID {pid} running at {BASE_URL}; waiting up to {wait}s for software readiness/worker",
              flush=True)
        deadline = time.monotonic() + wait
        last_result = None
        while True:
            last_result = report(ui_only)
            if last_result["result"] == "SOFTWARE_READY":
                print(json.dumps(last_result, ensure_ascii=False, indent=2), flush=True)
                print("Demo is running in the foreground. Press Ctrl+C to stop broadcast and UI.", flush=True)
                while owns_ui(pid):
                    time.sleep(0.5)
                # If the UI exits unexpectedly, do not leave its audio child behind.
                for controller_pid in controller_pids():
                    row = process_info(controller_pid)
                    target = str(SOURCE / "scripts/ui_mic_controller.py")
                    if row and row["cwd"] == str(SOURCE) and target in row["args"]:
                        os.kill(controller_pid, signal.SIGINT)
                return 0
            if time.monotonic() >= deadline:
                print(json.dumps(last_result, ensure_ascii=False, indent=2), flush=True)
                raise RuntimeError("software readiness wait expired; stopping the foreground demo")
            time.sleep(2)
    except KeyboardInterrupt:
        print("\nCtrl+C received; stopping broadcast and UI...", flush=True)
        if pid is not None:
            stop_demo_ui(pid, process)
        return 0
    except Exception:
        if pid is not None:
            stop_demo_ui(pid, process)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "check"))
    parser.add_argument("--ui-only", action="store_true", help="Do not start/require Controller and GPU Worker")
    parser.add_argument("--wait", type=int, default=300, help="Startup readiness wait in seconds (0..600)")
    args = parser.parse_args()
    if not 0 <= args.wait <= 600:
        parser.error("--wait must be 0..600")
    try:
        if args.action == "start":
            return start(args.ui_only, args.wait)
        validate_environment()
        result = report(args.ui_only)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["result"] == "SOFTWARE_READY" else 1
    except (OSError, RuntimeError, ValueError, HTTPError, URLError) as error:
        print(f"Demo {args.action} failed: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
