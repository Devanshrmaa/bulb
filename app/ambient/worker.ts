// Watches the shared screen and works out the lights' colours. It lives in a worker because
// browsers slow down a page that isn't in front, which is how this one runs during a film.
import { type Analysis, analyse, type Area, type Frame, Glide, type RGB, type Settings } from "@/lib/ambient/color";

export type ToWorker =
  | { type: "settings"; settings: Settings; areas: Area[] }
  | { type: "frames"; readable: ReadableStream<VideoFrame> }
  | { type: "picture"; bitmap: ImageBitmap };
export type FromWorker =
  | { type: "colours"; colours: Partial<Record<Area, { screen: RGB; linear: RGB }>>; level: number; fps: number }
  | { type: "need-picture" };

const WIDTH = 160;
const TICK = 1000 / 24;

const canvas = new OffscreenCanvas(WIDTH, 90);
const ctx = canvas.getContext("2d", { willReadFrequently: true })!;
ctx.imageSmoothingEnabled = false;

let settings: Settings | null = null;
let areas: Area[] = [];
let fresh = false; // the canvas or the settings changed since the last analysis
let hasPicture = false;
let asksForPictures = true; // until a stream of frames arrives
let level = 0;
const glides = new Map<Area, Glide>();
const found = new Map<Area, Analysis>();
const reads: number[] = [];

const post = (m: FromWorker) => self.postMessage(m);

function draw(image: CanvasImageSource, w: number, h: number) {
  const height = Math.max(1, Math.round((WIDTH * h) / w));
  if (canvas.height !== height) {
    canvas.height = height; // also resets the context
    ctx.imageSmoothingEnabled = false;
  }
  ctx.drawImage(image, 0, 0, WIDTH, height);
  hasPicture = fresh = true;
}

async function readFrames(readable: ReadableStream<VideoFrame>) {
  asksForPictures = false;
  const reader = readable.getReader();
  for (;;) {
    const { done, value: frame } = await reader.read();
    if (done) return;
    // Draw every one: a still screen sends no more frames, so the last one counts.
    draw(frame, frame.displayWidth, frame.displayHeight);
    frame.close();
  }
}

self.onmessage = ({ data: m }: MessageEvent<ToWorker>) => {
  if (m.type === "settings") {
    settings = m.settings;
    areas = m.areas;
    fresh = true;
  } else if (m.type === "frames") {
    void readFrames(m.readable);
  } else {
    draw(m.bitmap, m.bitmap.width, m.bitmap.height);
    m.bitmap.close();
  }
};

setInterval(() => {
  if (!settings) return;
  if (asksForPictures) post({ type: "need-picture" });
  if (!hasPicture) return;
  const now = performance.now() / 1000;
  if (fresh) {
    fresh = false;
    const frame: Frame = ctx.getImageData(0, 0, canvas.width, canvas.height);
    for (const area of areas) {
      const a = analyse(frame, { ...settings, area }, found.get(area)?.hue ?? null);
      found.set(area, a);
      if (!glides.has(area)) glides.set(area, new Glide());
      glides.get(area)!.aim(a, settings.smoothness, now);
    }
    level = found.get(settings.area)?.level ?? 0;
    reads.push(now);
  }
  while (reads.length && now - reads[0] > 2) reads.shift();
  const colours: Partial<Record<Area, { screen: RGB; linear: RGB }>> = {};
  for (const area of areas) colours[area] = glides.get(area)?.now(now) ?? undefined;
  post({ type: "colours", colours, level, fps: reads.length / 2 });
}, TICK);
