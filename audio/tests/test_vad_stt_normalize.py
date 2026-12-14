from pathlib import Path

from src.stt.vad_engine import record_one_utterance
from src.stt.whisper_engine import (
    start_whisper_server,
    transcribe_audio,
    stop_whisper_server,
)
from src.safety.normalizer import normalize_text


OUTPUT = Path("output/normalized_text.txt")
OUTPUT.parent.mkdir(exist_ok=True)


try:
    start_whisper_server()

    print("\n===== 1. VAD RECORDING =====")
    wav_path = record_one_utterance()

    print("\n===== 2. WHISPER STT =====")
    stt_text = transcribe_audio(wav_path)

    print("STT :", stt_text)

    print("\n===== 3. NORMALIZATION =====")
    normalized = normalize_text(stt_text)

    print("NORMALIZED :", normalized)

    OUTPUT.write_text(
        normalized,
        encoding="utf-8",
    )

    print("\nSaved:", OUTPUT)

finally:
    stop_whisper_server()
