"""The capture -> colour -> lights loop."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, replace

from .capture import ScreenGrabber
from .color import Analysis, Glide, analyse, to_hex
from .config import SyncSettings
from .lights import Light

log = logging.getLogger("screen_sync.engine")

PREVIEW_FPS = 4.0  # screen reads per second while paused (panel preview only)


class Engine:
    def __init__(self, settings: SyncSettings, bulbs: list[Light], grabber_factory=ScreenGrabber) -> None:
        self.settings = settings
        self.bulbs = bulbs  # every light, LED strips too
        self._grabber_factory = grabber_factory
        self._syncing = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._glides: dict[str, Glide] = {}  # the panel's live colour for each part of the screen in use
        self._screen_level = 0.0
        self._fps = 0.0
        self._frame_ms = 0.0
        self._capture_error = ""
        self._monitors: list[dict] = []

    # ------------------------------------------------------------------ API
    def start(self, syncing: bool = True) -> None:
        for b in self.bulbs:
            b.start()
        self.set_syncing(syncing)
        self._thread = threading.Thread(target=self._loop, name="capture", daemon=True)
        self._thread.start()

    @property
    def syncing(self) -> bool:
        return self._syncing

    def set_syncing(self, on: bool) -> None:
        self._syncing = bool(on)
        for b in self.bulbs:
            b.set_streaming(self._syncing)
        log.info("sync %s", "started" if on else "paused (lights restored)")

    def set_bulbs(self, bulbs: list[Light]) -> None:
        """Swap in a new set of lights. The ones that stay carry on undisturbed."""
        old, self.bulbs = self.bulbs, list(bulbs)
        for b in old:
            if b not in self.bulbs:
                b.shutdown(restore=True)
        for b in self.bulbs:
            if b not in old:
                b.start()
                b.set_streaming(self._syncing)
        log.info("now driving %d light(s)", len(self.bulbs))

    def find_bulb(self, bulb_id: str) -> Light | None:
        return next((b for b in self.bulbs if b.cfg.id == bulb_id), None)

    def shutdown(self, restore: bool = True) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(3)
        for b in self.bulbs:
            b.shutdown(restore=restore)

    def snapshot(self) -> dict:
        s = self.settings
        with self._lock:
            colours = {area: to_hex(glide.now()) for area, glide in self._glides.items()}
            main = colours.get(s.area)
            return {
                "syncing": self._syncing,
                "colour": main,
                "colours": colours,
                "screen_level": round(self._screen_level, 3),
                "fps": round(self._fps, 1),
                "frame_ms": round(self._frame_ms, 1),
                "capture_error": self._capture_error,
                "monitors": [
                    {"index": i, "width": m.get("width"), "height": m.get("height")}
                    for i, m in enumerate(self._monitors)
                ],
                "settings": asdict(s),
                "bulbs": [b.snapshot() for b in self.bulbs],
            }

    # -------------------------------------------------------------- worker
    def _loop(self) -> None:
        grabber = self._grabber_factory(monitor=self.settings.monitor)
        found: dict[str, Analysis] = {}
        frames: list[float] = []
        try:
            self._monitors = grabber.monitors()
        except Exception as exc:
            self._capture_error = f"screen capture unavailable: {exc}"
        while not self._stop.is_set():
            # The panel can change settings and areas at any moment: use one copy per frame.
            s = replace(self.settings)
            targets = [(b, b.cfg.area or s.area) for b in self.bulbs]
            period = 1.0 / (s.capture_fps if self._syncing else PREVIEW_FPS)
            t0 = time.monotonic()
            grabber.monitor = s.monitor
            try:
                frame = grabber.grab()
                self._capture_error = ""
            except Exception as exc:
                self._capture_error = f"screen capture failed: {exc}"
                log.warning(self._capture_error)
                self._stop.wait(1.0)
                continue

            found = {area: analyse(frame, replace(s, area=area), found[area].hue if area in found else None)
                     for area in {s.area} | {area for _, area in targets}}
            glides = {area: self._glides.get(area) or Glide() for area in found}
            for area, a in found.items():
                glides[area].aim(a, s.smoothness)
            for b, area in targets:
                b.glide.aim(found[area], s.smoothness)

            t1 = time.monotonic()
            frames = [t for t in frames if t1 - t < 2.0] + [t1]
            with self._lock:
                self._glides = glides
                self._screen_level = found[s.area].screen_level
                self._frame_ms = (t1 - t0) * 1000.0
                self._fps = len(frames) / 2.0
            self._stop.wait(max(0.0, period - (t1 - t0)))

        try:
            grabber.close()
        except Exception:
            pass
