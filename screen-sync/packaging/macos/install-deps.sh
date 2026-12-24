#!/usr/bin/env bash
# Install Ambient Sync's Python packages on macOS without needing a compiler:
#   packaging/macos/install-deps.sh path/to/python [extra pip args...]
# tinytuya normally pulls in 'cryptography', which has no ready-made download
# for Intel Macs (pip would try to compile it with Rust). PyCryptodomex does the
# same job for tinytuya and installs everywhere, so use that instead.
set -euo pipefail
PY="$1"; shift
"$PY" -m pip install --upgrade pip >/dev/null
"$PY" -m pip install "mss>=9.0" "numpy>=1.24" "bleak>=3.0" "pycryptodomex>=3.20" requests colorama "$@"
"$PY" -m pip install --no-deps "tinytuya>=1.17"
