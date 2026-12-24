"""The engine + control panel API, with a fake screen, the fake bulb and a mocked Tuya cloud."""

import io
import itertools
import json
import os
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from unittest import mock

import numpy as np

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from fake_bulb import FakeBulb  # noqa: E402
from screen_sync.bulbs import Bulb, BulbConfig  # noqa: E402
from screen_sync.cloud_setup import SetupError, fetch_devices, lights_in  # noqa: E402
from screen_sync.color import Glide, analyse  # noqa: E402
from screen_sync.config import SyncSettings  # noqa: E402
from screen_sync.engine import Engine  # noqa: E402
from screen_sync.server import PanelServer, _LocalServer, claim_port  # noqa: E402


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
        self.crashes = []  # a crash in a background thread doesn't fail a test by itself
        hook = mock.patch.object(threading, "excepthook", lambda a: self.crashes.append(repr(a.exc_value)))
        hook.start()
        self.addCleanup(hook.stop)
        self.fake = FakeBulb().start()
        self.settings = SyncSettings(smoothness=0.0, max_updates_per_second=10)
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
                                  info=lambda: {"source": "config.json"}, setup={"cloud": on_setup},
                                  on_open=lambda what: None, setup_errors=(SetupError,))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.engine.start(syncing=True)

    def _saved(self):
        self.saved += 1

    def tearDown(self):
        self.server.stop()
        self.engine.shutdown()
        self.fake.close()
        self.assertEqual(self.crashes, [])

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
        self.assertEqual(st["bulbs"][0]["choices"]["area"], "left")
        self.assertEqual(self.saved, 1)
        for wrong in ({"area": "nowhere"}, {"rest": "off"}, {"id": "x"}):  # only the settings on its card
            self.assertEqual(self.call(f"/api/bulbs/{self.fake.dev_id}", wrong)[0], 400)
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


class EngineTests(unittest.TestCase):
    def test_areas_changed_in_the_middle_of_a_frame(self):
        """This used to crash the capture thread now and then, freezing the lights until a restart."""
        bulb = mock.Mock(cfg=BulbConfig(id="b", key="0123456789abcdef"))
        engine = Engine(SyncSettings(), [bulb], grabber_factory=FakeScreen)

        def analyse_while_the_user_clicks(*args):
            bulb.cfg.area = "left"
            engine.settings.area = "top"
            return analyse(*args)

        with mock.patch("screen_sync.engine.analyse", analyse_while_the_user_clicks), \
                mock.patch.object(threading, "excepthook", lambda a: None):
            engine.start()
            self.addCleanup(engine.shutdown)
            self.assertTrue(wait_for(lambda: bulb.glide.aim.call_count >= 3, 3), "the capture thread died")

    def test_sticks_with_one_of_two_equal_colours(self):
        class OrangeAndTeal(FakeScreen):
            splits = itertools.cycle((66, 58))  # each is a little stronger in turn

            def grab(self):
                frame, split = super().grab(), next(self.splits)
                frame[:, :split], frame[:, split:] = (230, 120, 20), (20, 150, 160)
                return frame

        bulb = mock.Mock(cfg=BulbConfig(id="b", key="0123456789abcdef"), glide=Glide())
        engine = Engine(SyncSettings(smoothness=0.0), [bulb], grabber_factory=OrangeAndTeal)
        engine.start()
        self.addCleanup(engine.shutdown)
        self.assertTrue(wait_for(bulb.glide.now))
        reds = []
        for _ in range(30):
            reds.append(bulb.glide.now()[0])
            time.sleep(0.03)
        self.assertLess(max(reds) - min(reds), 0.1)

    def test_moving_a_bulb_to_another_area_glides_too(self):
        class RedAndBlue(FakeScreen):
            def grab(self):
                frame = super().grab()
                frame[:, :80], frame[:, 80:] = (255, 0, 0), (0, 0, 255)
                return frame

        cfg = BulbConfig(id="b", key="0123456789abcdef", area="left")
        bulb = mock.Mock(cfg=cfg, glide=Glide())
        engine = Engine(SyncSettings(smoothness=0.6), [bulb], grabber_factory=RedAndBlue)
        engine.start()
        self.addCleanup(engine.shutdown)
        self.assertTrue(wait_for(lambda: (bulb.glide.now() or (0,))[0] > 0.9))
        cfg.area = "right"
        time.sleep(0.4)
        self.assertGreater(bulb.glide.now()[0], 0.7)  # still mostly red
        self.assertTrue(wait_for(lambda: bulb.glide.now()[2] > 0.95 and bulb.glide.now()[0] < 0.2, 8))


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


class DroppedConnectionTests(unittest.TestCase):
    def test_says_nothing_when_the_window_drops_a_connection(self):
        """WebKit opens spare connections and drops them. That isn't an error worth a traceback."""
        server = PanelServer(mock.Mock(snapshot=dict), 0, on_settings_changed=lambda: None, on_quit=lambda: None)
        self.addCleanup(server.httpd.server_close)
        seen = threading.Event()
        shutdown_request = server.httpd.shutdown_request
        with mock.patch.object(server.httpd, "shutdown_request", lambda r: (shutdown_request(r), seen.set())), \
                mock.patch("sys.stderr", new_callable=io.StringIO) as err:
            with socket.create_connection(("127.0.0.1", server.port)) as conn:
                conn.sendall(b"GET /")
                threading.Thread(target=server.httpd.handle_request, daemon=True).start()
                time.sleep(0.2)
                conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))  # close with a reset
            self.assertTrue(seen.wait(5))
        self.assertEqual(err.getvalue(), "")


class ClaimPortTests(unittest.TestCase):
    """Opening the Mac app while another copy runs must not end up in the browser."""

    def start(self, port, engine=None, on_quit=lambda: None):
        server = PanelServer(engine or mock.Mock(snapshot=dict), port, on_settings_changed=lambda: None, on_quit=on_quit)
        self.addCleanup(server.httpd.server_close)
        return server

    def serve(self, httpd):
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 5)
        self.addCleanup(httpd.shutdown)

    def test_takes_over_from_a_running_copy(self):
        quits = []

        def old_copy_quits():  # it restores the lights, then its port is freed as it exits
            quits.append(time.monotonic())
            threading.Timer(0.5, lambda: (old.httpd.shutdown(), old.httpd.server_close())).start()

        old = self.start(0, on_quit=old_copy_quits)
        self.serve(old.httpd)
        new = claim_port(self.start, old.port)
        self.assertEqual(len(quits), 1)
        self.assertGreaterEqual(time.monotonic() - quits[0], 0.4)  # waited for it to finish
        self.assertEqual(new.port, old.port)

    def test_leaves_other_programs_alone(self):
        posts = []

        class Other(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()

            def do_POST(self):
                posts.append(self.path)

            def log_message(self, *_):
                pass

        other = _LocalServer(("127.0.0.1", 0), Other)
        self.addCleanup(other.server_close)
        self.serve(other)
        new = claim_port(self.start, other.server_port)
        self.assertNotIn(new.port, (0, other.server_port))
        self.assertEqual(posts, [])

    def test_still_opens_if_the_other_copy_hangs(self):
        old = self.start(0)  # says OK to quitting, but never does
        self.serve(old.httpd)
        with self.assertLogs("screen_sync.server", "WARNING"):
            new = claim_port(self.start, old.port, timeout=0.5)
        self.assertNotIn(new.port, (0, old.port))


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
