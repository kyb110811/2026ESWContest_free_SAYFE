"""Direct existing Piper -> WAV only. No worker, UI, microphone or playback."""
import json
import os
from pathlib import Path
import resource
import subprocess
import time
import wave
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
PIPER_DIR = ROOT / 'piper_linux/piper'
VOICES = {
    'ru': ROOT / 'models/piper_ru/ru_RU-dmitri-medium.onnx',
    'th': ROOT / 'models/piper_th/th_TH-tsync2-medium.onnx',
    'zh': ROOT / 'piper_models/zh_CN-huayan-medium.onnx',
    'vi': ROOT / 'piper_models/vi_VN-vais1000-medium.onnx',
}
# All text is a synthesis fixture, never a Verified safety translation.
TEXTS = {
    'ru': ['Встреча начинается в три часа дня.', 'Пожалуйста, уберите оборудование сегодня.',
           'Пожалуйста, подождите немного у двери.', 'Остановите работу.', 'Наденьте защитную каску.'],
    'th': ['การประชุมเริ่มเวลา บ่ายสามโมง', 'วันนี้กรุณาจัดเก็บอุปกรณ์ให้เรียบร้อย',
           'กรุณารอสักครู่ที่หน้าประตู', 'หยุดทำงาน', 'สวมหมวกนิรภัย'],
    'zh': ['会议下午三点开始。'],
    'vi': ['Cuộc họp bắt đầu lúc ba giờ chiều.'],
}


def no_core_dump():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def main():
    out = ROOT / 'output/ru_th_tts_phase3/standalone'
    out.mkdir(exist_ok=True)
    env = os.environ.copy()
    env['LD_LIBRARY_PATH'] = str(PIPER_DIR) + ':' + env.get('LD_LIBRARY_PATH', '')
    results = []
    for lang, texts in TEXTS.items():
        model = VOICES[lang]
        config = Path(str(model) + '.json')
        for index, text in enumerate(texts, 1):
            wav = out / f'{lang}_{index}.wav'
            if wav.exists():
                raise FileExistsError(wav)
            row = {'language': lang, 'index': index, 'text': text,
                   'category': 'safety_audio_fixture_unverified' if index > 3 else 'general',
                   'model': str(model), 'wav': str(wav), 'native_quality_verified': False,
                   'verified_translation': False, 'broadcast_supported': False}
            started = time.perf_counter()
            try:
                completed = subprocess.run(
                    [str(PIPER_DIR / 'piper'), '--model', str(model), '--config', str(config),
                     '--output_file', str(wav)], input=text + '\n', text=True,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env,
                    timeout=90, preexec_fn=no_core_dump,
                )
                row.update(returncode=completed.returncode, stderr=completed.stderr)
            except (OSError, subprocess.TimeoutExpired) as exc:
                row.update(returncode=None, error=str(exc))
            row['wall_sec'] = time.perf_counter() - started
            row['wav_exists'] = wav.exists()
            row['file_size'] = wav.stat().st_size if wav.exists() else 0
            row['success'] = False
            if wav.exists():
                try:
                    with wave.open(str(wav), 'rb') as f:
                        rate, frames = f.getframerate(), f.getnframes()
                        channels, width = f.getnchannels(), f.getsampwidth()
                        samples = np.frombuffer(f.readframes(frames), dtype='<i2')
                    row.update(sample_rate=rate, duration_sec=frames / rate,
                               channels=channels, sample_width=width,
                               peak=int(np.max(np.abs(samples.astype(np.int32)))) if len(samples) else 0,
                               rms=float(np.sqrt(np.mean(samples.astype(float)**2))) if len(samples) else 0,
                               clipped_samples=int(np.count_nonzero(np.abs(samples.astype(np.int32)) >= 32767)))
                    expected_rate = json.loads(config.read_text())['audio']['sample_rate']
                    row['success'] = (row['returncode'] == 0 and rate == expected_rate and
                                      frames > 0 and channels == 1 and width == 2 and row['peak'] > 0)
                    row['rtf_including_startup'] = row['wall_sec'] / row['duration_sec'] if frames else None
                except (OSError, ValueError, wave.Error) as exc:
                    row['wav_error'] = str(exc)
            results.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            (out / 'results.json').write_text(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
