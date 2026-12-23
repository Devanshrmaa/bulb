"""macOS menu-bar icon (uses the optional 'rumps' package)."""

from __future__ import annotations

import logging
import threading
import webbrowser

log = logging.getLogger("screen_sync.menubar")


def available() -> bool:
    try:
        import rumps
    except Exception:  # not installed, or PyObjC can't load
        return False
    return rumps is not None


def run(engine, panel_url: str | None, data_dir: str, done: threading.Event, on_quit=None,
        open_panel: bool = False) -> None:
    """Show the icon and run the macOS event loop until the app quits.

    Quitting goes through macOS's terminate step, which ends the process inside the
    event loop, so this never returns and code after it never runs. Pass the clean-up
    (restoring the lights) as on_quit: it runs however the app is quit (our menu, the
    panel's "Stop & exit", logging out, or "Quit & Reopen" after allowing Screen Recording).

    The control panel opens in the app's own window (at launch too, with open_panel),
    or in the browser if the window can't be used.
    """
    import rumps
    from rumps import events

    from . import system, window

    def open_browser() -> None:
        webbrowser.open(panel_url)

    panel = window.PanelWindow(panel_url, on_fail=open_browser) if panel_url and window.available() else None

    if on_quit is not None:
        events.before_quit.register(on_quit)  # rumps calls it from applicationWillTerminate:

    class MenuBarApp(rumps.App):
        def __init__(self) -> None:
            super().__init__("Ambient Sync", title="◉", quit_button=None)
            self.status_item = rumps.MenuItem("Starting…")
            self.toggle_item = rumps.MenuItem("Pause", callback=self.toggle)
            items = [self.status_item, None, self.toggle_item]
            if panel_url:
                items.append(rumps.MenuItem("Open Control Panel…", callback=self.open_panel))
            items += [
                rumps.MenuItem("Open Settings Folder", callback=self.open_folder),
                None,
                rumps.MenuItem("Quit Ambient Sync", callback=self.quit),
            ]
            self.menu = items
            self._shown = False
            self._timer = rumps.Timer(self.tick, 1)
            self._timer.start()

        def tick(self, _sender) -> None:
            if done.is_set():
                rumps.quit_application()
                return
            if not self._shown:
                self._shown = True
                log.info("Menu bar icon is up")
                if open_panel and panel_url:
                    self.open_panel(None)
            try:
                self.refresh()
            except Exception:
                log.exception("menu bar update failed")

        def refresh(self) -> None:
            # With no window on screen, macOS would put the app in App Nap and slow its
            # timers down, making the lights lag behind the screen.
            system.keep_responsive(engine.syncing)
            snap = engine.snapshot()
            bulbs = snap["bulbs"]
            live = sum(1 for b in bulbs if b["state"] == "live")
            if not bulbs:
                status = "No lights set up: open the Control Panel"
            elif engine.syncing:
                status = f"Syncing {live} of {len(bulbs)} light(s)"
            else:
                status = "Paused: your lights are normal"
            if snap.get("capture_error"):
                status = "Can't see the screen: check permissions"
            self.status_item.title = status
            self.toggle_item.title = "Pause" if engine.syncing else "Start"
            self.title = "◉" if engine.syncing else "○"

        def toggle(self, _sender) -> None:
            engine.set_syncing(not engine.syncing)
            self.refresh()

        def open_panel(self, _sender) -> None:
            if panel is not None:
                try:
                    panel.show()
                    return
                except Exception:
                    log.exception("the control panel window failed; using the browser")
            open_browser()

        def open_folder(self, _sender) -> None:
            system.open_folder(data_dir)

        def quit(self, _sender) -> None:
            done.set()
            rumps.quit_application()

    MenuBarApp().run()
