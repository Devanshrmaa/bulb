import assert from "node:assert/strict";
import { createHash, createHmac } from "node:crypto";
import { afterEach, test } from "node:test";
import { lightDetails, listLights, sendCommands } from "../lib/tuya.ts";

const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

/** A stand-in for Tuya's cloud that checks every signature, as its documentation describes it. */
function fakeTuya(secret: string, answer: (path: string, body: string) => object) {
  const seen: string[] = [];
  let token = 0;
  globalThis.fetch = (async (url: URL | string, init: RequestInit) => {
    const { host, pathname, search } = new URL(url);
    const path = pathname + search;
    const h = init.headers as Record<string, string>;
    const body = String(init.body ?? "");
    seen.push(`${init.method} ${host}${path}`);
    const text = h.client_id + (h.access_token ?? "") + h.t + init.method + "\n" +
      createHash("sha256").update(body).digest("hex") + "\n\n" + path;
    if (h.sign !== createHmac("sha256", secret).update(text).digest("hex").toUpperCase())
      return Response.json({ success: false, code: 1004, msg: "sign invalid" });
    if (pathname === "/v1.0/token") return Response.json({ success: true, result: { access_token: `t${++token}`, expire_time: 7200 } });
    return Response.json(answer(path, body));
  }) as typeof fetch;
  return seen;
}

test("lists only lights, page by page, without their local keys", async () => {
  const seen = fakeTuya("s1", (path) => ({
    success: true,
    result: path.includes("last_row_key=next")
      ? { devices: [{ id: "c", category: "dj", local_key: "KEY" }], has_more: false }
      : { devices: [{ id: "a", name: "Lamp", category: "dj", local_key: "KEY" }, { id: "b", name: "Plug", category: "cz" }], has_more: true, last_row_key: "next" },
  }));
  const found = await listLights({ region: "in", accessId: "id1", accessSecret: "s1" });
  assert.deepEqual(found, [{ id: "a", name: "Lamp" }, { id: "c", name: "Bulb" }]);
  assert.equal(seen.filter((s) => s.includes("/token")).length, 1);
  assert.ok(seen.every((s) => s.includes(" openapi.tuyain.com/")));
});

test("gets a new token when the old one stopped working", async () => {
  let first = true;
  const seen = fakeTuya("s2", () => {
    if (first) { first = false; return { success: false, code: 1010, msg: "token invalid" }; }
    return { success: true, result: true };
  });
  await sendCommands({ region: "us", accessId: "id2", accessSecret: "s2" }, "dev", [{ code: "switch_led", value: true }]);
  assert.equal(seen.filter((s) => s.includes("/token")).length, 2);
});

test("explains a wrong secret and an unknown data center", async () => {
  fakeTuya("right", () => ({}));
  await assert.rejects(lightDetails({ region: "in", accessId: "id3", accessSecret: "wrong" }, "dev"), /check the Access ID/);
  await assert.rejects(listLights({ region: "constructor", accessId: "x", accessSecret: "y" }), /Pick your data center/);
});
