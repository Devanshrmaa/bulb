"""Small OS helpers: macOS permissions, App Nap, and opening folders."""

from __future__ import annotations

import ctypes
import functools
import logging
import os
import subprocess
import sys

log = logging.getLogger("screen_sync.system")

IS_MAC = sys.platform == "darwin"
_CG_PATH = "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
_PRIVACY_PANE = "x-apple.systempreferences:com.apple.preference.security?Privacy_"


@functools.lru_cache(maxsize=1)
def _coregraphics():
    try:
        return ctypes.cdll.LoadLibrary(_CG_PATH)
    except OSError:
        return None


def screen_capture_allowed() -> bool | None:
    """macOS 10.15+: has the user allowed Screen Recording? None = not macOS / unknown."""
    if not IS_MAC:
        return None
    cg = _coregraphics()
    fn = getattr(cg, "CGPreflightScreenCaptureAccess", None) if cg else None
    if fn is None:
        return None
    fn.restype = ctypes.c_bool
    return bool(fn())


def request_screen_capture() -> None:
    """Show macOS's 'allow screen recording' prompt (only appears once per app)."""
    if not IS_MAC:
        return
    cg = _coregraphics()
    fn = getattr(cg, "CGRequestScreenCaptureAccess", None) if cg else None
    if fn is not None:
        fn.restype = ctypes.c_bool
        fn()


# NSActivityUserInitiatedAllowingIdleSystemSleep: no App Nap, but the Mac may still sleep.
_NO_NAP = 0x00EFFFFF
_activity = None


def keep_responsive(on: bool) -> None:
    """macOS: keep App Nap from throttling the app while the lights follow the screen."""
    global _activity
    if not IS_MAC or on == (_activity is not None):
        return
    try:
        from Foundation import NSProcessInfo
    except Exception:  # PyObjC is missing: nothing to do
        return
    info = NSProcessInfo.processInfo()
    if on:
        _activity = info.beginActivityWithOptions_reason_(_NO_NAP, "Syncing your lights to the screen")
    else:
        info.endActivity_(_activity)
        _activity = None


def _open(target: str) -> None:
    try:
        if IS_MAC:
            subprocess.Popen(["open", target])
        elif sys.platform == "win32":
            os.startfile(target)  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["xdg-open", target])
    except OSError as exc:
        log.warning("could not open %s: %s", target, exc)


def open_folder(path: str) -> None:
    _open(path)


def open_privacy_settings(page: str) -> None:
    """Open System Settings → Privacy & Security at "ScreenCapture" or "Bluetooth"."""
    if IS_MAC:
        _open(_PRIVACY_PANE + page)
