"""Auracast transmitter names and building-mode configuration.

This module does not touch hardware at import time.  The web control endpoint
is the only runtime caller of :func:`configure_transmitter_names`; Fast Path
workers only read the small JSON mode file.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict, dataclass
import fcntl
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Callable

from src.runtime_paths import OUTPUT_ROOT, require_hardware_enabled, workspace_path


# Final competition system: building is the ONLY broadcast mode. The former
# three-channel and SITE A/B modes were removed; a stale mode file naming one of them is read as building.
BUILDING = "building"
SUPPORTED_MODES = frozenset({BUILDING})
SUPPORTED_LANGUAGES = frozenset({"ko", "zh", "vi"})
LANGUAGE_NAMES = {"ko": "KOREAN", "zh": "CHINESE", "vi": "VIETNAMESE"}
FOREIGN_A = "FOREIGN_A"
FOREIGN_B = "FOREIGN_B"
NAME_WIDTH = 21
# Receiver-visible names identify only the language; site/building labels are not part of the name.
BUILDING_BIG_NAMES = ("CHINESE", "VIETNAMESE")
# The BTD700's own Bluetooth name is device-side and is not set by this code.
BTD700_BUILDING_NAME = "KOREAN"
AURACAST_PRESET = "48_4_2"
NRF_COMMAND_GAP_SECONDS = 0.2
DEFAULT_MODE_PATH = OUTPUT_ROOT / "final_ui" / "auracast_mode.json"
DEFAULT_NRF_STATE_PATH = OUTPUT_ROOT / "final_ui" / "nrf_state.json"
DEFAULT_NRF_LOCK_PATH = OUTPUT_ROOT / "final_ui" / ".nrf_serial.lock"
SILENT_READS_LIMIT = 3          # consecutive completely empty shell answers before giving up
SILENT_IDLE_READS = 10          # 10 x 0.3 s without a single byte -> the shell is not answering
NRF_ERROR = re.compile(r"error|fail|invalid|unknown command|not found|usage:", re.I)
_write_lock = threading.Lock()


@dataclass(frozen=True)
class BroadcastMode:
    mode: str = BUILDING
    language: str = "ko"

    def validate(self) -> None:
        if self.mode not in SUPPORTED_MODES:
            raise ValueError("지원하지 않는 방송 모드입니다.")
        if self.language not in SUPPORTED_LANGUAGES:
            raise ValueError("한국어, 중국어, 베트남어 중 하나를 선택해주세요.")

    def public(self) -> dict[str, str]:
        self.validate()
        return {
            "mode": self.mode,
            "language": self.language,
            "language_name": "전체 출력 · KOREAN · CHINESE · VIETNAMESE",
            "big_0_name": transmitter_names(self)[0].rstrip(),
            "big_1_name": transmitter_names(self)[1].rstrip(),
        }


def nrf_state_path() -> Path:
    configured = os.environ.get("SAYFE_NRF_STATE_JSON", "").strip()
    return workspace_path(configured) if configured else DEFAULT_NRF_STATE_PATH


def nrf_lock_path() -> Path:
    configured = os.environ.get("SAYFE_NRF_LOCK_FILE", "").strip()
    return workspace_path(configured) if configured else DEFAULT_NRF_LOCK_PATH


@contextmanager
def exclusive_nrf_control(enabled: bool = True):
    """Prevent two processes from driving the nRF shell at the same time."""

    if not enabled:
        yield
        return
    target = nrf_lock_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a+", encoding="utf-8") as handle:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise TransmitterBusyError(
                "다른 프로세스가 nRF 시리얼 설정을 사용 중입니다. 완료 후 다시 시도해주세요."
            ) from error
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def write_nrf_state(state: str, error: str | None = None) -> None:
    """Record the outcome of the last real nRF shell configuration (never raises).

    ``ok`` only means the BIGs were seen streaming with the expected names right after the last
    change; it is not a receiver acknowledgement.  ``failed`` / ``unresponsive`` mean the
    transmitter may be silent although USB audio is still being fed.
    """
    try:
        target = nrf_state_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = {"state": state, "error": error, "at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
        temporary = target.with_name(f".{target.name}.{os.getpid()}.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temporary, target)
    except Exception as error_:  # noqa: BLE001
        print(f"[NRF MODE] nrf_state not written ({type(error_).__name__}: {error_})", flush=True)


def read_nrf_state() -> dict | None:
    try:
        data = json.loads(nrf_state_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 - missing/corrupt file: unknown, not an error
        return None


def mode_path(environ: dict[str, str] | None = None) -> Path:
    env = os.environ if environ is None else environ
    configured = env.get("SAYFE_AURACAST_MODE_JSON", "").strip()
    return workspace_path(configured) if configured else DEFAULT_MODE_PATH


def parse_mode(value: object) -> BroadcastMode:
    if not isinstance(value, dict):
        raise ValueError("방송 모드 요청 형식이 올바르지 않습니다.")
    if set(value) - {"mode", "language"}:
        raise ValueError("방송 모드 요청에 알 수 없는 항목이 있습니다.")
    config = BroadcastMode(
        mode=value.get("mode", BUILDING),
        language=value.get("language", "ko"),
    )
    config.validate()
    return config


def load_mode(path: Path | None = None) -> tuple[BroadcastMode, bool]:
    """Return ``(mode, persisted)``.  Building is the only mode, so the answer is always
    ``(building, True)``: a missing, corrupt or legacy (three_channel / site_ab) file means building.
    The file is still written after a successful nRF apply, but no longer decides the routing.
    """

    target = path or mode_path()
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
        config = parse_mode(payload)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return BroadcastMode(), True
    return config, True


def save_mode(config: BroadcastMode, path: Path | None = None) -> Path:
    config.validate()
    target = path or mode_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = asdict(config)
    temporary = target.with_name(
        f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp"
    )
    with _write_lock:
        temporary.write_text(
            json.dumps(payload, ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
        os.replace(temporary, target)
    return target


def _padded_name(value: str) -> str:
    if not value or len(value) > NAME_WIDTH or any(ch in value for ch in ('"', "\r", "\n")):
        raise ValueError(f"Auracast 방송 이름은 1~{NAME_WIDTH}자의 안전한 문자열이어야 합니다.")
    return value.ljust(NAME_WIDTH)


def transmitter_names(config: BroadcastMode) -> tuple[str, str]:
    config.validate()
    if config.mode == BUILDING:
        return _padded_name(BUILDING_BIG_NAMES[0]), _padded_name(BUILDING_BIG_NAMES[1])
    raise ValueError("지원하지 않는 방송 모드입니다.")


def configuration_commands(names: tuple[str, str]) -> list[str]:
    """Full setup with consistent receiver-visible metadata for both BIGs."""

    big_0, big_1 = names
    visible_0, visible_1 = big_0.rstrip(), big_1.rstrip()
    return [
        "nac clear",
        f"nac preset {AURACAST_PRESET} 0",
        f"nac preset {AURACAST_PRESET} 1",
        "nac num_bises 1 0 0",
        "nac num_bises 1 1 0",
        f'nac program_info "{visible_0}" 0 0',
        f'nac program_info "{visible_1}" 1 0',
        f'nac adv_name "{visible_0}" 0',
        f'nac adv_name "{visible_1}" 1',
        f'nac broadcast_name "{big_0}" 0',
        f'nac broadcast_name "{big_1}" 1',
        "nac start",
    ]


def transmitter_commands(config: BroadcastMode) -> list[str]:
    """Safe complete mode change: stop, clear, rebuild both BIGs, start."""

    return ["nac stop", *configuration_commands(transmitter_names(config))]


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
# Zephyr log line, e.g. "[00:16:01.123,456] <inf> bt_le_audio_tx: Failed to send ...".  These are
# ASYNCHRONOUS firmware logs (the BIG is torn down while USB audio still streams); they are not the
# shell's answer to a command.  Command failures are printed by ``shell_error`` WITHOUT this prefix.
_LOG_LINE = re.compile(r"^\[\d+:\d{2}:\d{2}\.\d+,\d+\]\s*<(err|wrn|inf|dbg)>\s*(.*)$", re.I)
_PROMPT = "uart:~$"
_BIG_HEAD = re.compile(r"^BIG\s+(\d+):\s*$")
_STREAMING = re.compile(r"^Streaming:\s*(true|false)\s*$", re.I)
_ADV_NAME = re.compile(r"^Advertising name:\s*(.*?)\s*$")
_BCAST_NAME = re.compile(r"^Broadcast name:\s*(.*?)\s*$")
_PRESET = re.compile(r"^Preset:\s*(\S+)\s*$", re.I)
_PROGRAM_INFO = re.compile(r"^Program info:\s*(.*?)\s*$", re.I)
BIG_INDEXES = (0, 1)
STOP_VERIFY_TRIES = 10
START_VERIFY_TRIES = 16


class TransmitterStateError(RuntimeError):
    """The shell accepted the command(s) but the BIG(s) did not reach the expected state."""


class TransmitterBusyError(RuntimeError):
    """Another process owns the nRF serial reconfiguration lock."""


class ModeChangeAborted(RuntimeError):
    """The change was cancelled (e.g. an emergency Fast Path broadcast became active)."""


def _log(message: str) -> None:
    print(f"[NRF MODE] {message}", flush=True)


def classify_response(raw: str) -> dict[str, list[str]]:
    """Split a shell answer into command failures, async firmware logs and plain output.

    * ``failures``  - non-log lines that look like a shell error (``NRF_ERROR``).
    * ``log_errors`` - ``<err>`` firmware log lines (reported, but state verification decides).
    * ``async_logs`` - ``<inf>/<wrn>/<dbg>`` firmware log lines (never a command failure).
    """

    failures: list[str] = []
    log_errors: list[str] = []
    async_logs: list[str] = []
    output: list[str] = []
    for line in _ANSI.sub("", raw).replace("\r", "\n").split("\n"):
        text = line.strip()
        if not text or text.startswith(_PROMPT):
            continue
        # a log line can follow the prompt on the same line
        text = text.replace(_PROMPT, "").strip()
        log = _LOG_LINE.match(text)
        if log:
            (log_errors if log.group(1).lower() == "err" else async_logs).append(text)
        elif NRF_ERROR.search(text):
            failures.append(text)
        else:
            output.append(text)
    return {"failures": failures, "log_errors": log_errors, "async_logs": async_logs, "output": output}


def parse_show(raw: str) -> dict[int, dict[str, object]]:
    """Parse streaming and receiver-visible metadata from ``nac show``."""

    bigs: dict[int, dict[str, object]] = {}
    current: dict[str, object] | None = None
    for line in _ANSI.sub("", raw).replace("\r", "\n").split("\n"):
        text = line.strip()
        head = _BIG_HEAD.match(text)
        if head:
            current = {
                "streaming": None,
                "advertising_name": None,
                "name": None,
                "preset": None,
                "program_info": None,
            }
            bigs[int(head.group(1))] = current
            continue
        if current is None:
            continue
        flag = _STREAMING.match(text)
        if flag and current["streaming"] is None:
            current["streaming"] = flag.group(1).lower() == "true"
            continue
        advertising_name = _ADV_NAME.match(text)
        if advertising_name and current["advertising_name"] is None:
            current["advertising_name"] = advertising_name.group(1)
            continue
        name = _BCAST_NAME.match(text)
        if name and current["name"] is None:
            current["name"] = name.group(1)
            continue
        preset = _PRESET.match(text)
        if preset and current["preset"] is None:
            current["preset"] = preset.group(1)
            continue
        program_info = _PROGRAM_INFO.match(text)
        if program_info and current["program_info"] is None:
            current["program_info"] = program_info.group(1)
    return bigs


def _read_response(serial_port, wait: Callable[[float], None], max_reads: int = 40) -> str:
    """Read until the shell prompt has appeared and the line has gone quiet."""

    chunks: list[str] = []
    seen_prompt = False
    for index in range(max_reads):
        data = serial_port.read(4096)
        if data:
            chunks.append(data.decode("utf-8", errors="ignore"))
            seen_prompt = _PROMPT in "".join(chunks)
        elif seen_prompt:
            break
        elif not chunks and index + 1 >= SILENT_IDLE_READS:
            break           # not one byte (not even the echo): the shell is not answering
    return "".join(chunks)


def configure_transmitter_names(
    config: BroadcastMode,
    *,
    port: str | None = None,
    baud: int = 115200,
    serial_factory: Callable[..., object] | None = None,
    wait: Callable[[float], None] = time.sleep,
    abort_check: Callable[[], bool] | None = None,
) -> list[dict[str, str]]:
    """Apply a mode with ``stop -> clear -> full BIG setup -> start -> verify``.

    A command counts as failed only when the shell itself reports an error.  Asynchronous firmware
    logs (``<inf>``/``<wrn>``) that arrive while USB audio is still streaming are NOT failures.  The
    result of ``nac stop`` / ``nac start`` is checked against the real BIG state from ``nac show``
    (Streaming + Broadcast name), and a mismatch is a hard error.

    ``abort_check`` (e.g. "Fast Path is active") is evaluated before ``nac stop`` and before every
    subsequent configuration command.  If an emergency starts during the change, the same full setup
    is rebuilt with the OLD names before restart.  The caller persists the mode only after this
    function succeeds.
    """

    require_hardware_enabled()
    config.validate()
    real_hardware = serial_factory is None
    if serial_factory is None:
        import serial

        serial_factory = serial.Serial
    device = (port or os.environ.get("SAYFE_NRF_SERIAL_PORT", "").strip()
              or "/dev/ttyACM0")
    commands = transmitter_commands(config)
    expected = [name.rstrip() for name in transmitter_names(config)]
    previous_config, _ = load_mode()
    previous_names = [name.rstrip() for name in transmitter_names(previous_config)]
    results: list[dict[str, str]] = []
    silent = {"n": 0}       # consecutive shell answers that contained no byte at all

    def note_answer(raw: str) -> None:
        silent["n"] = silent["n"] + 1 if not raw.strip() else 0

    if abort_check is not None and abort_check():
        raise ModeChangeAborted("긴급(Fast Path) 방송 진행 중에는 방송 모드를 변경할 수 없습니다.")

    def send(serial_port, command: str) -> dict[str, list[str]]:
        serial_port.reset_input_buffer()
        serial_port.write((command + "\r\n").encode("utf-8"))
        serial_port.flush()
        raw = _read_response(serial_port, wait)
        wait(NRF_COMMAND_GAP_SECONDS)
        note_answer(raw)
        parsed = classify_response(raw)
        results.append({"command": command, "response": "\n".join(
            parsed["output"] + parsed["log_errors"] + parsed["async_logs"])})
        _log(f"{command!r} -> output={parsed['output'][:3]} failures={parsed['failures']} "
             f"log_errors={parsed['log_errors']} async_logs={len(parsed['async_logs'])}")
        return parsed

    def check_shell(command: str, parsed: dict[str, list[str]]) -> None:
        if parsed["failures"]:
            raise RuntimeError(f"nRF 명령 실패: {command} ({' | '.join(parsed['failures'])})")

    def read_state(serial_port) -> dict[int, dict[str, object]]:
        serial_port.reset_input_buffer()
        serial_port.write(b"nac show\r\n")
        serial_port.flush()
        raw = _read_response(serial_port, wait)
        wait(NRF_COMMAND_GAP_SECONDS)
        note_answer(raw)
        state = parse_show(raw)
        _log("nac show -> " + ", ".join(
            f"BIG{idx}: streaming={info['streaming']} adv={info['advertising_name']!r} "
            f"name={info['name']!r} program={info['program_info']!r} preset={info['preset']!r}"
            for idx, info in sorted(state.items())))
        return state

    def verify_stopped(serial_port) -> dict[int, dict[str, object]]:
        last: dict[int, dict[str, object]] = {}
        for attempt in range(STOP_VERIFY_TRIES):
            last = read_state(serial_port)
            if last and not any(info["streaming"] for info in last.values()):
                return last
            if not last and silent["n"] == 0 and attempt >= 1:
                # The shell answered (echo + prompt were received) but `nac show` lists no BIG:
                # a freshly booted/cleared transmitter has no broadcaster configured, so nothing
                # can be streaming.  A completely silent shell is NOT accepted here.
                _log("nac show: BIG 설정 없음(셸 응답 정상) - 방송 중 아님으로 처리")
                return last
            if silent["n"] >= SILENT_READS_LIMIT:
                raise TransmitterStateError(
                    "nRF 셸 무응답: nac show 에 응답 바이트가 없습니다 (펌웨어 정지/리셋 필요 가능)")
            wait(0.5)
        raise TransmitterStateError(f"nRF 상태 전환 실패: nac stop 후에도 BIG이 방송 중입니다 ({last})")

    def restore_previous_configuration(serial_port) -> None:
        """Best-effort full rebuild after clear; always attempt the final start."""

        padded = tuple(_padded_name(name) for name in previous_names)
        recovery = configuration_commands(padded)
        errors: list[str] = []
        for command in recovery[:-1]:
            try:
                check_shell(command, send(serial_port, command))
            except Exception as error:  # noqa: BLE001 - continue so nac start is still attempted
                errors.append(f"{command}: {error}")
                _log(f"recovery command failed: {command}: {error}")
        try:
            check_shell(recovery[-1], send(serial_port, recovery[-1]))
        except Exception as error:  # noqa: BLE001
            errors.append(f"{recovery[-1]}: {error}")
            _log(f"recovery start failed: {error}")
        verify_started_or_log(
            serial_port,
            read_state,
            wait,
            is_silent=lambda: silent["n"] >= SILENT_READS_LIMIT,
            expected_names=previous_names,
        )
        if errors:
            _log("recovery completed with command errors: " + " | ".join(errors))

    def verify_started(serial_port) -> None:
        last: dict[int, dict[str, object]] = {}
        for attempt in range(START_VERIFY_TRIES):
            last = read_state(serial_port)
            if all(last.get(idx, {}).get("streaming") is True for idx in BIG_INDEXES):
                names = [last[idx].get("name") for idx in BIG_INDEXES]
                if names != expected:
                    raise TransmitterStateError(
                        f"nRF 상태 전환 실패: 방송 이름 불일치 (기대 {expected}, 실제 {names})")
                advertising_names = [last[idx].get("advertising_name") for idx in BIG_INDEXES]
                if advertising_names != expected:
                    raise TransmitterStateError(
                        f"nRF 상태 전환 실패: 광고 이름 불일치 "
                        f"(기대 {expected}, 실제 {advertising_names})")
                program_info = [last[idx].get("program_info") for idx in BIG_INDEXES]
                if program_info != expected:
                    raise TransmitterStateError(
                        f"nRF 상태 전환 실패: 프로그램 정보 불일치 "
                        f"(기대 {expected}, 실제 {program_info})")
                presets = [last[idx].get("preset") for idx in BIG_INDEXES]
                if presets != [AURACAST_PRESET, AURACAST_PRESET]:
                    raise TransmitterStateError(
                        f"nRF 상태 전환 실패: preset 불일치 "
                        f"(기대 {[AURACAST_PRESET, AURACAST_PRESET]}, 실제 {presets})")
                return
            if silent["n"] >= SILENT_READS_LIMIT:
                raise TransmitterStateError(
                    "nRF 셸 무응답: nac show 에 응답 바이트가 없습니다 (펌웨어 정지/리셋 필요 가능)")
            wait(0.5)
        raise TransmitterStateError(f"nRF 상태 전환 실패: nac start 후 BIG이 방송을 시작하지 않았습니다 ({last})")

    failure: Exception | None = None
    stopped = False
    reconfiguration_started = False
    with exclusive_nrf_control(real_hardware):
        with serial_factory(device, baudrate=baud, timeout=1) as serial_port:
            try:
                serial_port.timeout = 0.3  # prompt/quiet detection polls in short slices
            except Exception:  # noqa: BLE001 - some fakes forbid attribute writes
                pass
            wait(1.0)
            serial_port.reset_input_buffer()
            try:
                check_shell(commands[0], send(serial_port, commands[0]))      # nac stop
                stopped = True
                stopped_state = verify_stopped(serial_port)
                shown_names = [stopped_state.get(idx, {}).get("name") for idx in BIG_INDEXES]
                if all(isinstance(name, str) and name.strip() for name in shown_names):
                    previous_names = [str(name).strip() for name in shown_names]
                if abort_check is not None and abort_check():
                    raise ModeChangeAborted("긴급(Fast Path) 방송이 시작되어 방송 모드 변경을 취소하고 기존 방송을 복구합니다.")
                for command in commands[1:-1]:                                # clear + full BIG setup
                    if abort_check is not None and abort_check():
                        raise ModeChangeAborted(
                            "긴급(Fast Path) 방송이 시작되어 방송 모드 변경을 취소하고 기존 방송을 복구합니다.")
                    if command == "nac clear":
                        reconfiguration_started = True
                    check_shell(command, send(serial_port, command))
                if abort_check is not None and abort_check():
                    raise ModeChangeAborted(
                        "긴급(Fast Path) 방송이 시작되어 방송 모드 변경을 취소하고 기존 방송을 복구합니다.")
                check_shell(commands[-1], send(serial_port, commands[-1]))    # nac start
                verify_started(serial_port)
            except Exception as error:  # noqa: BLE001 - recover, then re-raise the original
                failure = error
                _log(f"ERROR {type(error).__name__}: {error}")
                if stopped:
                    # Do not leave the transmitter silent.  Before clear, simply restart the unchanged
                    # setup.  After clear, rebuild the complete previous setup and then restart.
                    try:
                        if reconfiguration_started:
                            restore_previous_configuration(serial_port)
                        else:
                            state = read_state(serial_port)
                            if state and all(
                                state.get(idx, {}).get("streaming") is True
                                for idx in BIG_INDEXES
                            ):
                                _log("recovery: BIG 0/1 already streaming - nac start not needed")
                            else:
                                send(serial_port, "nac start")
                                verify_started_or_log(
                                    serial_port,
                                    read_state,
                                    wait,
                                    is_silent=lambda: silent["n"] >= SILENT_READS_LIMIT,
                                    expected_names=previous_names,
                                )
                    except Exception as recovery_error:  # noqa: BLE001
                        _log(f"ERROR recovery failed: {recovery_error}")
    if real_hardware:
        if failure is None:
            write_nrf_state("ok")
        else:
            unresponsive = silent["n"] >= SILENT_READS_LIMIT
            write_nrf_state("unresponsive" if unresponsive else "failed",
                            f"{type(failure).__name__}: {failure}")
    if failure is not None:
        raise failure
    return results


def stop_transmitter(
    *,
    port: str | None = None,
    baud: int = 115200,
    serial_factory: Callable[..., object] | None = None,
    wait: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    """Send ``nac stop`` and verify no BIG remains streaming."""

    require_hardware_enabled()
    real_hardware = serial_factory is None
    if serial_factory is None:
        import serial

        serial_factory = serial.Serial
    device = (port or os.environ.get("SAYFE_NRF_SERIAL_PORT", "").strip()
              or "/dev/ttyACM0")

    def send(serial_port, command: str) -> str:
        serial_port.reset_input_buffer()
        serial_port.write((command + "\r\n").encode("utf-8"))
        serial_port.flush()
        raw = _read_response(serial_port, wait)
        wait(NRF_COMMAND_GAP_SECONDS)
        if not raw.strip():
            raise TransmitterStateError(f"nRF 셸 무응답: {command}")
        failures = classify_response(raw)["failures"]
        if failures:
            raise TransmitterStateError(
                f"nRF 명령 실패: {command} ({' | '.join(failures)})")
        _log(f"{command!r} -> {raw.strip().splitlines()[:3]}")
        return raw

    try:
        with exclusive_nrf_control(real_hardware):
            with serial_factory(device, baudrate=baud, timeout=1) as serial_port:
                try:
                    serial_port.timeout = 0.3
                except Exception:  # noqa: BLE001 - some serial fakes forbid attribute writes
                    pass
                wait(1.0)
                send(serial_port, "nac stop")
                last: dict[int, dict[str, object]] = {}
                for attempt in range(STOP_VERIFY_TRIES):
                    raw = send(serial_port, "nac show")
                    last = parse_show(raw)
                    if not last or not any(bool(info.get("streaming")) for info in last.values()):
                        result = {"streaming": False, "bigs": last}
                        if real_hardware:
                            write_nrf_state("stopped")
                        return result
                    if attempt + 1 < STOP_VERIFY_TRIES:
                        wait(0.5)
                raise TransmitterStateError(
                    f"nac stop 후에도 BIG 방송이 계속됩니다: {last}")
    except Exception as error:  # noqa: BLE001 - retain the last real command outcome
        if real_hardware:
            write_nrf_state("failed", f"{type(error).__name__}: {error}")
        raise


def verify_started_or_log(
    serial_port,
    read_state,
    wait,
    is_silent=lambda: False,
    expected_names: list[str] | None = None,
) -> None:
    """Best-effort post-recovery state check (log only; the original error is what is raised)."""

    for _ in range(START_VERIFY_TRIES):
        state = read_state(serial_port)
        if all(state.get(idx, {}).get("streaming") is True for idx in BIG_INDEXES):
            actual_names = [state[idx].get("name") for idx in BIG_INDEXES]
            actual_advertising_names = [state[idx].get("advertising_name") for idx in BIG_INDEXES]
            actual_program_info = [state[idx].get("program_info") for idx in BIG_INDEXES]
            actual_presets = [state[idx].get("preset") for idx in BIG_INDEXES]
            if expected_names is not None and actual_names != expected_names:
                _log(f"recovery: BIG names differ (expected {expected_names}, actual {actual_names})")
            elif expected_names is not None and actual_advertising_names != expected_names:
                _log("recovery: advertising names differ "
                     f"(expected {expected_names}, actual {actual_advertising_names})")
            elif expected_names is not None and actual_program_info != expected_names:
                _log("recovery: program info differs "
                     f"(expected {expected_names}, actual {actual_program_info})")
            elif actual_presets != [AURACAST_PRESET, AURACAST_PRESET]:
                _log(f"recovery: BIG presets differ (actual {actual_presets})")
            else:
                _log("recovery: BIG 0/1 are streaming again with the previous names")
            return
        if is_silent():
            _log("recovery: nRF 셸 무응답 - 확인 중단")
            break
        wait(0.5)
    _log("recovery: BIGs did NOT report Streaming after nac start - check the transmitter")


def building_mode_enabled(path: Path | None = None) -> bool:
    """Whether the explicit 104/208 building route mode is active."""
    return True
