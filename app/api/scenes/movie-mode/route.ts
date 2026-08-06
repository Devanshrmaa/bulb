import { NextResponse } from "next/server";

// Movie Mode fires two IFTTT Maker Webhooks events in parallel. Neither Havells
// DigiTap nor Wipro Next Smart Home exposes a public device API, so IFTTT Applets
// (trigger: Webhooks "Receive a web request", action: the brand's scene) are the
// bridge. Create one Applet per event name below and they must match exactly.
const SCENES = [
  { event: "movie_mode_havells", brand: "Havells DigiTap" },
  { event: "movie_mode_wipro", brand: "Wipro Next Smart Home" },
] as const;

// Never run this at build/edge cache time — it performs outbound requests per call.
export const dynamic = "force-dynamic";

async function fireEvent(event: string, key: string): Promise<void> {
  const url = `https://maker.ifttt.com/trigger/${event}/with/key/${key}`;
  const res = await fetch(url, { method: "POST" });
  if (!res.ok) {
    const body = await res.text().catch(() => "");
    throw new Error(
      `IFTTT returned ${res.status} for "${event}"${body ? `: ${body.slice(0, 200)}` : ""}`,
    );
  }
}

export async function POST() {
  const key = process.env.IFTTT_WEBHOOKS_KEY;
  if (!key) {
    return NextResponse.json(
      {
        error:
          "IFTTT_WEBHOOKS_KEY is not set. Add it to .env.local (see .env.local.example).",
      },
      { status: 500 },
    );
  }

  // Fire both in parallel; one failing must not prevent the other from firing.
  const results = await Promise.allSettled(
    SCENES.map(({ event }) => fireEvent(event, key)),
  );

  const failed = results
    .map((result, i) => ({ result, ...SCENES[i] }))
    .filter(({ result }) => result.status === "rejected")
    .map(({ event, brand, result }) => ({
      event,
      brand,
      reason:
        result.status === "rejected"
          ? String(
              (result.reason as Error)?.message ?? result.reason,
            )
          : "",
    }));

  if (failed.length === 0) {
    return NextResponse.json(
      { ok: true, fired: SCENES.map((s) => s.event) },
      { status: 200 },
    );
  }

  // 207 Multi-Status: at least one webhook fired, at least one did not.
  return NextResponse.json({ ok: false, failed }, { status: 207 });
}
