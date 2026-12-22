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

PY=${PYTHON:-python3}
if [ ! -d .build-venv ]; then
  "$PY" -m venv .build-venv
fi
.build-venv/bin/python -m pip install --upgrade pip >/dev/null
.build-venv/bin/python -m pip install -r requirements.txt -r packaging/macos/requirements-build.txt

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
