"""What every light has in common, whether it's a Wi-Fi bulb or a Bluetooth LED strip."""

from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field

from .color import RGB, Glide, to_hex


@dataclass
class _Stats:
    sends: deque = field(default_factory=lambda: deque(maxlen=64))

    def mark(self) -> None:
        self.sends.append(time.monotonic())

    def rate(self, window: float = 2.0) -> float:
        now = time.monotonic()
        recent = [t for t in self.sends if now - t <= window]
        return len(recent) / window


class Light:
    """One light with a thread of its own, so a slow or offline one never stalls the
    screen capture or the other lights. ``glide`` holds the colour to show while syncing.

    Subclasses do the talking to the light in ``_run``, the thread's body.
    Everything without an underscore can be called from any thread.
    """

    kind = ""
    CHOICES: dict[str, tuple] = {}  # this light's own settings on its card, and the values they take

    def __init__(self, cfg, get_settings) -> None:
        self.cfg = cfg
        self.glide = Glide()
        self._get_settings = get_settings
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._want_stream = False
        self._streaming = False
        self._test_requested = False
        self._restore_on_exit = True
        self._next_send_at = 0.0
        self._last_sent: RGB | None = None
        self._stats = _Stats()
        self.state = "idle"
        self.error = ""

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name=f"{self.kind}-{self.cfg.label}", daemon=True)
            self._thread.start()

    def set_streaming(self, on: bool) -> None:
        self._want_stream = on
        self._wake.set()

    def request_test(self) -> None:
        self._test_requested = True
        self._wake.set()

    def choose(self, name: str, value) -> None:
        """Change one of this light's own settings."""
        if name not in self.CHOICES:
            raise ValueError(f"{self.cfg.label} has no setting called {name!r}")
        if value not in self.CHOICES[name]:
            raise ValueError(f"{name} must be one of {', '.join(str(v) for v in self.CHOICES[name] if v)}")
        setattr(self.cfg, name, value)
        self._wake.set()

    def choices(self) -> dict:
        return {name: getattr(self.cfg, name) for name in self.CHOICES}

    def shutdown(self, restore: bool = True, timeout: float = 6.0) -> None:
        self._restore_on_exit = restore
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def snapshot(self) -> dict:
        return {
            "id": self.cfg.id,
            "kind": self.kind,
            "name": self.cfg.label,
            "state": self.state,
            "error": self.error,
            "choices": self.choices(),
            "rate": round(self._stats.rate(), 1),
            "colour": to_hex(self._last_sent) if self._last_sent else None,
        }

    def _run(self) -> None:
        raise NotImplementedError
