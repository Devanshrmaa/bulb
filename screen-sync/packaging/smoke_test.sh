#!/usr/bin/env bash
# Smoke-test a built Ambient Sync binary against the fake bulb:
#   packaging/smoke_test.sh "dist/Ambient Sync.app/Contents/MacOS/Ambient Sync"
# Checks: it starts, serves the panel, connects to a bulb over the real Tuya
# protocol (so the bundled encryption works), streams colours, and restores
# the bulb when told to quit. On macOS it does it all again as the user gets it:
# with the menu-bar icon and the control panel in its own window, where quitting
# ends the process inside macOS's terminate step. Set SCREENSHOT to a .png path
# to save a picture of that window. Last, it leaves the app in the background and looks
# for LED strips: there are none here, and maybe no Bluetooth, but it has to say so
# instead of crashing. After that, the light must still be on time.
set -euo pipefail
cd "$(dirname "$0")/.."

BIN="$1"
PY=${PYTHON:-python3}
PORT=${PANEL_PORT:-8799}
BULB_PORT=${BULB_PORT:-6680}
HOME_DIR=$(mktemp -d)
BULB_LOG="$HOME_DIR/bulb.log"
export AMBIENT_SYNC_HOME="$HOME_DIR"

"$BIN" --version

"$PY" -u tests/fake_bulb.py --port "$BULB_PORT" > "$BULB_LOG" 2>&1 &
BULB_PID=$!
APP_PID=
OLD_PID=
trap 'kill $BULB_PID $APP_PID $OLD_PID 2>/dev/null || true' EXIT
cat > "$HOME_DIR/config.json" <<JSON
{"bulbs": [{"name": "Smoke bulb", "id": "fakebulb00000000001", "key": "0123456789abcdef",
            "ip": "127.0.0.1", "version": 3.3, "port": $BULB_PORT}]}
JSON

state() { curl -sf "http://127.0.0.1:$PORT/api/state"; }
post() { curl -sf -X POST -H 'Content-Type: application/json' -d "$2" "http://127.0.0.1:$PORT$1" >/dev/null; }
live() { state | "$PY" -c "import json,sys; s=json.load(sys.stdin); sys.exit(0 if s['bulbs'] and s['bulbs'][0]['state']=='live' else 1)" 2>/dev/null; }

# on_time GLOW: let the light glide to that brightness for 2 seconds. Did the bulb get its 12 colours a second?
on_time() {
  post /api/settings "{\"min_brightness\": $1}"
  sleep 2
  # Temporary: how does macOS treat the app?
  [ -z "${DIAG:-}" ] || sudo -n taskinfo "$(pgrep -f 'Contents/MacOS/Ambient Sync' | head -1)" 2>&1 \
    | grep -iE "eff role|eff latency|suppress|nap|darwin" | head -30 || true
  state | "$PY" -c "
import json, sys
s = json.load(sys.stdin)
rate = s['bulbs'][0]['rate']
print('gliding:', rate, 'colours a second | screen:', s['fps'], 'reads a second,', s['frame_ms'], 'ms each')
sys.exit(rate < 8)
"
}

# run_app LOG WAIT_FOR [args...]: start the app, wait until the bulb is live and
# WAIT_FOR is in the log, quit it from the panel, and check the bulb was restored.
run_app() {
  local log="$1" wait_for="$2"
  shift 2
  local mark rc=0 t0 panel_after=
  mark=$(wc -l < "$BULB_LOG")
  t0=$(date +%s)
  "$BIN" --port "$PORT" "$@" > "$log" 2>&1 &
  APP_PID=$!
  for _ in $(seq 1 90); do
    if [ -z "$panel_after" ] && state >/dev/null 2>&1; then panel_after=$(( $(date +%s) - t0 )); fi
    if live && grep -q "$wait_for" "$log"; then break; fi
    if ! kill -0 "$APP_PID" 2>/dev/null; then echo "App exited early:"; cat "$log"; exit 1; fi
    sleep 1
  done
  echo "control panel answered ${panel_after:-never}s after launch"
  # A slow start leaves the user with no icon and no panel, wondering if it opened.
  [ -n "$panel_after" ] && [ "$panel_after" -le 20 ] || { echo "Too slow to start:"; cat "$log"; exit 1; }
  state | "$PY" -c "
import json, sys
s = json.load(sys.stdin)
b = s['bulbs'][0]
print('bulb:', b['state'], b['method'], '| panel colour:', s['colour'], '| capture error:', s['capture_error'] or 'none')
assert b['state'] == 'live', b
"
  grep -q "$wait_for" "$log" || { echo "Never logged '$wait_for':"; cat "$log"; exit 1; }
  # Not "curl | grep -q": grep stops reading at the first match, so curl can fail to
  # write the rest, and pipefail then fails a test that was fine.
  grep -q "Set up your bulbs" <<< "$(curl -sf "http://127.0.0.1:$PORT/")"
  grep -q "dp21='music'" <<< "$(tail -n +"$((mark + 1))" "$BULB_LOG")"
  [ -z "${BEFORE_QUIT:-}" ] || "$BEFORE_QUIT" "$log"

  post /api/quit '{}'
  for _ in $(seq 1 30); do kill -0 "$APP_PID" 2>/dev/null || break; sleep 0.5; done
  if kill -0 "$APP_PID" 2>/dev/null; then echo "App did not quit:"; cat "$log"; exit 1; fi
  wait "$APP_PID" || rc=$?
  APP_PID=
  cat "$log"
  [ "$rc" -eq 0 ] || { echo "App exited with status $rc"; exit 1; }
  grep -q "restored previous light" "$log"
  tail -1 "$BULB_LOG" | grep -q "dp21='white'"
}

echo "--- without the menu-bar icon"
run_app "$HOME_DIR/app.log" "Control panel:" --no-menubar --no-browser

# Opening the app again while it runs must bring its window back, not do nothing.
check_window() {
  [ -z "${SCREENSHOT:-}" ] || { sleep 2; screencapture -x "$SCREENSHOT" || echo "(no screenshot)"; }
  open "${BIN%/Contents/MacOS/*}"
  for _ in $(seq 1 20); do
    [ "$(grep -c "Showing the control panel window" "$1")" -ge 2 ] && return
    sleep 0.5
  done
  echo "Opening the app again did not show its window:"; cat "$1"; exit 1
}
if [ "$(uname)" = Darwin ]; then
  echo "--- as a Mac app: menu-bar icon and window"
  BEFORE_QUIT=check_window run_app "$HOME_DIR/app-window.log" "Control panel window is up"
  if grep -q "Traceback" "$HOME_DIR/app-window.log"; then echo "Errors in the log"; exit 1; fi

  echo "--- opening a new copy while the old one still runs, as after an update"
  "$BIN" --no-browser --port "$PORT" > "$HOME_DIR/old.log" 2>&1 &
  OLD_PID=$!
  for _ in $(seq 1 60); do grep -q "Menu bar icon is up" "$HOME_DIR/old.log" && break; sleep 0.5; done
  run_app "$HOME_DIR/new.log" "Control panel window is up"
  if kill -0 "$OLD_PID" 2>/dev/null; then echo "The old copy is still running:"; cat "$HOME_DIR/old.log"; exit 1; fi
  grep -q "taking over from it" "$HOME_DIR/new.log"
  grep -q "Bye!" "$HOME_DIR/old.log"

  # From here on it's started with "open", because macOS treats a program that a script
  # started differently: here it would run at a script's low priority, and macOS wouldn't
  # mind that it uses Bluetooth without saying why in its Info.plist.
  echo "--- opened like a user does, then left in the background with no window"
  open -n --env "AMBIENT_SYNC_HOME=$HOME_DIR" --stdout "$HOME_DIR/opened.log" --stderr "$HOME_DIR/opened.log" \
    "${BIN%/Contents/MacOS/*}" --args --no-browser --port "$PORT"
  for _ in $(seq 1 60); do live && break; sleep 0.5; done
  open -a Finder

  echo "--- meanwhile: looking for LED strips over Bluetooth"
  FOUND="^  (✓|✗|No LED strip)"
  open -n --stdout "$HOME_DIR/strips.log" --stderr "$HOME_DIR/strips.log" \
    "${BIN%/Contents/MacOS/*}" --args --find-strips
  for _ in $(seq 1 90); do grep -qE "$FOUND" "$HOME_DIR/strips.log" && break; sleep 1; done
  cat "$HOME_DIR/strips.log"
  if ! grep -qE "$FOUND" "$HOME_DIR/strips.log" || grep -qE "Traceback|package is missing" "$HOME_DIR/strips.log"; then
    echo "The search for strips broke"; exit 1
  fi

  echo "--- is the light still on time?"
  # macOS slows down apps that have been in the background for a while ("App Nap").
  for glow in 0.9 0.04 0.9; do
    on_time "$glow" && LATE= && break || LATE=1
  done
  post /api/quit '{}'
  for _ in $(seq 1 30); do grep -q "Bye!" "$HOME_DIR/opened.log" && break; sleep 0.5; done
  cat "$HOME_DIR/opened.log"
  grep -q "Bye!" "$HOME_DIR/opened.log"
  [ -z "$LATE" ] || { echo "The light lags behind the screen"; exit 1; }
fi
echo "Smoke test passed."
