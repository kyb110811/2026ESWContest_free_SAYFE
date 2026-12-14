#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
if [[ "${SAYFE_DEV_ENABLE_HARDWARE:-0}" != "1" ]]; then
    echo "Development broadcast/hardware execution is disabled." >&2
    exit 78
fi
export SAYFE_PROJECT_ROOT="$PWD"
export SAYFE_OUTPUT_ROOT="$PWD/../output"
export SAYFE_CACHE_ROOT="$PWD/../cache"
export HF_HOME="$SAYFE_CACHE_ROOT/huggingface"
export XDG_CACHE_HOME="$SAYFE_CACHE_ROOT/xdg"
export TORCH_HOME="$SAYFE_CACHE_ROOT/torch"
export CONSTRUCTION_SAFETY_WHISPER_PORT="${CONSTRUCTION_SAFETY_WHISPER_PORT:-18080}"
export SAYFE_UI_PORT="${SAYFE_UI_PORT:-15001}"
if [[ ! -x ./venv_gpu/bin/python3 ]]; then
    echo "Development virtual environment is missing." >&2
    exit 69
fi

export CTRANSLATE2_ROOT="$PWD/third_party/CTranslate2/install_jp6_cuda126"
export LD_LIBRARY_PATH="$CTRANSLATE2_ROOT/lib:/usr/local/cuda-12.6/lib64:${LD_LIBRARY_PATH:-}"

# Finals-safe nRF5340 routing.  Keep RU/TH support installed, but pin the
# default broadcast path to the proven ZH/VI stereo assignment.
export SAYFE_FOREIGN_A=zh
export SAYFE_FOREIGN_B=vi


echo "========================================================"
echo " SAY:FE UI Integrated Demo"
echo "========================================================"

web_pid="$(lsof -nP -t -iTCP:${SAYFE_UI_PORT} -sTCP:LISTEN 2>/dev/null | head -n 1 || true)"
if [ -n "$web_pid" ]; then
    web_command="$(ps -p "$web_pid" -o args= 2>/dev/null || true)"
    echo "SAY:FE Web UI is already running on port ${SAYFE_UI_PORT} (PID $web_pid)."
    echo "Command: ${web_command:-unknown}"
    exit 0
fi

echo
echo "[1/2] Setting up nRF5340 Auracast ZH / VI..."
./venv_gpu/bin/python3 scripts/setup_auracast_zh_vi.py

echo
echo "[2/2] Starting SAY:FE Web UI..."
echo "Open http://127.0.0.1:${SAYFE_UI_PORT} in this machine's browser."
echo

TOKENIZERS_PARALLELISM=false \
CONSTRUCTION_SAFETY_NLLB_TOKENIZER="${CONSTRUCTION_SAFETY_NLLB_TOKENIZER:-$PWD/models/nllb_tokenizer}" \
CONSTRUCTION_SAFETY_WHISPER_SERVER="${CONSTRUCTION_SAFETY_WHISPER_SERVER:-$PWD/third_party/whisper.cpp/build_jp6_cuda126/bin/whisper-server}" \
CONSTRUCTION_SAFETY_WHISPER_MODEL="${CONSTRUCTION_SAFETY_WHISPER_MODEL:-$PWD/models/ggml-small.bin}" \
CONSTRUCTION_SAFETY_NLLB_MODEL="${CONSTRUCTION_SAFETY_NLLB_MODEL:-$PWD/models/nllb_600m_ct2_int8}" \
CONSTRUCTION_SAFETY_TRANSLATION_DEVICE=cuda \
PYTHONPATH=. \
exec ./venv_gpu/bin/python3 src/ui/safety_web.py
