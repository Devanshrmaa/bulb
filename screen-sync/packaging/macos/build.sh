#!/usr/bin/env bash
# Build "Ambient Sync.app" on a Mac (Apple Silicon or Intel):
#   ./packaging/macos/build.sh
# Result: dist/Ambient Sync.app and a zip you can share.
set -euo pipefail
cd "$(dirname "$0")/../.."

if [ "$(uname)" != "Darwin" ]; then
  echo "This builds a macOS app, so run it on a Mac." >&2
  exit 1
fi

# Find Python 3.10+. python.org and Homebrew install python3.x; the python3 that
# comes with Apple's command-line tools is 3.9, which is too old.
new_enough() { "$1" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; }
PY=${PYTHON:-}
if [ -z "$PY" ]; then
  for cand in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$cand" >/dev/null 2>&1 && new_enough "$cand"; then
      PY=$cand
      break
    fi
  done
fi
if [ -z "$PY" ] || ! new_enough "$PY"; then
  echo "Building Ambient Sync needs Python 3.10 or newer." >&2
  echo "Install it from https://www.python.org/downloads/macos/ and run this again." >&2
  exit 1
fi
echo "Using $("$PY" --version) from $(command -v "$PY")"

if [ -d .build-venv ] && ! new_enough .build-venv/bin/python; then
  rm -rf .build-venv  # made by an older Python
fi
if [ ! -d .build-venv ]; then
  "$PY" -m venv .build-venv
fi
bash packaging/macos/install-deps.sh .build-venv/bin/python -r packaging/macos/requirements-build.txt

.build-venv/bin/pyinstaller --noconfirm --clean packaging/macos/AmbientSync.spec

APP="dist/Ambient Sync.app"
# Ad-hoc sign the whole bundle so macOS remembers the permissions you grant it.
codesign --force --deep --sign - "$APP"
"$APP/Contents/MacOS/Ambient Sync" --version

ZIP="dist/Ambient-Sync-macOS-$(uname -m).zip"
rm -f "$ZIP"
ditto -c -k --keepParent "$APP" "$ZIP"
echo
echo "Built: $APP"
echo "Zip:   $ZIP"
echo "Install: drag 'Ambient Sync.app' into Applications, then open it."
