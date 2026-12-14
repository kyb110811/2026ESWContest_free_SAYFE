"""start_sayfe.sh / sayfe_preflight.py with FAKE state only.

Fake Vision (:5010) and UI HTTP servers on localhost, temporary status files, a fake
/proc/asound/cards, fake `ip` / `ps` output, a stub nmcli and a stub run_ui_final.sh.  No Vision
Jetson, no ESP32, no BTD700, no nRF5340, no serial port, no real UI/worker is touched."""
import http.server
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "start_sayfe.sh"
PREFLIGHT = ROOT / "scripts" / "sayfe_preflight.py"
sys.path.insert(0, str(ROOT / "scripts"))
import sayfe_preflight as sp  # noqa: E402

ASOUND_OK = (" 0 [Device         ]: USB-Audio - Usb Audio Device\n"
             " 1 [B700           ]: USB-Audio - BTD 700\n"
             " 2 [Audio          ]: USB-Audio - nRF5340 USB Audio\n")
IP_OK = "2: enP8p1s0    inet 192.168.100.2/24 brd 192.168.100.255 scope global enP8p1s0\n"
PS_OK = "  100 /usr/bin/aplay -q -D plughw:CARD=B700,DEV=0 -t raw -f S16_LE -r 48000 -c 2\n"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class FakeHttp:
    """Records every request; serves a mutable JSON per path."""

    def __init__(self, routes):
        self.routes, self.log = routes, []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _reply(self):
                outer.log.append((self.command, self.path))
                body = outer.routes.get(self.path)
                if callable(body):
                    body = body(self.command)
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = _reply

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def vision_ok(**over):
    data = {"running": True, "inference_alive": True, "observation": "OBSERVING", "observation_fault": False,
            "pipeline_error": None, "risk": "SAFE", "camera_reasons": {"CAM1": ["PERSON_OUTSIDE_EXCAVATOR_BOX"],
                                                                      "CAM2": ["PERSON_OUTSIDE_EXCAVATOR_BOX"]},
            "excavator_ble": {"connected": True, "connection_state": "CONNECTED"},
            "control_connected": True, "control_status": "OK"}
    data.update(over)
    return data


STATE_READY = {"running": True, "mic": {"status": "ready"}}
STATE_IDLE = {"running": False, "mic": {"status": "stopped"}}


class Env:
    """A complete fake machine in a temp dir."""

    def __init__(self, case):
        self.tmp = tempfile.TemporaryDirectory()
        case.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.status = self.dir / "final_ui"
        self.status.mkdir()
        self.asound = self.dir / "cards"
        self.asound.write_text(ASOUND_OK)
        self.ip = self.dir / "ip.txt"
        self.ip.write_text(IP_OK)
        self.ps = self.dir / "ps.txt"
        self.ps.write_text(PS_OK)
        self.byid = self.dir / "by-id"
        self.byid.mkdir()
        (self.dir / "ttyACM9").write_text("")
        self.link = self.byid / "usb-SEGGER_J-Link_000000000000-if00"
        self.link.symlink_to(self.dir / "ttyACM9")
        self.vision = FakeHttp({"/api/status": vision_ok()})
        case.addCleanup(self.vision.close)
        self.ui = FakeHttp({"/api/state": STATE_READY})
        case.addCleanup(self.ui.close)
        self.write_heartbeat()
        self.write_gas()

    def write_heartbeat(self, **over):
        data = {"watchdog_status": "NORMAL", "heartbeat_age_sec": 0.3, "heartbeat_timeout_sec": 3.5,
                "heartbeat_seq": 42, "manual_reset_required": False, "fault_component": None,
                "fault_reason": None, "reason": "Vision heartbeat normal", "detail": "Vision heartbeat normal"}
        data.update(over)
        (self.status / "vision_status.json").write_text(json.dumps(data))

    def write_gas(self, **over):
        data = {"ble_connected": True, "seconds_since_valid_rx": 0.4, "rx_timeout_sec": 3.0, "mq": 120,
                "last_valid_rx_at": "2026-11-03T15:00:00+09:00"}
        data.update(over)
        (self.status / "gas_status.json").write_text(json.dumps(data))

    def cfg(self, **kw):
        base = dict(status_dir=self.status, asound=self.asound, ui_url=f"http://127.0.0.1:{self.ui.port}",
                    vision_host="127.0.0.1", vision_port=self.vision.port, iface="enP8p1s0",
                    bind_ip="192.168.100.2", nrf_byid=str(self.link), byid_glob=str(self.byid / "usb-SEGGER_J-Link_*-if00"),
                    ip_output_file=self.ip, ps_output_file=self.ps, http_timeout=1.0)
        base.update(kw)
        return sp.Config(**base)

    def snapshot(self):
        return {p.name: p.read_bytes() for p in self.status.iterdir() if p.is_file()}


def by_key(checks):
    return {c.key: c for c in checks}


class PreflightTests(unittest.TestCase):
    def run_post(self, env, **kw):
        checks = sp.post_checks(env.cfg(**kw))
        return checks, by_key(checks)

    def verdict(self, checks):
        text = sp.render(checks, "t", time.time())
        return text, text.splitlines()[-1]

    def test_everything_ok_is_ready_and_only_get_requests_were_made(self):
        env = Env(self)
        before = env.snapshot()
        checks, k = self.run_post(env)
        text, last = self.verdict(checks)
        self.assertTrue(last.startswith("결과: READY"), text)
        self.assertEqual({m for m, _ in env.vision.log + env.ui.log}, {"GET"})
        self.assertEqual(env.snapshot(), before)                       # nothing written, nothing reset

    def test_vision_device_fault_cam2_is_not_ready_and_names_the_cause(self):
        env = Env(self)
        env.write_heartbeat(watchdog_status="DEVICE_FAULT", fault_component="CAMERA",
                            fault_reason="CAM2: capture progress stale; CAM2: INPUT_UNAVAILABLE",
                            manual_reset_required=True)
        env.vision.routes["/api/status"] = vision_ok(
            camera_reasons={"CAM1": ["PERSON_NOT_DETECTED"], "CAM2": ["INPUT_UNAVAILABLE"]}, inference_alive=True)
        checks, k = self.run_post(env)
        text, last = self.verdict(checks)
        self.assertTrue(last.startswith("결과: NOT READY"), text)
        self.assertEqual(k["vision_hb"].status, sp.FAIL)
        self.assertIn("CAM2", k["vision_hb"].detail)
        self.assertEqual(k["vision_http"].status, sp.FAIL)
        self.assertIn("CAM2", k["vision_http"].detail)
        self.assertIn("조치", text)

    def test_heartbeat_and_http_are_reported_separately(self):
        env = Env(self)
        env.vision.close()
        env.vision = FakeHttp({})                                       # port reachable but not serving /api/status
        checks, k = self.run_post(env, vision_port=free_port())         # nothing listens: HTTP unreachable
        self.assertEqual(k["vision_hb"].status, sp.OK)                  # heartbeat is fine
        self.assertEqual(k["vision_http"].status, sp.FAIL)
        self.assertEqual(k["excavator"].status, sp.UNKNOWN)
        self.assertTrue(self.verdict(checks)[1].startswith("결과: NOT READY"))
        env.vision.routes["/api/status"] = vision_ok()
        env.write_heartbeat(watchdog_status="COMM_LOST", heartbeat_age_sec=9.0)
        _, k = self.run_post(env)
        self.assertEqual(k["vision_hb"].status, sp.FAIL)
        self.assertEqual(k["vision_http"].status, sp.OK)

    def test_stale_heartbeat_file_is_not_normal(self):
        env = Env(self)
        old = time.time() - 60
        os.utime(env.status / "vision_status.json", (old, old))
        _, k = self.run_post(env)
        self.assertEqual(k["vision_hb"].status, sp.FAIL)

    def test_manual_reset_required_is_reported_and_never_cleared(self):
        env = Env(self)
        env.write_heartbeat(manual_reset_required=True)
        before = env.snapshot()
        checks, k = self.run_post(env)
        self.assertIn("manual_reset_required=true", k["vision_hb"].detail)
        self.assertIn("자동 해제하지 않음", k["vision_hb"].detail)
        self.assertEqual(env.snapshot(), before)
        self.assertEqual({m for m, _ in env.vision.log + env.ui.log}, {"GET"})

    def test_gas_ble_not_connected_is_not_ready(self):
        env = Env(self)
        env.write_gas(ble_connected=False, seconds_since_valid_rx=549.8, last_valid_rx_at="2026-11-03T15:30:50+09:00")
        checks, k = self.run_post(env)
        text, last = self.verdict(checks)
        self.assertEqual(k["gas"].status, sp.FAIL)
        self.assertIn("미연결", k["gas"].detail)
        self.assertIn("gas_ble_auto.log", k["gas"].action)
        self.assertTrue(last.startswith("결과: NOT READY"))
        self.assertIn("가스 ESP32", last)

    def test_gas_connected_but_no_recent_data_is_not_ready(self):
        env = Env(self)
        env.write_gas(ble_connected=True, seconds_since_valid_rx=12.0)
        self.assertEqual(self.run_post(env)[1]["gas"].status, sp.FAIL)

    def test_gas_status_file_not_updating_is_not_ready(self):
        env = Env(self)
        old = time.time() - 60
        os.utime(env.status / "gas_status.json", (old, old))
        _, k = self.run_post(env)
        self.assertEqual(k["gas"].status, sp.FAIL)
        self.assertIn("갱신", k["gas"].detail)

    def test_optional_devices_are_still_shown_but_do_not_block(self):
        env = Env(self)
        env.write_gas(ble_connected=False, seconds_since_valid_rx=99)
        env.vision.routes["/api/status"] = vision_ok(excavator_ble={"connected": False, "connection_state": "DISCONNECTED"},
                                                     control_connected=False, control_status="ERROR")
        checks, k = self.run_post(env, optional={"gas", "excavator"})
        text, last = self.verdict(checks)
        self.assertTrue(last.startswith("결과: READY"), text)
        self.assertIn("[FAIL] 가스 ESP32 (BLE)  (참고)", text)
        self.assertIn("[FAIL] 굴착기 ESP32", text)
        _, k2 = self.run_post(env)
        self.assertTrue(self.verdict(sp.post_checks(env.cfg()))[1].startswith("결과: NOT READY"))

    def test_excavator_esp32_disconnected_blocks_by_default(self):
        env = Env(self)
        env.vision.routes["/api/status"] = vision_ok(excavator_ble={"connected": False, "connection_state": "DISCONNECTED"},
                                                     control_connected=False, control_status="ERROR")
        checks, k = self.run_post(env)
        self.assertEqual(k["excavator"].status, sp.FAIL)
        self.assertTrue(self.verdict(checks)[1].startswith("결과: NOT READY"))

    def test_worker_not_started_or_loading_is_never_ready(self):
        env = Env(self)
        env.ui.routes["/api/state"] = STATE_IDLE
        checks, k = self.run_post(env)
        self.assertEqual(k["worker"].status, sp.FAIL)
        self.assertIn("방송 시작", k["worker"].detail)
        self.assertTrue(self.verdict(checks)[1].startswith("결과: NOT READY"))
        env.ui.routes["/api/state"] = {"running": True, "mic": {"status": "starting"}}
        checks, k = self.run_post(env)
        self.assertEqual(k["worker"].status, sp.FAIL)
        self.assertIn("모델 로딩", k["worker"].action + k["worker"].detail)
        self.assertTrue(self.verdict(checks)[1].startswith("결과: NOT READY"))

    def test_ui_down_is_not_ready_and_does_not_claim_the_rest(self):
        env = Env(self)
        checks, k = self.run_post(env, ui_url=f"http://127.0.0.1:{free_port()}")
        self.assertEqual(k["ui"].status, sp.FAIL)
        self.assertEqual(k["worker"].status, sp.FAIL)
        self.assertTrue(self.verdict(checks)[1].startswith("결과: NOT READY"))
        self.assertNotIn("gas", k)

    def test_btd700_and_nrf_usb_presence(self):
        env = Env(self)
        env.asound.write_text(" 0 [Device         ]: USB-Audio - Usb Audio Device\n")
        k = by_key(sp.pre_checks(env.cfg()))
        self.assertEqual(k["btd700_usb"].status, sp.FAIL)
        self.assertEqual(k["nrf_usb"].status, sp.FAIL)
        env.asound.write_text(ASOUND_OK)
        self.assertTrue(all(c.status == sp.OK for c in sp.pre_checks(env.cfg())))
        text = sp.render(sp.pre_checks(env.cfg()), "t", time.time(), final=False)
        self.assertNotIn("결과:", text)                                  # a pre-start pass is not a READY verdict
        self.assertIn("시작 전 점검: 통과", text)

    def test_btd700_stream_requires_a_live_aplay_after_the_worker_is_up(self):
        env = Env(self)
        env.ps.write_text("  1 /bin/bash\n")
        _, k = self.run_post(env)
        self.assertEqual(k["btd700_stream"].status, sp.FAIL)
        self.assertIn("끊긴", k["btd700_stream"].detail)
        env.ps.write_text(PS_OK)
        self.assertEqual(self.run_post(env)[1]["btd700_stream"].status, sp.OK)

    def test_lan_address_check(self):
        env = Env(self)
        self.assertEqual(sp.check_lan(env.cfg()).status, sp.OK)
        env.ip.write_text("2: enP8p1s0    inet 10.0.0.5/24 scope global enP8p1s0\n")
        lan = sp.check_lan(env.cfg())
        self.assertEqual(lan.status, sp.FAIL)
        self.assertIn("nmcli con up SAYFE-LAN", lan.action)
        env.ip.write_text("")
        self.assertEqual(sp.check_lan(env.cfg()).status, sp.FAIL)

    def test_nrf_serial_uses_the_stable_by_id_path(self):
        env = Env(self)
        port, how = sp.resolve_nrf_port(env.cfg())
        self.assertEqual(port, str(env.link))
        self.assertNotIn("ttyACM0", port)
        env.link.unlink()                                               # board with another serial number
        other = env.byid / "usb-SEGGER_J-Link_999-if00"
        other.symlink_to(env.dir / "ttyACM9")
        self.assertEqual(sp.resolve_nrf_port(env.cfg())[0], str(other))
        second = env.byid / "usb-SEGGER_J-Link_777-if00"
        second.symlink_to(env.dir / "ttyACM9")
        port, how = sp.resolve_nrf_port(env.cfg())
        self.assertIsNone(port)
        self.assertIn("어느 것인지 알 수 없음", how)
        other.unlink()
        second.unlink()
        self.assertEqual(sp.check_nrf_serial(env.cfg()).status, sp.FAIL)

    def test_nrf_setup_result_is_taken_from_the_start_log_only(self):
        env = Env(self)
        log = env.dir / "ui.log"
        log.write_text("SEND: nac stop\nRECV: ok\nAuracast setup complete\n")
        cfg = env.cfg(ui_started_by_script=True, ui_log=log)
        self.assertEqual(sp.check_nrf_setup(cfg).status, sp.OK)
        self.assertIn("수신기", sp.check_nrf_setup(cfg).detail)
        log.write_text("SEND: nac start\nRECV: Error: invalid argument\nAuracast setup complete\n")
        self.assertEqual(sp.check_nrf_setup(cfg).status, sp.FAIL)
        log.write_text("SEND: nac stop\n")
        self.assertEqual(sp.check_nrf_setup(cfg).status, sp.FAIL)
        attach = sp.check_nrf_setup(env.cfg(ui_started_by_script=False))
        self.assertEqual(attach.status, sp.WARN)                        # cannot be known: said so, not claimed
        self.assertFalse(attach.required)

    def test_wait_returns_as_soon_as_everything_is_ready(self):
        env = Env(self)
        env.write_gas(ble_connected=False, seconds_since_valid_rx=99)
        threading.Timer(1.0, env.write_gas).start()
        import io
        out = io.StringIO()
        started = time.time()
        code = sp.run_phase(env.cfg(), "post", 20.0, out=out)
        self.assertEqual(code, 0)
        self.assertLess(time.time() - started, 10)
        self.assertIn("대기 중", out.getvalue())
        self.assertTrue(out.getvalue().strip().splitlines()[-1].startswith("결과: READY"))

    def test_wait_gives_up_and_stays_not_ready(self):
        env = Env(self)
        env.write_gas(ble_connected=False, seconds_since_valid_rx=99)
        import io
        out = io.StringIO()
        self.assertEqual(sp.run_phase(env.cfg(), "post", 0.2, out=out), 1)
        self.assertTrue(out.getvalue().strip().splitlines()[-1].startswith("결과: NOT READY"))


class ScriptTests(unittest.TestCase):
    """start_sayfe.sh itself, with a stub run_ui_final.sh and a stub nmcli."""

    def setUp(self):
        self.env = Env(self)
        self.dir = self.env.dir
        self.calls = self.dir / "calls.log"
        self.ui_port = free_port()
        self.state_file = self.dir / "ui_state.json"
        self.state_file.write_text(json.dumps(STATE_IDLE))
        self.posts = self.dir / "posts.log"
        fake_ui = self.dir / "fake_ui.py"
        fake_ui.write_text(
            "import http.server, json, sys\n"
            "port = int(sys.argv[1]); state = sys.argv[2]; posts = sys.argv[3]\n"
            "class H(http.server.BaseHTTPRequestHandler):\n"
            "    def log_message(self, *a): pass\n"
            "    def do_GET(self):\n"
            "        body = open(state, 'rb').read(); self.send_response(200)\n"
            "        self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)\n"
            "    def do_POST(self):\n"
            "        open(posts, 'a').write(self.path + '\\n')\n"
            "        open(state, 'w').write(json.dumps({'running': True, 'mic': {'status': 'ready'}}))\n"
            "        body = b'{\"ok\": true}'; self.send_response(200)\n"
            "        self.send_header('Content-Length', str(len(body))); self.end_headers(); self.wfile.write(body)\n"
            "http.server.ThreadingHTTPServer(('127.0.0.1', port), H).serve_forever()\n")
        self.run_ui = self.dir / "run_ui_stub.sh"
        self.run_ui.write_text(
            "#!/usr/bin/env bash\n"
            f"echo \"run_ui called port=$SAYFE_UI_PORT nrf=${{SAYFE_NRF_SERIAL_PORT:-}} zone=${{SAYFE_EXPLOSION_ZONE_ROUTING:-}} "
            f"repeat=${{SAYFE_VISION_RISK_REPEAT_SEC:-}} nllb=${{CONSTRUCTION_SAFETY_NLLB_MODEL:-}}\" >> {self.calls}\n"
            "echo 'SEND: nac stop'; echo 'RECV: ok'; echo 'Auracast setup complete'\n"
            f"exec python3 {fake_ui} \"$SAYFE_UI_PORT\" {self.state_file} {self.posts}\n")
        self.run_ui.chmod(0o755)
        self.nmcli = self.dir / "nmcli_stub.sh"
        self.nmcli.write_text(f"#!/usr/bin/env bash\necho \"nmcli $*\" >> {self.calls}\nexit 0\n")
        self.nmcli.chmod(0o755)
        self.procs = []
        self.addCleanup(self.cleanup_procs)

    def cleanup_procs(self):
        pid_file = self.env.status / "sayfe_ui.pid"
        if pid_file.exists():
            try:
                os.kill(int(pid_file.read_text().strip()), 15)
            except (OSError, ValueError):
                pass
        for proc in self.procs:
            proc.terminate()

    def run_script(self, *args, stdin=subprocess.DEVNULL, extra_env=None, timeout=60):
        env = dict(os.environ)
        for key in [k for k in env if k.startswith(("SAYFE_", "CONSTRUCTION_SAFETY_"))]:
            del env[key]
        env.update({
            "SAYFE_OUTPUT_ROOT": str(self.dir), "SAYFE_UI_PORT": str(self.ui_port),
            "SAYFE_RUN_UI_SCRIPT": str(self.run_ui), "SAYFE_NMCLI": str(self.nmcli),
            "SAYFE_UI_PGREP_PATTERN": "fake_ui_for_this_test_only",
            "SAYFE_PREFLIGHT_IP_FILE": str(self.env.ip), "SAYFE_PREFLIGHT_PS_FILE": str(self.env.ps),
            "SAYFE_PREFLIGHT_ASOUND": str(self.env.asound),
            "SAYFE_PREFLIGHT_BYID_GLOB": str(self.env.byid / "usb-SEGGER_J-Link_*-if00"),
            "SAYFE_NRF_SERIAL_BYID": str(self.env.link),
            "SAYFE_VISION_HTTP_HOST": "127.0.0.1", "SAYFE_VISION_HTTP_PORT": str(self.env.vision.port),
        })
        env.update(extra_env or {})
        return subprocess.run(["bash", str(SCRIPT), *args], env=env, stdin=stdin, capture_output=True,
                              text=True, timeout=timeout)

    def called(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_syntax_and_help(self):
        self.assertEqual(subprocess.run(["bash", "-n", str(SCRIPT)]).returncode, 0)
        out = self.run_script("--help")
        self.assertEqual(out.returncode, 0)
        self.assertIn("--auto-start-broadcast", out.stdout)
        bad = self.run_script("--bogus")
        self.assertEqual(bad.returncode, 2)

    def test_check_mode_changes_nothing_and_starts_nothing(self):
        self.env.ui.routes["/api/state"] = STATE_READY
        before = self.env.snapshot()
        out = self.run_script("--check", extra_env={"SAYFE_UI_PORT": str(self.env.ui.port)})
        self.assertEqual(self.called(), [])
        self.assertEqual(self.env.snapshot(), before)
        self.assertIn("결과: READY", out.stdout)
        self.assertIn("아무것도 시작·변경하지 않았습니다", out.stdout)
        self.assertEqual(out.returncode, 0, out.stdout)
        self.assertEqual({m for m, _ in self.env.vision.log + self.env.ui.log}, {"GET"})

    def test_check_mode_reports_not_ready_with_causes_and_actions(self):
        self.env.ui.routes["/api/state"] = STATE_READY
        self.env.write_heartbeat(watchdog_status="DEVICE_FAULT", fault_component="CAMERA",
                                 fault_reason="CAM2: INPUT_UNAVAILABLE", manual_reset_required=True)
        self.env.write_gas(ble_connected=False, seconds_since_valid_rx=500)
        out = self.run_script("--check", extra_env={"SAYFE_UI_PORT": str(self.env.ui.port)})
        self.assertEqual(out.returncode, 1)
        self.assertIn("결과: NOT READY", out.stdout)
        self.assertIn("CAM2", out.stdout)
        self.assertIn("가스 ESP32", out.stdout)
        self.assertIn("조치", out.stdout)
        self.assertNotIn("\n결과: READY", out.stdout)

    def test_start_without_broadcast_is_never_ready_and_never_posts_start(self):
        out = self.run_script("--yes", "--wait", "1")
        self.assertEqual(self.called().__len__(), 1, out.stdout + out.stderr)
        line = self.called()[0]
        self.assertIn(f"nrf={self.env.link}", line)                      # stable by-id path, not ttyACM0
        self.assertIn("zone=1", line)                                    # explosion A/B routing kept
        self.assertIn("repeat=10", line)                                 # fast excavator settings kept
        self.assertIn("nllb=/home/user/construction_safety/models/nllb_600m_ct2_int8", line)
        self.assertEqual(out.returncode, 1, out.stdout)
        self.assertIn("결과: NOT READY", out.stdout)
        self.assertIn("방송 시작은 하지 않았습니다", out.stdout)
        self.assertFalse(self.posts.exists())                            # /api/start not called
        self.assertTrue((self.env.status / "sayfe_ui.pid").exists())

    def test_auto_start_broadcast_is_a_separate_option_and_reaches_ready(self):
        self.env.vision.routes["/api/status"] = vision_ok()
        out = self.run_script("--yes", "--auto-start-broadcast", "--wait", "20")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.posts.read_text().split(), ["/api/start"])  # exactly once
        self.assertIn("결과: READY", out.stdout)
        self.assertIn("수신기", out.stdout)

    def test_auto_start_with_a_failed_device_is_not_ready(self):
        self.env.write_gas(ble_connected=False, seconds_since_valid_rx=500)
        out = self.run_script("--yes", "--auto-start-broadcast", "--wait", "1")
        self.assertEqual(out.returncode, 1)
        self.assertIn("결과: NOT READY", out.stdout)
        self.assertIn("가스 ESP32", out.stdout)

    def test_consent_is_required_without_yes(self):
        out = self.run_script()                                          # stdin is not a terminal
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.called(), [])
        self.assertIn("--yes", out.stdout)

    def test_running_ui_is_checked_not_restarted(self):
        stub = self.dir / "fake_ui_for_this_test_only.sh"
        stub.write_text("#!/usr/bin/env bash\nsleep 120\n")
        stub.chmod(0o755)
        proc = subprocess.Popen([str(stub)])
        self.procs.append(proc)
        time.sleep(0.3)
        self.env.ui.routes["/api/state"] = STATE_READY
        out = self.run_script("--yes", "--wait", "1", extra_env={"SAYFE_UI_PORT": str(self.env.ui.port)})
        self.assertIn("이미 실행 중", out.stdout)
        self.assertIn("재시작하지 않고", out.stdout)
        self.assertEqual(self.called(), [])                              # no second UI, no nRF reconfiguration
        self.assertIsNone(proc.poll())                                   # the running process was left alone
        self.assertEqual(out.returncode, 0, out.stdout)

    def test_port_in_use_by_another_program_aborts_without_killing_anything(self):
        other = FakeHttp({})
        self.addCleanup(other.close)
        out = self.run_script("--yes", extra_env={"SAYFE_UI_PORT": str(other.port)})
        self.assertEqual(out.returncode, 1)
        self.assertIn("다른 프로그램이 사용 중", out.stdout)
        self.assertEqual(self.called(), [])

    def test_failed_pre_start_check_does_not_start_anything(self):
        self.env.asound.write_text(" 0 [Device         ]: USB-Audio - Usb Audio Device\n")
        out = self.run_script("--yes")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.called(), [])
        self.assertIn("BTD700", out.stdout)
        self.assertIn("nRF5340", out.stdout)
        self.assertIn("UI 를 시작하지 않았습니다", out.stdout)

    def test_force_starts_despite_a_failed_pre_start_check(self):
        self.env.asound.write_text(ASOUND_OK.replace(" 1 [B700           ]: USB-Audio - BTD 700\n", ""))
        out = self.run_script("--yes", "--force", "--wait", "1")
        self.assertEqual(len(self.called()), 1, out.stdout)
        self.assertIn("결과: NOT READY", out.stdout)

    def test_lan_is_connected_only_when_missing(self):
        out = self.run_script("--yes", "--wait", "1")
        self.assertFalse([c for c in self.called() if c.startswith("nmcli")])      # address present: untouched
        # missing address: nmcli is asked once; the start is refused because the address is still missing
        self.state_file.write_text(json.dumps(STATE_IDLE))
        self.env.ip.write_text("")
        other_port = free_port()
        out = self.run_script("--yes", extra_env={"SAYFE_UI_PORT": str(other_port)})
        nm = [c for c in self.called() if c.startswith("nmcli")]
        self.assertEqual(nm, ["nmcli con up SAYFE-LAN"])
        self.assertEqual(out.returncode, 1)
        self.assertIn("192.168.100.2", out.stdout)

    def test_second_launcher_is_refused_while_one_is_running(self):
        lock = self.env.status / ".start_sayfe.lock"
        holder = subprocess.Popen(["flock", "-x", str(lock), "sleep", "20"])
        self.procs.append(holder)
        time.sleep(0.5)
        out = self.run_script("--yes")
        self.assertEqual(out.returncode, 3, out.stdout + out.stderr)
        self.assertIn("이미 실행 중", out.stdout)
        self.assertEqual(self.called(), [])

    def test_script_never_contains_kill_or_reset_commands(self):
        text = SCRIPT.read_text(encoding="utf-8") + PREFLIGHT.read_text(encoding="utf-8")
        code = [line for line in text.splitlines() if not line.lstrip().startswith(("#", '"""'))]
        joined = "\n".join(code)
        for forbidden in ("kill -9", "pkill", "killall", "-KILL", "rm -", "nac ", "/api/reset", "/api/vision/reset",
                          "manual_reset_required\": False", "systemctl"):
            self.assertNotIn(forbidden, joined, forbidden)
        self.assertIn("kill -0", joined)                               # only liveness test
        self.assertEqual(joined.count("-X POST"), 1)                   # the single, option-gated start call
        self.assertEqual(joined.count("$UI_URL/api/start"), 1)
        self.assertIn("AUTO_START -eq 1", joined)


class DefaultsFileTests(unittest.TestCase):
    def test_env_file_keeps_the_running_configuration_and_lets_the_shell_win(self):
        code = (f"source {ROOT / 'start_sayfe.env'}; "
                "echo $SAYFE_EXPLOSION_ZONE_ROUTING $SAYFE_VISION_RISK_REPEAT_SEC $SAYFE_VISION_RISK_POLL_SEC "
                "$SAYFE_VISION_RISK_FAST_POLL_SEC $SAYFE_AUDIO_SIREN_FASTPATH ${SAYFE_VISION_DANGER_EVENT_FASTPATH:-unset} "
                "$CONSTRUCTION_SAFETY_WHISPER_PORT $SAYFE_PIPER_DIR")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("SAYFE_", "CONSTRUCTION_SAFETY_"))}
        out = subprocess.run(["bash", "-c", code], env=env, capture_output=True, text=True).stdout.split()
        self.assertEqual(out[:7], ["1", "10", "0.25", "0.1", "0", "unset", "18080"])
        self.assertTrue(out[7].endswith("piper_linux/piper"))
        env["SAYFE_EXPLOSION_ZONE_ROUTING"] = "0"
        out = subprocess.run(["bash", "-c", code], env=env, capture_output=True, text=True).stdout.split()
        self.assertEqual(out[0], "0")                                  # an exported value wins

    def test_setup_script_uses_verified_complete_building_configuration(self):
        from src.audio.broadcast_mode import BroadcastMode, transmitter_commands

        setup = (ROOT / "scripts" / "setup_auracast_zh_vi.py").read_text(encoding="utf-8")
        self.assertIn("configure_transmitter_names(config)", setup)
        self.assertIn("save_mode(config)", setup)
        commands = transmitter_commands(BroadcastMode())
        for command in (
            "nac stop",
            "nac clear",
            "nac preset 48_4_2 0",
            "nac start",
            'nac program_info "104 CHINA" 0 0',
            'nac adv_name "104 CHINA" 0',
            'nac broadcast_name "104 CHINA            " 0',
        ):
            self.assertIn(command, commands)


if __name__ == "__main__":
    unittest.main()
