#!/usr/bin/env bash
# Start Ambient Sync on macOS or Linux:  ./start-mac-linux.sh
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "First run: setting things up, this takes a minute..."
  python3 -m venv .venv
  if [ "$(uname)" = "Darwin" ]; then
    packaging/macos/install-deps.sh .venv/bin/python
  else
    .venv/bin/python -m pip install --upgrade pip >/dev/null
    .venv/bin/python -m pip install -r requirements.txt
  fi
fi
exec .venv/bin/python ambient.py "$@"
