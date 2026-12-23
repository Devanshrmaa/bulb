#!/usr/bin/env bash
# Temporary: does macOS put the app to sleep in the background when it's allowed to, and how does it wake up?
cd "$(dirname "$0")/../.."
APP="dist/Ambient Sync.app"; PORT=8797; H=$(mktemp -d)
python3 -u tests/fake_bulb.py --port 6683 > "$H/bulb.log" 2>&1 & BULB=$!
echo '{"bulbs": [{"name": "Nap bulb", "id": "fakebulb00000000001", "key": "0123456789abcdef", "ip": "127.0.0.1", "version": 3.3, "port": 6683}]}' > "$H/config.json"
post() { curl -sf -X POST -H 'Content-Type: application/json' -d "$2" "http://127.0.0.1:$PORT$1" >/dev/null; }
look() {
  echo "== $1"
  sudo -n taskinfo "$(pgrep -f 'Contents/MacOS/Ambient Sync' | head -1)" 2>&1 | grep -iE "eff role|eff latency|suppress|nap|darwin" | head -30
  curl -sf "http://127.0.0.1:$PORT/api/state" | python3 -c "
import json, sys
s = json.load(sys.stdin)
print('   syncing:', s['syncing'], '| colours a second:', s['bulbs'][0]['rate'], '| screen reads a second:', s['fps'], s['frame_ms'], 'ms each')"
}
open -n --env "AMBIENT_SYNC_HOME=$H" --stdout "$H/app.log" --stderr "$H/app.log" "$APP" --args --no-browser --port "$PORT"
for _ in $(seq 1 60); do grep -q "syncing (music" "$H/app.log" && break; sleep 0.5; done
open -a Finder
post /api/sync '{"on": false}'
sleep 5; look "paused, 5 s in the background"
sleep 60; look "paused, 65 s in the background"
post /api/sync '{"on": true}'; post /api/settings '{"min_brightness": 0.9}'
sleep 2; look "2 s after syncing started again"
post /api/settings '{"min_brightness": 0.04}'
sleep 2; look "4 s after syncing started again"
post /api/quit '{}'; sleep 2; cat "$H/app.log"; kill $BULB
