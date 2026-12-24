import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { CloudBulb, colourCommand, colourFormat, restoreCommands } from "../lib/ambient/cloud-bulb.ts";
import type { RGB } from "../lib/ambient/color.ts";
import { FULL_BRIGHTNESS, showCommand, Strip, type StripDevice, TURN_OFF, TURN_ON } from "../lib/ambient/strip.ts";

const colour = (...c: RGB) => ({ screen: c, linear: c });
const tick = (ms = 0) => new Promise((r) => setTimeout(r, ms));
const hex = (b: Uint8Array) => Buffer.from(b).toString("hex");
const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

async function until(ok: () => boolean) {
  for (let i = 0; i < 300 && !ok(); i++) await tick(10);
  assert.ok(ok(), "it never happened");
}

class FakeStrip extends EventTarget {
  id = "s1";
  name = "MELK-OA21";
  sent: string[] = [];
  slow = 0;
  gatt = {
    connected: false,
    connect: async () => { this.gatt.connected = true; return this.gatt; },
    disconnect: () => { this.gatt.connected = false; this.dispatchEvent(new Event("gattserverdisconnected")); },
    getPrimaryService: async () => ({ getCharacteristic: async () => this.port }),
  };
  write = async (b: Uint8Array) => { await tick(this.slow); this.sent.push(hex(b)); };
  port = { properties: { write: true, writeWithoutResponse: true }, writeValueWithResponse: this.write, writeValueWithoutResponse: this.write };
}

test("strip commands match the app's", () => {
  assert.equal(hex(showCommand([1, 0.5, 0])), "7e070503ff800010ef");
  assert.equal(hex(showCommand([1, 0.5, 0], "grb")), "7e07050380ff0010ef");
});

test("a strip follows, reconnects after a drop, and rests when stopped", async () => {
  const fake = new FakeStrip();
  const strip = new Strip(fake as unknown as StripDevice);
  strip.restAs = "off";
  strip.offer(colour(1, 0, 0)); // not started
  await tick(20);
  assert.equal(fake.sent.length, 0);

  strip.start();
  strip.offer(colour(1, 0, 0));
  await until(() => strip.shown !== null);
  assert.deepEqual(fake.sent.slice(1), [hex(TURN_ON), hex(FULL_BRIGHTNESS), hex(showCommand([1, 0, 0]))]);

  // Colours that come while it is busy are skipped, not queued.
  fake.sent = [];
  fake.slow = 50;
  for (let i = 1; i <= 5; i++) strip.offer(colour(0, i / 5, 0));
  await tick(120);
  assert.deepEqual(fake.sent, [hex(showCommand([0, 0.2, 0]))]);
  fake.slow = 0;

  fake.gatt.disconnect();
  assert.equal(strip.state, "connecting");
  strip.offer(colour(0, 0, 1));
  await until(() => strip.state === "live" && strip.shown![2] === 1);

  await strip.stop();
  assert.equal(fake.sent.at(-1), hex(TURN_OFF));
  assert.equal(strip.state, "standby");
  strip.forget();
});

test("a strip that can't be reached says so", async () => {
  const fake = new FakeStrip();
  fake.gatt.connect = async () => { throw new Error("GATT"); };
  const strip = new Strip(fake as unknown as StripDevice);
  strip.start();
  strip.offer(colour(1, 0, 0));
  await until(() => strip.state === "error");
  assert.match(strip.error, /Can't reach the strip/);
  await strip.stop();
});

test("bulb colours use the bulb's own scale", () => {
  const v1 = colourFormat({ functions: [{ code: "colour_data", values: '{"v":{"max":255}}' }], status: [] })!;
  assert.deepEqual(colourCommand([0, 1, 0], v1), { code: "colour_data", value: { h: 120, s: 255, v: 255 } });
  const v2 = colourFormat({ functions: [], status: [{ code: "colour_data_v2", value: "{}" }] })!;
  assert.deepEqual(colourCommand([0, 0, 0], v2).value, { h: 0, s: 0, v: 10 }); // never quite off
  assert.equal(colourFormat({ functions: [{ code: "bright_value_v2", values: "{}" }], status: [] }), null);
});

test("a bulb gets few calls, and its earlier light back", async () => {
  const status = [
    { code: "switch_led", value: false }, { code: "work_mode", value: "white" },
    { code: "bright_value_v2", value: 400 }, { code: "colour_data_v2", value: '{"h":1,"s":2,"v":3}' },
  ];
  const calls: { action: string; commands?: { code: string; value: unknown }[] }[] = [];
  globalThis.fetch = (async (_: string, init: RequestInit) => {
    const body = JSON.parse(String(init.body));
    calls.push(body);
    return Response.json(body.action === "details" ? { functions: [], status } : { ok: true });
  }) as typeof fetch;

  const bulb = new CloudBulb({ id: "b1", name: "Lamp" }, () => ({ region: "in", accessId: "a", accessSecret: "s" }), () => 0.2);
  bulb.start();
  bulb.offer(colour(1, 0, 0));
  await until(() => bulb.shown !== null);
  assert.deepEqual(calls.map((c) => c.action), ["details", "send", "send"]);

  bulb.offer(colour(0, 1, 0)); // too soon
  await tick(250);
  bulb.offer(colour(1, 0.01, 0)); // too small a change
  await tick();
  assert.equal(calls.length, 3);
  bulb.offer(colour(0, 1, 0));
  await until(() => calls.length === 4);

  await bulb.stop();
  assert.deepEqual(calls[4].commands, [
    { code: "work_mode", value: "white" }, { code: "bright_value_v2", value: 400 }, { code: "switch_led", value: false }]);
  assert.deepEqual(restoreCommands([{ code: "work_mode", value: "colour" }, status[3]])[1].value, { h: 1, s: 2, v: 3 });
});
