from pathlib import Path
import subprocess
from src.runtime_paths import OUTPUT_ROOT, PROJECT_ROOT, require_hardware_enabled

from src.translation.nllb_engine import translate_triple_safe


require_hardware_enabled()
INPUT_FILE = OUTPUT_ROOT / "normalized_text.txt"
OUTPUT_DIR = OUTPUT_ROOT
OUTPUT_DIR.mkdir(exist_ok=True)

PIPER_BIN = str(PROJECT_ROOT / "piper_linux" / "piper" / "piper")

EN_MODEL = str(PROJECT_ROOT / "piper_models" / "en_US-lessac-medium.onnx")
EN_CONFIG = str(PROJECT_ROOT / "piper_models" / "en_US-lessac-medium.onnx.json")

ZH_MODEL = str(PROJECT_ROOT / "piper_models" / "zh_CN-huayan-medium.onnx")
ZH_CONFIG = str(PROJECT_ROOT / "piper_models" / "zh_CN-huayan-medium.onnx.json")

VI_MODEL = str(PROJECT_ROOT / "piper_models" / "vi_VN-vais1000-medium.onnx")
VI_CONFIG = str(PROJECT_ROOT / "piper_models" / "vi_VN-vais1000-medium.onnx.json")


def run_tts(text, model, config, output):
    subprocess.run(
        [
            PIPER_BIN,
            "--model", model,
            "--config", config,
            "--output_file", str(output),
        ],
        input=text,
        text=True,
        check=True,
    )


text = INPUT_FILE.read_text(encoding="utf-8").strip()

print("===== NORMALIZED KOREAN =====")
print(text)

print("\n===== NLLB SAFE TRIPLE BATCH =====")
result = translate_triple_safe(text)

print("English    :", result["en"])
print("Chinese    :", result["zh"])
print("Vietnamese :", result["vi"])
print("Translation:", f"{result['translation_time']:.3f} sec")

print("\n===== TTS =====")

run_tts(
    result["en"],
    EN_MODEL,
    EN_CONFIG,
    OUTPUT_DIR / "safe_en.wav",
)

run_tts(
    result["zh"],
    ZH_MODEL,
    ZH_CONFIG,
    OUTPUT_DIR / "safe_zh.wav",
)

run_tts(
    result["vi"],
    VI_MODEL,
    VI_CONFIG,
    OUTPUT_DIR / "safe_vi.wav",
)

print("English WAV    : output/safe_en.wav")
print("Chinese WAV    : output/safe_zh.wav")
print("Vietnamese WAV : output/safe_vi.wav")
print("\nSAFE PATH STEP 2: SUCCESS")
