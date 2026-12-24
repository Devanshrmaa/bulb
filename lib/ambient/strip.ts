// Bluetooth LED strips (Magic-Lantern, Lotus Lantern), straight from the browser with Web Bluetooth.
// Same commands as screen-sync/screen_sync/strips.py.
import { type RGB, WARM_WHITE } from "./color.ts";
import { type Colour, Light, wait } from "./light.ts";

export const ORDERS = ["rgb", "rbg", "grb", "gbr", "brg", "bgr"] as const;
export type Order = (typeof ORDERS)[number];
export type Rest = "warm" | "off" | "keep";

// The parts of Web Bluetooth used here: TypeScript doesn't ship its types.
interface Port {
  properties: { write: boolean; writeWithoutResponse: boolean };
  writeValueWithResponse(v: Uint8Array): Promise<void>;
  writeValueWithoutResponse(v: Uint8Array): Promise<void>;
}
interface Gatt {
  connected: boolean;
  connect(): Promise<Gatt>;
  disconnect(): void;
  getPrimaryService(uuid: number): Promise<{ getCharacteristic(uuid: number): Promise<Port> }>;
}
export interface StripDevice extends EventTarget {
  id: string;
  name?: string;
  gatt: Gatt;
}
interface Bluetooth {
  requestDevice(options: object): Promise<StripDevice>;
}

const PORTS = [[0xfff0, 0xfff3], [0xffe0, 0xffe1]]; // service, and its characteristic that takes commands
const NAMES = ["MELK", "ELK", "LED", "OA", "XROCKER"];

const command = (...body: number[]) => Uint8Array.of(0x7e, ...body, 0xef);
export const TURN_ON = command(0x04, 0x04, 0xf0, 0x00, 0x01, 0xff, 0x00);
export const TURN_OFF = command(0x04, 0x04, 0x00, 0x00, 0x00, 0xff, 0x00);
export const FULL_BRIGHTNESS = command(0x04, 0x01, 100, 0x01, 0xff, 0xff, 0x00);
export const setClock = (d: Date) =>
  command(0x07, 0x83, d.getHours(), d.getMinutes(), d.getSeconds(), d.getDay() || 7, 0xff);

export function showCommand(rgb: RGB, order: Order = "rgb"): Uint8Array {
  const level = (name: string) => Math.round(Math.min(1, Math.max(0, rgb["rgb".indexOf(name)])) * 255);
  return command(0x07, 0x05, 0x03, ...[...order].map(level), 0x10);
}

const bluetooth = () => (navigator as Navigator & { bluetooth?: Bluetooth }).bluetooth;
export const canUseBluetooth = () => bluetooth() !== undefined;

/** Opens the browser's own device list. Must be called from a click. Null if the user closes it. */
export async function pickStrip(anyDevice: boolean): Promise<StripDevice | null> {
  const services = PORTS.map(([service]) => service);
  const which = anyDevice
    ? { acceptAllDevices: true }
    : { filters: [...NAMES.map((namePrefix) => ({ namePrefix })), { services: [0xfff0] }] };
  try {
    return await bluetooth()!.requestDevice({ ...which, optionalServices: services });
  } catch (e) {
    if (e instanceof DOMException && e.name === "NotFoundError" && /cancel/i.test(e.message)) return null;
    throw e;
  }
}

function withLimit<T>(work: Promise<T>, ms: number, message: string): Promise<T> {
  let timer: ReturnType<typeof setTimeout>;
  const limit = new Promise<never>((_, fail) => { timer = setTimeout(() => fail(new Error(message)), ms); });
  return Promise.race([work, limit]).finally(() => clearTimeout(timer));
}

const NOT_REACHED =
  "Can't reach the strip. Check that it's switched on and nearby, and close its app on your phone: a strip talks to one app at a time.";

export class Strip extends Light {
  readonly kind = "strip";
  readonly id: string;
  readonly name: string;
  order: Order = "rgb";
  restAs: Rest = "warm";
  private port: Port | null = null;
  private confirms = true;
  private last = "";
  private lastAt = 0;
  private letGo: ReturnType<typeof setTimeout> | undefined;
  private device: StripDevice;

  constructor(device: StripDevice) {
    super();
    this.device = device;
    this.id = device.id;
    this.name = device.name || "LED strip";
    device.addEventListener("gattserverdisconnected", () => {
      this.port = null;
      this.drop();
    });
  }

  protected async prepare(): Promise<void> {
    clearTimeout(this.letGo);
    if (!this.port || !this.device.gatt.connected) await this.connect();
    this.touched = true;
    for (const c of [TURN_ON, FULL_BRIGHTNESS]) {
      await this.send(c);
      await wait(100);
    }
    this.last = "";
  }

  private async connect(): Promise<void> {
    let gatt: Gatt;
    try {
      gatt = await withLimit(this.device.gatt.connect(), 15_000, NOT_REACHED);
    } catch {
      this.device.gatt.disconnect(); // also calls off an attempt that is still going
      throw new Error(NOT_REACHED);
    }
    for (const [service, characteristic] of PORTS) {
      try {
        this.port = await (await gatt.getPrimaryService(service)).getCharacteristic(characteristic);
        break;
      } catch {
        // not this kind of strip: try the next
      }
    }
    if (!this.port) {
      const dropped = !gatt.connected;
      gatt.disconnect();
      throw new Error(dropped ? NOT_REACHED : "This Bluetooth device isn't an LED strip that Ambient Sync can control.");
    }
    this.confirms = this.port.properties.write;
    await this.send(setClock(new Date()));
    await wait(100);
  }

  private async send(bytes: Uint8Array): Promise<void> {
    const port = this.port;
    if (!port) throw new Error(NOT_REACHED);
    const write = this.confirms ? port.writeValueWithResponse(bytes) : port.writeValueWithoutResponse(bytes);
    try {
      await withLimit(write, 2000, "The strip stopped answering.");
    } catch (e) {
      if (port.properties.writeWithoutResponse) this.confirms = false; // some say they confirm commands but don't
      throw e;
    }
  }

  protected due({ linear }: Colour): boolean {
    // An unchanged colour is sent again now and then, in case one got lost on the way.
    return String(showCommand(linear, this.order)) !== this.last || performance.now() - this.lastAt > 2000;
  }

  protected async show({ linear }: Colour): Promise<void> {
    const bytes = showCommand(linear, this.order);
    await this.send(bytes);
    this.last = String(bytes);
    this.lastAt = performance.now();
  }

  protected async rest(): Promise<void> {
    if (this.restAs !== "keep") {
      if (!this.port) await this.connect();
      const glow = WARM_WHITE.map((c) => 0.5 * c ** 2.2) as RGB;
      const commands = this.restAs === "off"
        ? [showCommand([0, 0, 0]), TURN_OFF] // some strips only know one of these
        : [TURN_ON, showCommand(glow, this.order)];
      for (const c of commands) {
        await this.send(c);
        await wait(100);
      }
    }
    // Let go of the strip, so the phone app can have it. Not at once: syncing may start again.
    clearTimeout(this.letGo);
    this.letGo = setTimeout(() => this.device.gatt.disconnect(), 10_000);
  }

  forget(): void {
    clearTimeout(this.letGo);
    this.device.gatt.disconnect();
  }
}
