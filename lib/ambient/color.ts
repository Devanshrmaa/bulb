// Turns a screen frame into one pleasant ambient colour.
// A port of screen-sync/screen_sync/color.py: tests/color.test.ts holds the two to the same results.

export type RGB = [number, number, number]; // 0..1

export const WARM_WHITE: RGB = [1.0, 0.8, 0.6];
const NEUTRAL_WHITE: RGB = [1, 1, 1];

export const AREAS = ["full", "edges", "center", "left", "right", "top", "bottom"] as const;
export type Area = (typeof AREAS)[number];

export interface Settings {
  style: "vivid" | "natural";
  area: Area;
  saturation_boost: number;
  max_brightness: number;
  min_brightness: number;
  follow_brightness: number;
  black_level: number;
  warm_greys: boolean;
  smoothness: number;
}

export const DEFAULTS: Settings = {
  style: "vivid",
  area: "full",
  saturation_boost: 1.25,
  max_brightness: 1,
  min_brightness: 0.04,
  follow_brightness: 0.8,
  black_level: 0.07,
  warm_greys: true,
  smoothness: 0.55,
};

export interface Frame {
  width: number;
  height: number;
  data: ArrayLike<number>; // RGBA, 0..255
}

export interface Analysis {
  chroma: RGB | null; // null when the frame is (nearly) black: keep the previous hue
  brightness: number;
  level: number; // how bright the frame looks
  hue: number | null;
}

const clamp = (x: number, lo = 0, hi = 1) => (x < lo ? lo : x > hi ? hi : x);
const mod = (x: number, n: number) => ((x % n) + n) % n;

function normalise(c: RGB): RGB {
  const peak = Math.max(...c);
  return peak <= 1e-6 ? WARM_WHITE : [c[0] / peak, c[1] / peak, c[2] / peak];
}

export function toHsv([r, g, b]: RGB): { h: number; s: number; v: number } {
  const v = Math.max(r, g, b);
  const c = v - Math.min(r, g, b);
  if (c <= 0) return { h: 0, s: 0, v };
  const h = v === r ? mod((g - b) / c, 6) : v === g ? (b - r) / c + 2 : (r - g) / c + 4;
  return { h: h * 60, s: c / v, v };
}

function boosted(c: RGB, boost: number): RGB {
  const { h, s } = toHsv(c);
  const richer = clamp(s * boost);
  const channel = (n: number) => {
    const k = mod(n + h / 60, 6);
    return 1 - richer * clamp(Math.min(k, 4 - k));
  };
  return [channel(5), channel(3), channel(1)];
}

/** The picture without its letterbox bars, as [top, bottom, left, right) bounds. */
function pictureBounds({ width: w, height: h, data }: Frame, blackLevel: number) {
  const limit = blackLevel * 255;
  let top = h, bottom = 0, left = w, right = 0;
  for (let y = 0; y < h; y++) {
    for (let x = 0; x < w; x++) {
      const i = (y * w + x) * 4;
      if (data[i] > limit || data[i + 1] > limit || data[i + 2] > limit) {
        if (y < top) top = y;
        if (y >= bottom) bottom = y + 1;
        if (x < left) left = x;
        if (x >= right) right = x + 1;
      }
    }
  }
  return bottom ? { top, bottom, left, right } : { top: 0, bottom: h, left: 0, right: w };
}

function inArea(area: Area, w: number, h: number): (x: number, y: number) => boolean {
  if (area === "edges") {
    const bh = Math.max(1, Math.floor(h * 0.18));
    const bw = Math.max(1, Math.floor(w * 0.12));
    if (h >= 4 && w >= 4) return (x, y) => y < bh || y >= h - bh || x < bw || x >= w - bw;
  }
  if (area === "full" || h < 4 || w < 4) return () => true;
  const mx = Math.floor(w / 5), my = Math.floor(h / 5);
  const sx = Math.max(1, Math.floor(w * 0.4)), sy = Math.max(1, Math.floor(h * 0.4));
  switch (area) {
    case "center": return (x, y) => x >= mx && x < w - mx && y >= my && y < h - my;
    case "left": return (x) => x < sx;
    case "right": return (x) => x >= w - sx;
    case "top": return (_, y) => y < sy;
    default: return (_, y) => y >= h - sy;
  }
}

/** Which 10 degree bucket a pixel's hue falls in. In 32-bit floats like the app, so the two agree at the borders. */
function hueBucket(r: number, g: number, b: number): number {
  const f = Math.fround;
  const mx = Math.max(r, g, b);
  const c = f(mx - Math.min(r, g, b)) || 1;
  const h = mx === r ? f(mod(f(f(g - b) / c), 6)) : mx === g ? f(f(f(b - r) / c) + 2) : f(f(f(r - g) / c) + 4);
  return Math.floor(f(f(h * 60) / 10)) % 36;
}

/** currentHue: the hue picked last time. Between two about equally strong colours, the choice stays with it. */
export function analyse(frame: Frame, s: Settings, currentHue: number | null = null): Analysis {
  const { top, bottom, left, right } = pictureBounds(frame, s.black_level);
  const wanted = inArea(s.area, right - left, bottom - top);
  const lit: number[] = []; // r, g, b, brightest, saturation of each pixel that isn't black
  let count = 0, levels = 0, satSum = 0, maxSum = 0;
  for (let y = top; y < bottom; y++) {
    for (let x = left; x < right; x++) {
      if (!wanted(x - left, y - top)) continue;
      const i = (y * frame.width + x) * 4;
      const r = Math.fround(frame.data[i] / 255), g = Math.fround(frame.data[i + 1] / 255), b = Math.fround(frame.data[i + 2] / 255);
      const mx = Math.max(r, g, b);
      count++;
      levels += 0.5 * (0.2126 * r + 0.7152 * g + 0.0722 * b) + 0.5 * mx;
      if (mx <= s.black_level) continue;
      const sat = (mx - Math.min(r, g, b)) / mx;
      lit.push(r, g, b, mx, sat);
      satSum += sat * mx;
      maxSum += mx;
    }
  }
  const floor = clamp(s.min_brightness);
  const level = count ? levels / count : 0;
  if (lit.length / 5 < Math.max(4, 0.003 * count)) return { chroma: null, brightness: floor, level, hue: null };

  const follow = clamp(level / 0.45) ** 0.8;
  const k = clamp(s.follow_brightness);
  // Same order as Python's clamp: the floor wins if it is above the ceiling.
  const brightness = clamp(s.max_brightness * (1 - k + k * follow), floor, clamp(s.max_brightness));

  let colourfulness = satSum / maxSum;
  let hue: number | null = null;
  let chroma: RGB = WARM_WHITE;
  const mean = (weight: (at: number) => number): RGB => {
    let r = 0, g = 0, b = 0, total = 0;
    for (let p = 0; p < lit.length; p += 5) {
      const w = weight(p);
      r += lit[p] * w; g += lit[p + 1] * w; b += lit[p + 2] * w; total += w;
    }
    total = Math.max(total, 1e-6);
    return normalise([r / total, g / total, b / total]);
  };

  if (s.style === "natural") {
    chroma = mean((p) => lit[p + 3]);
    colourfulness = toHsv(chroma).s;
  } else {
    const BINS = 36;
    const weight = (p: number) => lit[p + 4] ** 2 * lit[p + 3];
    const bin = new Uint8Array(lit.length / 5);
    const raw = new Array<number>(BINS).fill(0);
    let total = 0;
    for (let p = 0; p < lit.length; p += 5) {
      const b = hueBucket(lit[p], lit[p + 1], lit[p + 2]);
      bin[p / 5] = b;
      raw[b] += weight(p);
      total += weight(p);
    }
    if (total >= 1e-3) {
      let peak = 0, best = -1;
      for (let b = 0; b < BINS; b++) {
        let score = raw[b] + 0.5 * (raw[mod(b - 1, BINS)] + raw[(b + 1) % BINS]);
        if (currentHue !== null) {
          const away = Math.abs(mod(b * 10 + 5 - currentHue + 180, 360) - 180);
          score *= 1 + 0.5 * clamp(1 - away / 30);
        }
        if (score > best) { best = score; peak = b; }
      }
      hue = peak * 10 + 5;
      chroma = mean((p) => {
        const d = Math.abs(bin[p / 5] - peak);
        return Math.min(d, BINS - d) <= 2 ? weight(p) : 0;
      });
    }
  }

  // Low-colour scenes fade to (warm) white instead of a muddy tint.
  const rich = boosted(chroma, s.saturation_boost);
  const t = clamp((colourfulness - 0.04) / 0.16);
  const neutral = s.warm_greys ? WARM_WHITE : NEUTRAL_WHITE;
  const mixed = neutral.map((n, i) => n + (rich[i] - n) * t) as RGB;
  return { chroma: normalise(mixed), brightness, level, hue };
}

/** How long the light takes to get 90% of the way to a new colour, in seconds. */
export const settleTime = (smoothness: number) => 0.1 + 5.9 * clamp(smoothness) ** 1.75;

const GAMMA = 2.2;

/** Moves the light like a weight on a spring that never bounces. Colours cross-fade in linear light. */
export class Glide {
  private goal = [...WARM_WHITE.map((c) => c ** GAMMA), 0]; // linear R, G, B, then brightness
  private pos: number[] | null = null; // null until the first aim, which is shown at once
  private pace = [0, 0, 0, 0];
  private tau = 1;
  private at = 0;

  aim(a: Analysis, smoothness: number, at: number): void {
    this.advance(at);
    const colour = a.chroma ? a.chroma.map((c) => c ** GAMMA) : this.goal.slice(0, 3);
    this.goal = [...colour, a.brightness];
    this.tau = settleTime(smoothness) / 3.89;
    this.pos ??= [...this.goal];
  }

  /** `screen` is a screen colour, which bulbs understand. `linear` is how much light each LED should give. */
  now(at: number): { screen: RGB; linear: RGB } | null {
    this.advance(at);
    if (!this.pos) return null;
    const [r, g, b, level] = this.pos.map((c) => clamp(c));
    return {
      screen: [r, g, b].map((c) => c ** (1 / GAMMA) * level) as RGB,
      linear: [r * level, g * level, b * level],
    };
  }

  private advance(at: number): void {
    const t = (at - this.at) / this.tau;
    if (t <= 0) return;
    this.at = at;
    if (!this.pos) return;
    const fade = Math.exp(-t);
    for (let i = 0; i < 4; i++) {
      const gap = this.pos[i] - this.goal[i];
      const push = this.pace[i] + gap;
      this.pos[i] = this.goal[i] + (gap + push * t) * fade;
      this.pace[i] = (this.pace[i] - push * t) * fade;
    }
  }
}

export const toHex = (c: RGB) =>
  "#" + c.map((x) => Math.round(clamp(x) * 255).toString(16).padStart(2, "0")).join("");
