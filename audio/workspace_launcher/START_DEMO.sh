#!/usr/bin/env bash
set -euo pipefail
DEMO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
source "$DEMO_ROOT/demo.env"
exec /usr/bin/python3 -B "$DEMO_ROOT/demo_runtime.py" start "$@"
