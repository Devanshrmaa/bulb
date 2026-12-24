"""Command-line entry point: python -m screen_sync (or python ambient.py)."""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time
import webbrowser

from . import __version__
from .bulbs import Bulb
from .config import load_bulbs, load_settings, save_settings
from .lights import Light
from .paths import FROZEN, data_dir
from .strip_setup import StripSetup, load_strips
from .strips import Strip, StripConfig, StripError, search

log = logging.getLogger("screen_sync")


def _parse_args(argv=None):
    home = data_dir()
    ap = argparse.ArgumentParser(
        prog="ambient",
        description="Make your smart bulbs and LED strips follow the colours on your screen.",
    )
    ap.add_argument("--config", default=os.path.join(home, "config.json"),
                    help="bulb list you wrote (default: config.json in the app's folder)")
    ap.add_argument("--devices", default=os.path.join(home, "devices.json"),
                    help="devices.json from the in-app setup or 'python -m tinytuya wizard'")
    ap.add_argument("--strips", default=os.path.join(home, "strips.json"),
                    help="the LED strips you added in the control panel")
    ap.add_argument("--settings", default=os.path.join(home, "settings.json"),
                    help="where the control panel saves your settings")
    ap.add_argument("--port", type=int, default=8765, help="control panel port (default 8765)")
    ap.add_argument("--no-ui", action="store_true", help="no control panel, just sync until Ctrl+C")
    ap.add_argument("--no-browser", action="store_true", help="don't open the control panel automatically")
    ap.add_argument("--no-menubar", action="store_true", help="macOS: don't show the menu-bar icon")
    ap.add_argument("--paused", action="store_true", help="start paused (press Start in the panel)")
    ap.add_argument("--dry-run", action="store_true", help="ignore your lights; only show the colour in the panel")
    ap.add_argument("--test", action="store_true", help="flash each bulb red, green, blue, then exit")
    ap.add_argument("--find-strips", action="store_true", help="list the Bluetooth LED strips nearby, then exit")
    ap.add_argument("--list-monitors", action="store_true", help="print the screens you can capture, then exit")
    ap.add_argument("-v", "--verbose", action="store_true", help="show debug logs")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    if argv is None:
        # Finder adds -psn_... to apps launched on older macOS; ignore it.
        argv = [a for a in sys.argv[1:] if not a.startswith("-psn_")]
    return ap.parse_args(argv)


def _setup_logging(verbose: bool) -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if FROZEN:
        # A double-clicked app has no console: keep a small log file instead.
        handlers.append(logging.handlers.RotatingFileHandler(
            os.path.join(data_dir(), "ambient-sync.log"), maxBytes=512_000, backupCount=1, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s  %(message)s", datefmt="%H:%M:%S", handlers=handlers)
    if not verbose:
        logging.getLogger("tinytuya").setLevel(logging.WARNING)


def _check_dependencies() -> None:
    missing = []
    for mod in ("numpy", "mss", "tinytuya"):
        try:
            __import__(mod)
        except ImportError as exc:
            missing.append(f"{mod} ({exc})")
    if missing:
        msg = ("Missing packages: " + "; ".join(missing) +
               "\nInstall them with:  python -m pip install -r requirements.txt")
        log.error(msg)
        sys.exit(msg)


def _once(fn):
    """Wrap fn so it runs at most once; a second caller waits until the first has finished."""
    lock = threading.Lock()
    ran = False

    def wrapper() -> None:
        nonlocal ran
        with lock:
            if ran:
                return
            ran = True
            fn()

    return wrapper


def _wait(done: threading.Event) -> None:
    try:
        while not done.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass


def _load_overrides(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        bulbs = data.get("bulbs", {})
        return bulbs if isinstance(bulbs, dict) else {}
    except (OSError, ValueError):
        return {}


def main(argv=None) -> int:
    args = _parse_args(argv)
    _setup_logging(args.verbose)
    _check_dependencies()

    from . import menubar, system
    from .capture import ScreenGrabber
    from .cloud_setup import REGIONS, SetupError, fetch_devices, lights_in, save_devices
    from .engine import Engine
    from .server import PanelServer, claim_port

    if args.list_monitors:
        grabber = ScreenGrabber()
        for i, m in enumerate(grabber.monitors()):
            name = "all screens" if i == 0 else f"screen {i}"
            print(f"  {i}: {name}  {m['width']}x{m['height']} at ({m['left']},{m['top']})")
        grabber.close()
        return 0

    if args.find_strips:
        return _find_strips()

    settings = load_settings(args.settings)
    source = ""

    def with_choices(lights: list[Light]) -> list[Light]:
        """Give lights the settings they had on their cards last time."""
        saved = _load_overrides(args.settings)
        for light in lights:
            for name, value in saved.get(light.cfg.id, {}).items():
                try:
                    light.choose(name, value)
                except ValueError:  # from another version of the app
                    pass
        return lights

    def make_bulbs() -> list[Bulb]:
        nonlocal source
        if args.dry_run:
            return []
        cfgs, source = load_bulbs(args.config, args.devices)
        return with_choices([Bulb(cfg, lambda: settings) for cfg in cfgs])

    def make_strips(cfgs: list[StripConfig]) -> list[Strip]:
        return with_choices([Strip(cfg, lambda: settings) for cfg in cfgs])

    bulbs = make_bulbs()
    strips = [] if args.dry_run else make_strips(load_strips(args.strips))
    if bulbs:
        log.info("Loaded %d bulb(s) from %s: %s", len(bulbs), os.path.basename(source),
                 ", ".join(b.cfg.label for b in bulbs))
    if strips:
        log.info("Loaded %d LED strip(s): %s", len(strips), ", ".join(s.cfg.label for s in strips))
    if args.dry_run:
        log.info("Dry run: your lights are ignored, the colour only shows in the panel.")
    elif not bulbs and not strips:
        log.warning("No lights set up yet (looked for %s, %s and %s). Add them in the control panel.",
                    args.config, args.devices, args.strips)
        if args.test or args.no_ui:
            return 1

    if args.test:
        return _run_test(bulbs)

    # macOS only lets apps read other windows after you allow "Screen Recording".
    if system.screen_capture_allowed() is False:
        log.warning("macOS Screen Recording permission is off: asking for it now.")
        system.request_screen_capture()

    engine = Engine(settings, [*bulbs, *strips])
    strip_setup = StripSetup(engine, args.strips, make_strips)
    save_lock = threading.Lock()
    done = threading.Event()

    def persist() -> None:
        with save_lock:
            try:
                save_settings(args.settings, settings, {b.cfg.id: b.choices() for b in engine.bulbs})
            except OSError as exc:
                log.warning("could not save settings: %s", exc)

    def run_cloud_setup(body: dict) -> dict:
        devices = fetch_devices(str(body.get("region", "")), str(body.get("api_key", "")),
                                str(body.get("api_secret", "")), str(body.get("device_id", "")))
        lights = lights_in(devices)
        if not lights:
            names = ", ".join(d.get("name") or d.get("id", "?") for d in devices[:6])
            raise SetupError(f"Found {len(devices)} device(s) ({names}) but no lights among them")
        save_devices(args.devices, devices)
        log.info("Saved %d device(s) from Tuya cloud to %s", len(devices), args.devices)
        engine.set_bulbs([*make_bulbs(), *(b for b in engine.bulbs if isinstance(b, Strip))])
        notes = []
        light_ids = {d["id"] for d in lights}
        skipped = [f"{d.get('name') or d.get('id', '?')} (type {d.get('category') or 'unknown'})"
                   for d in devices if d.get("id") not in light_ids]
        if skipped:
            log.info("Not lights, skipped: %s", ", ".join(skipped))
            notes.append(f"Skipped, not a light: {', '.join(skipped)}.")
        if source and os.path.abspath(source) == os.path.abspath(args.config):
            notes.append("config.json lists bulbs, so it is still used. Delete it to use the bulbs found here.")
        return {"found": [d.get("name") or d["id"] for d in lights], "note": " ".join(notes)}

    def info() -> dict:
        return {
            "source": os.path.basename(source) if source else "",
            "dry_run": args.dry_run,
            "data_dir": data_dir(),
            "screen_permission": system.screen_capture_allowed(),
            "regions": REGIONS,
            "version": __version__,
        }

    def open_thing(what: str) -> None:
        if what == "folder":
            system.open_folder(data_dir())
        elif what == "screen-recording":
            system.request_screen_capture()
            system.open_privacy_settings("ScreenCapture")
        elif what == "bluetooth":
            system.open_privacy_settings("Bluetooth")
        else:
            raise ValueError("unknown thing to open")

    def start_server(port: int) -> PanelServer:
        return PanelServer(engine, port, on_settings_changed=persist, on_quit=done.set,
                           info=info, on_open=open_thing, setup_errors=(SetupError, StripError),
                           setup={"cloud": run_cloud_setup, "find-strips": strip_setup.search,
                                  "add-strip": strip_setup.add, "remove-strip": strip_setup.remove})

    use_menubar = system.IS_MAC and not args.no_menubar and menubar.available()
    server = None
    if not args.no_ui:
        try:
            server = claim_port(start_server, args.port) if use_menubar else start_server(args.port)
        except OSError as exc:
            log.error("Can't open the control panel on port %d (%s). Is Ambient Sync already running? "
                      "Try --port 8766.", args.port, exc)
            if not args.no_browser:
                webbrowser.open(f"http://127.0.0.1:{args.port}/")  # show the copy that is running
            return 1

    engine.start(syncing=not args.paused)  # only now, so two copies never fight over the bulbs
    if server is not None:
        threading.Thread(target=server.serve_forever, name="panel", daemon=True).start()
        log.info("Control panel: %s", server.url)
    open_panel = server is not None and not args.no_browser
    if open_panel and not use_menubar:  # the menu-bar app shows the panel in its own window
        threading.Timer(0.6, lambda: webbrowser.open(server.url)).start()

    signal.signal(signal.SIGINT, lambda *_: done.set())
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: done.set())

    @_once
    def stop() -> None:
        log.info("Stopping… restoring your lights")
        if server is not None:
            server.stop()
        engine.shutdown(restore=True)
        log.info("Bye!")

    if use_menubar:
        log.info("Ambient Sync is in your menu bar (◉). Quit from there to restore your lights.")
        try:
            # Quitting ends the process inside macOS, so the menu bar calls stop() itself.
            menubar.run(engine, server.url if server else None, data_dir(), done, on_quit=stop, open_panel=open_panel)
        except Exception:
            log.exception("The menu-bar icon failed to start; use the control panel instead")
            if open_panel:
                webbrowser.open(server.url)
            _wait(done)
    else:
        log.info("Press Ctrl+C here (or 'Stop & exit' in the panel) to stop and restore your lights.")
        _wait(done)

    stop()
    return 0


def _find_strips() -> int:
    print("Looking for Bluetooth LED strips nearby…", flush=True)
    try:
        nearby = search()
    except StripError as exc:
        print(f"  ✗ {exc}")
        return 1
    for n in nearby:
        print(f"  {'✓' if n.is_strip else ' '} {n.name}  ({n.signal} dBm, {n.address})")
    if not any(n.is_strip for n in nearby):
        print("  No LED strip found. Switch it on, close its app on your phone, and try again.")
    return 0


def _run_test(bulbs: list[Bulb]) -> int:
    for b in bulbs:
        b.start()
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline and any(b.state in ("idle", "connecting") for b in bulbs):
        time.sleep(0.1)
    ok = True
    for b in bulbs:
        if b.state != "ready":
            ok = False
            print(f"  ✗ {b.cfg.label}: {b.error or b.state}")
            continue
        print(f"  … {b.cfg.label}: connected at {b.address} (protocol {b.version}). Flashing red, green, blue")
        b.request_test()
    time.sleep(4.5)
    for b in bulbs:
        if b.state == "ready":
            print(f"  ✓ {b.cfg.label}: did it flash? If not, set \"method\": \"colour\" for it in config.json")
        b.shutdown()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
