#!/usr/bin/env bash
set -euo pipefail

PROJECT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
DEV_ROOT="$(cd -- "$PROJECT/.." && pwd -P)"
cd "$PROJECT"

# Never configure a transmitter from this copy without an explicit opt-in.
if [[ "${SAYFE_DEV_ENABLE_HARDWARE:-0}" != "1" ]]; then
    echo "Development broadcast/hardware execution is disabled." >&2
    exit 78
fi

export SAYFE_PROJECT_ROOT="$PROJECT"
export SAYFE_OUTPUT_ROOT="$DEV_ROOT/output"
export SAYFE_CACHE_ROOT="$DEV_ROOT/cache"
export XDG_CACHE_HOME="$SAYFE_CACHE_ROOT/xdg"
export HF_HOME="$SAYFE_CACHE_ROOT/huggingface"
export TORCH_HOME="$SAYFE_CACHE_ROOT/torch"
export PYTHONPYCACHEPREFIX="$SAYFE_CACHE_ROOT/pycache"
export HF_HUB_OFFLINE=1
export TRANSFORMERS_OFFLINE=1
export PYTHONPATH="$PROJECT"

export CTRANSLATE2_ROOT="${SAYFE_CTRANSLATE2_ROOT:-$PROJECT/third_party/CTranslate2/install_jp6_cuda126}"
export LD_LIBRARY_PATH="$CTRANSLATE2_ROOT/lib:/usr/local/cuda-12.6/lib64:${LD_LIBRARY_PATH:-}"
export CONSTRUCTION_SAFETY_NLLB_TOKENIZER="${CONSTRUCTION_SAFETY_NLLB_TOKENIZER:-$PROJECT/models/nllb_tokenizer}"
export CONSTRUCTION_SAFETY_WHISPER_SERVER="${CONSTRUCTION_SAFETY_WHISPER_SERVER:-$PROJECT/third_party/whisper.cpp/build_jp6_cuda126/bin/whisper-server}"
export CONSTRUCTION_SAFETY_WHISPER_MODEL="${CONSTRUCTION_SAFETY_WHISPER_MODEL:-$PROJECT/models/ggml-small.bin}"
export CONSTRUCTION_SAFETY_NLLB_MODEL="${CONSTRUCTION_SAFETY_NLLB_MODEL:-$PROJECT/models/nllb_600m_ct2_int8}"
export CONSTRUCTION_SAFETY_TRANSLATION_DEVICE="${CONSTRUCTION_SAFETY_TRANSLATION_DEVICE:-cuda}"
export CONSTRUCTION_SAFETY_WHISPER_PORT="${CONSTRUCTION_SAFETY_WHISPER_PORT:-18080}"

export SAYFE_FOREIGN_A=zh
export SAYFE_FOREIGN_B=vi
export SAYFE_UI_PORT="${SAYFE_UI_PORT:-15000}"
export SAYFE_NODE_TIMEOUT_SEC="${SAYFE_NODE_TIMEOUT_SEC:-3.0}"
export SAYFE_GAS_ENABLED="${SAYFE_GAS_ENABLED:-1}"
export SAYFE_GAS_NAME="${SAYFE_GAS_NAME:-ESP32C3_MQ}"
export SAYFE_GAS_RX_TIMEOUT_SEC="${SAYFE_GAS_RX_TIMEOUT_SEC:-3.0}"
export SAYFE_VISION_HEARTBEAT_ENABLED="${SAYFE_VISION_HEARTBEAT_ENABLED:-1}"
export SAYFE_VISION_HEARTBEAT_BIND="${SAYFE_VISION_HEARTBEAT_BIND:-127.0.0.1}"
export SAYFE_VISION_HEARTBEAT_PORT="${SAYFE_VISION_HEARTBEAT_PORT:-18766}"
export SAYFE_VISION_HEARTBEAT_TIMEOUT_SEC="${SAYFE_VISION_HEARTBEAT_TIMEOUT_SEC:-3.5}"
export SAYFE_VISION_HTTP_ENABLED="${SAYFE_VISION_HTTP_ENABLED:-0}"

for required in \
    "$PROJECT/venv_gpu/bin/python3" \
    "$CONSTRUCTION_SAFETY_WHISPER_SERVER" \
    "$CONSTRUCTION_SAFETY_WHISPER_MODEL" \
    "$CONSTRUCTION_SAFETY_NLLB_MODEL/model.bin" \
    "$CONSTRUCTION_SAFETY_NLLB_TOKENIZER/tokenizer_config.json" \
    "$CTRANSLATE2_ROOT/lib/libctranslate2.so" \
    "${SAYFE_PIPER_DIR:-$PROJECT/piper_linux/piper}/piper"; do
    if [[ ! -f "$required" ]]; then
        echo "Development runtime dependency missing: $required" >&2
        exit 69
    fi
done

web_pid="$(lsof -nP -t -iTCP:"$SAYFE_UI_PORT" -sTCP:LISTEN 2>/dev/null | head -n 1 || true)"
if [[ -n "$web_pid" ]]; then
    echo "Development UI port $SAYFE_UI_PORT is occupied; start cancelled." >&2
    exit 1
fi

mkdir -p "$SAYFE_OUTPUT_ROOT" "$SAYFE_CACHE_ROOT"
"$PROJECT/venv_gpu/bin/python3" "$PROJECT/scripts/setup_auracast_zh_vi.py"
TOKENIZERS_PARALLELISM=false exec "$PROJECT/venv_gpu/bin/python3" "$PROJECT/src/ui/safety_web_final.py"
