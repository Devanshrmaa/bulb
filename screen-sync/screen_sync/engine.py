"""The capture -> colour -> bulbs loop."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, replace

from .bulbs import Bulb
from .capture import ScreenGrabber
from .color import Smoother, analyse, to_hex
from .config import SyncSettings

log = logging.getLogger("screen_sync.engine")

PREVIEW_FPS = 4.0  # screen reads per second while paused (panel preview only)


class Engine:
    def __init__(self, settings: SyncSettings, bulbs: list[Bulb], grabber_factory=ScreenGrabber) -> None:
        self.settings = settings
        self.bulbs = bulbs
        self._grabber_factory = grabber_factory
        self._syncing = False
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._colours: dict[str, tuple[float, float, float]] = {}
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

    def set_bulbs(self, bulbs: list[Bulb]) -> None:
        """Swap in a new set of bulbs (after the in-app setup found them)."""
        old, self.bulbs = self.bulbs, list(bulbs)
        for b in old:
            b.shutdown(restore=True)
        for b in self.bulbs:
            b.start()
            b.set_streaming(self._syncing)
        log.info("now driving %d bulb(s)", len(self.bulbs))

    def find_bulb(self, bulb_id: str) -> Bulb | None:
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
            colours = {k: to_hex(v) for k, v in self._colours.items()}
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
        smoothers: dict[str, Smoother] = {}
        last = time.monotonic()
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

            dt, last = t0 - last, t0
            areas = {s.area} | {area for _, area in targets}
            out = {}
            level = 0.0
            for area in areas:
                a = analyse(frame, replace(s, area=area))
                out[area] = smoothers.setdefault(area, Smoother()).update(a, dt, s.smoothness)
                if area == s.area:
                    level = a.screen_level

            if self._syncing:
                for b, area in targets:
                    b.push(out[area])

            t1 = time.monotonic()
            frames = [t for t in frames if t1 - t < 2.0] + [t1]
            with self._lock:
                self._colours = out
                self._screen_level = level
                self._frame_ms = (t1 - t0) * 1000.0
                self._fps = len(frames) / 2.0
            self._stop.wait(max(0.0, period - (t1 - t0)))

        try:
            grabber.close()
        except Exception:
            pass
