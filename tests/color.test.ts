import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { analyse, DEFAULTS, type Frame, Glide } from "../lib/ambient/color.ts";

const known = JSON.parse(readFileSync(new URL("./color-fixtures.json", import.meta.url), "utf8"));

function frame(name: string): Frame {
  const rgb: number[] = known.frames[name];
  const data = new Uint8ClampedArray(known.width * known.height * 4).fill(255);
  for (let p = 0; p < rgb.length / 3; p++) data.set(rgb.slice(p * 3, p * 3 + 3), p * 4);
  return { width: known.width, height: known.height, data };
}

function close(actual: unknown, expected: unknown, what: string) {
  if (expected === null) return assert.equal(actual, null, what);
  const a = [actual].flat() as number[], e = [expected].flat() as number[];
  assert.equal(a.length, e.length, what);
  a.forEach((x, i) => assert.ok(Math.abs(x - e[i]) < 1e-4, `${what}: ${a} is not ${e}`));
}

test("picks the same colours as the app", () => {
  assert.ok(known.cases.length > 200);
  for (const c of known.cases) {
    const a = analyse(frame(c.frame), { ...DEFAULTS, ...c.settings }, c.current_hue);
    const what = `${c.frame} ${JSON.stringify(c.settings)} ${c.current_hue}`;
    for (const key of ["chroma", "brightness", "level", "hue"] as const) close(a[key], c[key], `${what} ${key}`);
  }
});

test("glides like the app", () => {
  const glide = new Glide();
  for (const step of known.glide) {
    if (step.aim) glide.aim(analyse(frame(step.frame), DEFAULTS), 0.4, step.at);
    const now = glide.now(step.at)!;
    close(now.screen, step.screen, `screen at ${step.at}`);
    close(now.linear, step.linear, `linear at ${step.at}`);
  }
});
