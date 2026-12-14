"""One-time, explicitly authorized transition; never edits the old source tree."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import time
import urllib.request
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
OLD_SOURCE = Path('/home/user/SAYFE_ZONE_ROUTING_DEV_20261105')
OLD_OUTPUT = Path('/home/user/output_finals_20261106')
NEW_OUTPUT = ROOT / 'output_finals_20261106'


def http(url, *, post=False):
    request = urllib.request.Request(url, data=b'{}' if post else None,
                                     headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.load(response)


def identity(pid):
    directory = Path('/proc') / str(pid)
    try:
        stat = (directory / 'stat').read_text().split(') ', 1)[1].split()
        return {'state': stat[0], 'start_ticks': stat[19],
                'cwd': os.readlink(directory / 'cwd'),
                'args': (directory / 'cmdline').read_bytes().replace(b'\0', b' ').decode().strip()}
    except (OSError, ValueError):
        return None


def same_running(record):
    current = identity(record['pid'])
    return (current is not None and current['state'] != 'Z'
            and current['start_ticks'] == record['start_ticks']
            and current['args'] == record['args']
            and current['cwd'] == str(OLD_SOURCE))


def wait_stopped(record, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if not same_running(record):
            return True
        time.sleep(0.2)
    return not same_running(record)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--execute', action='store_true', help='Stop the captured old app and migrate its data')
    args = parser.parse_args()
    if ROOT != Path('/home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106'):
        raise SystemExit('Unexpected development root')
    if NEW_OUTPUT.exists():
        raise SystemExit('Destination already exists; refusing to overwrite runtime data')
    records = json.loads((ROOT / 'evidence/pre_transition_processes.json').read_text())
    ui = next(row for row in records if row['args'].endswith('/src/ui/safety_web_final.py'))
    if not same_running(ui):
        raise SystemExit('Captured UI identity changed; collect fresh inventory first')
    state = http('http://127.0.0.1:15000/api/state')
    if (state.get('fast_path', {}).get('active')
            or state.get('broadcast', {}).get('mode') != 'standby'
            or state.get('vision', {}).get('event_active')
            or state.get('gas', {}).get('state') == 'DANGER'):
        raise SystemExit('Active broadcast or danger reported; transition deferred')
    vision = http('http://192.168.100.1:5010/api/status')
    if vision.get('hazard_latched') or vision.get('risk') == 'DANGER' or vision.get('site_state') == 'DANGER':
        raise SystemExit('Vision danger reported; transition deferred')
    mode = json.loads((OLD_OUTPUT / 'final_ui/auracast_mode.json').read_text())
    if mode.get('mode') != 'building':
        raise SystemExit('Unexpected routing mode; do not silently change the demo configuration')
    if not (ROOT / 'START_DEMO.sh').is_file():
        raise SystemExit('Prepare the new launcher before stopping anything')
    for path in OLD_OUTPUT.rglob('*'):
        if path.is_symlink():
            raise SystemExit(f'Unexpected runtime symlink: {path}')
    report = {'started_at': datetime.now(ZoneInfo('Asia/Seoul')).isoformat(),
              'old_source': str(OLD_SOURCE), 'new_source': str(ROOT / 'source'),
              'old_output': str(OLD_OUTPUT), 'new_output': str(NEW_OUTPUT),
              'mode': mode, 'emergency_active': False,
              'captured_processes': [{k: row[k] for k in ('pid', 'args', 'start_ticks')} for row in records]}
    if not args.execute:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    (ROOT / 'evidence/transition_before_stop.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    reply = http('http://127.0.0.1:15000/api/stop', post=True)
    if reply.get('ok') is not True:
        raise SystemExit(f'Controller stop was not acknowledged: {reply}')
    # Graceful UI shutdown publishes STOPPED and releases the heartbeat/BLE services.
    if same_running(ui):
        os.kill(ui['pid'], signal.SIGINT)
        if not wait_stopped(ui, 8):
            os.kill(ui['pid'], signal.SIGTERM)
            if not wait_stopped(ui, 5):
                raise SystemExit('Old UI did not stop; do not start a second owner')
    # Only exact captured application identities can receive a cleanup signal.
    for record in records:
        if same_running(record):
            os.kill(record['pid'], signal.SIGTERM)
            if not wait_stopped(record, 5):
                raise SystemExit(f'Old application child still running: {record["pid"]}')
    active = [row['pid'] for row in records if same_running(row)]
    if active:
        raise SystemExit(f'Old application remains: {active}')
    staging = ROOT / '.runtime_transition_copy'
    if staging.exists():
        raise SystemExit('Unexpected prior staging data; inspect before proceeding')
    shutil.copytree(OLD_OUTPUT, staging, copy_function=shutil.copy2)
    remapped = []
    skipped_runtime_tokens = []
    for path in staging.rglob('*'):
        if not path.is_file():
            continue
        if path.suffix in ('.pid', '.lock') or path.name.endswith('.lock'):
            skipped_runtime_tokens.append(str(path.relative_to(staging)))
            path.unlink()  # Copied process tokens only; original remains untouched.
            continue
        if path.suffix not in ('.json', '.jsonl', '.csv'):
            continue
        original = path.read_text(encoding='utf-8')
        updated = original.replace(str(OLD_OUTPUT), str(NEW_OUTPUT)).replace(str(OLD_SOURCE), str(ROOT / 'source'))
        if updated != original:
            path.write_text(updated, encoding='utf-8')
            remapped.append({'path': str(path.relative_to(staging)),
                             'before_sha256': hashlib.sha256(original.encode()).hexdigest(),
                             'after_sha256': hashlib.sha256(updated.encode()).hexdigest()})
    staging.rename(NEW_OUTPUT)
    report.update(completed_at=datetime.now(ZoneInfo('Asia/Seoul')).isoformat(),
                  stopped_original_pids=[row['pid'] for row in records],
                  remapped_text_files=remapped, omitted_copied_process_tokens=skipped_runtime_tokens,
                  copied_files=sum(path.is_file() for path in NEW_OUTPUT.rglob('*')),
                  old_source_modified=False, nrf_configuration_commands=0)
    (ROOT / 'evidence/runtime_transition.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
