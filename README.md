# Bulb

Two small tools for smart lights at home:

| Tool | What it does | Where |
| --- | --- | --- |
| **Ambient Sync** | Your Wipro smart bulb follows the colours on your screen, live: a Mac app (menu bar), plus Windows and Linux | [`screen-sync/`](screen-sync/README.md) |
| **Movie Mode** | One button fires a Havells + Wipro scene through IFTTT | this Next.js app (below) |

**Start with Ambient Sync →** [screen-sync/README.md](screen-sync/README.md)

---

## Movie Mode

A minimal Next.js (App Router) personal utility. One button fires two IFTTT
Maker Webhooks events in parallel — one triggers a **Havells DigiTap** scene,
one triggers a **Wipro Next Smart Home** scene. Neither brand has a public
device API, so IFTTT Applets are the bridge.

### How it works

`POST /api/scenes/movie-mode` fires both events with `Promise.allSettled`:

| Event name            | IFTTT action (your Applet)     |
| --------------------- | ------------------------------ |
| `movie_mode_havells`  | Havells DigiTap scene          |
| `movie_mode_wipro`    | Wipro Next Smart Home scene    |

- **200** — both fired: `{ "ok": true }`
- **207** — one fired, one didn't: `{ "ok": false, "failed": ["movie_mode_wipro"] }` (the failed event name(s))
- **500** — `IFTTT_WEBHOOKS_KEY` missing

The UI shows a loading state, a success state, and — on a 207 — maps the failed
event name(s) to brand labels so it names the exact brand(s) that failed rather
than a generic error.

### Setup

1. **Install & set your key**

   ```bash
   npm install
   cp .env.local.example .env.local   # then edit .env.local
   ```

   Get your key from <https://ifttt.com/maker_webhooks> → **Documentation**.
   `.env.local` is gitignored, so the real key never leaves your machine.

2. **Create the two IFTTT Applets** (once) on <https://ifttt.com>. For each:
   - **If This** → **Webhooks** → *Receive a web request* → **Event Name**
     (must match **exactly**):
     - `movie_mode_havells`
     - `movie_mode_wipro`
   - **Then That** → the brand's service (Havells DigiTap / Wipro Next Smart
     Home) → *Activate scene* (or equivalent), pick your "movie" scene.

3. **Run it**

   ```bash
   npm run dev
   # open http://localhost:3000 and press Movie Mode
   ```

### Test the webhooks directly

Confirm your Applets are wired **before** trusting the UI button.

```bash
# both events (reads the key from .env.local):
npm run test:webhooks
# or one at a time:
./scripts/test-webhooks.sh havells
./scripts/test-webhooks.sh wipro
```

Or with raw curl (swap in your key):

```bash
curl -X POST "https://maker.ifttt.com/trigger/movie_mode_havells/with/key/YOUR_KEY"
curl -X POST "https://maker.ifttt.com/trigger/movie_mode_wipro/with/key/YOUR_KEY"
```

A wired Applet returns `HTTP 200` with `Congratulations! You've fired the
movie_mode_havells event`. A bad key returns `401`. Note: an event with **no**
matching Applet still returns 200 (IFTTT accepts the ping), so also watch your
lights to confirm the scene actually ran.
