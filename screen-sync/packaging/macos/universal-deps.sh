#!/usr/bin/env bash
# Make the installed packages run on Intel and Apple Silicon Macs alike, so that one
# build makes an app for both. Run it on an Intel Mac, after install-deps.sh:
#   packaging/macos/universal-deps.sh path/to/python
# Then build with TARGET_ARCH=universal2. That needs a Python from python.org, which is
# made for both as well. PyInstaller stops if any part of the app isn't.
set -euo pipefail
PY="$1"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
fetch() { "$PY" -m pip download --quiet --no-deps --only-binary=:all: --platform "$1" -d "$TMP" "$2"; }
installed() { "$PY" -c "from importlib.metadata import version; print(version('$1'))"; }

# pip picks the Intel-only download of this one, so ask for the one for both.
fetch macosx_10_9_universal2 "pycryptodomex==$(installed pycryptodomex)"
"$PY" -m pip install --no-deps --force-reinstall "$TMP"/pycryptodomex-*.whl

# numpy has no download for both: add the Apple Silicon half to the installed files.
fetch macosx_14_0_arm64 "numpy==$(installed numpy)"
unzip -q "$TMP"/numpy-*.whl -d "$TMP/arm64"
cd "$("$PY" -c 'import numpy, os; print(os.path.dirname(os.path.dirname(numpy.__file__)))')"
find numpy -type f \( -name '*.so' -o -name '*.dylib' \) | while read -r f; do
  lipo -create "$f" "$TMP/arm64/$f" -output "$TMP/both"
  cp "$TMP/both" "$f"
done
