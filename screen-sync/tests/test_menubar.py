"""Exercise the macOS menu-bar code with a stand-in for the 'rumps' library."""

import os
import sys
import threading
import types
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


def make_fake_rumps():
    rumps = types.ModuleType("rumps")
    rumps.quit_calls = 0

    class MenuItem:
        def __init__(self, title, callback=None):
            self.title, self.callback = title, callback

    class Timer:
        def __init__(self, callback, interval):
            self.callback, self.interval = callback, interval

        def start(self):
            rumps.timer = self

    class App:
        def __init__(self, name, title=None, quit_button="Quit"):
            self.name, self.title = name, title
            self.menu = []

        def run(self):
            rumps.app = self
            rumps.timer.callback(rumps.timer)  # one tick
            rumps.on_run(self)

    def quit_application():
        rumps.quit_calls += 1

    rumps.MenuItem, rumps.Timer, rumps.App, rumps.quit_application = MenuItem, Timer, App, quit_application
    return rumps


class FakeEngine:
    def __init__(self):
        self.syncing = True

    def set_syncing(self, on):
        self.syncing = on

    def snapshot(self):
        return {"bulbs": [{"state": "live" if self.syncing else "ready"}], "capture_error": ""}


class MenuBarTests(unittest.TestCase):
    def setUp(self):
        self.rumps = make_fake_rumps()
        sys.modules["rumps"] = self.rumps

    def tearDown(self):
        sys.modules.pop("rumps", None)

    def test_menu_toggle_and_quit(self):
        from screen_sync import menubar
        self.assertTrue(menubar.available())
        engine, done = FakeEngine(), threading.Event()

        def on_run(app):
            titles = [i.title for i in app.menu if i is not None]
            self.assertIn("Open Control Panel…", titles)
            self.assertEqual(app.status_item.title, "Syncing 1 of 1 bulb(s)")
            self.assertEqual(app.title, "◉")
            app.toggle_item.callback(app.toggle_item)  # Pause
            self.assertFalse(engine.syncing)
            self.assertEqual(app.toggle_item.title, "Start")
            self.assertEqual(app.title, "○")
            quit_item = [i for i in app.menu if i is not None][-1]
            quit_item.callback(quit_item)

        self.rumps.on_run = on_run
        menubar.run(engine, "http://127.0.0.1:8765/", "/tmp", done)
        self.assertTrue(done.is_set())
        self.assertEqual(self.rumps.quit_calls, 1)

    def test_quits_when_panel_says_stop(self):
        from screen_sync import menubar
        done = threading.Event()
        done.set()  # e.g. "Stop & exit" pressed in the browser panel
        self.rumps.on_run = lambda app: None
        menubar.run(FakeEngine(), None, "/tmp", done)
        self.assertEqual(self.rumps.quit_calls, 1)


if __name__ == "__main__":
    unittest.main()
