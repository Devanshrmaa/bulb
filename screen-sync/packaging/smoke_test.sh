#!/usr/bin/env bash
# Smoke-test a built Ambient Sync binary against the fake bulb:
#   packaging/smoke_test.sh "dist/Ambient Sync.app/Contents/MacOS/Ambient Sync"
# Checks: it starts, serves the panel, connects to a bulb over the real Tuya
# protocol (so the bundled encryption works), streams colours, and restores
# the bulb when told to quit.
set -euo pipefail
cd "$(dirname "$0")/.."

BIN="$1"
PY=${PYTHON:-python3}
PORT=${PANEL_PORT:-8799}
BULB_PORT=${BULB_PORT:-6680}
HOME_DIR=$(mktemp -d)
LOG="$HOME_DIR/smoke.log"
export AMBIENT_SYNC_HOME="$HOME_DIR"

"$BIN" --version

"$PY" -u tests/fake_bulb.py --port "$BULB_PORT" > "$HOME_DIR/bulb.log" 2>&1 &
BULB_PID=$!
trap 'kill $BULB_PID 2>/dev/null || true' EXIT
cat > "$HOME_DIR/config.json" <<JSON
{"bulbs": [{"name": "Smoke bulb", "id": "fakebulb00000000001", "key": "0123456789abcdef",
            "ip": "127.0.0.1", "version": 3.3, "port": $BULB_PORT}]}
JSON

"$BIN" --no-browser --no-menubar --port "$PORT" > "$LOG" 2>&1 &
APP_PID=$!

state() { curl -sf "http://127.0.0.1:$PORT/api/state"; }
for _ in $(seq 1 90); do
  if state | "$PY" -c "import json,sys; s=json.load(sys.stdin); sys.exit(0 if s['bulbs'] and s['bulbs'][0]['state']=='live' else 1)" 2>/dev/null; then
    break
  fi
  if ! kill -0 "$APP_PID" 2>/dev/null; then echo "App exited early:"; cat "$LOG"; exit 1; fi
  sleep 1
done
state | "$PY" -c "
import json, sys
s = json.load(sys.stdin)
b = s['bulbs'][0]
print('bulb:', b['state'], b['method'], '| panel colour:', s['colour'], '| capture error:', s['capture_error'] or 'none')
assert b['state'] == 'live', b
"
curl -sf "http://127.0.0.1:$PORT/" | grep -q "Set up your bulbs"
grep -q "dp21='music'" "$HOME_DIR/bulb.log"

curl -sf -X POST -H 'Content-Type: application/json' -d '{}' "http://127.0.0.1:$PORT/api/quit" >/dev/null
for _ in $(seq 1 20); do kill -0 "$APP_PID" 2>/dev/null || break; sleep 0.5; done
cat "$LOG"
grep -q "restored previous light" "$LOG"
tail -1 "$HOME_DIR/bulb.log" | grep -q "dp21='white'"
echo "Smoke test passed."
