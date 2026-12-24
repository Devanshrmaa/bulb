// Wi-Fi bulbs (Wipro and other Tuya brands), through Tuya's cloud. A website can't reach a bulb on
// your home network, so this is slower than the app, and Tuya counts every call.
import { type RGB, toHsv } from "./color.ts";
import { type Colour, Light } from "./light.ts";

export type Account = { region: string; accessId: string; accessSecret: string };
export type Command = { code: string; value: unknown };
export type CloudDevice = { id: string; name: string };
export type BulbDetails = { functions: { code: string; values: string }[]; status: Command[] };

export const usage = { calls: 0 }; // since the page was opened

export async function tuya<T>(account: Account, action: string, more: object = {}, keepalive = false): Promise<T> {
  usage.calls += action === "details" ? 2 : 1;
  const res = await fetch("/api/tuya", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ...account, action, ...more }),
    keepalive,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error ?? `The website's server had a problem (HTTP ${res.status}).`);
  return data as T;
}

function parsed(value: unknown): unknown {
  if (typeof value !== "string") return value;
  try {
    return JSON.parse(value);
  } catch {
    return value;
  }
}

/** The commands that bring back what the bulb was showing. */
export function restoreCommands(before: Command[]): Command[] {
  const get = (code: string) => before.find((c) => c.code === code);
  const mode = get("work_mode");
  const wanted: Record<string, string[]> = {
    white: ["bright_value_v2", "bright_value", "temp_value_v2", "temp_value"],
    colour: ["colour_data_v2", "colour_data"],
    scene: ["scene_data_v2", "scene_data"],
  };
  const found = [mode, ...(wanted[String(mode?.value)] ?? []).map(get), get("switch_led")];
  return found.flatMap((c) => (c ? [{ code: c.code, value: parsed(c.value) }] : []));
}

/** How this bulb wants its colours: the command's name and the top of its saturation and brightness scale. */
export function colourFormat({ functions, status }: BulbDetails): { code: string; max: number } | null {
  for (const code of ["colour_data_v2", "colour_data"]) {
    const f = functions.find((x) => x.code === code);
    if (!f && !status.some((x) => x.code === code)) continue;
    const range = parsed(f?.values) as { v?: { max?: number } } | undefined;
    return { code, max: range?.v?.max ?? (code === "colour_data_v2" ? 1000 : 255) };
  }
  return null;
}

export function colourCommand(rgb: RGB, format: { code: string; max: number }): Command {
  const { h, s, v } = toHsv(rgb);
  return {
    code: format.code,
    value: { h: Math.round(h) % 360, s: Math.round(s * format.max), v: Math.max(Math.ceil(format.max / 100), Math.round(v * format.max)) },
  };
}

export class CloudBulb extends Light {
  readonly kind = "bulb";
  readonly id: string;
  readonly name: string;
  private format: { code: string; max: number } | null = null;
  private before: Command[] = [];
  private nextAt = 0;
  private account: () => Account;
  private everySeconds: () => number;

  constructor(device: CloudDevice, account: () => Account, everySeconds: () => number) {
    super();
    this.account = account;
    this.everySeconds = everySeconds;
    this.id = device.id;
    this.name = device.name;
  }

  private send(commands: Command[], keepalive = false): Promise<unknown> {
    return tuya(this.account(), "send", { deviceId: this.id, commands }, keepalive);
  }

  protected async prepare(): Promise<void> {
    if (!this.touched) {
      // Look at the bulb before changing it, to be able to put it back.
      const details = await tuya<BulbDetails>(this.account(), "details", { deviceId: this.id });
      this.format = colourFormat(details);
      if (!this.format) throw new Error("This bulb only does white light, so it can't follow the screen.");
      this.before = restoreCommands(details.status);
    }
    this.touched = true;
    await this.send([{ code: "switch_led", value: true }, { code: "work_mode", value: "colour" }]);
    this.nextAt = 0;
  }

  protected due({ screen }: Colour): boolean {
    if (performance.now() < this.nextAt) return false;
    // Too small a change to see isn't worth one of the month's calls.
    return !this.shown || screen.some((c, i) => Math.abs(c - this.shown![i]) > 0.03);
  }

  protected async show({ screen }: Colour): Promise<void> {
    this.nextAt = performance.now() + this.everySeconds() * 1000;
    await this.send([colourCommand(screen, this.format!)]);
  }

  protected async rest(): Promise<void> {
    if (this.before.length) await this.send(this.before);
  }

  /** The page is closing: there is only time to fire off one last request. */
  restoreNow(): void {
    if (this.touched && this.before.length) void this.send(this.before, true).catch(() => {});
  }
}
