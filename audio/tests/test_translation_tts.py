from pathlib import Path
import subprocess

from src.translation.nllb_engine import translate_dual_batch


PIPER_BIN = "/home/user/project/piper_linux/piper/piper"

ZH_MODEL = "/home/user/project/piper_models/zh_CN-huayan-medium.onnx"
ZH_CONFIG = "/home/user/project/piper_models/zh_CN-huayan-medium.onnx.json"

VI_MODEL = "/home/user/project/piper_models/vi_VN-vais1000-medium.onnx"
VI_CONFIG = "/home/user/project/piper_models/vi_VN-vais1000-medium.onnx.json"


def tts(text, model, config, output):
    subprocess.run(
        [
            PIPER_BIN,
            "--model", model,
            "--config", config,
            "--output_file", output,
        ],
        input=text,
        text=True,
        check=True,
    )


korean = "작업자는 중장비 위험구역에서 즉시 벗어나십시오."

print("===== 1. NLLB 번역 =====")
result = translate_dual_batch(korean)

print("Korean     :", result["source"])
print("Chinese    :", result["zh"])
print("Vietnamese :", result["vi"])
print("Translation time:", f"{result['translation_time']:.3f} sec")

Path("output").mkdir(exist_ok=True)

print("\n===== 2. Chinese TTS =====")
tts(
    result["zh"],
    ZH_MODEL,
    ZH_CONFIG,
    "output/zh_output.wav",
)

print("Chinese WAV OK")

print("\n===== 3. Vietnamese TTS =====")
tts(
    result["vi"],
    VI_MODEL,
    VI_CONFIG,
    "output/vi_output.wav",
)

print("Vietnamese WAV OK")

print("\n===== DONE =====")
print("output/zh_output.wav")
print("output/vi_output.wav")
