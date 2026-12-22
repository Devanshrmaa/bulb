"""Drive Tuya-based smart bulbs (Wipro, Havells DigiTap, ...) over the local network with tinytuya.

Each bulb gets its own worker thread so a slow or offline bulb never stalls
screen capture or the other bulbs. While syncing, it sends the colour of that
very moment on an even beat, without waiting for each reply (``nowait=True``),
but it holds back while a bulb still has earlier colours to carry out. By default
colours go to the bulb's *music mode* channel (DP 28 on most Tuya bulbs), built for
rapid colour changes and fades smoothly between them. Bulbs without music mode
get plain colour mode instead; the control panel can force either one.
"""

from __future__ import annotations

import contextlib
import logging
import select
import threading
import time
from collections import deque
from dataclasses import dataclass, field

try:
    import tinytuya
    from tinytuya.core import command_types, message_helper
except ImportError:  # pragma: no cover - reported nicely at start-up
    tinytuya = None

from .color import RGB, WARM_WHITE, Glide, to_hex

log = logging.getLogger("screen_sync.bulbs")

# Finding a bulb's IP listens for its UDP broadcasts; do one bulb at a time.
_DISCOVERY_LOCK = threading.Lock()
_NO_LOCK = contextlib.nullcontext()

METHODS = ("auto", "music", "colour")
TRANSITIONS = ("fade", "jump")

# Hints for the tinytuya error codes people actually hit during setup.
_ERROR_HINTS = {
    "901": "can't reach the bulb: check its IP address and that this computer is on the same Wi-Fi",
    "902": "the bulb did not answer in time: check its IP address",
    "904": "the bulb rejected the message: the local key or protocol version is probably wrong",
    "905": "the bulb seems to be offline",
    "914": "wrong local key or protocol version. The key changes every time the bulb is re-paired, "
           "so run 'Set up bulbs' again",
}


class BulbError(RuntimeError):
    pass


@dataclass
class BulbConfig:
    id: str
    key: str
    name: str = ""
    ip: str = "Auto"
    version: float | None = None
    area: str | None = None        # None -> use the global area setting
    method: str = "auto"           # auto | music | colour
    bulb_type: str | None = None   # force tinytuya bulb type "A"/"B"/"C" if detection fails
    port: int = 6668
    enabled: bool = True

    @property
    def label(self) -> str:
        return self.name or self.id[-6:]


@dataclass
class _Stats:
    sends: deque = field(default_factory=lambda: deque(maxlen=64))

    def mark(self) -> None:
        self.sends.append(time.monotonic())

    def rate(self, window: float = 2.0) -> float:
        now = time.monotonic()
        recent = [t for t in self.sends if now - t <= window]
        return len(recent) / window


def _error_text(res: dict) -> str:
    code = str(res.get("Err", ""))
    text = str(res.get("Error", "unknown error"))
    hint = _ERROR_HINTS.get(code)
    return f"{text} (code {code}): {hint}" if hint else f"{text} (code {code})"


class Bulb:
    """One bulb, one thread. ``glide`` holds the colour to show while streaming.
    Thread-safe public methods: set_streaming, request_test, snapshot, shutdown."""

    HEARTBEAT_EVERY = 9.0
    REASSERT_MODE_EVERY = 20.0
    MAX_PENDING = 2      # commands a bulb may still be working on before it gets another colour
    REPLY_TIMEOUT = 0.5  # stop waiting for confirmations after this long

    def __init__(self, cfg: BulbConfig, get_settings) -> None:
        self.cfg = cfg
        self.glide = Glide()
        self._get_settings = get_settings
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._dev = None
        self._want_stream = False
        self._streaming = False
        self._restore: dict = {}
        self._restore_on_exit = True
        self._test_requested = False
        self._method_override: str | None = None
        self._music_ok: bool | None = None  # None until the bulb has shown whether it has music mode
        self._next_send_at = 0.0
        self._last_send_at = 0.0
        self._inbox = b""
        self._pending: deque[str] = deque()  # commands the bulb hasn't confirmed yet: "mode" or "colour"
        self._confirms: bool | None = None  # does it confirm colours? None until the first one shows it
        self._last_activity = 0.0
        self._last_mode_at = 0.0
        self._last_sent: RGB | None = None
        self._stats = _Stats()
        self.state = "idle"
        self.error = ""
        self.method: str | None = None
        self.bulb_type: str | None = None
        self.address = cfg.ip
        self.version = cfg.version

    # ------------------------------------------------------------------ API
    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name=f"bulb-{self.cfg.label}", daemon=True)
            self._thread.start()

    def set_streaming(self, on: bool) -> None:
        self._want_stream = on
        self._wake.set()

    def set_method(self, method: str) -> None:
        if method not in METHODS:
            raise ValueError(f"method must be one of {METHODS}")
        self.cfg.method = method
        self._method_override = method
        self._wake.set()

    def request_test(self) -> None:
        self._test_requested = True
        self._wake.set()

    def shutdown(self, restore: bool = True, timeout: float = 6.0) -> None:
        self._restore_on_exit = restore
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)

    def snapshot(self) -> dict:
        return {
            "id": self.cfg.id,
            "name": self.cfg.label,
            "state": self.state,
            "error": self.error,
            "method": self.method,
            "configured_method": self.cfg.method,
            "bulb_type": self.bulb_type,
            "address": self.address,
            "version": self.version,
            "area": self.cfg.area,
            "rate": round(self._stats.rate(), 1),
            "colour": to_hex(self._last_sent) if self._last_sent else None,
        }

    # -------------------------------------------------------------- worker
    def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            if self._dev is None:
                if not self._connect():
                    self._stop.wait(backoff)
                    backoff = min(backoff * 2, 20.0)
                    continue
                backoff = 1.0
            try:
                self._step()
            except Exception as exc:  # keep the thread alive, reconnect later
                self._fail(exc)
        self._finish()

    def _connect(self) -> bool:
        if tinytuya is None:
            self.state, self.error = "error", "The 'tinytuya' package is missing: pip install -r requirements.txt"
            return False
        cfg = self.cfg
        self.state, self.error = "connecting", ""
        address = (cfg.ip or "Auto").strip() or "Auto"
        version = cfg.version
        if address != "Auto" and not version:
            version = 3.3  # most Wipro bulbs; the wizard's devices.json has the exact value
        try:
            if address == "Auto":
                self.address = "searching…"
            with _DISCOVERY_LOCK if address == "Auto" else _NO_LOCK:
                dev = tinytuya.BulbDevice(
                    cfg.id, address=address, local_key=cfg.key, version=version, port=cfg.port,
                    connection_timeout=3, connection_retry_limit=1, connection_retry_delay=1,
                )
            if cfg.bulb_type:
                dev.set_bulb_type(cfg.bulb_type)
            dev.set_socketPersistent(True)
            if hasattr(dev, "set_sendRetryLimit"):
                dev.set_sendRetryLimit(0)
            status = dev.status()
            if not isinstance(status, dict) or status.get("Error"):
                raise BulbError(_error_text(status) if isinstance(status, dict) else "no reply from bulb")
            if not dev.bulb_configured:
                dev.detect_bulb(status)
            if not dev.bulb_configured:
                raise BulbError("this device does not look like a bulb (unknown data points)")
            self.bulb_type = dev.bulb_type
            self.method = self._pick_method(dev)
        except Exception as exc:
            msg = str(exc)
            if "Unable to find device" in msg:
                msg = ("bulb not found on this network: check that it is switched on and on the same Wi-Fi "
                       "as this computer (or put its IP address in config.json)")
            self.state, self.error = "error", msg
            log.warning("[%s] connect failed: %s", cfg.label, msg)
            return False

        self._dev = dev
        self.address = dev.address
        self.version = getattr(dev, "version", version)
        self.state = "ready"
        self._last_activity = time.monotonic()
        log.info("[%s] connected at %s (protocol %s, type %s, %s mode)",
                 cfg.label, self.address, self.version, self.bulb_type, self.method)
        return True

    def _pick_method(self, dev) -> str:
        dps = dev.dpset
        wanted = self.cfg.method
        if wanted == "music" and dps.get("music"):
            return "music"
        if wanted == "colour" and dps.get("colour"):
            return "colour"
        # tinytuya lists a music channel for every type A and B bulb, whether or not
        # it has one. Type A is the older generation, where that channel is a scene.
        if dps.get("music") and dev.bulb_type != "A" and self._music_ok is not False:
            return "music"
        if dps.get("colour"):
            return "colour"
        raise BulbError("this bulb only does white light, so it can't follow the colours on screen")

    def _step(self) -> None:
        pause = self._next_send_at - time.monotonic() if self._streaming else 1.0
        if pause > 0:
            self._wake.wait(timeout=pause)
        self._wake.clear()
        if self._stop.is_set():
            return

        if self._method_override is not None:
            self._method_override = None
            new_method = self._pick_method(self._dev)
            if new_method != self.method:
                self.method = new_method
                self._last_sent = None  # send the colour again, in the new mode
                if self._streaming:
                    self._start_mode()

        if self._test_requested:
            self._test_requested = False
            self._run_test()

        if self._want_stream and not self._streaming:
            self._begin_stream()
        elif not self._want_stream and self._streaming:
            self._end_stream()

        if self._streaming:
            self._stream()
        else:
            self._drain()
        if time.monotonic() - self._last_activity > self.HEARTBEAT_EVERY:
            self._check(self._dev.heartbeat(nowait=True))
            self._last_activity = time.monotonic()

    def _stream(self) -> None:
        """Send the colour of this very moment, if it's time and the bulb is ready for it."""
        now = time.monotonic()
        if now < self._next_send_at:
            return  # woken up for something else
        confirmed = self._drain()  # also catches a dropped connection before sending into it
        if not self._ready(confirmed):
            self._next_send_at = now + 0.02
            return
        settings = self._get_settings()
        self._next_send_at = now + 1.0 / settings.max_updates_per_second
        if self._last_mode_at == 0.0:
            self._enter_mode()
        colour = self.glide.now()
        if colour is not None and self._changed(colour):
            self._send_colour(colour, settings.transition)
        if time.monotonic() - self._last_mode_at > self.REASSERT_MODE_EVERY:
            self._enter_mode()  # in case someone changed the bulb from the phone app

    def _ready(self, confirmed: int) -> bool:
        """Can the bulb take another colour, now that it confirmed this many commands?

        A colour sent while it's still busy only queues up inside the bulb, and the
        light falls behind the screen. Bulbs that don't confirm colours can't tell us,
        so they just get the usual rate.
        """
        for _ in range(confirmed):  # they come back in the order the commands were sent
            if not self._pending or self._pending.popleft() == "colour":
                self._confirms = True
        if self._confirms is False:
            return True
        if self._pending and time.monotonic() - self._last_activity > self.REPLY_TIMEOUT:
            self._pending.clear()
            self._confirms = False  # until it confirms a colour after all
        return len(self._pending) < self.MAX_PENDING

    # ------------------------------------------------------------- helpers
    def _check(self, res) -> None:
        if isinstance(res, dict) and res.get("Error"):
            raise BulbError(_error_text(res))

    def _drain(self) -> int:
        """Read what the bulb sent back, so the socket buffer never fills up, and notice
        when it has closed the connection (they drop idle ones). Returns how many
        commands it confirmed."""
        sock = getattr(self._dev, "socket", None)
        if sock is None:
            return 0
        try:
            while select.select([sock], [], [], 0)[0]:
                data = sock.recv(65536)
                if not data:
                    self._connection_lost()
                    return 0
                self._inbox += data
        except (OSError, ValueError):
            self._connection_lost()
            return 0
        confirmed = 0
        while len(self._inbox) >= 18:  # the longest header
            try:
                head = message_helper.parse_header(self._inbox)
            except Exception:
                self._inbox = b""  # not the start of a message: carry on with the next one
                break
            if len(self._inbox) < head.total_length:
                break
            self._inbox = self._inbox[head.total_length:]
            confirmed += head.cmd in (command_types.CONTROL, command_types.CONTROL_NEW)
        return confirmed

    def _hang_up(self) -> None:
        self._dev.close()
        self._inbox = b""
        self._pending.clear()

    def _connection_lost(self) -> None:
        # The next command reconnects automatically. Whatever was sent just
        # before the drop may never have arrived, so send the colour and mode again.
        self._hang_up()
        self._last_sent = None
        self._last_mode_at = 0.0

    def _fresh(self) -> None:
        """Start a blocking request on a clean connection (no stale replies queued)."""
        self._drain()
        self._hang_up()

    def _dp(self, name: str):
        return self._dev.dpset.get(name)

    def _read_state(self) -> dict:
        self._fresh()
        status = self._dev.status()
        if not isinstance(status, dict) or "dps" not in status:
            return {}
        dps = status["dps"]
        keep = {}
        for name in ("switch", "mode", "brightness", "colourtemp", "colour"):
            dp = self._dp(name)
            if dp and dp in dps:
                keep[dp] = dps[dp]
        return keep

    def _write_state(self, values: dict) -> None:
        if not values:
            return
        self._fresh()
        self._check(self._dev.set_multiple_values(values))

    def _enter_mode(self) -> None:
        values = {}
        if self._dp("switch"):
            values[self._dp("switch")] = True
        if self._dp("mode"):
            values[self._dp("mode")] = "music" if self.method == "music" else "colour"
        if values:
            self._check(self._dev.set_multiple_values(values, nowait=True))
            self._pending.append("mode")
        self._last_mode_at = self._last_activity = time.monotonic()

    def _start_mode(self) -> None:
        """Enter the bulb's mode, and make sure music mode really took.

        Bulbs without music mode ignore the request without an error, and would
        stay white while we stream colours at them. So unless music mode was
        chosen by hand, read the mode back once and fall back to colour mode.
        """
        self._enter_mode()
        if self.method != "music" or self.cfg.method == "music" or self._music_ok:
            return
        mode = None
        for pause in (0.3, 0.7):  # a slow bulb gets a second look
            if self._stop.wait(pause):
                return
            mode = self._read_state().get(self._dp("mode"))
            if mode == "music":
                self._music_ok = True
                return
        if mode is None:
            return  # no answer, so we can't tell: keep going and check again next time
        self._music_ok = False
        log.info("[%s] no music mode on this bulb (it stayed in %r): using colour mode", self.cfg.label, mode)
        self.method = self._pick_method(self._dev)
        self._enter_mode()

    def _floor(self, rgb: RGB) -> tuple[float, float, float]:
        dps = self._dev.dpset
        vmin = (dps.get("value_min") or 10) / float(dps.get("value_max") or 1000) + 0.003
        r, g, b = (min(1.0, max(0.0, c)) for c in rgb)
        peak = max(r, g, b)
        if peak <= 1e-6:
            r, g, b = WARM_WHITE
            peak = 1.0
        if peak < vmin:
            scale = vmin / peak
            r, g, b = r * scale, g * scale, b * scale
        return r, g, b

    def _changed(self, rgb: RGB) -> bool:
        if self._last_sent is None:
            return True
        return max(abs(a - b) for a, b in zip(rgb, self._last_sent)) > 0.002

    def _send_colour(self, rgb: RGB, transition: str = "fade") -> None:
        r, g, b = self._floor(rgb)
        dev = self._dev
        if self.method == "music":
            mode = dev.MUSIC_TRANSITION_JUMP if transition == "jump" else dev.MUSIC_TRANSITION_FADE
            res = dev.set_music_colour(mode, r * 255.0, g * 255.0, b * 255.0, nowait=True)
        else:
            hexval = dev.rgb_to_hexvalue(r * 255.0, g * 255.0, b * 255.0, dev.dpset["value_hexformat"])
            res = dev.set_value(self._dp("colour"), hexval, nowait=True)
        self._check(res)
        if self._confirms is not False:
            self._pending.append("colour")
        self._last_sent = (r, g, b)
        self._last_send_at = self._last_activity = time.monotonic()
        self._stats.mark()

    def _begin_stream(self) -> None:
        if not self._restore:
            self._restore = self._read_state()
        self._start_mode()
        self._streaming = True
        self._last_sent = None
        self.state = "live"
        log.info("[%s] syncing (%s mode)", self.cfg.label, self.method)

    def _end_stream(self) -> None:
        self._streaming = False
        self.state = "ready"
        if self._restore:
            self._write_state(self._restore)
            log.info("[%s] restored previous light", self.cfg.label)
        self._restore = {}

    def _run_test(self) -> None:
        log.info("[%s] test: red, green, blue", self.cfg.label)
        before = {} if self._streaming else self._read_state()
        self._start_mode()
        for colour in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
            self._send_colour(colour, "jump")
            if self._stop.wait(0.8):
                break
        self._last_sent = None
        if before:
            self._write_state(before)

    def _fail(self, exc: Exception) -> None:
        self.state, self.error = "error", str(exc)
        log.warning("[%s] %s (reconnecting)", self.cfg.label, exc)
        try:
            if self._dev is not None:
                self._hang_up()
        finally:
            self._dev = None
            self._streaming = False  # re-enter music/colour mode after reconnecting
        self._stop.wait(1.0)

    def _finish(self) -> None:
        try:
            if self._dev is not None and self._restore_on_exit and self._restore:
                self._write_state(self._restore)
                log.info("[%s] restored previous light", self.cfg.label)
        except Exception as exc:
            log.warning("[%s] could not restore the light: %s", self.cfg.label, exc)
        finally:
            if self._dev is not None:
                self._dev.close()
            self._dev = None
            self.state = "stopped"
