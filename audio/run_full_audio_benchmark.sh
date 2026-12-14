#!/bin/bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"
if [[ "${SAYFE_DEV_ENABLE_MODEL_BENCHMARK:-0}" != "1" ]]; then
    echo "Development model benchmark execution is disabled." >&2
    exit 78
fi
export SAYFE_PROJECT_ROOT="$PWD"
export SAYFE_OUTPUT_ROOT="$PWD/../output"
export SAYFE_CACHE_ROOT="$PWD/../cache"
export HF_HOME="$SAYFE_CACHE_ROOT/huggingface"

export TOKENIZERS_PARALLELISM=false
export PYTHONPATH=.
export CONSTRUCTION_SAFETY_NLLB_MODEL="${CONSTRUCTION_SAFETY_NLLB_MODEL:-$PWD/models/nllb_600m_ct2_int8}"
export CONSTRUCTION_SAFETY_TRANSLATION_DEVICE=cuda

PY=./venv_gpu/bin/python3

echo
echo "============================================================"
echo "  CONSTRUCTION SAFETY - FULL AUDIO BENCHMARK"
echo "============================================================"

mkdir -p benchmark/full_run

echo
echo "[1/5] STT 50문장 평가"
$PY benchmark/stt/evaluate_stt_50.py \
    2>&1 | tee benchmark/full_run/01_stt.log

echo
echo "[2/5] 번역 50문장 Safety 평가"
$PY benchmark/translation/evaluate_translation_50.py \
    2>&1 | tee benchmark/full_run/02_translation.log

echo
echo "[3/5] 번역 Sequential / Batch / Parallel 평가"
$PY benchmark/execution_modes/benchmark_translation_modes.py \
    2>&1 | tee benchmark/full_run/03_translation_modes.log

echo
echo "[4/5] TTS Sequential / Parallel 평가"
$PY benchmark/tts/benchmark_tts_modes.py \
    2>&1 | tee benchmark/full_run/04_tts.log

echo
echo "[5/5] STT → Translation → TTS E2E 50문장 평가"
$PY benchmark/e2e/benchmark_e2e_50.py \
    2>&1 | tee benchmark/full_run/05_e2e.log

echo
echo "============================================================"
echo "  FULL AUDIO BENCHMARK COMPLETE"
echo "============================================================"

echo
echo "===== STT ====="
cat benchmark/stt/stt_metrics_summary.txt 2>/dev/null || true

echo
echo "===== TRANSLATION ====="
cat benchmark/translation/translation_metrics_summary.txt 2>/dev/null || true

echo
echo "===== TRANSLATION MODES ====="
cat benchmark/execution_modes/execution_modes_summary.txt 2>/dev/null || true

echo
echo "===== TTS ====="
cat benchmark/tts/tts_modes_summary.txt 2>/dev/null || true

echo
echo "===== E2E ====="
cat benchmark/e2e/e2e_summary.txt 2>/dev/null || true
