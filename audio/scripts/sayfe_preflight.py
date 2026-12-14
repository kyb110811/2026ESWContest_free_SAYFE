#!/usr/bin/env python3
"""SAYFE Audio Jetson: read-only link / device preflight used by ./start_sayfe.sh.

Nothing here sends a command to a device: it reads files (``vision_status.json``,
``gas_status.json``, ``/proc/asound/cards``), lists processes, resolves
``/dev/serial/by-id`` links and issues HTTP GETs (Vision ``/api/status``, UI ``/api/state``).
It never resets a watchdog, a hazard latch or ``manual_reset_required``.

``READY`` is printed only when every REQUIRED check is OK.  Anything that cannot be verified
by software (for example that a receiver really hears the Auracast broadcast) is said so.

Exit code: 0 = READY, 1 = NOT READY, 2 = usage error.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

OK, FAIL, WARN, UNKNOWN = "OK", "FAIL", "WARN", "UNKNOWN"
TAGS = {OK: "[ OK ]", FAIL: "[FAIL]", WARN: "[WARN]", UNKNOWN: "[ ?? ]"}
READY_MIC_STATES = {"ready", "requested", "listening", "processing"}
FAULT_WORDS = re.compile(r"UNAVAILABLE|STALE|FAULT|ERROR|LOST|TIMEOUT", re.I)
NRF_ERROR_WORDS = re.compile(r"error|fail|invalid|unknown command|not found|usage:", re.I)

EXPECTED_ENV = (          # reported (not enforced) when attaching to a system that is already running
    "SAYFE_EXPLOSION_ZONE_ROUTING", "SAYFE_VISION_RISK_FASTPATH", "SAYFE_VISION_RISK_REPEAT_SEC",
    "SAYFE_AUDIO_EVENT_FASTPATH", "SAYFE_AUDIO_SIREN_FASTPATH",
)


@dataclass
class Check:
    key: str
    title: str
    status: str
    detail: str = ""
    action: str = ""
    required: bool = True

    @property
    def blocking(self) -> bool:
        return self.required and self.status != OK


@dataclass
class Config:
    status_dir: Path = Path("output/final_ui")
    asound: Path = Path("/proc/asound/cards")
    ui_url: str = "http://127.0.0.1:15000"
    vision_host: str = "192.168.100.1"
    vision_port: int = 5010
    iface: str = "enP8p1s0"
    bind_ip: str = "192.168.100.2"
    lan_profile: str = "SAYFE-LAN"
    nrf_byid: str = "/dev/serial/by-id/usb-SEGGER_J-Link_000000000000-if00"
    byid_glob: str = "/dev/serial/by-id/usb-SEGGER_J-Link_*-if00"
    http_timeout: float = 2.5
    optional: set[str] = field(default_factory=set)
    ui_log: Path | None = None
    ui_pid: int | None = None
    ip_output_file: Path | None = None
    ps_output_file: Path | None = None
    ui_started_by_script: bool = False
    now: Callable[[], float] = time.time

    @property
    def vision_url(self) -> str:
        return f"http://{self.vision_host}:{self.vision_port}/api/status"


# ----------------------------------------------------------------------- helpers
def http_get_json(url: str, timeout: float) -> tuple[Any, str]:
    """GET only.  Returns (data, '') or (None, reason)."""
    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(4_000_000)
        return json.loads(raw.decode("utf-8")), ""
    except urllib.error.HTTPError as error:
        return None, f"HTTP {error.code}"
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        reason = getattr(error, "reason", error)
        return None, "응답 시간 초과" if "timed out" in str(reason).lower() else f"연결 불가({reason})"
    except ValueError:
        return None, "JSON이 아닌 응답"


def read_json(path: Path) -> dict | None:
    try:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else None
    except (OSError, ValueError):
        return None


def file_age(path: Path, now: float) -> float | None:
    try:
        return max(0.0, now - Path(path).stat().st_mtime)
    except OSError:
        return None


def _run_text(command: list[str]) -> str:
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def ip_output(cfg: Config) -> str:
    if cfg.ip_output_file is not None:
        try:
            return cfg.ip_output_file.read_text(encoding="utf-8")
        except OSError:
            return ""
    return _run_text(["ip", "-4", "-o", "addr", "show", "dev", cfg.iface])


def ps_output(cfg: Config) -> str:
    if cfg.ps_output_file is not None:
        try:
            return cfg.ps_output_file.read_text(encoding="utf-8")
        except OSError:
            return ""
    return _run_text(["ps", "-eo", "pid,args"])


def asound_text(cfg: Config) -> str:
    try:
        return cfg.asound.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return ""


def resolve_nrf_port(cfg: Config) -> tuple[str | None, str]:
    """Stable device path for the nRF5340 shell: configured by-id link, else the only J-Link link."""
    configured = Path(cfg.nrf_byid)
    if configured.exists():
        return str(configured), "설정된 by-id 경로"
    candidates = sorted(glob.glob(cfg.byid_glob))
    if len(candidates) == 1:
        return candidates[0], "유일한 J-Link by-id 경로를 대신 사용"
    if len(candidates) > 1:
        return None, f"J-Link가 {len(candidates)}개 있어 어느 것인지 알 수 없음: {', '.join(candidates)}"
    return None, "J-Link by-id 경로 없음"


# ------------------------------------------------------------------- pre-start checks
def check_lan(cfg: Config) -> Check:
    text = ip_output(cfg)
    if re.search(rf"\binet {re.escape(cfg.bind_ip)}/", text):
        return Check("lan", "LAN (Vision 연결)", OK, f"{cfg.bind_ip} on {cfg.iface}")
    return Check("lan", "LAN (Vision 연결)", FAIL, f"{cfg.iface}에 {cfg.bind_ip} 주소가 없음",
                 f"nmcli con up {cfg.lan_profile}  (하트비트 서버는 이 주소가 있어야 시작됨)")


def check_btd700_usb(cfg: Config) -> Check:
    text = asound_text(cfg)
    if re.search(r"\bB700\b|BTD 700", text):
        return Check("btd700_usb", "BTD700 USB 오디오", OK, "ALSA 카드 B700 인식")
    return Check("btd700_usb", "BTD700 USB 오디오", FAIL, "ALSA 카드 B700 없음",
                 "BTD700 전원·USB 케이블 확인 (aplay -l 에 'BTD 700'이 보여야 함)")


def check_nrf_usb(cfg: Config) -> Check:
    text = asound_text(cfg)
    if "nRF5340 USB Audio" in text or re.search(r"\[Audio\s*\]", text):
        return Check("nrf_usb", "nRF5340 USB 오디오", OK, "ALSA 카드 Audio(nRF5340) 인식")
    return Check("nrf_usb", "nRF5340 USB 오디오", FAIL, "ALSA 카드 Audio(nRF5340 USB Audio) 없음",
                 "nRF5340 Audio DK 전원·USB 케이블 확인")


def check_nrf_serial(cfg: Config) -> Check:
    port, how = resolve_nrf_port(cfg)
    if port is None:
        return Check("nrf_serial", "nRF5340 설정용 시리얼 포트", FAIL, how,
                     "J-Link USB(VCOM) 연결 확인. 포트 없이 시작하면 Auracast 설정 단계에서 중단됨")
    resolved = os.path.realpath(port)
    return Check("nrf_serial", "nRF5340 설정용 시리얼 포트", OK, f"{port} -> {resolved} ({how})")


def pre_checks(cfg: Config) -> list[Check]:
    return [check_lan(cfg), check_btd700_usb(cfg), check_nrf_usb(cfg), check_nrf_serial(cfg)]


# ----------------------------------------------------------------- post-start checks
def check_ui(cfg: Config) -> tuple[Check, dict | None]:
    data, err = http_get_json(f"{cfg.ui_url}/api/state", cfg.http_timeout)
    if data is None:
        return Check("ui", "SAYFE UI", FAIL, f"{cfg.ui_url} 응답 없음: {err}",
                     "./start_sayfe.sh 로 UI 시작 (로그: output/final_ui/start_sayfe_ui.log)"), None
    return Check("ui", "SAYFE UI", OK, f"{cfg.ui_url} 응답"), data


def check_worker(state: dict | None) -> Check:
    title = "방송 시스템 (WORKER_READY)"
    if state is None:
        return Check("worker", title, UNKNOWN, "UI 상태를 읽을 수 없음", "UI 응답부터 확인")
    mic = state.get("mic") if isinstance(state.get("mic"), dict) else {}
    status = str(mic.get("status") or "stopped")
    if state.get("running") and status in READY_MIC_STATES:
        return Check("worker", title, OK, f"컨트롤러·워커 준비 완료 (mic={status})")
    if state.get("running"):
        return Check("worker", title, FAIL, f"워커 준비 중 (mic={status}) — 모델 로딩이 끝나기 전에는 Fast Path가 동작하지 않음",
                     "WORKER_READY 가 나올 때까지 대기 (--wait 로 기다릴 수 있음)")
    return Check("worker", title, FAIL, "방송 시작 전 (컨트롤러/워커가 실행 중이 아님 → Fast Path 동작 안 함)",
                 "UI에서 '방송 시작'을 누르거나 ./start_sayfe.sh --auto-start-broadcast 로 승인 후 시작")


def check_vision_heartbeat(cfg: Config) -> Check:
    title = "Vision 하트비트 (TCP 8766)"
    data = read_json(cfg.status_dir / "vision_status.json")
    if data is None:
        return Check("vision_hb", title, FAIL, "vision_status.json 없음/읽기 불가", "UI가 시작됐는지 확인")
    status = str(data.get("watchdog_status") or "")
    age = data.get("heartbeat_age_sec")
    limit = data.get("heartbeat_timeout_sec") or 3.5
    file_stale = file_age(cfg.status_dir / "vision_status.json", cfg.now())
    reset = data.get("manual_reset_required") is True
    note = " · manual_reset_required=true (자동 해제하지 않음: Vision 쪽 수동 리셋 필요)" if reset else ""
    if status == "NORMAL" and isinstance(age, (int, float)) and age <= limit and (file_stale is None or file_stale <= limit + 2):
        return Check("vision_hb", title, OK, f"NORMAL · 마지막 수신 {age:.1f}초 전 · seq={data.get('heartbeat_seq')}{note}")
    if status == "DEVICE_FAULT":
        return Check("vision_hb", title, FAIL,
                     f"DEVICE_FAULT: {data.get('fault_component') or '-'} · {data.get('fault_reason') or data.get('reason') or '원인 미상'}{note}",
                     "Vision Jetson에서 해당 카메라/추론 입력을 점검 (예: CAM2 USB·전원). 복구 후에도 수동 리셋 필요")
    if status in ("COMM_LOST", "ERROR", "STOPPED", "WAITING_FIRST_HEARTBEAT", ""):
        return Check("vision_hb", title, FAIL, f"{status or '상태 없음'} · {data.get('detail') or data.get('reason') or ''}".rstrip(" ·"),
                     "Vision Jetson 프로그램 실행·LAN(192.168.100.x) 연결 확인 (Vision이 192.168.100.2:8766으로 접속해야 함)")
    return Check("vision_hb", title, FAIL, f"{status} · 마지막 수신 {age}초 전 (오래됨)", "Vision 하트비트 송신 확인")


def check_vision_http(cfg: Config) -> tuple[Check, dict | None]:
    title = "Vision HTTP (:5010 /api/status)"
    data, err = http_get_json(cfg.vision_url, cfg.http_timeout)
    if data is None:
        return Check("vision_http", title, FAIL, f"{cfg.vision_url} {err} (하트비트와 별개의 연결)",
                     "Vision 웹 서버(포트 5010) 실행 확인 — 굴착기 위험 HTTP 브리지는 이 응답이 있어야 동작"), None
    problems = []
    if data.get("running") is not True:
        problems.append("running=false")
    if data.get("inference_alive") is not True:
        problems.append("inference_alive=false")
    if data.get("observation_fault") not in (False, None):
        problems.append("observation_fault")
    if data.get("observation") not in ("OBSERVING", None):
        problems.append(f"observation={data.get('observation')}")
    if data.get("pipeline_error"):
        problems.append(f"pipeline_error={data.get('pipeline_error')}")
    reasons = data.get("camera_reasons") if isinstance(data.get("camera_reasons"), dict) else {}
    for camera, items in reasons.items():
        joined = ",".join(map(str, items)) if isinstance(items, list) else str(items)
        if FAULT_WORDS.search(joined):
            problems.append(f"{camera}: {joined}")
    if problems:
        return Check("vision_http", title, FAIL, "; ".join(problems),
                     "Vision Jetson의 카메라/추론 상태 점검 (이 상태에서는 위험 판정을 신뢰할 수 없음)"), data
    return Check("vision_http", title, OK, f"running · inference_alive · {data.get('observation') or 'OBSERVING'} · risk={data.get('risk')}"), data


def check_excavator(vision: dict | None, cfg: Config) -> Check:
    title = "굴착기 ESP32 (Vision이 BLE 연결)"
    if vision is None:
        return Check("excavator", title, UNKNOWN, "Vision HTTP 응답이 없어 확인 불가", "Vision HTTP 먼저 복구",
                     required="excavator" not in cfg.optional)
    ble = vision.get("excavator_ble") if isinstance(vision.get("excavator_ble"), dict) else {}
    state = str(ble.get("connection_state") or "UNKNOWN")
    if ble.get("connected") is True:
        return Check("excavator", title, OK, f"BLE {state} · control_status={vision.get('control_status')}",
                     required="excavator" not in cfg.optional)
    return Check("excavator", title, FAIL,
                 f"BLE {state} · control_connected={vision.get('control_connected')} · control_status={vision.get('control_status')}",
                 "굴착기 ESP32 전원·거리 확인 (연결과 재연결은 Vision Jetson 프로그램이 담당)",
                 required="excavator" not in cfg.optional)


def check_gas(cfg: Config) -> Check:
    title = "가스 ESP32 (BLE)"
    path = cfg.status_dir / "gas_status.json"
    data = read_json(path)
    if data is None:
        return Check("gas", title, FAIL, "gas_status.json 없음/읽기 불가", "UI 시작 확인 (UI가 BLE 연결을 담당)",
                     required="gas" not in cfg.optional)
    limit = data.get("rx_timeout_sec") if isinstance(data.get("rx_timeout_sec"), (int, float)) else 3.0
    since = data.get("seconds_since_valid_rx")
    age = file_age(path, cfg.now())
    if age is not None and age > 5.0:
        return Check("gas", title, FAIL, f"상태 파일이 {age:.0f}초째 갱신되지 않음 (UI 가스 서비스 정지?)",
                     "UI 프로세스 상태 확인", required="gas" not in cfg.optional)
    if data.get("ble_connected") is True and isinstance(since, (int, float)) and since <= limit:
        return Check("gas", title, OK, f"BLE 연결 · 마지막 정상 수신 {since:.1f}초 전 · MQ={data.get('mq')}",
                     required="gas" not in cfg.optional)
    last = data.get("last_valid_rx_at") or "수신 기록 없음"
    since_text = f"{since:.0f}초 전" if isinstance(since, (int, float)) else "-"
    return Check("gas", title, FAIL, f"BLE 미연결/수신 없음 · 마지막 정상 수신 {last} ({since_text})",
                 "가스 ESP32(ESP32C3_MQ) 전원·거리·다른 기기 연결 여부 확인. 3초 간격으로 계속 재스캔 중이며 "
                 "output/final_ui/gas_ble_auto.log 에서 not_found/CONNECTED 확인",
                 required="gas" not in cfg.optional)


def check_btd700_stream(cfg: Config, worker_ok: bool) -> Check:
    title = "BTD700 한국어 출력 스트림"
    if not re.search(r"\bB700\b|BTD 700", asound_text(cfg)):
        return Check("btd700_stream", title, FAIL, "ALSA 카드 B700 없음", "BTD700 연결 확인 후 방송 시스템을 다시 시작")
    alive = any("aplay" in line and "CARD=B700" in line for line in ps_output(cfg).splitlines())
    if alive:
        return Check("btd700_stream", title, OK, "aplay(B700) 실행 중 — 장치가 열려 있음 (수신기 청취는 별도 확인)")
    if not worker_ok:
        return Check("btd700_stream", title, FAIL, "출력 프로세스 없음 (방송 시스템 시작 전)", "방송 시작 후 다시 점검")
    return Check("btd700_stream", title, FAIL,
                 "방송 시스템은 실행 중인데 aplay(B700)가 없음 — 한국어 출력이 끊긴 상태일 수 있음",
                 "BTD700 USB 재연결 후 방송 시스템 정상 종료·재시작 (현재 코드는 BTD700 자동 복구 없음)")


def check_nrf_setup(cfg: Config) -> Check:
    title = "nRF5340 Auracast 방송 설정"
    if not cfg.ui_started_by_script or cfg.ui_log is None:
        return Check("nrf_setup", title, WARN,
                     "이번 실행에서 설정 응답을 보지 못함 (기존 실행 중인 UI에 연결). 소프트웨어로는 방송 상태를 확인할 수 없음",
                     "수신기에서 CHINESE / VIETNAMESE 방송이 보이는지 직접 확인", required=False)
    try:
        text = cfg.ui_log.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        text = ""
    if "Auracast setup complete" not in text:
        return Check("nrf_setup", title, FAIL, "설정 완료 로그가 없음", f"{cfg.ui_log} 확인", required=True)
    bad = [line for line in text.splitlines() if line.startswith("RECV:") and NRF_ERROR_WORDS.search(line)]
    if bad:
        return Check("nrf_setup", title, FAIL, f"nRF 응답에 오류 문구: {bad[0][:120]}", f"{cfg.ui_log} 의 SEND:/RECV: 확인")
    return Check("nrf_setup", title, OK,
                 "설정 명령 전송 완료·오류 응답 없음 (방송이 실제로 송출되는지는 수신기에서 확인)")


def check_env(cfg: Config) -> Check:
    if not cfg.ui_pid:
        return Check("env", "Fast Path 설정", WARN, "실행 중인 UI PID를 몰라 확인 생략", required=False)
    try:
        raw = Path(f"/proc/{cfg.ui_pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return Check("env", "Fast Path 설정", WARN, "UI 환경을 읽을 수 없음", required=False)
    env = dict(item.decode("utf-8", "ignore").split("=", 1) for item in raw if b"=" in item)
    shown = ", ".join(f"{key.replace('SAYFE_', '')}={env.get(key, '(없음)')}" for key in EXPECTED_ENV)
    return Check("env", "Fast Path 설정", OK, shown, required=False)


def post_checks(cfg: Config) -> list[Check]:
    ui, state = check_ui(cfg)
    worker = check_worker(state)
    vision_http, vision = check_vision_http(cfg)
    checks = [
        ui, worker, check_vision_heartbeat(cfg), vision_http, check_excavator(vision, cfg), check_gas(cfg),
        check_btd700_stream(cfg, worker.status == OK), check_nrf_setup(cfg), check_env(cfg),
    ]
    if ui.status != OK:                      # no UI: the checks that depend on it are not trustworthy
        return [ui] + [c for c in checks if c.key in ("vision_http", "excavator")] + \
               [Check("worker", "방송 시스템 (WORKER_READY)", FAIL, "UI가 없어 확인 불가")]
    return checks


# --------------------------------------------------------------------------- output
def render(checks: list[Check], title: str, now: float, final: bool = True) -> str:
    lines = [f"== {title} ({datetime.fromtimestamp(now).strftime('%H:%M:%S')}) =="]
    for check in checks:
        mark = TAGS[check.status]
        suffix = "" if check.required else "  (참고)"
        lines.append(f"{mark} {check.title}{suffix}: {check.detail}")
        if check.status != OK and check.action:
            lines.append(f"       → 조치: {check.action}")
    blocking = [c for c in checks if c.blocking]
    if not final:
        # the pre-start section must never read like the overall verdict
        if blocking:
            lines.append(f"시작 전 점검: 미통과 {len(blocking)}건 — " + ", ".join(c.title for c in blocking))
        else:
            lines.append("시작 전 점검: 통과 (아직 READY 판정이 아님 — 시작 후 최종 점검에서 판정)")
    elif blocking:
        lines.append("결과: NOT READY — 미충족 " + f"{len(blocking)}건: " + ", ".join(c.title for c in blocking))
    else:
        lines.append("결과: READY (소프트웨어 점검 기준 — 수신기에서 실제 청취는 별도로 확인하세요)")
    return "\n".join(lines)


def run_phase(cfg: Config, phase: str, wait: float, out=sys.stdout) -> int:
    builder = {"lan": lambda c: [check_lan(c)], "pre": pre_checks}.get(phase, post_checks)
    title = {"lan": "LAN 점검", "pre": "시작 전 장치 점검"}.get(phase, "SAYFE 준비 상태 점검")
    deadline = cfg.now() + max(0.0, wait)
    last = None
    while True:
        checks = builder(cfg)
        signature = [(c.key, c.status, c.detail) for c in checks]
        blocking = [c for c in checks if c.blocking]
        if not blocking or cfg.now() >= deadline:
            print(render(checks, title, cfg.now(), final=phase == "post"), file=out, flush=True)
            return 1 if blocking else 0
        if signature != last:
            waiting = ", ".join(c.title for c in blocking)
            print(f"  … 대기 중 ({int(deadline - cfg.now())}초 남음): {waiting}", file=out, flush=True)
            last = signature
        time.sleep(2.0)


def build_config(args: argparse.Namespace) -> Config:
    env = os.environ
    return Config(
        status_dir=Path(args.status_dir),
        asound=Path(args.asound),
        ui_url=args.ui_url or f"http://127.0.0.1:{env.get('SAYFE_UI_PORT', '15000')}",
        vision_host=args.vision_host or env.get("SAYFE_VISION_HTTP_HOST", "192.168.100.1"),
        vision_port=int(args.vision_port or env.get("SAYFE_VISION_HTTP_PORT", "5010")),
        iface=args.iface or env.get("SAYFE_LAN_IFACE", "enP8p1s0"),
        bind_ip=args.bind_ip or env.get("SAYFE_VISION_HEARTBEAT_BIND", "192.168.100.2"),
        lan_profile=env.get("SAYFE_LAN_PROFILE", "SAYFE-LAN"),
        nrf_byid=args.nrf_byid or env.get("SAYFE_NRF_SERIAL_BYID", "/dev/serial/by-id/usb-SEGGER_J-Link_000000000000-if00"),
        byid_glob=args.byid_glob,
        optional={name.strip() for name in args.optional.split(",") if name.strip()},
        ui_log=Path(args.ui_log) if args.ui_log else None,
        ui_pid=args.ui_pid,
        ip_output_file=Path(args.ip_output_file) if args.ip_output_file else None,
        ps_output_file=Path(args.ps_output_file) if args.ps_output_file else None,
        ui_started_by_script=args.started_by_script,
    )


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--phase", choices=("lan", "pre", "post"), default="post")
    p.add_argument("--wait", type=float, default=0.0, help="seconds to keep re-checking until READY")
    p.add_argument("--status-dir", default=os.environ.get("SAYFE_OUTPUT_ROOT", "output") + "/final_ui")
    p.add_argument("--asound", default="/proc/asound/cards")
    p.add_argument("--ui-url", default="")
    p.add_argument("--vision-host", default="")
    p.add_argument("--vision-port", default="")
    p.add_argument("--iface", default="")
    p.add_argument("--bind-ip", default="")
    p.add_argument("--nrf-byid", default="")
    p.add_argument("--byid-glob", default="/dev/serial/by-id/usb-SEGGER_J-Link_*-if00")
    p.add_argument("--optional", default="", help="comma list of checks that may be missing: gas,excavator")
    p.add_argument("--ui-log", default="")
    p.add_argument("--ui-pid", type=int, default=None)
    p.add_argument("--started-by-script", action="store_true")
    p.add_argument("--ip-output-file", default="")
    p.add_argument("--ps-output-file", default="")
    p.add_argument("--resolve-nrf-port", action="store_true", help="print the serial path to use and exit")
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    cfg = build_config(args)
    if args.resolve_nrf_port:
        port, how = resolve_nrf_port(cfg)
        if port is None:
            print(how, file=sys.stderr)
            return 1
        print(port)
        return 0
    return run_phase(cfg, args.phase, args.wait)


if __name__ == "__main__":
    sys.exit(main())
