// Passes the Ambient Sync page's requests on to Tuya's cloud, which browsers can't call themselves.
// Each request brings the visitor's own Tuya keys: the site has none, so nobody else can use your lights.
import { lightDetails, listLights, sendCommands, TuyaError } from "@/lib/tuya";

const CODES = /^(switch_led|work_mode|(colour_data|bright_value|temp_value|scene_data)(_v2)?)$/;

const text = (v: unknown) => (typeof v === "string" && v.length <= 200 ? v.trim() : "");
const problem = (error: string, status = 400) => Response.json({ error }, { status });

export async function POST(req: Request) {
  const from = req.headers.get("sec-fetch-site");
  if (from && from !== "same-origin") return problem("Not allowed from another site.", 403);

  const body = (await req.json().catch(() => null)) as Record<string, unknown> | null;
  if (!body || typeof body !== "object") return problem("Bad request.");
  const account = { region: text(body.region), accessId: text(body.accessId), accessSecret: text(body.accessSecret) };
  if (!account.accessId || !account.accessSecret) return problem("Paste both the Access ID and the Access Secret.");
  if (!/^[\x21-\x7e]+$/.test(account.accessId)) return problem("That Access ID doesn't look right.");
  const id = text(body.deviceId);

  try {
    if (body.action === "lights") return Response.json({ lights: await listLights(account) });
    if (!/^[A-Za-z0-9]+$/.test(id)) return problem("Bad device ID.");
    if (body.action === "details") return Response.json(await lightDetails(account, id));
    if (body.action === "send") {
      const commands = Array.isArray(body.commands) ? body.commands : [];
      if (!commands.length || commands.length > 10 || !commands.every((c) => CODES.test(c?.code)))
        return problem("Bad commands.");
      await sendCommands(account, id, commands.map(({ code, value }) => ({ code, value })));
      return Response.json({ ok: true });
    }
    return problem("Unknown action.");
  } catch (e) {
    if (e instanceof TuyaError) return problem(e.message, 502);
    console.error("tuya route failed:", e instanceof Error ? e.name : "unknown");
    return problem("Something went wrong on the server.", 500);
  }
}
