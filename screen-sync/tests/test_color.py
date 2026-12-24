import colorsys
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from screen_sync.color import (  # noqa: E402
    WARM_WHITE,
    Analysis,
    ColorSettings,
    Glide,
    analyse,
    select_area,
    settle_time,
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


    def test_two_equal_colours_do_not_make_it_flicker(self):
        def orange_and_teal(split):
            f = solid((230, 120, 20))
            f[:, split:] = (20, 150, 160)
            return f

        s, hue, picked = ColorSettings(), None, []
        for split in (66, 58) * 5:  # each is a little stronger in turn
            a = analyse(orange_and_teal(split), s, hue)
            hue = a.hue
            picked.append(hue_of(a.chroma))
        self.assertLess(max(picked) - min(picked), 5, picked)
        self.assertLess(abs(hue_of(analyse(orange_and_teal(20), s, hue).chroma) - 184), 10)  # teal clearly wins now


class GlideTests(unittest.TestCase):
    RED, BLUE = Analysis((1.0, 0.0, 0.0), 1.0, 1.0), Analysis((0.0, 0.0, 1.0), 1.0, 1.0)

    def cut(self, smoothness, per_second=12, seconds=None, before=RED, after=BLUE):
        """Read the light like a bulb does while the screen cuts from one colour to another."""
        glide = Glide()
        glide.aim(before, smoothness, at=100.0)
        glide.aim(after, smoothness, at=101.0)
        seconds = seconds or 3 * settle_time(smoothness)
        return np.array([glide.now(at=101.0 + i / per_second) for i in range(int(seconds * per_second) + 1)])

    def test_a_scene_cut_has_no_visible_step(self):
        blue = self.cut(0.6)[:, 2] ** Glide.GAMMA  # 0 = still red, 1 = all blue
        steps = np.diff(blue)
        self.assertLess(steps.max(), 0.08)
        self.assertLess(steps[0], 0.02)  # sets off gently
        self.assertGreaterEqual(steps.min(), 0.0)  # and never swings back
        self.assertGreater(blue[-1], 0.995)

    def test_takes_the_time_the_smoothness_says(self):
        for smoothness in (0.2, 0.6, 1.0):
            blue = self.cut(smoothness, per_second=50)[:, 2] ** Glide.GAMMA
            self.assertAlmostEqual(np.argmax(blue >= 0.9) / 50, settle_time(smoothness), delta=0.05)
        self.assertLess(settle_time(0.0), settle_time(0.2))
        self.assertLess(settle_time(0.2), 0.6)  # the gaming mood stays quick

    def test_blends_like_two_lamps_without_going_dim(self):
        light = (self.cut(0.6) ** 2.2).sum(axis=1)  # what comes out of the lamp for a colour value
        self.assertGreater(light.min(), 0.98)
        self.assertLess(light.max(), 1.02)

    def test_same_glide_however_often_it_is_read(self):
        slow, fast = self.cut(0.6, per_second=4, seconds=4), self.cut(0.6, per_second=60, seconds=4)
        np.testing.assert_allclose(slow, fast[::15], atol=1e-9)

    def test_changing_smoothness_half_way_does_not_overshoot(self):
        glide = Glide()
        glide.aim(self.RED, 0.1, at=100.0)
        glide.aim(self.BLUE, 0.1, at=101.0)
        glide.aim(self.BLUE, 1.0, at=101.05)  # moving fast when the slider goes to the slowest
        blue = [glide.now(at=101.05 + i / 20)[2] for i in range(300)]
        self.assertTrue(all(b >= a for a, b in zip(blue, blue[1:])))
        self.assertGreater(blue[0], 0.2)
        self.assertLess(blue[10], 1.0)

    def test_dark_frame_dims_but_keeps_the_hue(self):
        s = ColorSettings(follow_brightness=0, min_brightness=0.1)
        glide = Glide()
        glide.aim(analyse(solid((0, 0, 255)), s), 0.0, at=100.0)
        glide.aim(analyse(solid((0, 0, 0)), s), 0.0, at=101.0)
        out = glide.now(at=106.0)
        self.assertAlmostEqual(out[2], 0.1, places=2)
        self.assertLess(out[0], 0.01)

    def test_first_colour_is_shown_at_once(self):
        glide = Glide()
        self.assertIsNone(glide.now())
        glide.aim(self.BLUE, 1.0)
        self.assertEqual(glide.now(), (0.0, 0.0, 1.0))

    def test_to_hex(self):
        self.assertEqual(to_hex((1.0, 0.5, 0.0)), "#ff8000")


if __name__ == "__main__":
    unittest.main()
