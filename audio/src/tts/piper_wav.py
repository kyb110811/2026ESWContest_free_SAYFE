"""Independent Piper WAV synthesis. No audio routing, worker or model downloads."""
import json
import os
from pathlib import Path
import subprocess
import time
import wave

from src.translation.language_support import get_language_capabilities, invalid_language_status

ROOT = Path(__file__).resolve().parents[2]
PIPER_DIR = ROOT / 'piper_linux/piper'
PIPER = PIPER_DIR / 'piper'
VOICE_MODELS = {
    'zh': ROOT / 'piper_models/zh_CN-huayan-medium.onnx',
    'vi': ROOT / 'piper_models/vi_VN-vais1000-medium.onnx',
    'ru': ROOT / 'models/piper_ru/ru_RU-dmitri-medium.onnx',
    # Thai dispatch uses a separate Python runtime.
    'th': ROOT / 'models/piper_th/th_TH-tsync2-medium.onnx',
}


def synthesize_wav(language, text, output_wav, *, timeout=90):
    """Return structured status; a generated file never authorizes broadcast.

    Same --model/--config/--output_file CLI convention and bundled libraries as
    the working ZH/VI wrapper. Preserve each voice's native WAV sample rate.
    """
    invalid = invalid_language_status([language], supported=tuple(VOICE_MODELS))
    if invalid:
        return invalid
    if language == 'th':
        from src.tts.piper_th_wav import synthesize_wav as synthesize_thai
        return synthesize_thai(text, output_wav, timeout=timeout)
    result = {"language": language, "ok": False, "broadcast_supported": False,
              "verified_translation_used": False, "all_safe": False}
    if not get_language_capabilities(language)['tts_supported']:
        return {**result, "status": "unsupported_tts"}
    if not isinstance(text, str) or not text.strip():
        return {**result, "status": "invalid_text"}
    model = VOICE_MODELS[language]
    config = Path(str(model) + '.json')
    output_wav = Path(output_wav)
    if output_wav.exists():
        return {**result, "status": "output_exists"}
    if not model.is_file() or not config.is_file():
        return {**result, "status": "model_unavailable"}
    env = os.environ.copy()
    env['LD_LIBRARY_PATH'] = str(PIPER_DIR) + ':' + env.get('LD_LIBRARY_PATH', '')
    started = time.perf_counter()
    try:
        expected_rate = json.loads(config.read_text())['audio']['sample_rate']
        output_wav.parent.mkdir(parents=True, exist_ok=True)
        completed = subprocess.run(
            [str(PIPER), '--model', str(model), '--config', str(config),
             '--output_file', str(output_wav)],
            input=text + '\n', text=True, stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE, env=env, timeout=timeout,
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
