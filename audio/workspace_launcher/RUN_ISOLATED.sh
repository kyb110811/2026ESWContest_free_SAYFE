#!/usr/bin/env bash
set -euo pipefail

DEV_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
EXPECTED=/home/user/SAYFE_WATCHDOG_RECOVERY_DEV_20261106
if [[ "$DEV_ROOT" != "$EXPECTED" ]]; then
    echo 'STOP: unexpected development root.' >&2
    exit 70
fi
for name in source scratch evidence dependencies; do
    if [[ ! -d "$DEV_ROOT/$name" || -L "$DEV_ROOT/$name" ]]; then
        echo "STOP: invalid development mount: $name" >&2
        exit 70
    fi
done
if [[ $# -eq 0 ]]; then
    echo 'Usage: bash RUN_ISOLATED.sh COMMAND [ARGS...]' >&2
    exit 64
fi
for tool in /usr/bin/bwrap /usr/bin/timeout /usr/bin/nice /usr/bin/ionice; do
    if [[ ! -x "$tool" ]]; then
        echo "STOP: missing isolation tool: $tool" >&2
        exit 69
    fi
done
ulimit -t 90
# SpiderMonkey (GJS) reserves several GiB of virtual address space even for
# small tests; this is an address-space limit, not a physical RAM allocation.
ulimit -v 8388608
ulimit -c 0
args=(
    --unshare-all --new-session --die-with-parent --cap-drop ALL --clearenv
    --ro-bind /usr /usr
    --symlink usr/bin /bin --symlink usr/sbin /sbin --symlink usr/lib /lib
    --dir /etc --dir /run --dir /home --dir /work
    --ro-bind "$DEV_ROOT/source" /work/source
    --ro-bind "$DEV_ROOT/evidence" /work/evidence
    --ro-bind "$DEV_ROOT/dependencies" /work/dependencies
    --bind "$DEV_ROOT/scratch" /work/scratch
    --tmpfs /tmp --proc /proc --dev /dev
    --setenv PATH /usr/bin:/bin
    --setenv TMPDIR /tmp --setenv LANG C.UTF-8
    --setenv PYTHONDONTWRITEBYTECODE 1 --setenv PYTHONPATH /work/source:/work/dependencies/python
    --setenv LD_LIBRARY_PATH /usr/lib/aarch64-linux-gnu/openblas-pthread
    --setenv OPENBLAS_NUM_THREADS 1 --setenv OMP_NUM_THREADS 1
    --setenv SAYFE_PROJECT_ROOT /work/source
    --setenv SAYFE_OUTPUT_ROOT /work/scratch/output
    --setenv SAYFE_CACHE_ROOT /work/scratch/cache
    --setenv XDG_CACHE_HOME /work/scratch/cache/xdg
    --setenv HF_HOME /work/scratch/cache/huggingface
    --setenv TORCH_HOME /work/scratch/cache/torch
    --setenv HF_HUB_OFFLINE 1 --setenv TRANSFORMERS_OFFLINE 1
    --setenv SAYFE_DEV_ENABLE_HARDWARE 0 --setenv SAYFE_ISOLATED_DEV 1
    --setenv SAYFE_GAS_ENABLED 0 --setenv SAYFE_VISION_HEARTBEAT_ENABLED 0
    --setenv SAYFE_VISION_HTTP_ENABLED 0 --setenv SAYFE_VISION_RISK_FASTPATH 0
    --setenv SAYFE_AUDIO_EVENT_FASTPATH 0 --setenv SAYFE_VISION_DANGER_EVENT_FASTPATH 0
    --setenv SAYFE_UI_PORT 15101
    --chdir /work/scratch
)
if [[ -e /etc/ld.so.cache ]]; then args+=(--ro-bind /etc/ld.so.cache /etc/ld.so.cache); fi
if [[ -d /lib64 ]]; then args+=(--ro-bind /lib64 /lib64); fi
exec /usr/bin/nice -n 19 /usr/bin/ionice -c 3 \
    /usr/bin/timeout --signal=TERM --kill-after=5s 120s \
    /usr/bin/bwrap "${args[@]}" -- "$@"
