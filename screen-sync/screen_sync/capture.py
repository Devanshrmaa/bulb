"""Fast, low-resolution screen capture with mss."""

from __future__ import annotations

import numpy as np

try:
    import mss
except ImportError:  # pragma: no cover - reported nicely at start-up
    mss = None


def _new_mss():
    if mss is None:
        raise RuntimeError("The 'mss' package is missing. Run: pip install -r requirements.txt")
    factory = getattr(mss, "MSS", None) or mss.mss
    return factory()


class ScreenGrabber:
    """Grabs one monitor and returns a small RGB numpy frame.

    mss handles are tied to the thread that created them, so the handle is
    created lazily on first use (inside the engine's capture thread).
    """

    def __init__(self, monitor: int = 1, target_width: int = 160) -> None:
        self.monitor = monitor
        self.target_width = target_width
        self._sct = None

    def _handle(self):
        if self._sct is None:
            self._sct = _new_mss()
        return self._sct

    def monitors(self) -> list[dict]:
        """mss monitors: index 0 is all screens combined, 1 is the primary, ..."""
        return list(self._handle().monitors)

    def grab(self) -> np.ndarray:
        sct = self._handle()
        mons = sct.monitors
        index = self.monitor if 0 <= self.monitor < len(mons) else 1 if len(mons) > 1 else 0
        shot = sct.grab(mons[index])
        bgra = np.asarray(shot)  # H x W x 4, uint8, BGRA
        step = max(1, bgra.shape[1] // max(16, self.target_width))
        # Sample every `step` pixels and swap BGR -> RGB.
        return np.ascontiguousarray(bgra[::step, ::step, 2::-1])

    def close(self) -> None:
        if self._sct is not None:
            try:
                self._sct.close()
            finally:
                self._sct = None
