"""Drive Bluetooth LED strips: the ones you control with the Magic-Lantern app, and close relatives.

These strips (they call themselves MELK-..., ELK-BLEDOM, LEDBLE...) take 9-byte commands,
without pairing or a password. The commands below are the ones the phone app sends. The
whole strip shows one colour at a time.

Two things differ from the Wi-Fi bulbs. A strip can't tell what it was showing before, so
there is no earlier light to put back: its card says what to show when syncing pauses. And
it talks to one app at a time, so while syncing is paused it is let go for the phone app.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import time
from dataclasses import dataclass

try:
    import bleak
except ImportError:  # reported when a strip is searched for or used
    bleak = None
try:
    from objc import autorelease_pool
except ImportError:  # not a Mac
    autorelease_pool = contextlib.nullcontext

from .color import AREAS, RGB, WARM_WHITE, Glide
from .lights import Light

log = logging.getLogger("screen_sync.strips")

RESTS = ("warm", "off", "keep")
ORDERS = ("rgb", "rbg", "grb", "gbr", "brg", "bgr")

NAMES = ("MELK", "ELK", "LED", "OA", "XROCKER")  # how these strips' names start
SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
WRITE_TO = ("0000fff3-0000-1000-8000-00805f9b34fb",  # the characteristic that takes commands
            "0000ffe1-0000-1000-8000-00805f9b34fb")  # the same on LEDBLE strips

ASK_FOR = 45.0  # how long to wait for the user to answer macOS's question about Bluetooth

NOT_REACHED = ("Can't reach the strip. Check that it's switched on and near this computer, and close its app "
               "on your phone: a strip talks to one app at a time")
NOT_ALLOWED = ("Ambient Sync isn't allowed to use Bluetooth. Turn it on in System Settings → "
               "Privacy & Security → Bluetooth")


class StripError(RuntimeError):
    """A problem the user can do something about. ``fix`` names the settings page that helps."""

    def __init__(self, message: str, fix: str = "") -> None:
        super().__init__(message)
        self.fix = fix


class NotAStrip(StripError):
    pass


# ------------------------------------------------------------------ commands
def _command(*body: int) -> bytes:
    return bytes((0x7E, *body, 0xEF))


TURN_ON = _command(0x04, 0x04, 0xF0, 0x00, 0x01, 0xFF, 0x00)
TURN_OFF = _command(0x04, 0x04, 0x00, 0x00, 0x00, 0xFF, 0x00)
FULL_BRIGHTNESS = _command(0x04, 0x01, 100, 0x01, 0xFF, 0xFF, 0x00)


def set_clock(now: time.struct_time) -> bytes:
    """The phone app starts with this one: strips can switch themselves on and off at set times."""
    return _command(0x07, 0x83, now.tm_hour, now.tm_min, now.tm_sec, now.tm_wday + 1, 0xFF)


def show(rgb: RGB, order: str = "rgb") -> bytes:
    """Show a colour, given as how much light each LED gives (0..1)."""
    level = {name: round(min(1.0, max(0.0, c)) * 255) for name, c in zip("rgb", rgb)}
    return _command(0x07, 0x05, 0x03, *(level[name] for name in order), 0x10)


# ------------------------------------------------------------------- finding
@dataclass
class Nearby:
    address: str   # on a Mac, an ID that only means something on this Mac
    name: str
    signal: int    # dBm: about -40 right next to it, -90 barely there
    is_strip: bool  # its name or service is one these strips use


def _explain(exc: Exception) -> StripError:
    """Put a Bluetooth error in words the user can act on."""
    if isinstance(exc, StripError):
        return exc
    if isinstance(exc, bleak.exc.BleakBluetoothNotAvailableError):
        reason = exc.reason.name
        if reason.startswith("DENIED"):
            return StripError(NOT_ALLOWED, fix="bluetooth")
        if reason == "POWERED_OFF":
            return StripError("Bluetooth is off. Turn it on in System Settings → Bluetooth")
        if reason == "NO_BLUETOOTH":
            return StripError("This computer has no Bluetooth")
        return StripError(f"Bluetooth isn't ready: {exc.args[0]}")
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return StripError(NOT_REACHED)
    return StripError(f"Bluetooth problem: {exc or type(exc).__name__}")


async def _scan(scan, seconds: float):
    """Run a scan of ``seconds``. macOS holds the app's first one until the user allows Bluetooth."""
    try:
        return await asyncio.wait_for(scan, seconds + ASK_FOR)
    except (TimeoutError, asyncio.TimeoutError):
        raise StripError("Bluetooth didn't start. If macOS asks whether Ambient Sync may use Bluetooth, "
                         "click Allow and try again", fix="bluetooth") from None


def _need_bleak() -> None:
    if bleak is None:
        raise StripError("The 'bleak' package is missing: pip install -r requirements.txt")


def search(seconds: float = 6.0) -> list[Nearby]:
    """Look for Bluetooth devices nearby: strips first, then by how close they are."""
    _need_bleak()

    async def look() -> dict:
        return await _scan(bleak.BleakScanner.discover(timeout=seconds, return_adv=True), seconds)

    try:
        seen = asyncio.run(look())
    except Exception as exc:
        raise _explain(exc) from exc
    nearby = []
    for device, adv in seen.values():
        name = " ".join((adv.local_name or device.name or "").split())
        if name:
            is_strip = name.upper().startswith(NAMES) or SERVICE in adv.service_uuids
            nearby.append(Nearby(device.address, name, adv.rssi, is_strip))
    return sorted(nearby, key=lambda n: (not n.is_strip, -n.signal))


# -------------------------------------------------------------------- driver
@dataclass
class StripConfig:
    address: str
    model: str = ""           # the name it goes by on Bluetooth, like "MELK-OA21"
    name: str = "LED strip"
    area: str | None = None   # None -> use the global area setting
    rest: str = "warm"        # when paused: soft "warm" white, "off", or "keep" the last colour
    order: str = "rgb"        # some strips are wired with their colours swapped

    @property
    def id(self) -> str:
        return "strip-" + re.sub(r"[^0-9a-z]+", "-", self.address.lower())

    @property
    def label(self) -> str:
        return self.name


class Strip(Light):
    """One LED strip."""

    kind = "strip"
    CHOICES = {"area": (None, *AREAS), "rest": RESTS, "order": ORDERS}
    FIND_FOR = 10.0      # how long to look for the strip, and then to wait for it to connect
    SETTLE = 0.1         # pause after a command that isn't a colour of the stream
    REPEAT_EVERY = 2.0   # send an unchanged colour again, in case one got lost on the way
    LET_GO_AFTER = 10.0  # when paused, stay connected this long in case syncing starts again

    def __init__(self, cfg: StripConfig, get_settings) -> None:
        super().__init__(cfg, get_settings)
        self._loop: asyncio.AbstractEventLoop | None = None  # runs only during a call, see _call
        self._device = None
        self._client = None
        self._port = None       # the characteristic that takes the commands
        self._confirms = True   # False once the strip turned out not to confirm commands
        self._showing = b""     # the last colour command
        self._last_write_at = 0.0
        # The paused light it was given. "" while it shows our colours, None if it never has.
        self._resting: str | None = None
        self.fix = ""
        self.state = "standby"

    def snapshot(self) -> dict:
        return {**super().snapshot(), "model": self.cfg.model, "fix": self.fix}

    # -------------------------------------------------------------- worker
    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        misses = 0
        while not self._stop.is_set():
            try:
                self._step()
                misses = 0
            except Exception as exc:
                if self._stop.is_set():
                    break
                misses += 1
                self._stop.wait(self._fail(exc, misses))
        self._finish()
        self._loop.close()

    def _step(self) -> None:
        if self._streaming:
            pause = self._next_send_at - time.monotonic()
        else:
            pause = 0.0 if self._want_stream or self._test_requested else 1.0
        if pause > 0:
            self._wake.wait(pause)
        self._wake.clear()
        if self._stop.is_set():
            return

        flash, self._test_requested = self._test_requested, False
        if not flash and not self._want_stream:
            self._streaming = False
            if self._resting not in (None, self.cfg.rest):
                self._rest()
            elif self._client is not None and time.monotonic() - self._last_write_at > self.LET_GO_AFTER:
                self._hang_up()
            return

        if not self._streaming:
            self._reach()
        if flash:
            self._flash()
        if self._want_stream:
            if not self._streaming:
                self._turn_on()
                self._streaming = True
                self.state = "live"
                log.info("[%s] syncing", self.cfg.label)
            self._stream()

    def _stream(self) -> None:
        """Send the colour of this very moment, if it's time."""
        now = time.monotonic()
        if now < self._next_send_at:
            return  # woken up for something else
        # A strip doesn't fade by itself like a bulb does, so it gets twice as many, smaller steps.
        self._next_send_at = now + 0.5 / self._get_settings().max_updates_per_second
        light = self.glide.now(linear=True)
        if light is None:
            return
        command = show(light, self.cfg.order)
        if command != self._showing or now - self._last_write_at > self.REPEAT_EVERY:
            self._send(command)
            self._showing = command
            self._last_sent = self.glide.now()
            self._stats.mark()

    # -------------------------------------------------------------- lights
    def _turn_on(self) -> None:
        self._resting = ""
        for command in (TURN_ON, FULL_BRIGHTNESS):  # colours carry their own brightness
            self._send(command)
            time.sleep(self.SETTLE)
        self._showing = b""

    def _flash(self) -> None:
        log.info("[%s] test: red, green, blue", self.cfg.label)
        self._turn_on()
        for rgb in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0)):
            self._send(show(rgb, self.cfg.order))
            self._last_sent = rgb
            if self._stop.wait(0.8):
                return

    def _rest(self) -> None:
        """Syncing paused, or the app is quitting: give the strip its paused light."""
        rest = self.cfg.rest
        if rest != "keep":
            self._reach()
            if rest == "off":
                commands, self._last_sent = (show((0.0, 0.0, 0.0)), TURN_OFF), None  # some only know one of these
            else:
                glow = tuple(0.5 * c ** Glide.GAMMA for c in WARM_WHITE)
                commands, self._last_sent = (TURN_ON, show(glow, self.cfg.order)), WARM_WHITE
            for command in commands:
                self._send(command)
                time.sleep(self.SETTLE)
        self._resting = rest
        self.state = "standby"
        log.info("[%s] paused (%s)", self.cfg.label, rest)

    # ----------------------------------------------------------- Bluetooth
    def _call(self, call, timeout: float, until_quit: bool = False):
        """Run one Bluetooth call to its end, for at most ``timeout`` seconds."""
        async def limited():
            task = asyncio.ensure_future(call)
            end = self._loop.time() + timeout
            while not task.done():
                if self._loop.time() > end or (until_quit and self._stop.is_set()):
                    task.cancel()
                    await asyncio.wait({task}, timeout=2.0)  # it may have to hang up first
                    raise TimeoutError
                await asyncio.wait({task}, timeout=0.1)
            return task.result()

        with autorelease_pool():  # this thread never ends, so macOS wouldn't tidy up after each call
            return self._loop.run_until_complete(limited())

    def _reach(self) -> None:
        """Connect, unless it still is from before."""
        if self._client is not None and not self._client.is_connected:
            self._hang_up()
        if self._client is None:
            self._connect()

    def _connect(self) -> None:
        _need_bleak()
        self.state = "connecting"
        device, self._device = self._device, None  # if it doesn't connect, look for it again next time
        if device is None:
            find = bleak.BleakScanner.find_device_by_address(self.cfg.address, timeout=self.FIND_FOR)
            device = self._call(_scan(find, self.FIND_FOR), 2 * self.FIND_FOR + ASK_FOR, until_quit=True)
            if device is None:
                raise StripError(NOT_REACHED)
        self._client = client = bleak.BleakClient(device, timeout=self.FIND_FOR)
        self._call(client.connect(), 1.5 * self.FIND_FOR, until_quit=True)
        self._device = device
        ports = {port.uuid: port for port in client.services.characteristics.values()}
        self._port = next((ports[uuid] for uuid in WRITE_TO if uuid in ports), None)
        if self._port is None:
            log.info("[%s] %s only offers %s", self.cfg.label, self.cfg.model or "the strip",  # to support it one day
                     ", ".join(f"{uuid} ({'/'.join(port.properties)})" for uuid, port in ports.items()) or "nothing")
            raise NotAStrip("This Bluetooth device isn't an LED strip that Ambient Sync can control. "
                            "Remove it and search again")
        if "write" not in self._port.properties:
            self._confirms = False
        log.info("[%s] connected to %s over Bluetooth (%s)", self.cfg.label, self.cfg.model or "the strip",
                 "confirms commands" if self._confirms else "doesn't confirm commands")
        self._send(set_clock(time.localtime()))
        time.sleep(self.SETTLE)
        self.state, self.error, self.fix = "ready", "", ""

    def _send(self, command: bytes) -> None:
        if not self._client.is_connected:
            raise StripError("The strip dropped the connection")
        try:
            self._call(self._client.write_gatt_char(self._port, command, response=self._confirms), 2.0)
        except Exception:
            if "write-without-response" in self._port.properties:
                self._confirms = False  # some say they confirm commands but don't: stop asking for that
            raise
        self._last_write_at = time.monotonic()

    def _hang_up(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            try:
                self._call(client.disconnect(), 3.0)
            except Exception as exc:
                log.debug("[%s] hanging up: %r", self.cfg.label, exc)

    def _fail(self, exc: Exception, misses: int) -> float:
        """Note what went wrong. Returns how long to wait before trying again."""
        dropped, self._streaming = self._streaming, False
        self._hang_up()
        problem = _explain(exc)
        if dropped:  # strips do that now and then: connect again before calling it a problem
            self.state = "connecting"
            log.info("[%s] lost the connection (%s), connecting again", self.cfg.label, exc or type(exc).__name__)
            return 0.2
        self.state, self.error, self.fix = "error", str(problem), problem.fix
        log.warning("[%s] %s", self.cfg.label, problem)
        if self._resting == "" and not self._want_stream:
            self._resting = self.cfg.rest  # couldn't give it its paused light: don't keep trying
        return 60.0 if isinstance(exc, NotAStrip) else min(2.0 ** misses, 15.0)

    def _finish(self) -> None:
        try:
            if self._client is not None and self._restore_on_exit and self._resting == "":
                self._rest()
        except Exception as exc:
            log.warning("[%s] could not set the paused light: %r", self.cfg.label, exc)
        self._hang_up()
        self.state = "stopped"
