"""Drive the real Bulb class against the fake Tuya bulb over TCP."""

import colorsys
import json
import os
import re
import sys
import tempfile
import time
import unittest
from dataclasses import fields

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, ".."))
sys.path.insert(0, HERE)

from fake_bulb import FakeBulb  # noqa: E402
from screen_sync.bulbs import Bulb, BulbConfig  # noqa: E402
from screen_sync.color import Analysis, Glide  # noqa: E402
from screen_sync.config import SyncSettings, load_bulbs, load_settings  # noqa: E402


def wait_for(pred, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.02)
    return False


def show(bulb, rgb):
    """Have the bulb show exactly this colour, without gliding to it."""
    level = max(rgb)
    glide = Glide()
    glide.aim(Analysis(tuple(c / level for c in rgb) if level else None, level, level), 0.0)
    bulb.glide = glide


class BulbTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeBulb().start()
        self.settings = SyncSettings(max_updates_per_second=10)
        cfg = BulbConfig(id=self.fake.dev_id, key="0123456789abcdef", name="Test",
                         ip="127.0.0.1", version=3.3, port=self.fake.port)
        self.bulb = Bulb(cfg, lambda: self.settings)
        self.bulb.start()
        self.assertTrue(wait_for(lambda: self.bulb.state == "ready"), self.bulb.snapshot())

    def tearDown(self):
        self.bulb.shutdown()
        self.fake.close()

    def test_streams_music_colours_and_restores(self):
        self.assertEqual(self.bulb.method, "music")
        self.assertEqual(self.bulb.bulb_type, "B")
        self.bulb.set_streaming(True)
        self.assertTrue(wait_for(lambda: self.bulb.state == "live"))
        self.assertEqual(self.fake.dps["21"], "music")

        show(self.bulb, (1.0, 0.0, 0.0))
        self.assertTrue(wait_for(lambda: len(self.fake.music_colours()) >= 1))
        transition, hue, sat, val = self.fake.music_colours()[-1]
        self.assertEqual((transition, hue, sat, val), (1, 0, 1.0, 1.0))

        show(self.bulb, (0.0, 0.0, 0.5))
        self.assertTrue(wait_for(lambda: self.fake.music_colours()[-1][1] == 240))
        self.assertAlmostEqual(self.fake.music_colours()[-1][3], 0.5, places=2)

        self.bulb.set_streaming(False)
        self.assertTrue(wait_for(lambda: self.fake.dps["21"] == "white"))
        self.assertEqual(self.fake.dps["22"], 800)

    def test_rate_limit(self):
        self.settings.max_updates_per_second = 5
        self.bulb.set_streaming(True)
        self.assertTrue(wait_for(lambda: self.bulb.state == "live"))
        start = time.monotonic()
        i = 0
        while time.monotonic() - start < 2.0:
            show(self.bulb, (1.0, (i % 50) / 50.0, 0.0))  # every push is a new colour
            i += 1
            time.sleep(0.01)
        sent = len(self.fake.music_colours())
        self.assertLessEqual(sent, 12)  # ~5/s for 2s, plus slack
        self.assertGreaterEqual(sent, 7)

    def test_glides_to_a_new_colour_in_small_steps(self):
        self.settings.max_updates_per_second = 12
        red, blue = Analysis((1.0, 0.0, 0.0), 1.0, 1.0), Analysis((0.0, 0.0, 1.0), 1.0, 1.0)
        self.bulb.glide.aim(red, 0.6)
        self.bulb.set_streaming(True)
        self.assertTrue(wait_for(lambda: len(self.fake.music_colours()) == 1))
        self.bulb.glide.aim(blue, 0.6)
        self.assertTrue(wait_for(lambda: self.fake.music_colours()[-1][1:3] == (240, 1.0), timeout=10))
        times = [c["t"] for c in self.fake.commands if "28" in c["dps"]]
        blue = [colorsys.hsv_to_rgb(h / 360, s, v)[2] ** 2.2 for _, h, s, v in self.fake.music_colours()]
        self.assertGreater(len(blue), 20)
        for i in range(3, len(blue)):  # by the clock, counting that colours can be held up on their way
            self.assertLess(blue[i] - blue[i - 1], 0.6 * (times[i] - times[i - 3]) + 0.1)

    def test_unchanged_colour_is_not_resent(self):
        self.bulb.set_streaming(True)
        self.assertTrue(wait_for(lambda: self.bulb.state == "live"))
        for _ in range(30):
            show(self.bulb, (0.2, 0.4, 1.0))
            time.sleep(0.02)
        time.sleep(0.3)
        self.assertEqual(len(self.fake.music_colours()), 1)

    def test_colour_method(self):
        self.bulb.choose("method", "colour")
        self.bulb.set_streaming(True)
        self.assertTrue(wait_for(lambda: self.bulb.state == "live" and self.bulb.method == "colour"))
        show(self.bulb, (0.0, 1.0, 0.0))
        self.assertTrue(wait_for(lambda: self.fake.dps.get("24") == "007803e803e8"))
        self.assertEqual(self.fake.dps["21"], "colour")

    def test_dark_colour_is_floored_not_off(self):
        self.bulb.set_streaming(True)
        self.assertTrue(wait_for(lambda: self.bulb.state == "live"))
        show(self.bulb, (0.0, 0.0, 0.0))
        self.assertTrue(wait_for(lambda: len(self.fake.music_colours()) >= 1))
        self.assertGreaterEqual(self.fake.music_colours()[-1][3], 0.01)

    def test_test_flash_restores_state(self):
        self.bulb.request_test()
        self.assertTrue(wait_for(lambda: len(self.fake.music_colours()) >= 3, timeout=6))
        self.assertTrue(wait_for(lambda: self.fake.dps["21"] == "white", timeout=6))

    def test_reconnects_after_bulb_drops_connection(self):
        self.bulb.set_streaming(True)
        show(self.bulb, (1.0, 0.0, 0.0))
        self.assertTrue(wait_for(lambda: len(self.fake.music_colours()) >= 1))
        before = self.fake.connections
        self.fake.drop_connections()
        time.sleep(0.3)
        show(self.bulb, (0.0, 1.0, 0.0))
        self.assertTrue(wait_for(lambda: self.fake.music_colours()[-1][1] == 120, timeout=8),
                        self.bulb.snapshot())
        self.assertGreater(self.fake.connections, before)

    def test_shutdown_restores(self):
        self.bulb.set_streaming(True)
        show(self.bulb, (1.0, 0.0, 1.0))
        self.assertTrue(wait_for(lambda: len(self.fake.music_colours()) >= 1))
        self.bulb.shutdown()
        self.assertEqual(self.fake.dps["21"], "white")
        self.assertEqual(self.bulb.state, "stopped")


class OtherBulbTests(unittest.TestCase):
    """Bulbs that differ from the usual colour bulb with music mode."""

    def start(self, dps=None, music=True, delay=0.0, confirms=True, **cfg):
        self.fake = FakeBulb(music=music, delay=delay, confirms=confirms).start()
        self.addCleanup(self.fake.close)
        if dps is not None:
            self.fake.dps = dict(dps)
        settings = SyncSettings(max_updates_per_second=10)
        bulb = Bulb(BulbConfig(id=self.fake.dev_id, key="0123456789abcdef", name="Other", ip="127.0.0.1",
                               version=3.3, port=self.fake.port, **cfg), lambda: settings)
        self.addCleanup(bulb.shutdown)
        bulb.start()
        bulb.set_streaming(True)
        show(bulb, (1.0, 0.0, 0.0))
        return bulb

    def keep_changing(self, bulb, seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            show(bulb, (1.0, (time.monotonic() * 0.7) % 1.0, 0.0))
            time.sleep(0.02)

    def test_slow_bulb_does_not_fall_behind(self):
        bulb = self.start(delay=0.25)  # it manages 4 colours a second
        self.keep_changing(bulb, 3.0)
        show(bulb, (0.0, 0.0, 1.0))
        changed = time.monotonic()
        self.assertTrue(wait_for(lambda: self.fake.music_colours()[-1][1] == 240, timeout=10))
        self.assertLess(time.monotonic() - changed, 2.5)  # sending at full speed would put it 6 s behind

    def test_bulb_that_never_confirms_colours_gets_the_full_rate(self):
        bulb = self.start(confirms=False)
        self.keep_changing(bulb, 1.0)
        before = len(self.fake.music_colours())
        self.keep_changing(bulb, 2.0)
        self.assertGreater(len(self.fake.music_colours()) - before, 12)  # of about 20

    def test_without_music_mode_uses_colour_mode(self):
        bulb = self.start(music=False)
        show(bulb, (0.0, 0.0, 1.0))  # blue: the fake bulb starts out red
        self.assertTrue(wait_for(lambda: self.fake.dps["24"] == "00f003e803e8"), (bulb.snapshot(), self.fake.dps))
        self.assertEqual((bulb.state, bulb.method, self.fake.dps["21"]), ("live", "colour", "colour"))
        bulb.set_streaming(False)
        self.assertTrue(wait_for(lambda: self.fake.dps["21"] == "white"))
        self.assertEqual(self.fake.dps["22"], 800)

    def test_flash_works_without_music_mode(self):
        bulb = self.start(music=False)
        self.assertTrue(wait_for(lambda: bulb.method == "colour"))
        bulb.set_streaming(False)
        self.assertTrue(wait_for(lambda: self.fake.dps["21"] == "white"))
        before = len(self.fake.commands)
        bulb.request_test()
        self.assertTrue(wait_for(lambda: len([c for c in self.fake.commands[before:] if "24" in c["dps"]]) >= 3))

    def test_music_mode_chosen_by_hand_is_kept(self):
        bulb = self.start(music=False, method="music")
        self.assertTrue(wait_for(lambda: bulb.state == "live"))
        time.sleep(1.5)
        self.assertEqual(bulb.method, "music")

    def test_older_type_a_bulb_uses_colour_mode(self):
        bulb = self.start({"1": True, "2": "white", "3": 255, "4": 255, "5": "ffffff0000ffff"})
        self.assertTrue(wait_for(lambda: self.fake.dps["5"].startswith("ff0000")), (bulb.snapshot(), self.fake.dps))
        self.assertEqual((bulb.bulb_type, bulb.method, self.fake.dps["2"]), ("A", "colour", "colour"))

    def test_white_only_bulbs_say_why(self):
        for dps in ({"1": True, "2": 500, "3": 0}, {"20": True, "21": "white", "22": 700, "23": 500}):
            with self.subTest(dps=dps):
                bulb = self.start(dps, music=False)
                self.assertTrue(wait_for(lambda: "only does white light" in bulb.error), bulb.snapshot())
                self.assertEqual(bulb.state, "error")
                self.assertTrue(bulb._thread.is_alive())


class BadKeyTests(unittest.TestCase):
    def test_wrong_key_reports_error(self):
        fake = FakeBulb().start()
        try:
            cfg = BulbConfig(id=fake.dev_id, key="wrongwrongwrong!", ip="127.0.0.1", version=3.3, port=fake.port)
            bulb = Bulb(cfg, SyncSettings)
            bulb.start()
            self.assertTrue(wait_for(lambda: bulb.state == "error", timeout=8), bulb.snapshot())
            self.assertTrue(bulb.error)
            bulb.shutdown(timeout=2)
        finally:
            fake.close()

    def test_unreachable_bulb_reports_error(self):
        cfg = BulbConfig(id="x" * 20, key="0123456789abcdef", ip="127.0.0.1", version=3.3, port=1)
        bulb = Bulb(cfg, SyncSettings)
        bulb.start()
        self.assertTrue(wait_for(lambda: bulb.state == "error", timeout=8), bulb.snapshot())
        bulb.shutdown(timeout=2)


class ConfigTests(unittest.TestCase):
    def test_devices_json_from_wizard_is_used(self):
        with tempfile.TemporaryDirectory() as tmp:
            devices = [
                {"name": "Bedroom Bulb", "id": "abc123", "key": "k" * 16, "category": "dj",
                 "ip": "192.168.1.20", "version": "3.3"},
                {"name": "Plug", "id": "plug1", "key": "p" * 16, "category": "cz"},
            ]
            with open(os.path.join(tmp, "devices.json"), "w") as fh:
                json.dump(devices, fh)
            bulbs, source = load_bulbs(os.path.join(tmp, "config.json"), os.path.join(tmp, "devices.json"))
            self.assertEqual([b.name for b in bulbs], ["Bedroom Bulb"])
            self.assertEqual(bulbs[0].version, 3.3)
            self.assertTrue(source.endswith("devices.json"))

    def test_config_json_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "config.json"), "w") as fh:
                json.dump({"bulbs": [{"name": "TV", "id": "id1", "key": "k" * 16, "area": "left"}]}, fh)
            bulbs, _ = load_bulbs(os.path.join(tmp, "config.json"), os.path.join(tmp, "devices.json"))
            self.assertEqual(bulbs[0].area, "left")
            self.assertEqual(bulbs[0].ip, "Auto")

    def test_settings_saved_by_an_older_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "settings.json")
            with open(path, "w") as fh:
                json.dump({"smoothness": 0.6, "area": "edges", "updates_per_second": 6.0}, fh)
            s = load_settings(path)
        self.assertEqual((s.smoothness, s.area), (0.6, "edges"))
        self.assertEqual(s.max_updates_per_second, SyncSettings().max_updates_per_second)  # not the old, slower rate

    def test_panel_only_changes_settings_that_exist(self):
        with open(os.path.join(HERE, "..", "screen_sync", "panel.html"), encoding="utf-8") as fh:
            html = fh.read()
        moods = re.search(r"const PRESETS = \{(.*?)\n  \};", html, re.S).group(1)
        used = set(re.findall(r'data-setting="(\w+)"', html)) | set(re.findall(r"(\w+): (?=[\"\d])", moods))
        self.assertGreater(len(used), 8)
        self.assertEqual(used - {f.name for f in fields(SyncSettings)}, set())

    def test_settings_validation(self):
        s = SyncSettings()
        s.update({"saturation_boost": 9, "smoothness": "0.3"})
        self.assertEqual(s.saturation_boost, 2.5)
        self.assertEqual(s.smoothness, 0.3)
        with self.assertRaises(ValueError):
            s.update({"area": "sideways"})


if __name__ == "__main__":
    unittest.main()
