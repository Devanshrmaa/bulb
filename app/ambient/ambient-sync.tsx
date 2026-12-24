"use client";

import Link from "next/link";
import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import {
  type Account, type CloudDevice, CloudBulb, tuya, usage,
} from "@/lib/ambient/cloud-bulb";
import { type Area, AREAS, DEFAULTS, type Settings, toHex } from "@/lib/ambient/color";
import { type Light, messageOf } from "@/lib/ambient/light";
import { canUseBluetooth, type Order, ORDERS, pickStrip, type Rest, Strip } from "@/lib/ambient/strip";
import styles from "./ambient.module.css";
import type { FromWorker, ToWorker } from "./worker";

type Mood = Partial<Settings>;
const MOODS: Record<string, Mood> = {
  Movie: { style: "vivid", area: "edges", smoothness: 0.6, saturation_boost: 1.25, follow_brightness: 0.85, max_brightness: 1, min_brightness: 0.03 },
  Gaming: { style: "vivid", area: "full", smoothness: 0.2, saturation_boost: 1.35, follow_brightness: 0.6, max_brightness: 1, min_brightness: 0.05 },
  Chill: { style: "natural", area: "full", smoothness: 0.85, saturation_boost: 1.1, follow_brightness: 0.5, max_brightness: 0.6, min_brightness: 0.08 },
  Party: { style: "vivid", area: "full", smoothness: 0.1, saturation_boost: 1.7, follow_brightness: 0.9, max_brightness: 1, min_brightness: 0.02 },
};
const AREA_NAMES: Record<Area, string> = {
  full: "Whole screen", edges: "Edges", center: "Centre", left: "Left side", right: "Right side", top: "Top", bottom: "Bottom",
};
const REGIONS: Record<string, string> = {
  in: "India", sg: "Singapore", eu: "Central Europe", "eu-w": "Western Europe", us: "Western America", "us-e": "Eastern America", cn: "China",
};
const STATE_NAMES = { standby: "Standby", connecting: "Connecting…", live: "Syncing", error: "Problem" };

type Slider = { key: "saturation_boost" | "smoothness" | "max_brightness" | "follow_brightness" | "min_brightness" | "black_level"; label: string; min: number; max: number; step: number; note?: string };
const SLIDERS: Slider[] = [
  { key: "smoothness", label: "Smoothness", min: 0, max: 1, step: 0.01, note: "Low is snappy, high is slow, dreamy fades." },
  { key: "saturation_boost", label: "Colour richness", min: 0.5, max: 2.5, step: 0.05 },
  { key: "max_brightness", label: "Max brightness", min: 0.02, max: 1, step: 0.01 },
  { key: "follow_brightness", label: "Follow screen brightness", min: 0, max: 1, step: 0.01, note: "0% keeps your lights at max brightness. 100% dims them in dark scenes." },
  { key: "min_brightness", label: "Dark-scene glow", min: 0.01, max: 0.5, step: 0.01 },
  { key: "black_level", label: "Ignore pixels darker than", min: 0, max: 0.3, step: 0.01, note: "Skips black letterbox bars and dark menus." },
];

const pct = (v: number) => Math.round(v * 100) + "%";

// What this browser remembers between visits.
type LightChoices = { area?: Area | ""; order?: Order; restAs?: Rest };
type Saved = { settings?: Partial<Settings>; bulbSeconds?: number; lights?: Record<string, LightChoices>; bulbs?: CloudDevice[]; account?: Account };
const STORE = "ambient-sync";
function load(): Saved {
  try {
    return JSON.parse(localStorage.getItem(STORE) ?? "{}") ?? {};
  } catch {
    return {};
  }
}
function save(change: Saved) {
  try {
    localStorage.setItem(STORE, JSON.stringify({ ...load(), ...change }));
  } catch {
    // private window: it works, but isn't remembered
  }
}

/** Chrome and Edge can hand the frames to the worker themselves, which keeps going behind other windows. */
type TrackProcessor = new (o: { track: MediaStreamTrack; maxBufferSize?: number }) => { readable: ReadableStream<VideoFrame> };
const trackProcessor = () => (window as unknown as { MediaStreamTrackProcessor?: TrackProcessor }).MediaStreamTrackProcessor;

type Screen = { stream: MediaStream; worker: Worker; video?: HTMLVideoElement };

export default function AmbientSync() {
  const [can, setCan] = useState({ capture: true, bluetooth: true, background: true });
  const [settings, setSettings] = useState<Settings>(DEFAULTS);
  const [bulbSeconds, setBulbSeconds] = useState(2);
  const [syncing, setSyncing] = useState(false);
  const [problem, setProblem] = useState("");
  const [open, setOpen] = useState<"strip" | "bulbs" | null>(null);
  const [, refresh] = useState(0); // the lights change by themselves: this shows how they are now

  const page = useRef<HTMLElement>(null);
  const lights = useRef<Light[]>([]);
  const screen = useRef<Screen | null>(null);
  const account = useRef<Account | null>(null);
  const live = useRef({ hex: "", level: 0, fps: 0 });
  const bulbPace = useRef(bulbSeconds);
  const redraw = useCallback(() => refresh((n) => n + 1), []);

  const addLight = useCallback((light: Light) => {
    const { area, order, restAs } = load().lights?.[light.id] ?? {};
    if (area) light.area = area;
    if (light instanceof Strip) {
      light.order = order ?? light.order;
      light.restAs = restAs ?? light.restAs;
    }
    lights.current = [...lights.current, light];
    if (screen.current) light.start();
  }, []);

  const makeBulb = useCallback(
    (d: CloudDevice) => new CloudBulb(d, () => account.current!, () => bulbPace.current), []);

  useEffect(() => {
    setCan({
      capture: !!navigator.mediaDevices?.getDisplayMedia,
      bluetooth: canUseBluetooth(),
      background: !!trackProcessor(),
    });
    const saved = load();
    setSettings({ ...DEFAULTS, ...saved.settings });
    if (saved.bulbSeconds) setBulbSeconds(saved.bulbSeconds);
    if (saved.account && !lights.current.length) {
      account.current = saved.account;
      saved.bulbs?.forEach((d) => addLight(makeBulb(d)));
    }
    const timer = setInterval(redraw, 250);
    const leave = () => lights.current.forEach((l) => l instanceof CloudBulb && l.restoreNow());
    window.addEventListener("pagehide", leave);
    return () => {
      clearInterval(timer);
      window.removeEventListener("pagehide", leave);
      closeScreen(screen);
      lights.current.forEach((l) => void l.stop());
    };
  }, [addLight, makeBulb, redraw]);

  const tellWorker = useCallback((s: Settings) => {
    const areas = [...new Set([s.area, ...lights.current.map((l) => l.area || s.area)])];
    screen.current?.worker.postMessage({ type: "settings", settings: s, areas } satisfies ToWorker);
  }, []);
  useEffect(() => tellWorker(settings), [settings, tellWorker]);
  useEffect(() => { bulbPace.current = bulbSeconds; }, [bulbSeconds]);

  // The latest settings, for the messages that come from the worker.
  const current = useRef(settings);
  useEffect(() => { current.current = settings; }, [settings]);

  function change(values: Partial<Settings>) {
    const next = { ...settings, ...values };
    setSettings(next);
    save({ settings: next });
  }

  async function stop() {
    closeScreen(screen);
    setSyncing(false);
    await Promise.all(lights.current.map((l) => l.stop()));
    redraw();
  }

  async function start() {
    setProblem("");
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: { frameRate: { max: 20 }, displaySurface: "monitor" },
        audio: false,
        selfBrowserSurface: "exclude",
        surfaceSwitching: "include",
      } as DisplayMediaStreamOptions);
    } catch (e) {
      const denied = e instanceof DOMException && e.name === "NotAllowedError";
      setProblem(denied
        ? "Your screen isn't shared, so there are no colours to follow. Press Start and pick a screen. On a Mac, your browser also needs System Settings → Privacy & Security → Screen Recording."
        : `Couldn't read your screen: ${messageOf(e)}`);
      return;
    }
    const [track] = stream.getVideoTracks();
    const worker = new Worker(new URL("./worker.ts", import.meta.url));
    const shared: Screen = { stream, worker };
    screen.current = shared;
    track.addEventListener("ended", () => { if (screen.current === shared) void stop(); });
    worker.onerror = () => setProblem("The part that reads your screen stopped. Reload the page and try again.");

    worker.onmessage = ({ data: m }: MessageEvent<FromWorker>) => {
      if (screen.current !== shared) return;
      if (m.type === "need-picture") return void sendPicture(shared);
      const main = m.colours[current.current.area];
      if (main) {
        const hex = toHex(main.screen);
        live.current = { hex, level: m.level, fps: m.fps };
        page.current?.style.setProperty("--live", hex);
      }
      for (const light of lights.current) {
        const colour = m.colours[light.area || current.current.area];
        if (colour) light.offer(colour);
      }
    };

    const Processor = trackProcessor();
    if (Processor) {
      const { readable } = new Processor({ track, maxBufferSize: 1 });
      worker.postMessage({ type: "frames", readable } satisfies ToWorker, [readable as unknown as Transferable]);
    } else {
      shared.video = document.createElement("video");
      shared.video.muted = true;
      shared.video.srcObject = stream;
      void shared.video.play();
    }
    tellWorker(settings);
    lights.current.forEach((l) => l.start());
    setSyncing(true);
  }

  function choose(light: Light, values: LightChoices) {
    Object.assign(light, values);
    const all = load().lights ?? {};
    save({ lights: { ...all, [light.id]: { ...all[light.id], ...values } } });
    tellWorker(settings);
    redraw();
  }

  async function remove(light: Light) {
    lights.current = lights.current.filter((l) => l !== light);
    if (light.kind === "bulb") save({ bulbs: load().bulbs?.filter((d) => d.id !== light.id) });
    redraw();
    await light.stop();
    if (light instanceof Strip) light.forget();
  }

  function addStrip(strip: Strip) {
    if (!lights.current.some((l) => l.id === strip.id)) addLight(strip);
    tellWorker(settings);
    redraw();
  }

  /** Swap in the bulbs of this account. */
  async function addBulbs(who: Account, remember: boolean): Promise<string[]> {
    const { lights: found } = await tuya<{ lights: CloudDevice[] }>(who, "lights");
    if (!found.length) throw new Error("Tuya returned no lights: is your Smart Life account linked to this project?");
    const old = lights.current.filter((l) => l.kind === "bulb");
    lights.current = lights.current.filter((l) => l.kind !== "bulb");
    await Promise.all(old.map((l) => l.stop()));
    account.current = who;
    found.forEach((d) => addLight(makeBulb(d)));
    save(remember ? { account: who, bulbs: found } : { account: undefined, bulbs: undefined });
    tellWorker(settings);
    redraw();
    return found.map((d) => d.name);
  }

  const all = lights.current;
  const { hex, level, fps } = live.current;
  const hasBulbs = all.some((l) => l.kind === "bulb");
  const toggle = (which: "strip" | "bulbs") => setOpen(open === which ? null : which);

  return (
    <main className={styles.page} ref={page}>
      <div className={styles.glow} aria-hidden />
      <header className={styles.header}>
        <div className={styles.brand}>
          <h1>Ambient Sync</h1>
          <p>Your screen&apos;s colours, on your smart lights</p>
        </div>
        <span className={styles.pill} data-on={syncing} role="status">
          {!syncing ? "Stopped" : all.length ? "Syncing" : "Preview only"}
        </span>
        <button className={styles.primary} onClick={syncing ? stop : start} disabled={!can.capture}>
          {syncing ? "Stop" : "Start"}
        </button>
      </header>

      {!can.capture && (
        <p className={styles.notice} data-bad>
          This browser can&apos;t share its screen, so there is nothing to follow. Phones and tablets can&apos;t do it.
          Open this page in Chrome or Edge on a computer.
        </p>
      )}
      {can.capture && !can.background && (
        <p className={styles.notice}>
          In this browser the lights may stop following when this page is behind another window. Chrome and Edge keep going.
        </p>
      )}
      {problem && <p className={styles.notice} data-bad role="alert">{problem}</p>}

      <section className={`${styles.card} ${styles.hero}`}>
        <div className={styles.orbWrap}>
          <div className={styles.orb} data-idle={!syncing} aria-hidden />
          <code>{syncing && hex ? hex.toUpperCase() : "–"}</code>
        </div>
        <div>
          <dl className={styles.stats}>
            <div><dt>Screen brightness</dt><dd>{syncing ? pct(level) : "–"}</dd></div>
            <div><dt>Screen reads / sec</dt><dd>{syncing ? Math.round(fps) : "–"}</dd></div>
            <div><dt>Lights syncing</dt><dd>{all.filter((l) => l.state === "live").length}/{all.length}</dd></div>
          </dl>
          <h2>Mood</h2>
          <div className={styles.row}>
            {Object.entries(MOODS).map(([name, mood]) => (
              <button key={name} onClick={() => change(mood)}
                aria-pressed={Object.entries(mood).every(([k, v]) => settings[k as keyof Settings] === v)}>
                {name}
              </button>
            ))}
          </div>
          <p className={styles.hint}>
            Press Start and pick <b>Entire screen</b>, or the tab that plays your film. Keep this page open; it can sit behind other windows.
          </p>
        </div>
      </section>

      <section>
        <div className={styles.sectionHead}>
          <h2>Lights</h2>
          <button aria-expanded={open === "strip"} onClick={() => toggle("strip")}>Add LED strip</button>
          <button aria-expanded={open === "bulbs"} onClick={() => toggle("bulbs")}>Add Wi-Fi bulbs</button>
        </div>
        {!all.length && !open && (
          <p className={styles.hint}>No lights yet. You can press Start to preview the colours without them.</p>
        )}
        <div className={styles.lights}>
          {all.map((light) => (
            <LightCard key={light.id} light={light} onChoose={choose} onRemove={remove} onChange={redraw} />
          ))}
        </div>
      </section>

      {open === "strip" && <StripSetup supported={can.bluetooth} onAdd={addStrip} />}
      {open === "bulbs" && <BulbSetup onAdd={addBulbs} onForget={() => save({ account: undefined, bulbs: undefined })} />}

      <section className={styles.card}>
        <h2>Look &amp; feel</h2>
        <div className={styles.controls}>
          <label className={styles.control}>
            <span>Colour style</span>
            <select value={settings.style} onChange={(e) => change({ style: e.target.value as Settings["style"] })}>
              <option value="vivid">Vivid</option>
              <option value="natural">Natural</option>
            </select>
            <small>Vivid follows the strongest colour on screen. Natural blends everything.</small>
          </label>
          <label className={styles.control}>
            <span>Part of the screen</span>
            <select value={settings.area} onChange={(e) => change({ area: e.target.value as Area })}>
              {AREAS.map((a) => <option key={a} value={a}>{AREA_NAMES[a]}</option>)}
            </select>
            <small>Each light can have its own, like one left and one right.</small>
          </label>
          {SLIDERS.map(({ key, label, note, ...range }) => (
            <label key={key} className={styles.control}>
              <span>{label}<output>{key === "saturation_boost" ? "×" + settings[key].toFixed(2) : pct(settings[key])}</output></span>
              <input type="range" {...range} value={settings[key]} onChange={(e) => change({ [key]: Number(e.target.value) })} />
              {note && <small>{note}</small>}
            </label>
          ))}
          {hasBulbs && (
            <label className={styles.control}>
              <span>Wi-Fi bulbs: new colour at most every<output>{bulbSeconds} s</output></span>
              <input type="range" min={1} max={10} step={1} value={bulbSeconds}
                onChange={(e) => { const v = Number(e.target.value); setBulbSeconds(v); save({ bulbSeconds: v }); }} />
              <small>
                Up to {(3600 / bulbSeconds).toLocaleString("en")} Tuya calls an hour for each bulb. Tuya&apos;s trial plan is listed at
                about 26,000 a month. This visit: {usage.calls.toLocaleString("en")}.
              </small>
            </label>
          )}
          <label className={styles.check}>
            <input type="checkbox" checked={settings.warm_greys} onChange={(e) => change({ warm_greys: e.target.checked })} />
            <span>Warm white for grey scenes<small>Documents and black-and-white films get a cosy glow, not cold blue-white.</small></span>
          </label>
        </div>
      </section>

      <footer className={styles.footer}>
        <p>
          The picture of your screen never leaves this computer. If a streaming service shows black, it blocks screen
          capture: turn off hardware acceleration in the browser that plays it.
        </p>
        <Link href="/">Movie Mode</Link>
      </footer>
    </main>
  );
}

function closeScreen(screen: { current: Screen | null }) {
  const shared = screen.current;
  screen.current = null;
  shared?.worker.terminate();
  shared?.stream.getTracks().forEach((t) => t.stop());
  if (shared?.video) shared.video.srcObject = null;
}

/** For browsers that can't hand the frames to the worker themselves. */
async function sendPicture({ video, worker }: Screen) {
  if (!video?.videoWidth) return;
  try {
    const bitmap = await createImageBitmap(video);
    worker.postMessage({ type: "picture", bitmap } satisfies ToWorker, [bitmap]);
  } catch {
    // no picture ready at this moment
  }
}

function LightCard({ light, onChoose, onRemove, onChange }: {
  light: Light;
  onChoose: (light: Light, values: LightChoices) => void;
  onRemove: (light: Light) => void;
  onChange: () => void;
}) {
  const [testing, setTesting] = useState(false);
  const colour = light.shown ? toHex(light.shown) : undefined;
  async function test() {
    setTesting(true);
    await light.test();
    setTesting(false);
    onChange();
  }
  return (
    <article className={`${styles.card} ${styles.light}`}>
      <div className={styles.lightTop}>
        <div className={styles.swatch} style={colour ? { background: colour, boxShadow: `0 0 16px ${colour}` } : undefined} />
        <div>
          <b>{light.name}</b>
          <small>{light.kind === "strip" ? "Bluetooth" : "Wi-Fi, through Tuya's cloud"}</small>
        </div>
        <span className={styles.state} data-state={light.state}>{STATE_NAMES[light.state]}</span>
      </div>
      {light.error && <p className={styles.error}>{light.error}</p>}
      <div className={styles.lightControls}>
        <label>Screen area
          <select value={light.area} onChange={(e) => onChoose(light, { area: e.target.value as Area | "" })}>
            <option value="">Main setting</option>
            {AREAS.map((a) => <option key={a} value={a}>{AREA_NAMES[a]}</option>)}
          </select>
        </label>
        {light instanceof Strip && (
          <>
            <label>When stopped
              <select value={light.restAs} onChange={(e) => onChoose(light, { restAs: e.target.value as Rest })}>
                <option value="warm">Warm white</option>
                <option value="off">Off</option>
                <option value="keep">Last colour</option>
              </select>
            </label>
            <label>Colour order
              <select value={light.order} onChange={(e) => onChoose(light, { order: e.target.value as Order })}>
                {ORDERS.map((o) => <option key={o} value={o}>{o === "rgb" ? "Normal" : o.toUpperCase()}</option>)}
              </select>
            </label>
          </>
        )}
      </div>
      <div className={styles.row}>
        <button onClick={test} disabled={testing}>{testing ? "Testing…" : "Test"}</button>
        <button className={styles.quiet} onClick={() => onRemove(light)} disabled={testing}>Remove</button>
      </div>
      {light.kind === "strip" && (
        <small>Test should flash red, green, then blue. If not, try another colour order.</small>
      )}
    </article>
  );
}

function StripSetup({ supported, onAdd }: { supported: boolean; onAdd: (strip: Strip) => void }) {
  const [result, setResult] = useState({ text: "", bad: false });
  async function search(anyDevice: boolean) {
    setResult({ text: "", bad: false });
    try {
      const device = await pickStrip(anyDevice);
      if (!device) return;
      const strip = new Strip(device);
      onAdd(strip);
      setResult({ text: `Added ${strip.name}. Press Test on its card.`, bad: false });
    } catch (e) {
      setResult({ text: `Bluetooth problem: ${messageOf(e)}`, bad: true });
    }
  }
  return (
    <section className={styles.card}>
      <h2>Add your LED strip</h2>
      {supported ? (
        <>
          <p>For Bluetooth strips you control with the <b>Magic-Lantern</b> app, or a similar one like Lotus Lantern.</p>
          <ol>
            <li>Switch the strip on, near this computer.</li>
            <li>Close its app on your phone. A strip talks to one app at a time.</li>
            <li>Press <b>Search</b>, pick the strip and press <b>Pair</b>.</li>
          </ol>
          <div className={styles.row}>
            <button className={styles.primary} onClick={() => search(false)}>Search</button>
            <button className={styles.quiet} onClick={() => search(true)}>Not listed? Show every device</button>
          </div>
          <p className={result.bad ? styles.error : styles.ok} role="status">{result.text}</p>
          <small>Browsers forget Bluetooth lights when the page is closed, so you pick the strip again on each visit.</small>
        </>
      ) : (
        <p>
          This browser has no Bluetooth for websites. Use <b>Chrome</b> or <b>Edge</b> on a computer. In Brave, turn it on
          first at <code>brave://flags/#brave-web-bluetooth-api</code>.
        </p>
      )}
    </section>
  );
}

function BulbSetup({ onAdd, onForget }: {
  onAdd: (account: Account, remember: boolean) => Promise<string[]>;
  onForget: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [remembered, setRemembered] = useState(() => !!load().account);
  const [result, setResult] = useState({ text: "", bad: false });
  async function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    const form = new FormData(e.currentTarget);
    const field = (name: string) => String(form.get(name) ?? "").trim();
    const remember = form.has("remember");
    setBusy(true);
    setResult({ text: "Talking to Tuya's cloud…", bad: false });
    try {
      const names = await onAdd(
        { region: field("region"), accessId: field("accessId"), accessSecret: field("accessSecret") }, remember);
      setRemembered(remember);
      setResult({ text: `Found ${names.join(", ")}.`, bad: false });
    } catch (err) {
      setResult({ text: messageOf(err), bad: true });
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className={styles.card}>
      <h2>Add your Wi-Fi bulbs</h2>
      <p>
        For Wipro, Havells DigiTap and other Tuya bulbs. A website can&apos;t reach a bulb on your home network, so colours go
        through Tuya&apos;s cloud and change every couple of seconds. For fast, smooth colours use the{" "}
        <a href="https://github.com/Devanshrmaa/bulb/tree/HEAD/screen-sync#readme" target="_blank" rel="noopener noreferrer">Ambient Sync app</a>.
      </p>
      <ol>
        <li>Add the bulb to the free <b>Smart Life</b> app.</li>
        <li>
          At <a href="https://iot.tuya.com" target="_blank" rel="noopener noreferrer">iot.tuya.com</a> create a <b>Cloud project</b>,
          with the data center of your Smart Life account&apos;s region.
        </li>
        <li>In the project, open <b>Devices → Link App Account</b> and scan the code with Smart Life.</li>
        <li>Copy the <b>Access ID</b> and <b>Access Secret</b> from its Overview page. If you set up the app, use the same ones.</li>
      </ol>
      <form className={styles.form} onSubmit={submit} autoComplete="off">
        <label>Data center
          <select name="region">{Object.entries(REGIONS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select>
        </label>
        <label>Access ID / Client ID<input name="accessId" required spellCheck={false} /></label>
        <label>Access Secret / Client Secret<input name="accessSecret" type="password" required autoComplete="off" /></label>
        <label className={styles.check}>
          <input type="checkbox" name="remember" />
          <span>Remember on this browser<small>Only on your own computer: anyone using this browser could read them.</small></span>
        </label>
        <div className={styles.row}>
          <button className={styles.primary} disabled={busy}>Find my bulbs</button>
          {remembered && (
            <button type="button" className={styles.quiet} onClick={() => { onForget(); setRemembered(false); }}>Forget saved keys</button>
          )}
        </div>
      </form>
      <p className={result.bad ? styles.error : styles.ok} role="status">{result.text}</p>
      <small>This site&apos;s server passes your keys on to Tuya with each request. It doesn&apos;t save them.</small>
    </section>
  );
}
