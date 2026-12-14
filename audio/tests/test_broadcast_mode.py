"""Broadcast mode tests (building is the only mode): fake serial and in-memory playback only."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from src.audio.broadcast_mode import (
    ModeChangeAborted,
    TransmitterBusyError,
    classify_response,
    parse_show,
    BroadcastMode,
    BUILDING,
    configure_transmitter_names,
    exclusive_nrf_control,
    load_mode,
    save_mode,
    transmitter_commands,
    transmitter_names,
)
from src.audio.foreign_slots import FOREIGN_A, FOREIGN_B
from src.safety import fast_path
from src.sensors import vision_risk_fast_path as vision_risk


class ModeFileTests(unittest.TestCase):
    def test_names_and_commands_match_the_two_physical_bigs(self):
        config = BroadcastMode(BUILDING, "ko")
        names = transmitter_names(config)
        self.assertEqual(tuple(name.rstrip() for name in names), ("104 CHINA", "104 VIETNAM"))
        self.assertEqual(transmitter_commands(config), [
            "nac stop",
            "nac clear",
            "nac preset 48_4_2 0",
            "nac preset 48_4_2 1",
            "nac num_bises 1 0 0",
            "nac num_bises 1 1 0",
            'nac program_info "104 CHINA" 0 0',
            'nac program_info "104 VIETNAM" 1 0',
            'nac adv_name "104 CHINA" 0',
            'nac adv_name "104 VIETNAM" 1',
            'nac broadcast_name "104 CHINA            " 0',
            'nac broadcast_name "104 VIETNAM          " 1',
            "nac start",
        ])
        for name in names:
            self.assertEqual(len(name), 21)

    def test_building_is_the_only_mode(self):
        for old in ("three_channel", "site_ab", "", "unknown"):
            with self.assertRaises(ValueError):
                BroadcastMode(old, "ko").validate()
        from src.audio.broadcast_mode import parse_mode
        self.assertEqual(parse_mode({}).mode, BUILDING)          # the mode key may be omitted
        with self.assertRaises(ValueError):
            parse_mode({"mode": "three_channel"})

    def test_missing_corrupt_or_legacy_file_means_building(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mode.json"
            self.assertEqual(load_mode(path), (BroadcastMode(BUILDING, "ko"), True))      # no file
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(load_mode(path), (BroadcastMode(BUILDING, "ko"), True))      # corrupt
            path.write_text('{"language": "ko", "mode": "three_channel"}', encoding="utf-8")
            self.assertEqual(load_mode(path), (BroadcastMode(BUILDING, "ko"), True))      # stale legacy
            path.write_text('{"language": "ko", "mode": "site_ab"}', encoding="utf-8")
            self.assertEqual(load_mode(path), (BroadcastMode(BUILDING, "ko"), True))
            save_mode(BroadcastMode(BUILDING, "ko"), path)
            self.assertEqual(load_mode(path), (BroadcastMode(BUILDING, "ko"), True))


PROMPT = "\x1b[1;32muart:~$ \x1b[m"
# Asynchronous firmware logs seen while USB audio still streams during `nac stop` (reported UI error).
NOISE = (
    "[00:16:30.100,000] \x1b[0m<inf> bt_le_audio_tx: Failed to send to idx: 0 stream: 0x20008ec4, ret: -128 \x1b[0m\r\n"
    "[00:16:30.110,000] \x1b[1;33m<wrn> nrf_auraconfig: broadcast_source_send returned: -5\x1b[0m\r\n"
)


def show_text(names=("CHINESE", "VIETNAMESE"), streaming=(True, True),
              advertising_names=None, program_info=None):
    advertising_names = names if advertising_names is None else advertising_names
    program_info = names if program_info is None else program_info
    out = "nac show\r\n"
    for idx, (name, on, advertising, program) in enumerate(
            zip(names, streaming, advertising_names, program_info)):
        out += (f"BIG {idx}:\r\n\tStreaming: {'true' if on else 'false'}\r\n"
                f"\tAdvertising name: {advertising}\r\n\tBroadcast name: {name.ljust(21)}\r\n"
                "\tSubgroup 0:\r\n\t\tPreset: 48_4_2\r\n"
                f"\t\tProgram info: {program}\r\n")
    return out + PROMPT


class _ScriptedNrf:
    """Fake nRF shell: ``handler(command)`` returns the text the shell would print."""

    def __init__(self, handler):
        self.handler = handler
        self.commands = []
        self._pending = []
        self.timeout = 1

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def reset_input_buffer(self):
        self._pending = []

    def write(self, value):
        command = value.decode("utf-8").strip()
        self.commands.append(command)
        self._pending.append(self.handler(command).encode("utf-8"))

    def flush(self):
        pass

    def read(self, _size=1):
        return self._pending.pop(0) if self._pending else b""


class StatefulNrf:
    """Behaves like the firmware: clear erases BIGs; setup rebuilds them before start."""

    def __init__(self, *, stop_noise=False, stop_error=None, stuck=False, start_works=True):
        self.names = ["CHINESE", "VIETNAMESE"]
        self.advertising_names = ["CHINESE", "VIETNAMESE"]
        self.program_info = ["CHINESE", "VIETNAMESE"]
        self.streaming = [True, True]
        self.stop_noise, self.stop_error, self.stuck, self.start_works = stop_noise, stop_error, stuck, start_works

    def __call__(self, command):
        if command == "nac stop":
            if self.stop_error:
                return f"nac stop\r\n\x1b[1;31m{self.stop_error}\x1b[m\r\n" + PROMPT
            if not self.stuck:
                self.streaming = [False, False]
            return "nac stop\r\n" + (NOISE if self.stop_noise else "") + PROMPT
        if command == "nac clear":
            self.names = ["", ""]
            self.advertising_names = ["", ""]
            self.program_info = ["", ""]
            self.streaming = [False, False]
            return "nac clear\r\n" + PROMPT
        if command.startswith(("nac preset ", "nac num_bises ")):
            return command + "\r\n" + PROMPT
        if command.startswith("nac program_info"):
            idx = int(command.rsplit(" ", 2)[1])
            self.program_info[idx] = command.split('"')[1].rstrip()
            return command + "\r\n" + PROMPT
        if command.startswith("nac adv_name"):
            idx = int(command.rsplit(" ", 1)[1])
            self.advertising_names[idx] = command.split('"')[1].rstrip()
            return command + "\r\n" + PROMPT
        if command.startswith("nac broadcast_name"):
            idx = int(command.rsplit(" ", 1)[1])
            self.names[idx] = command.split('"')[1].rstrip()
            return command + "\r\n" + PROMPT
        if command == "nac start":
            if self.start_works:
                self.streaming = [True, True]
            return "nac start\r\n" + PROMPT
        if command == "nac show":
            return show_text(
                self.names, self.streaming, self.advertising_names, self.program_info
            )
        return "unknown command\r\n" + PROMPT


def _run(config, nrf, **kwargs):
    with patch.dict("os.environ", {"SAYFE_DEV_ENABLE_HARDWARE": "1"}), patch("builtins.print"):
        return configure_transmitter_names(
            config, port="/dev/fake-nrf", serial_factory=Mock(return_value=nrf),
            wait=lambda _seconds: None, **kwargs)


class ResponseParsingTests(unittest.TestCase):
    def test_async_firmware_logs_are_not_command_failures(self):
        parsed = classify_response("nac stop\r\n" + NOISE + PROMPT)
        self.assertEqual(parsed["failures"], [])
        self.assertEqual(len(parsed["async_logs"]), 2)

    def test_shell_error_is_a_command_failure(self):
        parsed = classify_response("nac stop\r\n\x1b[1;31mFailed to stop broadcaster(s) -5\x1b[m\r\n" + PROMPT)
        self.assertEqual(parsed["failures"], ["Failed to stop broadcaster(s) -5"])
        self.assertTrue(classify_response("nac foo\r\nnac: unknown command: foo\r\n")["failures"])

    def test_err_level_log_is_reported_but_not_a_command_failure_by_itself(self):
        parsed = classify_response("[00:00:01.000,000] <err> bt_mgmt: something\r\n")
        self.assertEqual(parsed["failures"], [])
        self.assertEqual(len(parsed["log_errors"]), 1)

    def test_parse_show_real_capture(self):
        bigs = parse_show(show_text(("CHINESE", "VIETNAMESE"), (True, False)))
        self.assertEqual(bigs[0], {
            "streaming": True, "advertising_name": "CHINESE", "name": "CHINESE",
            "preset": "48_4_2", "program_info": "CHINESE",
        })
        self.assertEqual(bigs[1], {
            "streaming": False, "advertising_name": "VIETNAMESE", "name": "VIETNAMESE",
            "preset": "48_4_2", "program_info": "VIETNAMESE",
        })


class SerialCommandTests(unittest.TestCase):
    def test_commands_and_state_verification_sequence(self):
        nrf = _ScriptedNrf(StatefulNrf())
        _run(BroadcastMode(BUILDING, "ko"), nrf)
        self.assertEqual(nrf.commands, [
            "nac stop", "nac show",
            "nac clear",
            "nac preset 48_4_2 0", "nac preset 48_4_2 1",
            "nac num_bises 1 0 0", "nac num_bises 1 1 0",
            'nac program_info "104 CHINA" 0 0', 'nac program_info "104 VIETNAM" 1 0',
            'nac adv_name "104 CHINA" 0', 'nac adv_name "104 VIETNAM" 1',
            'nac broadcast_name "104 CHINA            " 0', 'nac broadcast_name "104 VIETNAM          " 1',
            "nac start", "nac show"])
        self.assertEqual([c for c in nrf.commands if c != "nac show"],
                         transmitter_commands(BroadcastMode(BUILDING, "ko")))

    def test_async_logs_during_stop_do_not_fail_the_mode_change(self):
        nrf = _ScriptedNrf(StatefulNrf(stop_noise=True))
        results = _run(BroadcastMode(BUILDING, "ko"), nrf)
        self.assertEqual(results[0]["command"], "nac stop")
        self.assertEqual(nrf.handler.names, ["104 CHINA", "104 VIETNAM"])
        self.assertEqual(nrf.handler.streaming, [True, True])

    def test_real_shell_error_on_stop_fails_and_restarts(self):
        nrf = _ScriptedNrf(StatefulNrf(stop_error="Failed to stop broadcaster(s) -5"))
        with self.assertRaisesRegex(RuntimeError, "nRF 명령 실패: nac stop"):
            _run(BroadcastMode(BUILDING, "ko"), nrf)
        self.assertNotIn('nac broadcast_name', " ".join(nrf.commands))
        self.assertEqual(nrf.handler.streaming, [True, True])

    def test_stop_that_does_not_stop_is_a_state_error(self):
        nrf = _ScriptedNrf(StatefulNrf(stuck=True))
        with self.assertRaisesRegex(RuntimeError, "상태 전환 실패"):
            _run(BroadcastMode(BUILDING, "ko"), nrf)
        self.assertNotIn('nac broadcast_name', " ".join(nrf.commands))
        self.assertEqual(nrf.commands.count("nac start"), 0)  # still streaming: no restart needed

    def test_start_that_does_not_stream_is_a_state_error(self):
        nrf = _ScriptedNrf(StatefulNrf(start_works=False))
        with self.assertRaisesRegex(RuntimeError, "상태 전환 실패"):
            _run(BroadcastMode(BUILDING, "ko"), nrf)

    def test_start_is_attempted_after_a_name_error(self):
        class NameError_(StatefulNrf):
            def __init__(self):
                super().__init__()
                self.failed_once = False

            def __call__(self, command):
                if (not self.failed_once and command.startswith("nac broadcast_name")
                        and command.endswith(" 0")):
                    self.failed_once = True
                    return command + "\r\nERROR invalid name\r\n" + PROMPT
                return super().__call__(command)
        nrf = _ScriptedNrf(NameError_())
        with self.assertRaisesRegex(RuntimeError, "nRF 명령 실패"):
            _run(BroadcastMode(BUILDING, "ko"), nrf)
        self.assertEqual(nrf.commands[0], "nac stop")
        self.assertIn("nac start", nrf.commands)
        self.assertEqual(nrf.commands.count("nac clear"), 2)
        self.assertEqual(nrf.handler.names, ["CHINESE", "VIETNAMESE"])
        self.assertEqual(nrf.handler.streaming, [True, True])

    def test_clear_failure_rebuilds_previous_full_configuration(self):
        class ClearErrorOnce(StatefulNrf):
            def __init__(self):
                super().__init__()
                self.failed_once = False

            def __call__(self, command):
                if command == "nac clear" and not self.failed_once:
                    self.failed_once = True
                    return "nac clear\r\nERROR clear failed\r\n" + PROMPT
                return super().__call__(command)

        nrf = _ScriptedNrf(ClearErrorOnce())
        with self.assertRaisesRegex(RuntimeError, "nRF 명령 실패: nac clear"):
            _run(BroadcastMode(BUILDING, "ko"), nrf)
        self.assertEqual(nrf.commands.count("nac clear"), 2)
        self.assertEqual(nrf.handler.names, ["CHINESE", "VIETNAMESE"])
        self.assertEqual(nrf.handler.streaming, [True, True])

    def test_started_bigs_with_wrong_preset_are_rejected(self):
        class WrongPreset(StatefulNrf):
            def __call__(self, command):
                response = super().__call__(command)
                if command == "nac show" and all(self.streaming):
                    return response.replace("Preset: 48_4_2", "Preset: wrong")
                return response

        nrf = _ScriptedNrf(WrongPreset())
        with self.assertRaisesRegex(RuntimeError, "preset 불일치"):
            _run(BroadcastMode(BUILDING, "ko"), nrf)
        self.assertGreaterEqual(nrf.commands.count("nac clear"), 2)

    def test_fast_path_blocks_before_any_command(self):
        nrf = _ScriptedNrf(StatefulNrf())
        with self.assertRaises(ModeChangeAborted):
            _run(BroadcastMode(BUILDING, "ko"), nrf, abort_check=lambda: True)
        self.assertEqual(nrf.commands, [])

    def test_fast_path_during_stop_restores_old_names_immediately(self):
        calls = iter([False, True])
        nrf = _ScriptedNrf(StatefulNrf())
        with self.assertRaises(ModeChangeAborted):
            _run(BroadcastMode(BUILDING, "ko"), nrf, abort_check=lambda: next(calls))
        self.assertNotIn("nac clear", nrf.commands)
        self.assertNotIn("broadcast_name", " ".join(nrf.commands))
        self.assertEqual(nrf.handler.names, ["CHINESE", "VIETNAMESE"])
        self.assertEqual(nrf.handler.streaming, [True, True])
        self.assertEqual(nrf.commands.count("nac start"), 1)

    def test_fast_path_after_clear_rebuilds_previous_complete_metadata(self):
        calls = iter([False, False, False, True])
        nrf = _ScriptedNrf(StatefulNrf())
        with self.assertRaises(ModeChangeAborted):
            _run(BroadcastMode(BUILDING, "ko"), nrf, abort_check=lambda: next(calls))
        self.assertEqual(nrf.commands.count("nac clear"), 2)
        self.assertEqual(nrf.handler.names, ["CHINESE", "VIETNAMESE"])
        self.assertEqual(nrf.handler.advertising_names, ["CHINESE", "VIETNAMESE"])
        self.assertEqual(nrf.handler.program_info, ["CHINESE", "VIETNAMESE"])
        self.assertEqual(nrf.handler.streaming, [True, True])

    def test_nrf_serial_lock_rejects_a_second_process_owner(self):
        with tempfile.TemporaryDirectory() as tmp, patch(
                "src.audio.broadcast_mode.nrf_lock_path",
                return_value=Path(tmp) / "nrf.lock",
        ):
            with exclusive_nrf_control():
                with self.assertRaisesRegex(TransmitterBusyError, "다른 프로세스"):
                    with exclusive_nrf_control():
                        pass

if __name__ == "__main__":
    unittest.main()
