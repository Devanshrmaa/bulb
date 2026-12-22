"""Where Ambient Sync keeps its files.

Run from source, everything lives next to ambient.py (as before). The packaged
app can't write inside itself, so it uses the normal per-user folder:
  macOS:   ~/Library/Application Support/Ambient Sync
  Windows: %APPDATA%\\Ambient Sync
  Linux:   ~/.config/ambient-sync
Set AMBIENT_SYNC_HOME to use another folder.
"""

from __future__ import annotations

import os
import sys

SOURCE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FROZEN = bool(getattr(sys, "frozen", False))


def data_dir() -> str:
    custom = os.environ.get("AMBIENT_SYNC_HOME")
    if custom:
        path = os.path.expanduser(custom)
    elif not FROZEN:
        return SOURCE_DIR
    elif sys.platform == "darwin":
        path = os.path.expanduser("~/Library/Application Support/Ambient Sync")
    elif sys.platform == "win32":
        path = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Ambient Sync")
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        path = os.path.join(base, "ambient-sync")
    os.makedirs(path, exist_ok=True)
    return path


def resource(*parts: str) -> str:
    """A file shipped with the app (works from source and from a PyInstaller bundle)."""
    here = os.path.join(os.path.dirname(os.path.abspath(__file__)), *parts)
    if os.path.exists(here):
        return here
    bundle = getattr(sys, "_MEIPASS", "")
    return os.path.join(bundle, "screen_sync", *parts)
