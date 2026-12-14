#!/usr/bin/env bash
# READ-ONLY pre-flight for the building-mode broadcast test.  Opens no audio/serial device,
# starts/stops nothing, writes nothing.  Safe to run on the host at any time.
set -u
ok() { printf 'PASS  %s\n' "$*"; }; bad() { printf 'FAIL  %s\n' "$*"; rc=1; }; inf() { printf 'INFO  %s\n' "$*"; }
rc=0
cards="$(cat /proc/asound/cards 2>/dev/null)"
grep -q "nRF5340 USB Audio" <<<"$cards" && ok "nRF5340 USB audio card present (plughw:CARD=Audio,DEV=0)" || bad "nRF5340 USB audio card missing"
grep -qi "B700" <<<"$cards" && ok "BTD700 ALSA card B700 present (plughw:CARD=B700,DEV=0)" || bad "BTD700 ALSA card B700 NOT present (not enumerated by the kernel)"
lsusb 2>/dev/null | grep -q "1915:530a" && ok "nRF5340 USB device 1915:530a" || bad "nRF5340 USB device missing"
ls /dev/ttyACM* >/dev/null 2>&1 && ok "nRF shell serial node: $(ls /dev/ttyACM* | tr '\n' ' ')" || bad "no /dev/ttyACM* serial node"
for s in /proc/asound/card*/pcm*p/sub0/status; do
  c="$(basename "$(dirname "$(dirname "$(dirname "$s")")")")"; st="$(head -1 "$s" 2>/dev/null)"
  case "$c" in card2) inf "nRF PCM playback state: $st (closed = no aplay owns it)";; esac
  grep -qi "B700" "/proc/asound/${c}/id" 2>/dev/null && inf "BTD700 PCM playback state: $st"
done
procs="$(pgrep -af 'ui_mic_controller\.py|ui_gpu_worker\.py|safety_web_final\.py|^aplay|/aplay ' | grep -v 'bash -c' | cut -c1-160)"
inf "SAYFE processes: $(printf '%s' "$procs" | grep -c .) (0 = nothing owns the devices)"
[ -n "$procs" ] && printf '%s\n' "$procs"
OUT=/home/user/output/final_ui
for f in auracast_mode.json nrf_state.json; do [ -r "$OUT/$f" ] && inf "$f: $(cat "$OUT/$f")"; done
exit $rc
