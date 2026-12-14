"""Standalone Vision-event -> excavator bridge; DRY-RUN and no radio by default."""
import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from copy import deepcopy
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import signal
import sqlite3
import threading
import time
from urllib.parse import urlencode, urlsplit
from urllib.request import build_opener, ProxyHandler, HTTPRedirectHandler, Request

from excavator_ble import DEVICE_ADDRESS, ExcavatorBLE, utc_now

ROOT = Path(__file__).resolve().parent


def require_exclusive_control(config_path=ROOT / 'config.json'):
    """Refuse LIVE alongside a separately configured in-process BLE sender."""
    config = json.loads(Path(config_path).read_text())
    legacy = config.get('excavator_ble', {})
    if not isinstance(legacy, dict) or legacy.get('enabled', False) is not False:
        raise RuntimeError('Competing in-process BLE is configured in config.json; '
                           'resolve that transport before enabling this LIVE bridge')


class Journal:
    """Durable at-most-once *attempts*, scoped by device/mode/run/episode.

    ATTEMPTING is committed BEFORE BLE I/O. A crash/timeout is ambiguous and is
    never retried automatically. Dry-run records do not consume live attempts.
    """
    def __init__(self, path):
        self.db = sqlite3.connect(path)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS commands (
            address TEXT, mode TEXT, run_id TEXT, episode_id TEXT,
            outcome TEXT, created_at TEXT, updated_at TEXT, error TEXT,
            PRIMARY KEY(address, mode, run_id, episode_id))''')
        self.db.commit()

    def claim(self, mode, run_id, episode_id):
        now = utc_now()
        with self.db:
            result = self.db.execute('INSERT OR IGNORE INTO commands VALUES (?,?,?,?,?,?,?,?)',
                                     (DEVICE_ADDRESS, mode, run_id, episode_id,
                                      'ATTEMPTING', now, now, None))
        return result.rowcount == 1

    def finish(self, mode, run_id, episode_id, outcome, error=None):
        with self.db:
            self.db.execute('''UPDATE commands SET outcome=?, updated_at=?, error=?
                WHERE address=? AND mode=? AND run_id=? AND episode_id=?''',
                            (outcome, utc_now(), error, DEVICE_ADDRESS, mode, run_id, episode_id))

    def history(self, limit=100):
        self.db.row_factory = sqlite3.Row
        return [{**dict(row), 'command': 'excavator_danger', 'ack_verified': False,
                 'control_application': 'UNKNOWN'} for row in self.db.execute(
            'SELECT * FROM commands ORDER BY rowid DESC LIMIT ?', (limit,))]

    def close(self):
        self.db.close()


class PublishedStatus:
    def __init__(self):
        self.lock = threading.Lock()
        self.value = {'schema_version': 1, 'bridge_state': 'STARTING',
                      'updated_at': utc_now(), 'control_application': 'UNKNOWN',
                      'automatic_restart_authorized': False}

    def set(self, value):
        with self.lock:
            self.value = deepcopy(value)

    def get(self):
        with self.lock:
            return deepcopy(self.value)


def make_status_handler(published):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path not in ('/api/excavator/status', '/api/excavator/history'):
                self.send_error(404)
                return
            value = published.get()
            if self.path.endswith('/history'):
                value = {'schema_version': 1, 'updated_at': value['updated_at'],
                         'history': value.get('command_history', [])}
            data = json.dumps(value, ensure_ascii=False, allow_nan=False).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args):
            pass

    return Handler


def make_status_server(host, port, published):
    server = ThreadingHTTPServer((host, port), make_status_handler(published))
    server.daemon_threads = True
    return server


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        raise ValueError('Vision API redirects are not allowed')


class VisionAPI:
    def __init__(self, base_url, timeout=2.):
        parts = urlsplit(base_url)
        if (parts.scheme not in ('http', 'https') or not parts.hostname
                or parts.username or parts.password or parts.query or parts.fragment
                or parts.path not in ('', '/')):
            raise ValueError('Vision URL must be an http(s) origin without credentials')
        self.base_url = base_url.rstrip('/')
        self.timeout = timeout
        self.opener = build_opener(ProxyHandler({}), NoRedirect())
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix='vision-http')

    def _get(self, path):
        request = Request(self.base_url + path, headers={'Cache-Control': 'no-cache'})
        with self.opener.open(request, timeout=self.timeout) as response:
            data = response.read(2_000_001)
        if len(data) > 2_000_000:
            raise ValueError('Vision API response too large')
        return json.loads(data)

    async def poll(self, after, run_id):
        query = {'after': after}
        if run_id is not None:
            query['run_id'] = run_id
        # Bounded HTTP worker; polling completion keeps this compatible with
        # restricted runtimes that prohibit cross-thread socket wakeups.
        events = await self._get_async('/api/vision/events?' + urlencode(query))
        status = await self._get_async('/api/status')
        return events, status

    async def _get_async(self, path):
        future = self.worker.submit(self._get, path)
        while not future.done():
            await asyncio.sleep(.02)
        return future.result()

    def close(self):
        self.worker.shutdown(wait=False, cancel_futures=True)


def validate_snapshot(events, status):
    if not isinstance(events, dict) or not isinstance(status, dict):
        raise ValueError('Vision API objects required')
    run_id = events.get('run_id')
    if (events.get('schema_version') != 1 or not isinstance(run_id, str) or not run_id
            or len(run_id) > 128 or status.get('run_id') != run_id):
        raise ValueError('Vision schema/run mismatch; retry a consistent snapshot')
    latest, oldest = events.get('latest_sequence'), events.get('oldest_sequence')
    if (type(latest) is not int or latest < 0 or type(oldest) is not int
            or not 1 <= oldest <= latest + 1
            or type(events.get('gap')) is not bool
            or type(events.get('reset_required')) is not bool):
        raise ValueError('Invalid Vision event cursor')
    if type(status.get('hazard_latched')) is not bool or type(status.get('running')) is not bool:
        raise ValueError('Missing Vision latch/running state')
    if status['hazard_latched']:
        episode = status.get('episode_id')
        if not isinstance(episode, str) or not episode or len(episode) > 256:
            raise ValueError('Missing active episode identity')
    rows = events.get('events')
    if not isinstance(rows, list) or len(rows) > 100:
        raise ValueError('Invalid Vision event list')
    previous = 0
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid Vision event')
        sequence = row.get('sequence')
        if (type(sequence) is not int or not oldest <= sequence <= latest or sequence <= previous
                or row.get('schema_version') != 1 or row.get('run_id') != run_id
                or row.get('source') != 'vision'
                or row.get('event') not in ('hazard_latched', 'hazard_reset')
                or not isinstance(row.get('episode_id'), str) or not row['episode_id']
                or len(row['episode_id']) > 256):
            raise ValueError('Invalid Vision event identity/order')
        previous = sequence


class HazardBridge:
    def __init__(self, ble, journal, api, status_path=None, published=None, control_guard=None):
        self.ble, self.journal, self.api = ble, journal, api
        self.mode = 'DRY_RUN' if ble.dry_run else 'LIVE'
        self.status_path = Path(status_path) if status_path else None
        self.published = published or PublishedStatus()
        self.run_id = None
        self.cursor = 0
        self.last_vision_ok = None
        self.last_vision_monotonic = None
        self.vision_error = None
        self.event_gap = False
        self.reset_required = False
        self.vision_summary = None
        self.pending_episode = None
        self.last_trigger = None
        self.control_guard = control_guard

    async def step(self, events, status):
        validate_snapshot(events, status)
        run_id = events['run_id']
        if run_id == self.run_id and events['latest_sequence'] < self.cursor and not events['reset_required']:
            raise ValueError('Vision cursor moved backwards')
        self.event_gap = events['gap']
        self.reset_required = events['reset_required']
        self.vision_summary = {key: status.get(key) for key in (
            'run_id', 'running', 'inference_alive', 'risk', 'site_state',
            'hazard_latched', 'episode_id', 'observation', 'pipeline_error')}
        # Ignore historical, already-cleared latches. Current status recovers an
        # active episode even if it has fallen out of the 100-entry event ring.
        active = (status['episode_id'] if status['hazard_latched'] and status['running']
                  and status.get('risk') == 'DANGER' else None)
        self.pending_episode = active
        if active:
            event_match = any(row['event'] == 'hazard_latched' and row['episode_id'] == active
                              for row in events['events'])
            self.last_trigger = 'hazard_latched' if event_match else 'status_latch_recovery'
            if self.ble.dry_run or self.ble.connected:
                if not self.ble.dry_run and self.control_guard:
                    self.control_guard()
                # Commit claim before calling the transport. Disk failure stops
                # this step without sending. Unknown results are never replayed.
                if self.journal.claim(self.mode, run_id, active):
                    try:
                        outcome = await self.ble.send_danger()
                    except asyncio.CancelledError:
                        self.journal.finish(self.mode, run_id, active, 'UNKNOWN', 'Cancelled during write')
                        raise
                    except Exception as exc:
                        outcome = 'UNKNOWN'
                        self.journal.finish(self.mode, run_id, active, outcome,
                                            type(exc).__name__ + ': ' + str(exc))
                    else:
                        self.journal.finish(self.mode, run_id, active, outcome)
                self.pending_episode = None
        self.run_id, self.cursor = run_id, events['latest_sequence']
        self.last_vision_ok, self.last_vision_monotonic = utc_now(), time.monotonic()
        self.vision_error = None

    def publish(self, bridge_state='RUNNING'):
        age = None if self.last_vision_monotonic is None else time.monotonic() - self.last_vision_monotonic
        history = self.journal.history()
        result = {
            'schema_version': 1, 'updated_at': utc_now(), 'bridge_state': bridge_state,
            'mode': self.mode, **self.ble.state,
            'vision': self.vision_summary, 'vision_last_ok': self.last_vision_ok,
            'vision_age_seconds': age,
            'vision_link': 'UNAVAILABLE' if self.vision_error or age is None or age > 5 else 'REACHABLE',
            'vision_error': self.vision_error, 'event_gap': self.event_gap,
            'reset_required': self.reset_required, 'run_id': self.run_id, 'cursor': self.cursor,
            'pending_episode': self.pending_episode, 'last_trigger': self.last_trigger,
            'last_command': history[0] if history else None, 'command_history': history,
            'ack_protocol': 'UNVERIFIED', 'history_limit': 100,
            'delivery_policy': 'AT_MOST_ONCE_ATTEMPT_NO_AUTOMATIC_RETRY',
        }
        self.published.set(result)
        if self.status_path:
            temp = self.status_path.with_suffix('.json.tmp')
            temp.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n')
            temp.replace(self.status_path)
        return result

    async def run(self, stop, interval=1.):
        try:
            while not stop.is_set():
                try:
                    events, status = await self.api.poll(self.cursor, self.run_id)
                    await self.step(events, status)
                except Exception as exc:
                    self.vision_error = type(exc).__name__ + ': ' + str(exc)
                    # Never dispatch from a stale snapshot following a failure.
                    self.pending_episode = None
                self.publish()
                try:
                    await asyncio.wait_for(stop.wait(), interval)
                except asyncio.TimeoutError:
                    pass
        finally:
            self.publish('STOPPED')


@contextmanager
def device_lock():
    directory = ROOT / '.locks'
    directory.mkdir(exist_ok=True)
    with (directory / ('excavator-' + DEVICE_ADDRESS.replace(':', '').lower() + '.lock')).open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError('Another excavator bridge/probe holds the device lock') from exc
        yield


async def serve(args):
    if args.enable_control:
        require_exclusive_control()
    runtime = args.runtime_dir.resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    ble = ExcavatorBLE(dry_run=not args.enable_control, timeout=args.ble_timeout)
    if args.read_only_probe:
        # No event consumer, command calls, or notification descriptor writes.
        try:
            await ble.connect_once(notifications=False)
            report = {'checked_at': utc_now(), 'probe_result': 'READ_OK', **ble.state,
                      'control_writes_attempted': 0}
            print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
            (runtime / 'read_only_probe.json').write_text(json.dumps(report, indent=2) + '\n')
        except Exception as exc:
            report = {'checked_at': utc_now(), 'probe_result': 'FAILED', **ble.state,
                      'error': type(exc).__name__ + ': ' + str(exc), 'control_writes_attempted': 0}
            (runtime / 'read_only_probe.json').write_text(json.dumps(report, indent=2) + '\n')
            print(json.dumps(report, indent=2), flush=True)
            return 1
        finally:
            await ble.close()
        return 0
    api = VisionAPI(args.vision_url)
    journal = Journal(runtime / 'commands.sqlite3')
    published = PublishedStatus()
    bridge = HazardBridge(ble, journal, api, runtime / 'status.json', published,
                          control_guard=require_exclusive_control)
    server = None
    workers = []
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    try:
        if not args.no_status_http:
            server = make_status_server(args.status_host, args.status_port, published)
            threading.Thread(target=server.serve_forever, name='excavator-status', daemon=True).start()
        bridge.publish('STARTING')
        print(json.dumps({'mode': bridge.mode, 'radio_enabled': args.enable_control or args.observe_ble,
                          'status_url': (f'http://{args.status_host}:{server.server_port}/api/excavator/status'
                                         if server else None),
                          'runtime_dir': str(runtime)}, ensure_ascii=False), flush=True)
        if args.enable_control or args.observe_ble:
            workers.append(asyncio.create_task(ble.maintain_connection(stop), name='ble-worker'))
        workers.append(asyncio.create_task(bridge.run(stop, args.interval), name='vision-bridge'))
        if args.duration:
            async def deadline():
                await asyncio.sleep(args.duration)
                stop.set()
            workers.append(asyncio.create_task(deadline(), name='deadline'))
        # Any worker failure must shut down the process, not leave a healthy-
        # looking status service with a dead bridge.
        stop_task = asyncio.create_task(stop.wait())
        workers.append(stop_task)
        done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        stop.set()
        for task in workers:
            task.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        await ble.close()
        bridge.publish('STOPPED')
        if server:
            server.shutdown()  # bounded shutdown of this process's HTTP server
            server.server_close()
        journal.close()
        api.close()
    return 0


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--vision-url', default='http://127.0.0.1:5010')
    parser.add_argument('--runtime-dir', type=Path, default=ROOT / 'runs' / 'excavator_bridge')
    parser.add_argument('--status-host', default='127.0.0.1')
    parser.add_argument('--status-port', type=int, default=5011)
    parser.add_argument('--no-status-http', action='store_true', help='Publish status.json only; do not bind a socket')
    parser.add_argument('--interval', type=float, default=1.)
    parser.add_argument('--ble-timeout', type=float, default=8.)
    parser.add_argument('--duration', type=float)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--dry-run', action='store_true', help='Default: simulate commands, no radio')
    modes.add_argument('--enable-control', action='store_true', help='Permit real danger writes')
    modes.add_argument('--read-only-probe', action='store_true', help='Scan/connect/read once; no notify subscription')
    parser.add_argument('--confirm-command', choices=['excavator_danger'])
    parser.add_argument('--observe-ble', action='store_true', help='Connect/read/subscribe in DRY-RUN; no control writes')
    args = parser.parse_args(argv)
    if args.enable_control != (args.confirm_command == 'excavator_danger'):
        parser.error('Real writes require BOTH --enable-control and --confirm-command excavator_danger')
    if args.observe_ble and (args.enable_control or args.read_only_probe):
        parser.error('--observe-ble is only for DRY-RUN')
    for name in ('interval', 'ble_timeout', 'duration'):
        value = getattr(args, name)
        if value is not None and (not math.isfinite(value) or value <= 0):
            parser.error(name + ' must be finite and positive')
    if not 1 <= args.status_port <= 65535:
        parser.error('Invalid status port')
    return args


def main(argv=None):
    args = parse_args(argv)
    # Radio-free DRY-RUN can run alongside Vision; any BLE connection cannot.
    with (device_lock() if args.enable_control or args.observe_ble or args.read_only_probe
          else nullcontext()):
        return asyncio.run(serve(args))


if __name__ == '__main__':
    raise SystemExit(main())
