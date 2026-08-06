#!/usr/bin/env bash
#
# Fire the two Movie Mode IFTTT webhooks directly (bypassing the app) so you can
# confirm your IFTTT Applets are wired up before trusting the UI button.
#
# Usage:
#   ./scripts/test-webhooks.sh            # reads IFTTT_WEBHOOKS_KEY from .env.local or env
#   IFTTT_WEBHOOKS_KEY=abc123 ./scripts/test-webhooks.sh
#   ./scripts/test-webhooks.sh havells    # fire only one (havells | wipro)
#
# A correctly-wired Applet returns HTTP 200 with a body like:
#   "Congratulations! You've fired the movie_mode_havells event"
# A wrong/missing key returns 401; an event with no matching Applet still
# returns 200 (IFTTT accepts it) but nothing happens — so also watch your lights.

set -euo pipefail

# Load IFTTT_WEBHOOKS_KEY from .env.local if it isn't already in the environment.
if [[ -z "${IFTTT_WEBHOOKS_KEY:-}" && -f "$(dirname "$0")/../.env.local" ]]; then
  # shellcheck disable=SC1090
  set -a
  source "$(dirname "$0")/../.env.local"
  set +a
fi

KEY="${IFTTT_WEBHOOKS_KEY:-}"
if [[ -z "$KEY" || "$KEY" == "your_ifttt_webhooks_key_here" ]]; then
  echo "❌ IFTTT_WEBHOOKS_KEY is not set. Put it in .env.local or pass it inline." >&2
  exit 1
fi

fire() {
  local event="$1"
  echo "→ Firing ${event} ..."
  # -s silent, -w prints the HTTP status on its own line after the body.
  curl -s -w $'\n[HTTP %{http_code}]\n' -X POST \
    "https://maker.ifttt.com/trigger/${event}/with/key/${KEY}"
  echo
}

case "${1:-both}" in
  havells) fire "movie_mode_havells" ;;
  wipro)   fire "movie_mode_wipro" ;;
  both)
    fire "movie_mode_havells"
    fire "movie_mode_wipro"
    ;;
  *)
    echo "Unknown target '$1'. Use: havells | wipro | both" >&2
    exit 1
    ;;
esac
