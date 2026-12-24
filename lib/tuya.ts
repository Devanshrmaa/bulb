// Server side only: signed calls to Tuya's cloud. Nothing here stores or logs the keys.
import { createHash, createHmac } from "node:crypto";

const HOSTS: Record<string, string> = {
  in: "openapi.tuyain.com",
  sg: "openapi-sg.iotbing.com",
  eu: "openapi.tuyaeu.com",
  "eu-w": "openapi-weaz.tuyaeu.com",
  us: "openapi.tuyaus.com",
  "us-e": "openapi-ueaz.tuyaus.com",
  cn: "openapi.tuyacn.com",
};
const LIGHT_CATEGORIES = new Set(["dj", "dd", "dc", "fwd", "xdd", "fsd", "gyd", "tyndj"]);

export type Account = { region: string; accessId: string; accessSecret: string };
export class TuyaError extends Error {}

type Reply = { success?: boolean; code?: number; msg?: string; result?: unknown };

const sha256 = (text: string) => createHash("sha256").update(text).digest("hex");

export function sign(a: Account, token: string, t: string, method: string, path: string, body: string): string {
  const request = [method, sha256(body), "", path].join("\n");
  return createHmac("sha256", a.accessSecret).update(a.accessId + token + t + request).digest("hex").toUpperCase();
}

function explain({ code, msg }: Reply): string {
  const text = `Tuya cloud said "${msg ?? "unknown error"}" (${code ?? "no code"})`;
  const low = String(msg).toLowerCase();
  if (code === 1004 || code === 1005 || low.includes("sign invalid") || low.includes("clientid"))
    return `${text}: check the Access ID, Access Secret and data center.`;
  if (low.includes("offline")) return `${text}: check that the bulb is switched on and connected to Wi-Fi.`;
  if (low.includes("quota") || low.includes("expired"))
    return `${text}: check your plan in the Tuya console under Cloud → Cloud Services.`;
  if (code === 1106 || low.includes("permission"))
    return `${text}: link your Smart Life account to the cloud project, pick the right data center, and check that its IoT Core service is active.`;
  return `${text}.`;
}

async function request(a: Account, token: string, method: string, path: string, payload?: object): Promise<Reply> {
  const host = Object.hasOwn(HOSTS, a.region) ? HOSTS[a.region] : undefined;
  if (!host) throw new TuyaError("Pick your data center.");
  const body = payload ? JSON.stringify(payload) : "";
  const t = String(Date.now());
  const headers: Record<string, string> = {
    client_id: a.accessId,
    sign: sign(a, token, t, method, path, body),
    t,
    sign_method: "HMAC-SHA256",
  };
  if (token) headers.access_token = token;
  if (body) headers["Content-Type"] = "application/json";
  try {
    const res = await fetch(`https://${host}${path}`, {
      method, headers, body: body || undefined, cache: "no-store", signal: AbortSignal.timeout(10_000),
    });
    return (await res.json()) as Reply;
  } catch {
    throw new TuyaError("Couldn't reach Tuya's cloud. Try again in a moment.");
  }
}

// Tokens last about two hours. Keeping them in memory saves a call each time.
const tokens = new Map<string, { token: string; until: number }>();

async function getToken(a: Account, key: string): Promise<string> {
  const known = tokens.get(key);
  if (known && known.until > Date.now()) return known.token;
  const reply = await request(a, "", "GET", "/v1.0/token?grant_type=1");
  if (!reply.success) throw new TuyaError(explain(reply));
  const { access_token, expire_time } = reply.result as { access_token: string; expire_time: number };
  if (tokens.size >= 100) tokens.clear();
  tokens.set(key, { token: access_token, until: Date.now() + (expire_time - 60) * 1000 });
  return access_token;
}

async function call(a: Account, method: string, path: string, payload?: object): Promise<unknown> {
  const key = sha256(JSON.stringify([a.region, a.accessId, a.accessSecret]));
  let reply = await request(a, await getToken(a, key), method, path, payload);
  if (!reply.success && (reply.code === 1010 || reply.code === 1011 || /token invalid/i.test(reply.msg ?? ""))) {
    tokens.delete(key);
    reply = await request(a, await getToken(a, key), method, path, payload);
  }
  if (!reply.success) throw new TuyaError(explain(reply));
  return reply.result;
}

/** The account's lights. Only their id and name: the devices' local keys never leave the server. */
export async function listLights(a: Account): Promise<{ id: string; name: string }[]> {
  type Page = { devices?: { id: string; name?: string; category?: string }[]; has_more?: boolean; last_row_key?: string };
  const devices: NonNullable<Page["devices"]> = [];
  let after = "";
  for (let page = 0; page < 10; page++) {
    const path = "/v1.0/iot-01/associated-users/devices?" + (after && `last_row_key=${after}&`) + "size=50";
    const result = (await call(a, "GET", path)) as Page;
    devices.push(...(result.devices ?? []));
    if (!result.has_more || !result.last_row_key) break;
    after = result.last_row_key;
  }
  return devices
    .filter((d) => !d.category || LIGHT_CATEGORIES.has(d.category))
    .map((d) => ({ id: d.id, name: d.name || "Bulb" }));
}

export async function lightDetails(a: Account, id: string) {
  const functions = await call(a, "GET", `/v1.0/iot-03/devices/${id}/functions`);
  const status = await call(a, "GET", `/v1.0/iot-03/devices/${id}/status`);
  return { functions: (functions as { functions?: unknown[] }).functions ?? [], status };
}

export const sendCommands = (a: Account, id: string, commands: object[]) =>
  call(a, "POST", `/v1.0/iot-03/devices/${id}/commands`, { commands });
