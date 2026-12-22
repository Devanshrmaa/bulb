#!/usr/bin/env bash
# Smoke-test a built Ambient Sync binary against the fake bulb:
#   packaging/smoke_test.sh "dist/Ambient Sync.app/Contents/MacOS/Ambient Sync"
# Checks: it starts, serves the panel, connects to a bulb over the real Tuya
# protocol (so the bundled encryption works), streams colours, and restores
# the bulb when told to quit. On macOS it does it all again with the menu-bar
# icon on, where quitting ends the process inside macOS's terminate step.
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
trap 'kill $BULB_PID $APP_PID 2>/dev/null || true' EXIT
cat > "$HOME_DIR/config.json" <<JSON
{"bulbs": [{"name": "Smoke bulb", "id": "fakebulb00000000001", "key": "0123456789abcdef",
            "ip": "127.0.0.1", "version": 3.3, "port": $BULB_PORT}]}
JSON

state() { curl -sf "http://127.0.0.1:$PORT/api/state"; }

# run_app LOG WAIT_FOR [args...]: start the app, wait until the bulb is live and
# WAIT_FOR is in the log, quit it from the panel, and check the bulb was restored.
run_app() {
  local log="$1" wait_for="$2"
  shift 2
  local mark rc=0 t0 panel_after=
  mark=$(wc -l < "$BULB_LOG")
  t0=$(date +%s)
  "$BIN" --no-browser --port "$PORT" "$@" > "$log" 2>&1 &
  APP_PID=$!
  for _ in $(seq 1 90); do
    if [ -z "$panel_after" ] && state >/dev/null 2>&1; then panel_after=$(( $(date +%s) - t0 )); fi
    if state | "$PY" -c "import json,sys; s=json.load(sys.stdin); sys.exit(0 if s['bulbs'] and s['bulbs'][0]['state']=='live' else 1)" 2>/dev/null \
        && grep -q "$wait_for" "$log"; then
      break
    fi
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
  curl -sf "http://127.0.0.1:$PORT/" | grep -q "Set up your bulbs"
  tail -n +"$((mark + 1))" "$BULB_LOG" | grep -q "dp21='music'"

  curl -sf -X POST -H 'Content-Type: application/json' -d '{}' "http://127.0.0.1:$PORT/api/quit" >/dev/null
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
run_app "$HOME_DIR/app.log" "Control panel:" --no-menubar
if [ "$(uname)" = Darwin ]; then
  echo "--- with the menu-bar icon"
  run_app "$HOME_DIR/app-menubar.log" "Menu bar icon is up"
fi
echo "Smoke test passed."
