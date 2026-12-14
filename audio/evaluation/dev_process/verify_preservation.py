"""Read-only original-tree comparison; write evidence only in this dev root."""
import difflib
import hashlib
import json
import os
from pathlib import Path
import stat
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
ORIGINAL = Path('/home/user/SAYFE_ZONE_ROUTING_DEV_20261105')


def snapshot(root):
    entries = {}

    def visit(folder):
        for entry in sorted(os.scandir(folder), key=lambda item: item.name):
            path = Path(entry.path)
            info = entry.stat(follow_symlinks=False)
            record = {'mode': oct(stat.S_IMODE(info.st_mode)), 'mtime_ns': info.st_mtime_ns}
            if stat.S_ISLNK(info.st_mode):
                record.update(type='symlink', target=os.readlink(path))
            elif stat.S_ISDIR(info.st_mode):
                record['type'] = 'directory'
                visit(path)
            elif stat.S_ISREG(info.st_mode):
                digest = hashlib.sha256()
                with path.open('rb') as handle:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b''):
                        digest.update(chunk)
                record.update(type='file', size=info.st_size, sha256=digest.hexdigest())
            else:
                record['type'] = 'other'
            entries[str(path.relative_to(root))] = record

    visit(root)
    return entries


def differences(before, after):
    return [{'path': key, 'before': before.get(key), 'after': after.get(key)}
            for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)]


def main():
    baseline = json.loads((ROOT / 'evidence/source_baseline_manifest.json').read_text())
    if baseline['source'] != str(ORIGINAL):
        raise SystemExit('Unexpected original path')
    original = snapshot(ORIGINAL)
    copied = snapshot(ROOT / 'source')
    original_changes = differences(baseline['entries'], original)
    copy_changes = differences(baseline['entries'], copied)
    content_changes = [row for row in copy_changes
                       if (row['after'] or row['before']).get('type') != 'directory'
                       and {k: v for k, v in (row['before'] or {}).items() if k != 'mtime_ns'}
                       != {k: v for k, v in (row['after'] or {}).items() if k != 'mtime_ns'}]
    report = {
        'checked_at': datetime.now(ZoneInfo('Asia/Seoul')).isoformat(),
        'original': str(ORIGINAL), 'baseline_recorded_at': baseline['recorded_at'],
        'original_entry_count': len(original),
        'original_differences': original_changes,
        'original_unchanged': not original_changes,
        'development_content_changes': [row['path'] for row in content_changes],
        'development_tree_differences': copy_changes,
    }
    (ROOT / 'evidence/final_preservation.json').write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    patches = []
    for row in content_changes:
        relative = row['path']
        before, after = ORIGINAL / relative, ROOT / 'source' / relative
        if after.is_symlink() or before.is_symlink():
            continue
        try:
            old = before.read_text().splitlines(keepends=True) if before.is_file() else []
            new = after.read_text().splitlines(keepends=True) if after.is_file() else []
        except UnicodeDecodeError:
            continue
        patches.extend(difflib.unified_diff(old, new, fromfile=f'original/{relative}',
                                            tofile=f'development/{relative}'))
    (ROOT / 'evidence/development_changes.diff').write_text(''.join(patches))
    print(json.dumps({key: report[key] for key in (
        'checked_at', 'original_entry_count', 'original_unchanged',
        'original_differences', 'development_content_changes')}, ensure_ascii=False, indent=2))
    return 0 if not original_changes else 1


if __name__ == '__main__':
    raise SystemExit(main())
