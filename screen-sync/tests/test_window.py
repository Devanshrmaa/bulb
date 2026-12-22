"""The control panel's Mac window. The real web view is only tested on a Mac."""

import http.server
import os
import sys
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from screen_sync import window  # noqa: E402

PAGE = b"""<!doctype html><title>start</title><body><input id="box">
<a id="out" href="https://iot.tuya.com/" target="_blank">out</a><script>
  alert("hello");
  document.title = "confirmed:" + confirm("sure?");
  document.getElementById("out").click();
</script>"""


class InsideTests(unittest.TestCase):
    def test_only_the_panel_opens_inside(self):
        panel = "http://127.0.0.1:8765/"
        for url in (panel, panel + "#setup", "about:blank"):
            self.assertTrue(window.is_inside(url, panel), url)
        for url in ("https://iot.tuya.com/", "http://127.0.0.1:9999/", "http://127.0.0.1:8765.evil.com/", "file:///etc"):
            self.assertFalse(window.is_inside(url, panel), url)


@unittest.skipUnless(sys.platform == "darwin" and window.available(), "needs macOS and PyObjC's WebKit")
class RealWindowTests(unittest.TestCase):
    def setUp(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                self.end_headers()
                self.wfile.write(PAGE)

            def log_message(self, *_):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.asked, self.opened, self.failed = [], [], []
        for p in (mock.patch.object(window, "ask", lambda message, cancel=False: self.asked.append((message, cancel)) or True),
                  mock.patch.object(window, "open_outside", lambda url: self.opened.append(str(url.absoluteString())))):
            p.start()
            self.addCleanup(p.stop)

    def spin(self, pred, timeout=20):
        from Foundation import NSDate, NSRunLoop
        end = time.monotonic() + timeout
        while not pred() and time.monotonic() < end:
            NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.05))
        return pred()

    def test_popups_links_paste_and_closing(self):
        import AppKit
        app = AppKit.NSApplication.sharedApplication()
        panel = window.PanelWindow(f"http://127.0.0.1:{self.server.server_port}/", on_fail=lambda: self.failed.append(1))
        panel.show()
        self.addCleanup(panel._window.orderOut_, None)
        self.assertTrue(self.spin(lambda: self.opened and str(panel.view.title()) == "confirmed:true"),
                        (str(panel.view.title()), self.asked, self.opened, self.failed))
        self.assertEqual(self.asked, [("hello", False), ("sure?", True)])
        self.assertEqual(self.opened, ["https://iot.tuya.com/"])  # in the browser, and the panel stays put
        self.assertEqual(self.failed, [])
        self.assertEqual(app.activationPolicy(), AppKit.NSApplicationActivationPolicyRegular)

        edit = next(m.submenu() for m in app.mainMenu().itemArray() if str(m.submenu().title()) == "Edit")
        shortcuts = {str(i.keyEquivalent()): str(i.action()) for i in edit.itemArray() if i.action()}
        self.assertEqual((shortcuts["v"], shortcuts["c"], shortcuts["a"]), ("paste:", "copy:", "selectAll:"))

        first = panel._window
        first.performClose_(None)
        self.assertTrue(self.spin(lambda: app.activationPolicy() == AppKit.NSApplicationActivationPolicyAccessory))
        self.assertFalse(first.isVisible())
        panel.show()
        self.assertTrue(first.isVisible())
        self.assertIs(panel._window, first)

    def test_unreachable_page_reports_failure(self):
        panel = window.PanelWindow("http://127.0.0.1:9/", on_fail=lambda: self.failed.append(1))
        panel.show()
        self.addCleanup(panel._window.orderOut_, None)
        self.assertTrue(self.spin(lambda: self.failed))


if __name__ == "__main__":
    unittest.main()
