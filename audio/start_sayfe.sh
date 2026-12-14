#!/usr/bin/env bash
# SAYFE Audio Jetson one-command start.
#
#   ./start_sayfe.sh                 check the devices, start the UI (run_ui_final.sh), wait, report READY / NOT READY
#   ./start_sayfe.sh --check         read-only: report the current state, change nothing
#   ./start_sayfe.sh --yes           do not ask before the nRF5340 Auracast setup that run_ui_final.sh performs
#   ./start_sayfe.sh --auto-start-broadcast
#                                    ALSO press "방송 시작" (POST /api/start): loads the models, opens BTD700.
#                                    Off by default; it is a separate approval.
#   ./start_sayfe.sh --wait SEC      how long to wait for the devices to become ready (default 90, 600 with
#                                    --auto-start-broadcast)
#   ./start_sayfe.sh --optional gas,excavator
#                                    do not let these devices block READY (they are still reported)
#   ./start_sayfe.sh --force         start the UI although a pre-start device check failed
#
# What it never does: stop or restart a running SAYFE process, reset a watchdog / hazard latch /
# manual_reset_required, send anything to Vision or the ESP32s, or change Vision code.
# What it may do (only when needed): `nmcli con up SAYFE-LAN`.  Starting the UI runs
# run_ui_final.sh, which reconfigures the nRF5340 Auracast broadcasts (~13 s without CHINESE /
# VIETNAMESE): that is why it asks first.  If the UI is already running it only checks.

set -u -o pipefail

PROJECT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
cd "$PROJECT"

usage() { sed -n '2,23p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

MODE=start; ASSUME_YES=0; AUTO_START=0; FORCE=0; WAIT=""; OPTIONAL=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --check) MODE=check ;;
        --yes|-y) ASSUME_YES=1 ;;
        --auto-start-broadcast) AUTO_START=1 ;;
        --force) FORCE=1 ;;
        --wait) shift; WAIT="${1:-}" ;;
        --optional) shift; OPTIONAL="${1:-}" ;;
        -h|--help) usage; exit 0 ;;
        *) echo "알 수 없는 옵션: $1" >&2; usage >&2; exit 2 ;;
    esac
    shift
done
if [[ -n "$WAIT" && ! "$WAIT" =~ ^[0-9]+$ ]]; then echo "--wait 값은 정수(초)여야 합니다: $WAIT" >&2; exit 2; fi
[[ -z "$WAIT" ]] && { [[ $AUTO_START -eq 1 ]] && WAIT=600 || WAIT=90; }

# --- environment: defaults only, anything already exported wins
# shellcheck source=/dev/null
source "$PROJECT/start_sayfe.env"

PY="${SAYFE_START_PYTHON:-python3}"
PREFLIGHT="$PROJECT/scripts/sayfe_preflight.py"
RUN_UI="${SAYFE_RUN_UI_SCRIPT:-$PROJECT/run_ui_final.sh}"
NMCLI="${SAYFE_NMCLI:-nmcli}"
UI_PATTERN="${SAYFE_UI_PGREP_PATTERN:-src/ui/safety_web_final.py}"
DEV_ROOT="$(cd -- "$PROJECT/.." && pwd -P)"
OUT_DIR="${SAYFE_OUTPUT_ROOT:-$DEV_ROOT/output}/final_ui"
UI_LOG="$OUT_DIR/start_sayfe_ui.log"
PID_FILE="$OUT_DIR/sayfe_ui.pid"
UI_URL="http://127.0.0.1:${SAYFE_UI_PORT}"

pre_args=(--status-dir "$OUT_DIR" --ui-url "$UI_URL")
[[ -n "$OPTIONAL" ]] && pre_args+=(--optional "$OPTIONAL")
# test hooks: fake the machine state (never set in normal use)
[[ -n "${SAYFE_PREFLIGHT_IP_FILE:-}" ]] && pre_args+=(--ip-output-file "$SAYFE_PREFLIGHT_IP_FILE")
[[ -n "${SAYFE_PREFLIGHT_PS_FILE:-}" ]] && pre_args+=(--ps-output-file "$SAYFE_PREFLIGHT_PS_FILE")
[[ -n "${SAYFE_PREFLIGHT_ASOUND:-}" ]] && pre_args+=(--asound "$SAYFE_PREFLIGHT_ASOUND")
[[ -n "${SAYFE_PREFLIGHT_BYID_GLOB:-}" ]] && pre_args+=(--byid-glob "$SAYFE_PREFLIGHT_BYID_GLOB")
[[ -n "${SAYFE_VISION_HTTP_HOST:-}" ]] && pre_args+=(--vision-host "$SAYFE_VISION_HTTP_HOST")
[[ -n "${SAYFE_VISION_HTTP_PORT:-}" ]] && pre_args+=(--vision-port "$SAYFE_VISION_HTTP_PORT")

say() { printf '%s\n' "$*"; }
port_open() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }
ui_pids() { pgrep -f -- "$UI_PATTERN" 2>/dev/null | grep -vx "$$" || true; }

say "========================================================"
say " SAYFE Audio Jetson · start_sayfe.sh ($MODE)"
say "========================================================"

# ------------------------------------------------------------------ read-only mode
if [[ "$MODE" == "check" ]]; then
    "$PY" "$PREFLIGHT" --phase pre "${pre_args[@]}"; pre_rc=$?
    say ""
    pids="$(ui_pids | head -1)"
    "$PY" "$PREFLIGHT" --phase post "${pre_args[@]}" ${pids:+--ui-pid "$pids"}; post_rc=$?
    say ""; say "(--check: 아무것도 시작·변경하지 않았습니다)"
    [[ $pre_rc -eq 0 && $post_rc -eq 0 ]] && exit 0 || exit 1
fi

# ------------------------------------------------------------ no concurrent launchers
mkdir -p "$OUT_DIR"
exec 9>"$OUT_DIR/.start_sayfe.lock"
if ! flock -n 9; then
    say "다른 start_sayfe.sh 가 이미 실행 중입니다. 끝난 뒤 다시 실행하세요."; exit 3
fi

# --------------------------------------------------------------------------- LAN
if ! "$PY" "$PREFLIGHT" --phase lan "${pre_args[@]}" >/dev/null 2>&1; then
    say "[LAN] ${SAYFE_VISION_HEARTBEAT_BIND} 주소가 없습니다 → '${SAYFE_LAN_PROFILE}' 연결을 시도합니다."
    if "$NMCLI" con up "$SAYFE_LAN_PROFILE" >/dev/null 2>&1; then
        for _ in 1 2 3 4 5 6 7 8 9 10; do
            "$PY" "$PREFLIGHT" --phase lan "${pre_args[@]}" >/dev/null 2>&1 && break
            sleep 1
        done
    fi
fi

# --------------------------------------------------------------- already running?
existing="$(ui_pids | head -1)"
if [[ -n "$existing" ]]; then
    say "SAYFE UI 가 이미 실행 중입니다 (PID $existing). 재시작하지 않고 상태만 점검합니다."
    say "(nRF Auracast 재설정도 하지 않습니다.)"
    say ""
    "$PY" "$PREFLIGHT" --phase post "${pre_args[@]}" --ui-pid "$existing" --wait "$WAIT"
    exit $?
fi
if port_open "$SAYFE_UI_PORT"; then
    say "포트 ${SAYFE_UI_PORT} 를 다른 프로그램이 사용 중입니다. 아무 프로세스도 종료하지 않았습니다."
    say "→ 조치: ss -ltnp | grep ${SAYFE_UI_PORT} 로 확인하세요."
    exit 1
fi

# -------------------------------------------------------------- pre-start devices
"$PY" "$PREFLIGHT" --phase pre "${pre_args[@]}"; pre_rc=$?
if [[ $pre_rc -ne 0 && $FORCE -ne 1 ]]; then
    say ""
    say "시작 전 점검이 통과하지 않아 UI 를 시작하지 않았습니다 (아무것도 변경하지 않음)."
    say "→ 위 '조치'를 먼저 처리하거나, 알고도 시작하려면 --force 를 사용하세요."
    exit 1
fi
if NRF_PORT="$("$PY" "$PREFLIGHT" --resolve-nrf-port "${pre_args[@]}" 2>/dev/null)" && [[ -n "$NRF_PORT" ]]; then
    export SAYFE_NRF_SERIAL_PORT="$NRF_PORT"
    say "[nRF] 설정용 시리얼 포트: $NRF_PORT"
else
    say "[nRF] 고유 시리얼 경로를 찾지 못했습니다 (--force 로 계속하면 기존 기본 포트 /dev/ttyACM0 사용)."
fi

# --------------------------------------------------------------------- consent
if [[ $ASSUME_YES -ne 1 ]]; then
    say ""
    say "UI 를 시작하면 run_ui_final.sh 가 nRF5340 Auracast 방송을 다시 설정합니다"
    say "(약 13초 동안 CHINESE / VIETNAMESE 방송이 끊김). 방송 시작 버튼은 누르지 않습니다."
    if [[ ! -t 0 ]]; then say "대화형 터미널이 아니므로 --yes 없이는 진행하지 않습니다."; exit 1; fi
    read -r -p "계속하려면 yes 를 입력하세요: " answer
    [[ "$answer" == "yes" ]] || { say "취소했습니다 (아무것도 변경하지 않음)."; exit 1; }
fi

# ----------------------------------------------------------------------- start UI
: > "$UI_LOG"
say ""
say "UI 시작: $RUN_UI  (로그: $UI_LOG)"
# fd 9 (the launcher lock) is closed for the UI so it does not keep the lock after this script ends
setsid nohup "$RUN_UI" >>"$UI_LOG" 2>&1 9>&- < /dev/null &
UI_PID=$!
echo "$UI_PID" > "$PID_FILE"
for ((i = 0; i < 90; i++)); do
    if port_open "$SAYFE_UI_PORT"; then break; fi
    if ! kill -0 "$UI_PID" 2>/dev/null; then
        say "UI 가 시작 중 종료되었습니다. 로그 마지막 줄:"; tail -n 15 "$UI_LOG" | sed 's/^/  | /'
        say "→ 조치: 위 오류를 해결한 뒤 다시 실행하세요 (다른 프로세스는 건드리지 않았습니다)."
        exit 1
    fi
    sleep 1
done
if ! port_open "$SAYFE_UI_PORT"; then
    say "UI 포트 ${SAYFE_UI_PORT} 가 90초 안에 열리지 않았습니다. 로그: $UI_LOG"; tail -n 10 "$UI_LOG" | sed 's/^/  | /'
    exit 1
fi
say "UI 응답 확인 (PID $UI_PID) → $UI_URL"

# ----------------------------------------------------------- optional: broadcast
if [[ $AUTO_START -eq 1 ]]; then
    say "[승인 옵션] 방송 시작(/api/start)을 요청합니다."
    reply="$(curl -s -m 15 -X POST -H 'Content-Type: application/json' \
        -d '{"languages":["ko","zh","vi"]}' "$UI_URL/api/start" || true)"
    say "  응답: ${reply:-<없음>}"
else
    say "방송 시작은 하지 않았습니다 → UI 의 '방송 시작' 버튼을 누르거나 --auto-start-broadcast 로 다시 실행하세요."
fi
say ""
"$PY" "$PREFLIGHT" --phase post "${pre_args[@]}" --ui-pid "$UI_PID" --ui-log "$UI_LOG" --started-by-script --wait "$WAIT"
rc=$?
say ""
say "UI 로그 보기: tail -f $UI_LOG"
say "정상 종료: UI 의 '정지' 버튼 후 kill -INT $UI_PID  (강제 종료 금지)"
exit $rc
