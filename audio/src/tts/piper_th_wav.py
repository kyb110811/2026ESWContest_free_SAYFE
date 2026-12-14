"""Thai-only isolated CPU runtime; WAV files only, no broadcast integration."""
import json
import os
from pathlib import Path
import subprocess
import time
import wave

from src.translation.language_support import get_language_capabilities

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'third_party/piper_th_new'
PYTHON = RUNTIME / 'venv/bin/python'
MODEL = ROOT / 'models/piper_th/th_TH-tsync2-medium.onnx'


def synthesize_wav(text, output_wav, *, timeout=90):
    """Generate a native WAV in a separate Python process using CPU inference."""
    language = 'th'
    result = {"language": language, "ok": False, "broadcast_supported": False,
              "verified_translation_used": False, "all_safe": False}
    if not get_language_capabilities(language)['tts_supported']:
        return {**result, "status": "unsupported_tts"}
    if not isinstance(text, str) or not text.strip():
        return {**result, "status": "invalid_text"}
    model = MODEL
    config = Path(str(model) + '.json')
    output_wav = Path(output_wav)
    if output_wav.exists():
        return {**result, "status": "output_exists"}
    if not model.is_file() or not config.is_file():
        return {**result, "status": "model_unavailable"}
    env = os.environ.copy()
    for key in ('PYTHONPATH', 'PYTHONHOME', 'LD_LIBRARY_PATH', 'LD_PRELOAD'):
        env.pop(key, None)
    started = time.perf_counter()
    try:
        expected_rate = json.loads(config.read_text())['audio']['sample_rate']
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(
            [str(PYTHON), '-I', '-B', '-m', 'piper', '--model', str(model),
             '--output_file', str(output_wav)],
            input=text + '\n', text=True, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, env=env, cwd=RUNTIME, timeout=timeout,
        )
        result.update(wall_sec=time.perf_counter() - started, returncode=completed.returncode,
                      stderr=completed.stderr, output_wav=str(output_wav))
        if completed.returncode != 0:
            return {**result, "status": "tts_failed"}
        with wave.open(str(output_wav), 'rb') as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            channels, width = wav.getnchannels(), wav.getsampwidth()
        if rate != expected_rate or frames <= 0 or channels != 1 or width != 2:
            return {**result, "status": "invalid_wav"}
        return {**result, "ok": True, "status": "wav_ready", "sample_rate": rate,
                "duration_sec": frames / rate, "file_size": output_wav.stat().st_size}
    except (OSError, ValueError, KeyError, wave.Error, subprocess.TimeoutExpired) as exc:
        return {**result, "status": "tts_failed", "error": str(exc),
                "wall_sec": time.perf_counter() - started}
