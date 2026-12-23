"""LED strips: the commands, the driver and adding them in the panel, with stand-in strips."""

import contextlib
import inspect
import io
import json
import os
import sys
import statistics
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

import bleak
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.service import BleakGATTServiceCollection
from bleak.exc import BleakBluetoothNotAvailableError, BleakBluetoothNotAvailableReason

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from fake_strip import FFE1, FFF0, FakeBluetooth, FakeStrip  # noqa: E402
from screen_sync import __main__, server, strips  # noqa: E402
from screen_sync.color import Analysis, Glide  # noqa: E402
from screen_sync.config import SyncSettings  # noqa: E402
from screen_sync.engine import Engine  # noqa: E402
from screen_sync.strip_setup import StripSetup, load_strips  # noqa: E402
from screen_sync.strips import Strip, StripConfig, StripError, search, set_clock, show  # noqa: E402
from test_app import FakeScreen, wait_for  # noqa: E402

GLOW = (128, 78, 41)  # the soft warm white of a paused strip


def aim(glide: Glide, rgb, smoothness=0.0) -> None:
    glide.aim(Analysis(rgb, 1.0, 1.0), smoothness)


def bluetooth_is(reason: str) -> BleakBluetoothNotAvailableError:
    return BleakBluetoothNotAvailableError("Bluetooth said no", BleakBluetoothNotAvailableReason[reason])


class CommandTests(unittest.TestCase):
    def test_same_bytes_as_the_phone_app(self):
        """Captured from the Magic-Lantern app by the authors of homebridge-lanternic."""
        self.assertEqual(strips.TURN_ON.hex(), "7e0404f00001ff00ef")
        self.assertEqual(strips.TURN_OFF.hex(), "7e0404000000ff00ef")
        self.assertEqual(strips.FULL_BRIGHTNESS.hex(), "7e04016401ffff00ef")
        self.assertEqual(show((1.0, 0.0, 0.0)).hex(), "7e070503ff000010ef")
        sunday = time.strptime("2026-12-20 21:30:05", "%Y-%m-%d %H:%M:%S")
        self.assertEqual(set_clock(sunday).hex(), "7e0783151e0507ffef")

    def test_colour_order(self):
        for order, sent in (("rgb", "010203"), ("grb", "020103"), ("brg", "030102"), ("bgr", "030201")):
            self.assertEqual(show((1 / 255, 2 / 255, 3 / 255), order).hex()[8:14], sent, order)

    def test_glide_gives_the_light_of_a_screen_colour(self):
        glide = Glide()
        aim(glide, (1.0, 0.5, 0.0), 0.0)
        time.sleep(0.05)
        self.assertAlmostEqual(glide.now()[1], 0.5, 2)
        self.assertAlmostEqual(glide.now(linear=True)[1], 0.5 ** 2.2, 2)
        self.assertAlmostEqual(glide.now(linear=True)[0], 1.0, 2)


class RealPackageTests(unittest.TestCase):
    """The stand-in would hide it if the app called the real package in a way it doesn't allow."""

    def test_calls_fit_the_real_package(self):
        for call, args, kwargs in (
            (bleak.BleakScanner.discover, (), {"timeout": 6.0, "return_adv": True}),
            (bleak.BleakScanner.find_device_by_address, ("AA:BB",), {"timeout": 10.0}),
            (bleak.BleakClient, ("AA:BB",), {"timeout": 10.0}),
            (bleak.BleakClient.connect, (None,), {}),
            (bleak.BleakClient.disconnect, (None,), {}),
            (bleak.BleakClient.write_gatt_char, (None, "char", b"data"), {"response": True}),
        ):
            inspect.signature(call).bind(*args, **kwargs)
        self.assertTrue(inspect.iscoroutinefunction(bleak.BleakClient.write_gatt_char))
        self.assertIsInstance(bleak.BleakClient.is_connected, property)
        self.assertIsInstance(bleak.BleakClient.services, property)
        self.assertEqual(BleakGATTServiceCollection().characteristics, {})
        port = BleakGATTCharacteristic(None, 7, FFE1, ["write"], lambda: 20, mock.Mock())
        self.assertEqual((port.uuid, port.properties), (FFE1, ["write"]))
        names = {reason.name for reason in BleakBluetoothNotAvailableReason}
        self.assertLessEqual({"NO_BLUETOOTH", "POWERED_OFF", "DENIED_BY_USER", "DENIED_BY_SYSTEM"}, names)


class StripTestCase(unittest.TestCase):
    def use(self, *fakes, broken=None):
        """Put these strips in range."""
        self.bluetooth = FakeBluetooth(*fakes, broken=broken)
        patch = mock.patch.object(strips, "bleak", self.bluetooth)
        patch.start()
        self.addCleanup(patch.stop)

    def strip(self, fake, **choices):
        self.settings = SyncSettings(max_updates_per_second=12)
        strip = Strip(StripConfig(fake.address, fake.name, **choices), lambda: self.settings)
        strip.FIND_FOR, strip.SETTLE, strip.LET_GO_AFTER = 0.3, 0.01, 1.0
        self.addCleanup(strip.shutdown)
        return strip

    def syncing(self, fake, rgb=(1.0, 0.0, 0.0), **choices):
        strip = self.strip(fake, **choices)
        aim(strip.glide, rgb, 0.0)
        strip.set_streaming(True)
        strip.start()
        return strip


    @staticmethod
    def lateness(strip):
        """Returns a list that fills up with how much too late the strip's thread was woken each time."""
        late, wait = [], strip._wake.wait

        def timed_wait(seconds):
            start = time.monotonic()
            called = wait(seconds)
            late.append(0.0 if called else time.monotonic() - start - seconds)
            return called

        strip._wake.wait = timed_wait
        return late


class StripTests(StripTestCase):
    def setUp(self):
        self.fake = FakeStrip()
        self.use(self.fake)

    def last(self):
        return self.fake.colours[-1][1] if self.fake.colours else None

    def test_syncs_then_rests_and_lets_go(self):
        strip = self.syncing(self.fake)
        self.assertTrue(wait_for(lambda: self.last() == (255, 0, 0)))
        self.assertEqual((strip.state, self.fake.power, self.fake.brightness), ("live", True, 100))
        self.assertEqual(self.fake.clock[3], time.localtime().tm_wday + 1)
        strip.set_streaming(False)
        self.assertTrue(wait_for(lambda: self.last() == GLOW))
        self.assertTrue(self.fake.connected)  # still there in case syncing starts again
        self.assertTrue(wait_for(lambda: not self.fake.connected, 3))
        self.assertEqual((strip.state, strip.error), ("standby", ""))

        strip.set_streaming(True)  # it remembers the strip: no second search
        self.assertTrue(wait_for(lambda: strip.state == "live"))
        self.assertEqual((self.bluetooth.scans, self.bluetooth.connects), (1, 2))

    def test_leaves_bluetooth_alone_until_needed(self):
        strip = self.strip(self.fake)
        strip.start()
        strip.choose("rest", "off")
        time.sleep(0.3)
        strip.shutdown()
        self.assertEqual((self.bluetooth.scans, self.fake.commands), (0, []))

    def test_glides_in_small_even_steps(self):
        strip = self.syncing(self.fake)
        self.assertTrue(wait_for(lambda: self.last() == (255, 0, 0)))
        late = self.lateness(strip)
        time.sleep(0.2)
        start = time.monotonic()
        aim(strip.glide, (0.0, 0.0, 1.0), 0.6)
        self.assertTrue(wait_for(lambda: self.last()[2] > 245, 8))
        sent = [(when, r / 255, b / 255) for when, (r, _, b) in self.fake.colours if when >= start]
        # 42 ms apart, twice as often as a bulb. Some machines end every wait late, which isn't up to the strip.
        gap = statistics.median(later[0] - sooner[0] for sooner, later in zip(sent, sent[1:]))
        self.assertLess(gap - statistics.median(late), 0.065, f"{gap=:.3f}, late={statistics.median(late):.3f}")
        # A colour is worked out after the one before it arrived, and arrives a bit later itself. So the light
        # can't have moved further between two colours than in the time from the one before them to the last.
        sent = [(start, 1.0, 0.0)] * 2 + sent
        for (since, _, _), (_, _, before), (until, r, b) in zip(sent, sent[1:], sent[2:]):
            self.assertLess(b - before, 0.6 * (until - since) + 0.02)
            self.assertAlmostEqual(r + b, 1.0, 1)  # as much light halfway as at either end

    def test_repeats_a_colour_that_stays(self):
        strip = self.strip(self.fake)
        strip.REPEAT_EVERY = 0.3
        aim(strip.glide, (0.0, 1.0, 0.0), 0.0)
        strip.set_streaming(True)
        strip.start()
        time.sleep(1.3)
        greens = [c for _, c in self.fake.colours if c == (0, 255, 0)]
        self.assertTrue(3 <= len(greens) <= 6, greens)

    def test_dropped_connection_comes_back_by_itself(self):
        strip = self.syncing(self.fake)
        self.assertTrue(wait_for(lambda: strip.state == "live"))
        errors = []
        self.fake.drop_next = True
        aim(strip.glide, (0.0, 0.0, 1.0), 0.0)
        self.assertTrue(wait_for(lambda: (errors.append(strip.error), self.last() == (0, 0, 255))[1]))
        self.assertEqual((set(errors), strip.state, self.bluetooth.connects), ({""}, "live", 2))

    def test_out_of_reach_then_back(self):
        self.fake.in_range = False
        with self.assertLogs("screen_sync.strips", "WARNING"):
            strip = self.syncing(self.fake)
            self.assertTrue(wait_for(lambda: strip.state == "error"))
        self.assertIn("switched on and near this computer", strip.error)
        self.fake.in_range, self.bluetooth.search_takes = True, 0.4
        self.assertTrue(wait_for(lambda: strip.state == "connecting", 4))
        self.assertIn("switched on", strip.error)  # stays on the card while it tries again
        self.assertTrue(wait_for(lambda: strip.state == "live"))
        self.assertEqual(strip.error, "")

    def test_strip_that_never_confirms(self):
        self.fake.confirms = False
        with self.assertLogs("screen_sync.strips", "WARNING"):
            strip = self.syncing(self.fake)
            self.assertTrue(wait_for(lambda: strip.state == "live", 8))
        self.assertTrue(wait_for(lambda: self.last() == (255, 0, 0)))
        self.assertEqual([response for _, _, response in self.fake.commands].count(True), 1)

    def test_ledble_strips(self):
        self.fake.port, self.fake.properties = FFE1, ["write-without-response"]
        self.syncing(self.fake)
        self.assertTrue(wait_for(lambda: self.last() == (255, 0, 0)))

    def test_something_else(self):
        self.fake.port, self.fake.properties = "00002a00-0000-1000-8000-00805f9b34fb", ["read"]
        with self.assertLogs("screen_sync.strips") as logs:
            strip = self.syncing(self.fake)
            self.assertTrue(wait_for(lambda: strip.state == "error"))
        self.assertIn("isn't an LED strip", strip.error)
        self.assertIn(f"only offers {self.fake.port} (read)", logs.output[0])  # to support it one day
        self.assertEqual((self.fake.commands, self.fake.connected), ([], False))

    def test_problems_with_bluetooth_itself(self):
        for reason, words, fix in (("POWERED_OFF", "Bluetooth is off", ""), ("NO_BLUETOOTH", "has no Bluetooth", ""),
                                   ("DENIED_BY_USER", "isn't allowed to use Bluetooth", "bluetooth"),
                                   ("UNKNOWN", "isn't ready: Bluetooth said no", "")):
            self.bluetooth.broken = bluetooth_is(reason)
            with self.subTest(reason), self.assertLogs("screen_sync.strips", "WARNING"):
                strip = self.syncing(self.fake)
                self.assertTrue(wait_for(lambda: strip.state == "error"))
                self.assertIn(words, strip.error)
                self.assertEqual(strip.snapshot()["fix"], fix)
                strip.shutdown()

    def test_paused_light_off_or_unchanged(self):
        strip = self.syncing(self.fake, rest="off")
        self.assertTrue(wait_for(lambda: self.last() == (255, 0, 0)))
        strip.set_streaming(False)
        self.assertTrue(wait_for(lambda: self.fake.power is False))
        self.assertEqual(self.last(), (0, 0, 0))  # for strips that ignore "off"
        strip.set_streaming(True)
        self.assertTrue(wait_for(lambda: self.fake.power and self.last() == (255, 0, 0)))
        strip.choose("rest", "keep")
        sent = len(self.fake.commands)
        strip.set_streaming(False)
        self.assertTrue(wait_for(lambda: not self.fake.connected, 3))
        self.assertEqual((len(self.fake.commands), self.last()), (sent, (255, 0, 0)))
        strip.choose("rest", "warm")  # changing it while paused shows straight away
        self.assertTrue(wait_for(lambda: self.last() == GLOW))

    def test_paused_right_after_it_dropped_out(self):
        strip = self.syncing(self.fake)
        strip.REPEAT_EVERY = 60.0  # so it isn't noticed before the pause
        self.assertTrue(wait_for(lambda: self.last() == (255, 0, 0)))
        time.sleep(0.2)
        self.fake.in_range = False
        self.assertFalse(strip._client.is_connected)
        self.fake.in_range = True
        strip.set_streaming(False)
        self.assertTrue(wait_for(lambda: self.last() == GLOW and strip.state == "standby"))
        self.assertEqual(strip.error, "")

    def test_button(self):
        strip = self.strip(self.fake, order="grb")
        strip.start()
        strip.request_test()
        self.assertTrue(wait_for(lambda: self.last() == (78, 128, 41), 6))  # then its paused light
        self.assertEqual([c for _, c in self.fake.colours[:3]], [(0, 255, 0), (255, 0, 0), (0, 0, 255)])

    def test_quitting_gives_the_paused_light_and_lets_go(self):
        strip = self.syncing(self.fake)
        self.assertTrue(wait_for(lambda: self.last() == (255, 0, 0)))
        strip.shutdown()
        self.assertEqual((self.last(), self.fake.connected, strip.state), (GLOW, False, "stopped"))

    def test_quitting_while_searching_is_quick(self):
        self.fake.in_range = False
        strip = self.strip(self.fake)
        strip.FIND_FOR = 30.0
        strip.set_streaming(True)
        strip.start()
        self.assertTrue(wait_for(lambda: self.bluetooth.scans))
        start = time.monotonic()
        strip.shutdown()
        self.assertEqual(strip.state, "stopped")
        self.assertLess(time.monotonic() - start, 1.0)

    def test_paused_before_it_was_connected(self):
        """It never showed a colour of ours, so it keeps the light it had."""
        self.bluetooth.search_takes = 0.4
        strip = self.syncing(self.fake)
        self.assertTrue(wait_for(lambda: strip.state == "connecting"))
        strip.set_streaming(False)
        self.assertTrue(wait_for(lambda: self.bluetooth.connects and not self.fake.connected, 3))
        self.assertEqual((self.fake.colours, self.fake.power), ([], None))


class SetupTests(StripTestCase):
    def setUp(self):
        self.near, self.far = FakeStrip(signal=-40), FakeStrip("AA:BB:CC:00:11:33", "ELK-BLEDOM", signal=-85)
        self.use(self.far, FakeStrip("AA:BB:CC:00:11:44", "Headphones", signal=-30), self.near,
                 FakeStrip("AA:BB:CC:00:11:55", "Mystery light", signal=-90, services=[FFF0]),
                 FakeStrip("AA:BB:CC:00:11:66", ""))
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.path = os.path.join(home.name, "strips.json")
        self.engine = Engine(SyncSettings(), [], grabber_factory=FakeScreen)
        self.setup = StripSetup(self.engine, self.path,
                                lambda cfgs: [Strip(cfg, lambda: self.engine.settings) for cfg in cfgs])
        self.addCleanup(self.engine.shutdown)

    def names(self):
        return [d["name"] for d in self.setup.search({})["nearby"]]

    def test_finds_strips_first_and_closest_first(self):
        self.assertEqual([(n.name, n.is_strip) for n in search()],
                         [("MELK-OA21 CD", True), ("ELK-BLEDOM", True), ("Mystery light", True), ("Headphones", False)])

    def test_add_sync_remember_remove(self):
        self.engine.start(syncing=True)
        near = self.setup.search({})["nearby"][0]
        self.assertEqual(self.setup.add(near), {"added": "LED strip"})
        self.assertTrue(wait_for(lambda: self.near.colours))
        self.assertNotIn("MELK-OA21 CD", self.names())
        strip = self.engine.bulbs[0]
        self.assertEqual(self.setup.add({"address": self.far.address, "name": self.far.name}), {"added": "LED strip 2"})
        self.assertIs(self.engine.bulbs[0], strip)  # adding one doesn't disturb the others
        self.assertEqual(strip.state, "live")
        self.assertEqual(load_strips(self.path), [StripConfig(self.near.address, "MELK-OA21 CD", "LED strip"),
                                                  StripConfig(self.far.address, "ELK-BLEDOM", "LED strip 2")])
        self.setup.remove({"id": strip.cfg.id})
        self.assertEqual((self.near.colours[-1][1], self.near.connected), (GLOW, False))
        self.assertEqual([s.name for s in load_strips(self.path)], ["LED strip 2"])

    def test_refuses_nonsense(self):
        self.setup.add({"address": self.near.address, "name": self.near.name})
        for step, body in ((self.setup.add, {"address": self.near.address}), (self.setup.add, {"address": "../x"}),
                           (self.setup.add, {}), (self.setup.remove, {"id": "nope"})):
            with self.assertRaises(StripError):
                step(body)
        self.assertEqual(len(self.engine.bulbs), 1)

    def test_broken_or_missing_file(self):
        self.assertEqual(load_strips(self.path), [])
        for text in ("{", "[1]", '[{"address": "x"}]', '{"a": 1}'):
            with open(self.path, "w") as fh:
                fh.write(text)
            with self.assertLogs("screen_sync.strips", "WARNING"):
                self.assertEqual(load_strips(self.path), [])

    def test_command_line_search(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(__main__.main(["--find-strips"]), 0)
        self.assertIn("✓ MELK-OA21 CD", out.getvalue())
        self.bluetooth.broken = bluetooth_is("DENIED_BY_USER")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(__main__.main(["--find-strips"]), 1)
        self.assertIn("isn't allowed to use Bluetooth", out.getvalue())


class WholeAppTests(StripTestCase):
    """Start the app itself and use its panel, like the window does."""

    def setUp(self):
        self.fake = FakeStrip()
        self.use(self.fake)
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = home.name

    def run_app(self, use):
        """Run the app until ``use(call)`` is done with its panel."""
        started = []
        start = server.PanelServer.__init__

        def note(panel, *args, **kwargs):
            start(panel, *args, **kwargs)
            started.append(panel)

        def call(path, body=None):
            request = urllib.request.Request(started[0].url.rstrip("/") + path, json.dumps(body).encode() if body is not None
                                             else None, {"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(request, timeout=10) as reply:
                    return reply.status, json.loads(reply.read())
            except urllib.error.HTTPError as err:
                return err.code, json.loads(err.read())

        def session():
            try:
                if wait_for(lambda: started):
                    use(call)
                    done.append(True)
            finally:
                call("/api/quit", {})

        done = []
        bulb = {"id": "fakebulb00000000001", "key": "0123456789abcdef", "name": "Desk", "category": "dj", "ip": "127.0.0.1"}
        files = [f"--{name}={os.path.join(self.home, name)}.json" for name in ("config", "devices", "settings", "strips")]
        with mock.patch.object(server.PanelServer, "__init__", note), \
                mock.patch.object(Engine.__init__, "__defaults__", (FakeScreen,)), \
                mock.patch("screen_sync.cloud_setup.fetch_devices", lambda *_: [bulb]):
            thread = threading.Thread(target=session)
            thread.start()
            code = __main__.main([*files, "--port=0", "--no-browser", "--no-menubar"])
            thread.join()
        self.assertEqual((code, done), (0, [True]))

    def test_add_choose_restart_remove(self):
        def first_run(call):
            status, reply = call("/api/setup/find-strips", {})
            self.assertEqual((status, [d["name"] for d in reply["nearby"]]), (200, ["MELK-OA21 CD"]))
            status, reply = call("/api/setup/add-strip", reply["nearby"][0])
            self.assertEqual((status, reply["added"]), (200, "LED strip"))
            card, = reply["bulbs"]
            self.assertEqual((card["kind"], card["choices"]), ("strip", {"area": None, "rest": "warm", "order": "rgb"}))
            self.assertTrue(wait_for(lambda: call("/api/state")[1]["bulbs"][0]["state"] == "live", 6))
            status, _ = call("/api/bulbs/" + card["id"], {"rest": "off", "area": "left", "order": "grb"})
            self.assertEqual(status, 200)
            self.assertEqual(call("/api/setup/add-strip", {"address": self.fake.address})[0], 400)

        def second_run(call):
            state = call("/api/state")[1]
            card, = state["bulbs"]
            self.assertEqual((card["name"], card["choices"]), ("LED strip", {"area": "left", "rest": "off", "order": "grb"}))
            self.assertEqual(state["choices"]["rests"], ["warm", "off", "keep"])
            self.assertTrue(wait_for(lambda: call("/api/state")[1]["bulbs"][0]["state"] == "live", 6))
            status, reply = call("/api/setup/cloud", {})  # finding bulbs leaves the strip alone
            self.assertEqual((status, [(b["name"], b["kind"]) for b in reply["bulbs"]]),
                             (200, [("Desk", "bulb"), ("LED strip", "strip")]))
            self.assertEqual((reply["bulbs"][1]["state"], self.bluetooth.connects), ("live", 2))
            reply = call("/api/setup/remove-strip", {"id": card["id"]})[1]
            self.assertEqual([b["name"] for b in reply["bulbs"]], ["Desk"])
            card = call("/api/setup/add-strip", {"address": self.fake.address})[1]["bulbs"][1]
            self.assertEqual(card["choices"], {"area": "left", "rest": "off", "order": "grb"})  # it remembers
            call("/api/setup/remove-strip", {"id": card["id"]})
            self.bluetooth.broken = bluetooth_is("DENIED_BY_USER")
            status, reply = call("/api/setup/find-strips", {})
            self.assertEqual((status, reply["fix"]), (400, "bluetooth"))
            self.assertIn("isn't allowed to use Bluetooth", reply["error"])

        self.run_app(first_run)
        self.assertFalse(self.fake.power)  # quitting switched it off, as chosen
        self.run_app(second_run)
        self.assertEqual(load_strips(os.path.join(self.home, "strips.json")), [])


if __name__ == "__main__":
    unittest.main()
