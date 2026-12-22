"""Turn a screen frame into one pleasant ambient colour.

Everything here is pure numpy so it can be unit-tested without a screen or a
bulb. Colours are floats in 0..1. A "chroma" colour is a hue/saturation pair
expressed as RGB at full value (its brightest channel is 1.0); brightness is
kept separately and multiplied in at the end.
"""

from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass

import numpy as np

RGB = tuple[float, float, float]

# Cosy ~2800K tint used instead of harsh RGB-white when the screen is grey
# (documents, black-and-white films, desktop).
WARM_WHITE: RGB = (1.0, 0.80, 0.60)
NEUTRAL_WHITE: RGB = (1.0, 1.0, 1.0)

# Rec.709 luma weights (applied to gamma-encoded values; good enough here).
_LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)

AREAS = ("full", "edges", "center", "left", "right", "top", "bottom")
STYLES = ("vivid", "natural")


@dataclass
class ColorSettings:
    style: str = "vivid"            # "vivid": dominant colour; "natural": average colour
    area: str = "full"              # which part of the screen to read, see AREAS
    saturation_boost: float = 1.25  # >1 makes colours richer
    max_brightness: float = 1.0     # 0..1 ceiling
    min_brightness: float = 0.04    # 0..1 floor (dark scenes never switch the bulb off)
    follow_brightness: float = 0.8  # 0 = always max brightness, 1 = fully follow the screen
    black_level: float = 0.07       # pixels darker than this are ignored (letterbox bars)
    warm_greys: bool = True         # grey content -> warm white instead of cold white


@dataclass
class Analysis:
    chroma: RGB | None   # None when the frame is (nearly) black: keep the previous hue
    brightness: float    # 0..1, already clamped to the min/max settings
    screen_level: float  # how bright the frame looks, 0..1 (for display)


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def _normalise(rgb: np.ndarray | RGB) -> RGB:
    """Scale a colour so its brightest channel is 1.0."""
    arr = np.asarray(rgb, dtype=np.float64)
    peak = float(arr.max())
    if peak <= 1e-6:
        return WARM_WHITE
    arr = arr / peak
    return (float(arr[0]), float(arr[1]), float(arr[2]))


def trim_black_bars(frame: np.ndarray, black_level: float = 0.07) -> np.ndarray:
    """Crop letterbox / pillarbox bars so 'edges' reads the picture, not the bars."""
    if frame.size == 0:
        return frame
    limit = black_level * 255.0
    peak = frame.max(axis=2)
    rows = np.flatnonzero(peak.max(axis=1) > limit)
    cols = np.flatnonzero(peak.max(axis=0) > limit)
    if rows.size == 0 or cols.size == 0:
        return frame  # fully black: leave it, the analysis treats it as dark
    return frame[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


def select_area(frame: np.ndarray, area: str) -> np.ndarray:
    """Return the pixels (N x 3) of the requested part of an H x W x 3 frame."""
    h, w = frame.shape[:2]
    if area == "full" or h < 4 or w < 4:
        part = frame
    elif area == "center":
        part = frame[h // 5: h - h // 5, w // 5: w - w // 5]
    elif area == "left":
        part = frame[:, : max(1, int(w * 0.4))]
    elif area == "right":
        part = frame[:, w - max(1, int(w * 0.4)):]
    elif area == "top":
        part = frame[: max(1, int(h * 0.4))]
    elif area == "bottom":
        part = frame[h - max(1, int(h * 0.4)):]
    elif area == "edges":
        bh, bw = max(1, int(h * 0.18)), max(1, int(w * 0.12))
        return np.concatenate([
            frame[:bh].reshape(-1, 3),
            frame[h - bh:].reshape(-1, 3),
            frame[bh:h - bh, :bw].reshape(-1, 3),
            frame[bh:h - bh, w - bw:].reshape(-1, 3),
        ])
    else:
        raise ValueError(f"unknown area {area!r}; choose one of {', '.join(AREAS)}")
    return part.reshape(-1, 3)


def _hues(px: np.ndarray, mx: np.ndarray, chroma: np.ndarray) -> np.ndarray:
    """Vectorised hue in degrees (0..360) for N x 3 float pixels."""
    r, g, b = px[:, 0], px[:, 1], px[:, 2]
    safe = np.where(chroma > 1e-6, chroma, 1.0)
    h = np.select(
        [mx == r, mx == g],
        [((g - b) / safe) % 6.0, (b - r) / safe + 2.0],
        default=(r - g) / safe + 4.0,
    )
    return h * 60.0


def _boost(chroma: RGB, boost: float) -> RGB:
    h, s, _ = colorsys.rgb_to_hsv(*chroma)
    return colorsys.hsv_to_rgb(h, _clamp(s * boost), 1.0)


def _blend_towards_neutral(chroma: RGB, colourfulness: float, warm: bool) -> RGB:
    """Low-colour scenes fade to (warm) white instead of a muddy tint."""
    t = _clamp((colourfulness - 0.04) / 0.16)
    neutral = np.asarray(WARM_WHITE if warm else NEUTRAL_WHITE)
    mixed = neutral + (np.asarray(chroma) - neutral) * t
    return _normalise(mixed)


def _brightness(screen_level: float, s: ColorSettings) -> float:
    # Typical video sits around 0.15-0.4; 0.45+ counts as "fully bright".
    follow = _clamp(screen_level / 0.45) ** 0.8
    k = _clamp(s.follow_brightness)
    b = s.max_brightness * ((1.0 - k) + k * follow)
    return _clamp(b, _clamp(s.min_brightness), _clamp(s.max_brightness))


def analyse(frame: np.ndarray, s: ColorSettings) -> Analysis:
    """Pick the ambient colour and brightness for one H x W x 3 uint8 RGB frame."""
    frame = trim_black_bars(frame, s.black_level)
    px = select_area(frame, s.area).astype(np.float32) / 255.0
    if px.size == 0:
        return Analysis(None, _clamp(s.min_brightness), 0.0)

    mx = px.max(axis=1)
    mn = px.min(axis=1)
    chroma_px = mx - mn
    # Mix luma with the brightest channel so a vivid blue or red scene still
    # counts as bright (pure luma would call a saturated blue screen "dark").
    screen_level = float((0.5 * (px @ _LUMA) + 0.5 * mx).mean())
    brightness = _brightness(screen_level, s)

    lit = mx > s.black_level
    if lit.sum() < max(4, 0.003 * len(px)):
        return Analysis(None, _clamp(s.min_brightness), screen_level)

    px, mx, chroma_px = px[lit], mx[lit], chroma_px[lit]
    sat = chroma_px / np.maximum(mx, 1e-6)
    # How colourful is the picture overall (brightness-weighted mean saturation)?
    colourfulness = float((sat * mx).sum() / max(float(mx.sum()), 1e-6))

    if s.style == "natural":
        weights = mx
        mean = (px * weights[:, None]).sum(axis=0) / max(float(weights.sum()), 1e-6)
        chroma = _normalise(mean)
        colourfulness = colorsys.rgb_to_hsv(*chroma)[1]
    else:
        # Vivid: find the dominant hue, weighting saturated, bright pixels most.
        weights = sat * sat * mx
        total = float(weights.sum())
        if total < 1e-3:
            chroma = WARM_WHITE
        else:
            bins = 36  # 10 degree buckets
            idx = (_hues(px, mx, chroma_px) / (360.0 / bins)).astype(np.int64) % bins
            hist = np.bincount(idx, weights=weights, minlength=bins)
            hist = hist + 0.5 * (np.roll(hist, 1) + np.roll(hist, -1))
            peak = int(np.argmax(hist))
            dist = np.abs(idx - peak)
            near = np.minimum(dist, bins - dist) <= 2
            w = weights[near]
            mean = (px[near] * w[:, None]).sum(axis=0) / max(float(w.sum()), 1e-6)
            chroma = _normalise(mean)

    chroma = _boost(chroma, s.saturation_boost)
    chroma = _blend_towards_neutral(chroma, colourfulness, s.warm_greys)
    return Analysis(chroma, brightness, screen_level)


class Smoother:
    """Exponential smoothing that reacts faster to hard scene cuts.

    Smoothing is done on the final colour (chroma x brightness) so hue and
    brightness glide together.
    """

    def __init__(self) -> None:
        self.rgb: np.ndarray | None = None
        self.chroma: RGB = WARM_WHITE

    def reset(self) -> None:
        self.rgb = None

    def update(self, a: Analysis, dt: float, smoothness: float) -> RGB:
        if a.chroma is not None:
            self.chroma = a.chroma
        target = np.asarray(self.chroma, dtype=np.float64) * a.brightness
        if self.rgb is None:
            self.rgb = target
        else:
            tau = 0.04 + (_clamp(smoothness) ** 1.5) * 2.0  # seconds
            if float(np.abs(target - self.rgb).max()) > 0.45:
                tau *= 0.35  # scene cut: catch up quickly
            alpha = 1.0 - math.exp(-max(dt, 0.0) / tau)
            self.rgb = self.rgb + (target - self.rgb) * alpha
        r, g, b = (float(c) for c in np.clip(self.rgb, 0.0, 1.0))
        return (r, g, b)


def to_hex(rgb: RGB) -> str:
    return "#%02x%02x%02x" % tuple(int(round(_clamp(c) * 255)) for c in rgb)
