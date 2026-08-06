// app/api/scenes/movie-mode/route.ts
// Fires a "Movie Mode" scene across Havells (DigiTap) and Wipro (Next Smart Home)
// via IFTTT Webhooks — no direct brand APIs needed.
//
// SETUP (do this once, on ifttt.com, before this code does anything):
// 1. Get your Webhooks key: https://ifttt.com/maker_webhooks -> "Documentation"
// 2. Create Applet 1: If "Webhooks" event "movie_mode_havells" -> Then "Havells DigiTap" [pick your action]
// 3. Create Applet 2: If "Webhooks" event "movie_mode_wipro"   -> Then "Wipro Next Smart Home" [pick your action]
// 4. Add to .env.local:  IFTTT_WEBHOOKS_KEY=your_key_here

const IFTTT_KEY = process.env.IFTTT_WEBHOOKS_KEY;

async function fireIfttt(eventName: string) {
  const url = `https://maker.ifttt.com/trigger/${eventName}/with/key/${IFTTT_KEY}`;
  const res = await fetch(url, { method: "POST" });
  if (!res.ok) {
    throw new Error(`IFTTT trigger failed for ${eventName}: ${res.status}`);
  }
  return res.json().catch(() => ({}));
}

export async function POST() {
  if (!IFTTT_KEY) {
    return Response.json({ error: "Missing IFTTT_WEBHOOKS_KEY" }, { status: 500 });
  }

  // Fires both brands in parallel. Using allSettled on purpose — given what
  // we've seen with Havells/Wipro reliability, one brand failing shouldn't
  // block the other from firing.
  const events = ["movie_mode_havells", "movie_mode_wipro"];
  const results = await Promise.allSettled(events.map(fireIfttt));

  const failed = results
    .map((r, i) => ({ event: events[i], status: r.status }))
    .filter((r) => r.status === "rejected");

  if (failed.length > 0) {
    return Response.json(
      { ok: false, failed: failed.map((f) => f.event) },
      { status: 207 } // partial success — some scenes fired, some didn't
    );
  }

  return Response.json({ ok: true });
}
