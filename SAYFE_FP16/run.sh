#!/usr/bin/env bash
set -euo pipefail
SAYFE_ROOT="$(cd -- "$(dirname -- "$0")" && pwd)"
export PYTHONNOUSERSITE=1
export PYTHONDONTWRITEBYTECODE=1
export YOLO_AUTOINSTALL=false
export YOLO_OFFLINE=true
SAYFE_PYTHON="${SAYFE_VENV:-$HOME/venvs/sayfe_vision}/bin/python"
exec "$SAYFE_PYTHON" -s -B "$SAYFE_ROOT/main.py" "$@"
