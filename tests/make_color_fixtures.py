"""Record what screen-sync's colour code answers, for tests/color.test.ts to compare with.

Run after changing screen-sync/screen_sync/color.py: python tests/make_color_fixtures.py
"""
import json
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "screen-sync"))
from screen_sync.color import AREAS, ColorSettings, Glide, analyse  # noqa: E402

rng = np.random.default_rng(7)
W, H = 20, 14


def frames():
    yield "black", np.zeros((H, W, 3), np.uint8)
    yield "grey", np.full((H, W, 3), 128, np.uint8)
    yield "noise", rng.integers(0, 256, (H, W, 3), dtype=np.uint8)
    f = np.zeros((H, W, 3), np.uint8)
    f[3:11] = (230, 80, 20)
    f[5:9, 10:] = (20, 60, 220)
    yield "letterboxed film", f
    f = np.zeros((H, W, 3), np.uint8)
    f[:, :10], f[:, 10:] = (200, 20, 20), (20, 200, 20)
    yield "two colours", f
    yield "dim", rng.integers(0, 45, (H, W, 3), dtype=np.uint8)


FRAMES = dict(frames())  # once: some are random
cases = []
for name, frame in FRAMES.items():
    for area in AREAS:
        for extra in ({}, {"style": "natural", "warm_greys": False}, {"max_brightness": 0.5, "saturation_boost": 0.7}):
            for hue in (None, 125.0):
                a = analyse(frame, ColorSettings(area=area, **extra), hue)
                cases.append({"frame": name, "settings": {"area": area, **extra}, "current_hue": hue,
                              "chroma": a.chroma, "brightness": a.brightness, "level": a.screen_level, "hue": a.hue})

glide, steps = Glide(), []
for i, (name, frame) in enumerate(FRAMES.items()):
    glide.aim(analyse(frame, ColorSettings()), 0.4, at=10.0 + i * 0.7)
    for dt in (0.0, 0.05, 0.3):
        at = 10.0 + i * 0.7 + dt
        steps.append({"frame": name, "aim": dt == 0.0, "at": at, "screen": glide.now(at), "linear": glide.now(at, linear=True)})

out = {"width": W, "height": H, "frames": {n: f.reshape(-1).tolist() for n, f in FRAMES.items()}, 
       "cases": cases, "glide": steps}
(HERE / "color-fixtures.json").write_text(json.dumps(out) + "\n")
