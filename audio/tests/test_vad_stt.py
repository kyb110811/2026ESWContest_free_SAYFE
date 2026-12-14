from src.stt.vad_engine import record_one_utterance
from src.stt.whisper_engine import (
    start_whisper_server,
    transcribe_audio,
    stop_whisper_server,
)

try:
    start_whisper_server()

    print("\n===== VAD RECORDING =====")
    wav_path = record_one_utterance()

    print("\n===== WHISPER STT =====")
    text = transcribe_audio(wav_path)

    print("\n===== RESULT =====")
    print("WAV :", wav_path)
    print("STT :", text)

finally:
    stop_whisper_server()
