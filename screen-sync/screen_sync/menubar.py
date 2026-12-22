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


def run(engine, panel_url: str | None, data_dir: str, done: threading.Event) -> None:
    """Block on the macOS main thread until Quit (or done is set elsewhere)."""
    import rumps

    from .system import open_folder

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
            self._timer = rumps.Timer(self.tick, 1)
            self._timer.start()

        def tick(self, _sender) -> None:
            if done.is_set():
                rumps.quit_application()
                return
            snap = engine.snapshot()
            bulbs = snap["bulbs"]
            live = sum(1 for b in bulbs if b["state"] == "live")
            if not bulbs:
                status = "No bulbs set up: open the Control Panel"
            elif engine.syncing:
                status = f"Syncing {live} of {len(bulbs)} bulb(s)"
            else:
                status = "Paused: your lights are normal"
            if snap.get("capture_error"):
                status = "Can't see the screen: check permissions"
            self.status_item.title = status
            self.toggle_item.title = "Pause" if engine.syncing else "Start"
            self.title = "◉" if engine.syncing else "○"

        def toggle(self, _sender) -> None:
            engine.set_syncing(not engine.syncing)
            self.tick(None)

        def open_panel(self, _sender) -> None:
            webbrowser.open(panel_url)

        def open_folder(self, _sender) -> None:
            open_folder(data_dir)

        def quit(self, _sender) -> None:
            done.set()
            rumps.quit_application()

    MenuBarApp().run()
