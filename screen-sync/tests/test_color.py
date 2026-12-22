import colorsys
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from screen_sync.color import (  # noqa: E402
    WARM_WHITE,
    ColorSettings,
    Smoother,
    analyse,
    select_area,
    to_hex,
    trim_black_bars,
)


def solid(rgb, h=90, w=160):
    frame = np.zeros((h, w, 3), dtype=np.uint8)
    frame[:] = rgb
    return frame


def hue_of(rgb):
    return colorsys.rgb_to_hsv(*rgb)[0] * 360.0


class AnalyseTests(unittest.TestCase):
    def test_solid_red_gives_red(self):
        a = analyse(solid((220, 20, 20)), ColorSettings())
        self.assertIsNotNone(a.chroma)
        r, g, b = a.chroma
        self.assertAlmostEqual(r, 1.0, places=3)
        self.assertLess(g, 0.1)
        self.assertLess(b, 0.1)

    def test_vivid_picks_dominant_colour_over_grey_background(self):
        frame = solid((90, 90, 90))
        frame[20:70, 40:120] = (30, 60, 230)  # big blue area
        frame[0:5, 0:5] = (230, 30, 30)       # tiny red logo
        a = analyse(frame, ColorSettings(style="vivid"))
        self.assertTrue(200 < hue_of(a.chroma) < 250, hue_of(a.chroma))

    def test_black_frame_keeps_previous_hue_and_dims(self):
        s = ColorSettings(min_brightness=0.05)
        a = analyse(solid((0, 0, 0)), s)
        self.assertIsNone(a.chroma)
        self.assertAlmostEqual(a.brightness, 0.05)

    def test_grey_content_becomes_warm_white(self):
        a = analyse(solid((200, 200, 200)), ColorSettings(warm_greys=True))
        for got, want in zip(a.chroma, WARM_WHITE):
            self.assertAlmostEqual(got, want, places=2)

    def test_grey_content_neutral_when_warm_disabled(self):
        a = analyse(solid((200, 200, 200)), ColorSettings(warm_greys=False))
        self.assertGreater(min(a.chroma), 0.95)

    def test_natural_mode_averages(self):
        frame = solid((255, 0, 0))
        frame[:, 80:] = (0, 0, 255)
        a = analyse(frame, ColorSettings(style="natural", saturation_boost=1.0))
        self.assertTrue(280 < hue_of(a.chroma) < 320, hue_of(a.chroma))

    def test_brightness_follows_screen(self):
        s = ColorSettings(follow_brightness=1.0, min_brightness=0.02, max_brightness=1.0)
        dark = analyse(solid((40, 10, 10)), s).brightness
        bright = analyse(solid((250, 60, 60)), s).brightness
        self.assertLess(dark, bright)
        self.assertAlmostEqual(bright, 1.0, places=2)

    def test_follow_zero_is_constant_max(self):
        s = ColorSettings(follow_brightness=0.0, max_brightness=0.7)
        self.assertAlmostEqual(analyse(solid((40, 10, 10)), s).brightness, 0.7)

    def test_letterbox_bars_are_trimmed(self):
        frame = np.zeros((90, 160, 3), dtype=np.uint8)
        frame[20:70] = (0, 200, 0)
        trimmed = trim_black_bars(frame)
        self.assertEqual(trimmed.shape[0], 50)
        a = analyse(frame, ColorSettings(area="edges"))
        self.assertTrue(100 < hue_of(a.chroma) < 140)

    def test_left_and_right_areas(self):
        frame = solid((255, 0, 0))
        frame[:, 80:] = (0, 0, 255)
        left = analyse(frame, ColorSettings(area="left")).chroma
        right = analyse(frame, ColorSettings(area="right")).chroma
        self.assertGreater(left[0], 0.9)
        self.assertGreater(right[2], 0.9)

    def test_every_area_returns_pixels(self):
        frame = solid((10, 200, 10))
        for area in ("full", "edges", "center", "left", "right", "top", "bottom"):
            self.assertEqual(select_area(frame, area).shape[1], 3, area)


class SmootherTests(unittest.TestCase):
    def test_glides_towards_target(self):
        sm = Smoother()
        red = analyse(solid((255, 0, 0)), ColorSettings(follow_brightness=0))
        green = analyse(solid((0, 255, 0)), ColorSettings(follow_brightness=0))
        sm.update(red, 0.1, 0.5)
        mid = sm.update(green, 0.05, 0.9)
        self.assertGreater(mid[0], 0.2)  # still partly red
        for _ in range(200):
            end = sm.update(green, 0.05, 0.9)
        self.assertLess(end[0], 0.02)
        self.assertGreater(end[1], 0.98)

    def test_dark_frame_keeps_hue(self):
        sm = Smoother()
        s = ColorSettings(follow_brightness=0, min_brightness=0.1)
        sm.update(analyse(solid((0, 0, 255)), s), 0.1, 0.0)
        out = sm.update(analyse(solid((0, 0, 0)), s), 5.0, 0.0)
        self.assertAlmostEqual(out[2], 0.1, places=2)
        self.assertLess(out[0], 0.01)

    def test_to_hex(self):
        self.assertEqual(to_hex((1.0, 0.5, 0.0)), "#ff8000")


if __name__ == "__main__":
    unittest.main()
