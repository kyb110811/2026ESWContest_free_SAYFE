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
export CONSTRUCTION_SAFETY_WHISPER_PORT="${CONSTRUCTION_SAFETY_WHISPER_PORT:-18080}"

echo "========================================================"
echo " Construction Safety 3-Language Auracast Demo"
echo "========================================================"
echo
echo "[1/2] Setting up nRF5340 Auracast ZH / VI..."
python3 scripts/setup_auracast_zh_vi.py

echo
echo "[2/2] Starting realtime KO / ZH / VI voice pipeline..."
echo
echo "KO : BTD 700"
echo "ZH : nRF5340 BIG 0"
echo "VI : nRF5340 BIG 1"
echo
echo "Speak Korean after READY appears."
echo "Ctrl+C to stop."
echo "========================================================"
echo

TOKENIZERS_PARALLELISM=false \
CONSTRUCTION_SAFETY_NLLB_MODEL="${CONSTRUCTION_SAFETY_NLLB_MODEL:-$PWD/models/nllb_600m_ct2_int8}" \
CONSTRUCTION_SAFETY_TRANSLATION_DEVICE=cuda \
PYTHONPATH=. \
/usr/bin/python3 scripts/realtime_mic_controller.py
