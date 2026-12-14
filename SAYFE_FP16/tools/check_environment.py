import argparse
import hashlib
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
EXPECTED_VENV = Path(os.environ.get('SAYFE_VENV', str(Path.home() / 'venvs/sayfe_vision'))).resolve()
os.environ['YOLO_AUTOINSTALL'] = 'false'
os.environ['YOLO_OFFLINE'] = 'true'
os.environ['YOLO_CONFIG_DIR'] = str(ROOT/'environment'/'ultralytics')


def command(args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=5)
        return {'returncode': result.returncode, 'stdout': result.stdout.strip(), 'stderr': result.stderr.strip()}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'error': str(exc)}


def source_version():
    manifest = {}
    for path in sorted(ROOT.rglob('*')):
        relative = path.relative_to(ROOT)
        if path.is_file() and not set(relative.parts).intersection({'runs', '.locks', '__pycache__', '.git', 'environment'}) and path.suffix in {'.py', '.json', '.sh', '.md', '.html', '.css', '.js', '.mjs'}:
            manifest[str(relative)] = hashlib.sha256(path.read_bytes()).hexdigest()
    digest = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()
    return {'sha256': digest, 'files': manifest}


def inventory(check_gpu=True):
    (ROOT/'environment'/'ultralytics').mkdir(parents=True, exist_ok=True)
    modules = {}
    for name in ['numpy', 'cv2', 'torch', 'torchvision', 'tensorrt', 'ultralytics', 'flask', 'psutil']:
        try:
            module = importlib.import_module(name)
            version = getattr(module, '__version__', None) if name != 'flask' else importlib.metadata.version('Flask')
            modules[name] = {'version': version, 'file': getattr(module, '__file__', None)}
        except Exception as exc:
            modules[name] = {'error': str(exc)}
    import torch
    gpu_ok = torch.cuda.is_available() if check_gpu else None
    result = {
        'python': sys.version, 'executable': sys.executable, 'prefix': sys.prefix,
        'expected_venv': str(EXPECTED_VENV), 'correct_venv': Path(sys.prefix) == EXPECTED_VENV,
        'user_site_disabled': bool(sys.flags.no_user_site), 'platform': platform.platform(),
        'machine': platform.machine(), 'modules': modules, 'cuda_build': torch.version.cuda,
        'cuda_available': gpu_ok,
        'gpu': torch.cuda.get_device_name(0) if gpu_ok else None,
        'system_files': {}, 'power_mode': command(['nvpmodel', '-q']),
        'clocks': command(['jetson_clocks', '--show']),
        'system_packages': command(['dpkg-query', '-W', '-f=${Package} ${Version}\n',
            'nvidia-jetpack', 'nvidia-l4t-core', 'libnvinfer10', 'python3-libnvinfer',
            'nvidia-container-toolkit', 'v4l-utils', 'libopencv*']),
        'packages': sorted([{'name': d.metadata.get('Name'), 'version': d.version, 'location': str(d.locate_file(''))}
                           for d in importlib.metadata.distributions()], key=lambda d: (d['name'] or '').lower()),
    }
    for filename in ['/etc/os-release', '/etc/nv_tegra_release', '/usr/local/cuda/version.json', str(EXPECTED_VENV/'pyvenv.cfg')]:
        path = Path(filename)
        result['system_files'][filename] = path.read_text() if path.is_file() else None
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    data = inventory()
    data['code'] = source_version()
    data['devices'] = command(['v4l2-ctl', '--list-devices'])
    data['listeners'] = command(['ss', '-ltn'])
    if args.output:
        target = args.output.resolve()
        if not target.is_relative_to(ROOT):
            parser.error('저장 경로는 신규 SAYFE_final 내부여야 합니다')
        target.mkdir(parents=True, exist_ok=True)
        (target/'environment.json').write_text(json.dumps(data, ensure_ascii=False, indent=2)+'\n')
        (target/'packages-observed.txt').write_text('# 관측 목록. 설치용 requirements가 아닙니다.\n' +
            '\n'.join(f"{p['name']}=={p['version']} # {p['location']}" for p in data['packages'])+'\n')
        print(f'환경 기록: {target}')
    else:
        brief = {k: v for k, v in data.items() if k not in {'packages', 'code', 'system_files'}}
        print(json.dumps(brief, ensure_ascii=False, indent=2))
    failures = [name for name, info in data['modules'].items() if 'error' in info]
    return 0 if data['correct_venv'] and data['user_site_disabled'] and data['cuda_available'] and not failures else 1


if __name__ == '__main__':
    sys.exit(main())
