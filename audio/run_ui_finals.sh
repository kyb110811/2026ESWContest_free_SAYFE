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
# FINALS: separate state directory so ~/output (production status/mode/history files) is never overwritten.
export SAYFE_OUTPUT_ROOT="${SAYFE_FINALS_OUTPUT_ROOT:-$DEV_ROOT/output_finals_20261106}"
if [[ "$SAYFE_OUTPUT_ROOT" == "$DEV_ROOT/output" ]]; then
    echo "FINALS launcher must not use the production output directory." >&2; exit 78
fi
if [[ "${SAYFE_FINALS_CONFIRM:-}" != "YES" ]]; then
    echo "Set SAYFE_FINALS_CONFIRM=YES after reading docs/FINALS_UI_RUN_AND_VERIFY.md (this starts the real UI/Fast Path stack)." >&2
    exit 78
fi
# The development copy has no models / whisper-server / CTranslate2 / Piper of its own.
# start_sayfe.env supplies read-only defaults that point at the production tree (a value that is
# already exported wins).  Without this the dependency check below always stops with exit 69.
# It is sourced only AFTER the two safety gates above, so its hardware default cannot bypass them.
# shellcheck source=/dev/null
source "$PROJECT/start_sayfe.env"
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
# The finals CONTROL monitor reads Vision; Voice never owns this BLE link.
export SAYFE_CONTROL_STATUS_SOURCE=vision_heartbeat
export SAYFE_CONTROL_BLE_ENABLED=0
export SAYFE_VISION_HEARTBEAT_ENABLED="${SAYFE_VISION_HEARTBEAT_ENABLED:-1}"
export SAYFE_VISION_HEARTBEAT_BIND="${SAYFE_VISION_HEARTBEAT_BIND:-192.168.100.2}"   # Vision Jetson 192.168.100.1 -> here
export SAYFE_VISION_HEARTBEAT_PEER="${SAYFE_VISION_HEARTBEAT_PEER:-192.168.100.1}"
export SAYFE_VISION_HEARTBEAT_PORT="${SAYFE_VISION_HEARTBEAT_PORT:-8766}"
export SAYFE_VISION_RISK_FASTPATH="${SAYFE_VISION_RISK_FASTPATH:-1}"
export SAYFE_VISION_HEARTBEAT_TIMEOUT_SEC="${SAYFE_VISION_HEARTBEAT_TIMEOUT_SEC:-3.5}"
# Vision HTTP read path of the UI (GET /api/status + camera relay): off by default exactly as before
# (start_sayfe.env also defaults it to 0); export SAYFE_VISION_HTTP_ENABLED=1 to switch the read-only view on.
# Vision danger events reach the Fast Path through the GPU Worker bridges, not through this UI flag.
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

# The Voice Jetson never resets or controls the excavator (that is the Vision Jetson's own, separate
# safety function).  The finals launcher therefore never supplies a RESET PIN: whatever is exported in the
# calling shell is cleared, so POST /api/vision/admin/reset (an old, unused UI route) always answers 503
# "PIN not configured" and cannot reach Vision.  No PIN is required to start.
export SAYFE_VISION_RESET_PIN=""

# Pin the nRF shell to its unique by-id path (the mode API otherwise falls back to /dev/ttyACM0,
# which can change after a USB re-enumeration).  Only exported; nothing is opened here.
if [[ -z "${SAYFE_NRF_SERIAL_PORT:-}" && -e "${SAYFE_NRF_SERIAL_BYID:-}" ]]; then
    export SAYFE_NRF_SERIAL_PORT="$SAYFE_NRF_SERIAL_BYID"
fi

# Dry run: report what would start, touch nothing (no directory, no process, no device).
if [[ "${SAYFE_FINALS_DRYRUN:-0}" == "1" ]]; then
    echo "DRYRUN OK: dependencies present, port $SAYFE_UI_PORT free. Nothing was started."
    echo "  output root : $SAYFE_OUTPUT_ROOT  (mode file: $SAYFE_OUTPUT_ROOT/final_ui/auracast_mode.json)"
    echo "  vision hb   : bind=$SAYFE_VISION_HEARTBEAT_BIND:$SAYFE_VISION_HEARTBEAT_PORT peer=$SAYFE_VISION_HEARTBEAT_PEER enabled=$SAYFE_VISION_HEARTBEAT_ENABLED"
    echo "  vision risk fast path: $SAYFE_VISION_RISK_FASTPATH (starts DISARMED; needs a SAFE baseline first)"
    echo "  vision http : enabled=$SAYFE_VISION_HTTP_ENABLED $SAYFE_VISION_HTTP_HOST:$SAYFE_VISION_HTTP_PORT  RESET disabled (no PIN, Voice never resets Vision)"
    echo "  nRF shell   : ${SAYFE_NRF_SERIAL_PORT:-/dev/ttyACM0 (fallback)}"
    echo "  ui          : $PROJECT/src/ui/safety_web_final.py (nRF is NOT reconfigured; building mode is a separate step)"
    exit 0
fi
mkdir -p "$SAYFE_OUTPUT_ROOT" "$SAYFE_CACHE_ROOT"
# NOTE: scripts/setup_auracast_zh_vi.py is deliberately NOT run here: it resets the nRF to the
# three-channel names and persists mode=three_channel.  The building mode is applied separately
# (POST /api/auracast/mode {"mode":"building"}) only after explicit approval.
TOKENIZERS_PARALLELISM=false exec "$PROJECT/venv_gpu/bin/python3" "$PROJECT/src/ui/safety_web_final.py"
