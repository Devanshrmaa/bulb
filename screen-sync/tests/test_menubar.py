"""Exercise the macOS menu-bar code with a stand-in for the 'rumps' library."""

import os
import sys
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from screen_sync import system, window  # noqa: E402
from screen_sync.__main__ import _once  # noqa: E402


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

    class Emitter:
        def __init__(self):
            self.callbacks = []

        def register(self, func):
            self.callbacks.append(func)
            return func

    rumps.events = types.SimpleNamespace(before_quit=Emitter())

    def quit_application():
        # Like the real thing: NSApplication terminate: runs applicationWillTerminate:
        # (rumps emits before_quit there) and then ends the process.
        rumps.quit_calls += 1
        for func in rumps.events.before_quit.callbacks:
            func()
        raise SystemExit(0)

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
        self.stops = 0

    def tearDown(self):
        sys.modules.pop("rumps", None)

    def on_quit(self):
        self.stops += 1

    def test_menu_toggle_and_quit_restores_lights(self):
        from screen_sync import menubar
        self.assertTrue(menubar.available())
        engine, done = FakeEngine(), threading.Event()

        def on_run(app):
            titles = [i.title for i in app.menu if i is not None]
            self.assertIn("Open Control Panel…", titles)
            self.assertEqual(app.status_item.title, "Syncing 1 of 1 light(s)")
            self.assertEqual(app.title, "◉")
            app.toggle_item.callback(app.toggle_item)  # Pause
            self.assertFalse(engine.syncing)
            self.assertEqual(app.toggle_item.title, "Start")
            self.assertEqual(app.title, "○")
            self.assertEqual(self.stops, 0)
            quit_item = [i for i in app.menu if i is not None][-1]
            quit_item.callback(quit_item)

        self.rumps.on_run = on_run
        with self.assertRaises(SystemExit):  # the process ends inside Quit...
            menubar.run(engine, "http://127.0.0.1:8765/", "/tmp", done, on_quit=self.on_quit)
        self.assertTrue(done.is_set())
        self.assertEqual(self.rumps.quit_calls, 1)
        self.assertEqual(self.stops, 1)  # ...but the lights were restored first

    def test_panel_stop_quits_and_restores_lights(self):
        from screen_sync import menubar
        done = threading.Event()
        done.set()  # e.g. "Stop & exit" pressed in the browser panel
        self.rumps.on_run = lambda app: self.fail("should have quit on the first tick")
        with self.assertRaises(SystemExit):
            menubar.run(FakeEngine(), None, "/tmp", done, on_quit=self.on_quit)
        self.assertEqual(self.rumps.quit_calls, 1)
        self.assertEqual(self.stops, 1)

    def test_logs_icon_and_keeps_app_nap_off_while_syncing(self):
        from screen_sync import menubar
        engine, calls = FakeEngine(), []

        def on_run(app):
            app.toggle_item.callback(app.toggle_item)  # Pause
            app.toggle_item.callback(app.toggle_item)  # Start

        self.rumps.on_run = on_run
        with mock.patch.object(system, "keep_responsive", calls.append), \
                self.assertLogs("screen_sync.menubar", "INFO") as logs:
            menubar.run(engine, None, "/tmp", threading.Event())
        self.assertEqual(calls, [True, False, True])
        self.assertIn("Menu bar icon is up", "\n".join(logs.output))


class ControlPanelTests(unittest.TestCase):
    """The Mac app shows the panel in its own window, and uses the browser only if it can't."""

    URL = "http://127.0.0.1:8765/"

    def setUp(self):
        self.rumps = make_fake_rumps()
        self.rumps.on_run = lambda app: None
        self.windows, self.browser = [], []
        test = self

        class FakeWindow:
            fail = False

            def __init__(self, url, on_fail=None):
                self.url, self.on_fail, self.shown = url, on_fail, 0
                test.windows.append(self)

            def show(self):
                if self.fail:
                    raise RuntimeError("no window server")
                self.shown += 1

        self.FakeWindow = FakeWindow
        for p in (mock.patch.dict(sys.modules, {"rumps": self.rumps}),
                  mock.patch.object(window, "PanelWindow", FakeWindow),
                  mock.patch.object(window, "available", lambda: True),
                  mock.patch("webbrowser.open", self.browser.append)):
            p.start()
            self.addCleanup(p.stop)

    def run_app(self, **kwargs):
        from screen_sync import menubar
        menubar.run(FakeEngine(), self.URL, "/tmp", threading.Event(), **kwargs)

    def click_open(self):
        item = next(i for i in self.rumps.app.menu if i is not None and i.title.startswith("Open Control Panel"))
        item.callback(item)

    def test_opens_its_own_window_at_launch_and_from_the_menu(self):
        self.run_app(open_panel=True)
        self.assertEqual([(w.url, w.shown) for w in self.windows], [(self.URL, 1)])
        self.click_open()
        self.assertEqual([w.shown for w in self.windows], [2])  # the same window, not another
        self.assertEqual(self.browser, [])

    def test_stays_closed_at_launch_when_asked(self):
        self.run_app(open_panel=False)
        self.assertEqual([w.shown for w in self.windows], [0])
        self.assertEqual(self.browser, [])

    def test_browser_is_the_fallback(self):
        with mock.patch.object(window, "available", lambda: False):
            self.run_app(open_panel=True)
        self.assertEqual((self.windows, self.browser), ([], [self.URL]))

        self.browser.clear()
        with mock.patch.object(self.FakeWindow, "fail", True), self.assertLogs("screen_sync.menubar", "ERROR"):
            self.run_app(open_panel=True)
        self.assertEqual(self.browser, [self.URL])

        self.browser.clear()
        self.windows[-1].on_fail()  # the window opened but its page didn't load
        self.assertEqual(self.browser, [self.URL])


class FakeProcessInfo:
    def __init__(self):
        self.begun, self.ended = [], []

    def beginActivityWithOptions_reason_(self, options, reason):
        self.begun.append(options)
        return f"token{len(self.begun)}"

    def endActivity_(self, token):
        self.ended.append(token)


class KeepResponsiveTests(unittest.TestCase):
    def setUp(self):
        self.info = FakeProcessInfo()
        foundation = types.ModuleType("Foundation")
        foundation.NSProcessInfo = types.SimpleNamespace(processInfo=lambda: self.info)
        patches = [mock.patch.dict(sys.modules, {"Foundation": foundation}),
                   mock.patch.object(system, "IS_MAC", True),
                   mock.patch.object(system, "_activity", None)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    def test_one_activity_while_syncing(self):
        system.keep_responsive(True)
        system.keep_responsive(True)
        self.assertEqual(self.info.begun, [0x00EFFFFF])  # no App Nap, idle sleep still allowed
        system.keep_responsive(False)
        system.keep_responsive(False)
        self.assertEqual(self.info.ended, ["token1"])
        system.keep_responsive(True)
        self.assertEqual(len(self.info.begun), 2)

    def test_does_nothing_off_mac(self):
        with mock.patch.object(system, "IS_MAC", False):
            system.keep_responsive(True)
        self.assertEqual(self.info.begun, [])


class OnceTests(unittest.TestCase):
    def test_runs_once_and_late_callers_wait(self):
        started, release, runs = threading.Event(), threading.Event(), []

        def slow_stop():
            runs.append(1)
            started.set()
            release.wait(5)

        stop = _once(slow_stop)
        first = threading.Thread(target=stop)
        first.start()
        started.wait(5)
        second_done = threading.Event()
        second = threading.Thread(target=lambda: (stop(), second_done.set()))
        second.start()
        self.assertFalse(second_done.wait(0.2))  # still restoring: the second caller waits
        release.set()
        first.join(5)
        second.join(5)
        self.assertTrue(second_done.is_set())
        self.assertEqual(runs, [1])


if __name__ == "__main__":
    unittest.main()
