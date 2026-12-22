"""The engine + control panel API, with a fake screen, the fake bulb and a mocked Tuya cloud."""

import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from fake_bulb import FakeBulb  # noqa: E402
from screen_sync.bulbs import Bulb, BulbConfig  # noqa: E402
from screen_sync.cloud_setup import SetupError, fetch_devices, lights_in  # noqa: E402
from screen_sync.config import SyncSettings  # noqa: E402
from screen_sync.engine import Engine  # noqa: E402
from screen_sync.server import PanelServer  # noqa: E402


class FakeScreen:
    colour = (200, 30, 30)

    def __init__(self, monitor=1):
        self.monitor = monitor

    def monitors(self):
        return [{"width": 160, "height": 90}, {"width": 160, "height": 90}]

    def grab(self):
        frame = np.zeros((90, 160, 3), dtype=np.uint8)
        frame[:] = FakeScreen.colour
        return frame

    def close(self):
        pass


def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.03)
    return False


class AppTests(unittest.TestCase):
    def setUp(self):
        FakeScreen.colour = (200, 30, 30)
        self.fake = FakeBulb().start()
        self.settings = SyncSettings(smoothness=0.0, updates_per_second=10)
        cfg = BulbConfig(id=self.fake.dev_id, key="0123456789abcdef", name="Desk",
                         ip="127.0.0.1", version=3.3, port=self.fake.port)
        self.engine = Engine(self.settings, [Bulb(cfg, lambda: self.settings)], grabber_factory=FakeScreen)
        self.saved = 0
        self.quit = threading.Event()
        self.setup_calls = []

        def on_setup(body):
            self.setup_calls.append(body)
            if body.get("api_secret") == "bad":
                raise SetupError("sign invalid: check the Access ID and Access Secret")
            return {"found": ["Lamp"], "note": ""}

        self.server = PanelServer(self.engine, 0, on_settings_changed=self._saved, on_quit=self.quit.set,
                                  info=lambda: {"source": "config.json"}, on_cloud_setup=on_setup,
                                  on_open=lambda what: None, setup_errors=(SetupError,))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.engine.start(syncing=True)

    def _saved(self):
        self.saved += 1

    def tearDown(self):
        self.server.stop()
        self.engine.shutdown()
        self.fake.close()

    def call(self, path, body=None, headers=None):
        url = self.server.url.rstrip("/") + path
        data = None if body is None else json.dumps(body).encode()
        h = {"Content-Type": "application/json"} if body is not None else {}
        h.update(headers or {})
        req = urllib.request.Request(url, data=data, headers=h, method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as res:
                return res.status, json.loads(res.read() or b"null")
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read() or b"null")

    def test_screen_colour_reaches_bulb_and_panel(self):
        self.assertTrue(wait_for(lambda: self.fake.music_colours() and self.fake.music_colours()[-1][1] == 0, 6))
        status, st = self.call("/api/state")
        self.assertEqual(status, 200)
        self.assertTrue(st["syncing"])
        self.assertEqual(st["bulbs"][0]["state"], "live")
        self.assertTrue(st["colour"].startswith("#"))

        FakeScreen.colour = (20, 40, 220)  # the screen turns blue
        self.assertTrue(wait_for(lambda: 225 <= self.fake.music_colours()[-1][1] <= 240, 6))

    def test_pause_restores_and_resume(self):
        self.assertTrue(wait_for(lambda: self.fake.dps["21"] == "music", 6))
        status, st = self.call("/api/sync", {"on": False})
        self.assertEqual(status, 200)
        self.assertFalse(st["syncing"])
        self.assertTrue(wait_for(lambda: self.fake.dps["21"] == "white", 6))
        self.call("/api/sync", {"on": True})
        self.assertTrue(wait_for(lambda: self.fake.dps["21"] == "music", 6))

    def test_settings_update_and_validation(self):
        status, st = self.call("/api/settings", {"smoothness": 0.8, "style": "natural"})
        self.assertEqual(status, 200)
        self.assertEqual(st["settings"]["style"], "natural")
        self.assertEqual(self.saved, 1)
        status, st = self.call("/api/settings", {"area": "nowhere"})
        self.assertEqual(status, 400)

    def test_bulb_area_change_is_saved(self):
        status, st = self.call(f"/api/bulbs/{self.fake.dev_id}", {"area": "left"})
        self.assertEqual(status, 200)
        self.assertEqual(st["bulbs"][0]["area"], "left")
        self.assertEqual(self.saved, 1)
        status, _ = self.call("/api/bulbs/nope/test", {})
        self.assertEqual(status, 404)

    def test_rejects_non_json_and_foreign_hosts(self):
        req = urllib.request.Request(self.server.url + "api/sync", data=b"on=1", method="POST",
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, timeout=5)
        self.assertEqual(ctx.exception.code, 415)
        status, _ = self.call("/api/state", headers={"Host": "evil.example:8765"})
        self.assertEqual(status, 403)

    def test_panel_page_is_served(self):
        with urllib.request.urlopen(self.server.url, timeout=5) as res:
            html = res.read().decode()
        self.assertIn("Ambient Sync", html)
        self.assertIn("Set up your bulbs", html)

    def test_cloud_setup_endpoint(self):
        status, st = self.call("/api/setup/cloud", {"region": "in", "api_key": "k", "api_secret": "s"})
        self.assertEqual(status, 200)
        self.assertEqual(st["found"], ["Lamp"])
        status, st = self.call("/api/setup/cloud", {"region": "in", "api_key": "k", "api_secret": "bad"})
        self.assertEqual(status, 400)
        self.assertIn("sign invalid", st["error"])

    def test_quit(self):
        status, _ = self.call("/api/quit", {})
        self.assertEqual(status, 200)
        self.assertTrue(self.quit.wait(5))  # the server answers first, then quits


class FakeCloud:
    devices = []
    error = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def getdevices(self):
        return FakeCloud.devices


class PanelServerStartTests(unittest.TestCase):
    def test_start_does_no_host_name_lookup(self):
        # http.server calls socket.getfqdn while binding, which can hang for ~30 s on a Mac.
        with mock.patch("socket.getfqdn", side_effect=AssertionError("host-name lookup")):
            server = PanelServer(object(), 0, on_settings_changed=lambda: None, on_quit=lambda: None)
        try:
            self.assertTrue(server.url.startswith("http://127.0.0.1:"))
            self.assertTrue(server.httpd.daemon_threads)
        finally:
            server.httpd.server_close()


class CloudSetupTests(unittest.TestCase):
    def test_fetch_and_filter_lights(self):
        FakeCloud.devices = [
            {"id": "b1", "name": "Bedroom", "key": "k1", "category": "dj"},
            {"id": "p1", "name": "Plug", "key": "k2", "category": "cz"},
        ]
        devices = fetch_devices("in", " id ", " secret ", cloud_factory=FakeCloud)
        self.assertEqual([d["id"] for d in lights_in(devices)], ["b1"])

    def test_errors_are_friendly(self):
        with self.assertRaises(SetupError):
            fetch_devices("in", "", "", cloud_factory=FakeCloud)
        with self.assertRaises(SetupError):
            fetch_devices("mars", "a", "b", cloud_factory=FakeCloud)

        class Denied(FakeCloud):
            def getdevices(self):
                return {"Error": "Error Response from Tuya Cloud", "Err": "910", "Payload": "permission deny"}
        with self.assertRaises(SetupError) as ctx:
            fetch_devices("in", "a", "b", cloud_factory=Denied)
        self.assertIn("Link App Account", str(ctx.exception))

    def test_engine_swaps_bulbs_after_setup(self):
        fake = FakeBulb().start()
        try:
            settings = SyncSettings()
            engine = Engine(settings, [], grabber_factory=FakeScreen)
            engine.start(syncing=True)
            cfg = BulbConfig(id=fake.dev_id, key="0123456789abcdef", ip="127.0.0.1", version=3.3, port=fake.port)
            engine.set_bulbs([Bulb(cfg, lambda: settings)])
            self.assertTrue(wait_for(lambda: engine.bulbs[0].state == "live", 6))
            engine.shutdown()
            self.assertEqual(fake.dps["21"], "white")
        finally:
            fake.close()


class PathTests(unittest.TestCase):
    def test_custom_home(self):
        from screen_sync import paths
        with tempfile.TemporaryDirectory() as tmp:
            os.environ["AMBIENT_SYNC_HOME"] = os.path.join(tmp, "x")
            try:
                self.assertEqual(paths.data_dir(), os.path.join(tmp, "x"))
                self.assertTrue(os.path.isdir(os.path.join(tmp, "x")))
            finally:
                del os.environ["AMBIENT_SYNC_HOME"]
        self.assertTrue(os.path.exists(paths.resource("panel.html")))


if __name__ == "__main__":
    unittest.main()
