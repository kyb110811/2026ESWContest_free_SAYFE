"""Offline WAV-only compatibility probe. Never imports UI or audio routing."""
import argparse
import array
import json
import os
from pathlib import Path
import resource
import subprocess
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
TEXTS = ['การประชุมเริ่มเวลา บ่ายสามโมง', 'วันนี้กรุณาจัดเก็บอุปกรณ์ให้เรียบร้อย',
         'กรุณารอสักครู่ที่หน้าประตู', 'วันนี้อากาศดี', 'ขอบคุณมาก']


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    runtime = ROOT / 'third_party/piper_th_new'
    model = ROOT / 'models/piper_th/th_TH-tsync2-medium.onnx'
    env = os.environ.copy()
    for key in ('PYTHONPATH', 'PYTHONHOME', 'LD_LIBRARY_PATH', 'LD_PRELOAD'):
        env.pop(key, None)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    results = []
    for index, text in enumerate(TEXTS, 1):
        wav = args.output.resolve() / f'th_{index}.wav'
        command = [str(runtime / 'venv/bin/python'), '-I', '-B', '-m', 'piper',
                   '--model', str(model), '--output_file', str(wav)]
        row = dict(index=index, text=text, command=command, success=False,
                   broadcast_supported=False, verified_translation=False,
                   sample_rate=None, duration_sec=None, file_size=0)
        start = time.perf_counter()
        try:
            proc = subprocess.run(command, input=text + '\n', text=True,
                                  capture_output=True, env=env, cwd=runtime, timeout=120)
            row.update(returncode=proc.returncode, stderr=proc.stderr, stdout=proc.stdout)
            row['wall_sec'] = time.perf_counter() - start
            row['file_size'] = wav.stat().st_size if wav.exists() else 0
            if proc.returncode == 0:
                with wave.open(str(wav)) as stream:
                    rate, frames = stream.getframerate(), stream.getnframes()
                    channels, width = stream.getnchannels(), stream.getsampwidth()
                    samples = array.array('h', stream.readframes(frames))
                row.update(sample_rate=rate, duration_sec=frames / rate,
                           peak=max(map(abs, samples), default=0))
                row['success'] = (rate == 22050 and frames > 0 and channels == 1
                                  and width == 2 and row['peak'] > 0)
        except (OSError, ValueError, wave.Error, subprocess.TimeoutExpired) as exc:
            row.update(error=str(exc), wall_sec=time.perf_counter() - start)
        results.append(row)
        (args.output / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2))
        print(json.dumps(row, ensure_ascii=False), flush=True)
    return 0 if all(row['success'] for row in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
