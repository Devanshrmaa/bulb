import type { Area, RGB } from "./color.ts";

export type LightState = "standby" | "connecting" | "live" | "error";
export type Colour = { screen: RGB; linear: RGB };

export const TEST_COLOURS: RGB[] = [[1, 0, 0], [0, 1, 0], [0, 0, 1]];
export const wait = (ms: number) => new Promise<void>((done) => setTimeout(done, ms));
export const messageOf = (e: unknown) => (e instanceof Error ? e.message : String(e));

/**
 * One light that follows the screen. `offer` is called for every new colour, about 24 times a
 * second, and takes only as many as the light can handle: nothing queues up. No timers are used
 * for that, because browsers slow the timers of a page that isn't in front.
 */
export abstract class Light {
  abstract readonly id: string;
  abstract readonly name: string;
  abstract readonly kind: "strip" | "bulb";
  area: Area | "" = ""; // "" uses the main setting
  state: LightState = "standby";
  error = "";
  shown: RGB | null = null;

  protected on = false;
  private busy: Promise<void> | null = null;
  private retryAt = 0;
  private misses = 0;

  /** Connect if needed and get ready to show colours. Runs again after a problem. */
  protected abstract prepare(): Promise<void>;
  protected abstract show(colour: Colour): Promise<void>;
  protected abstract due(colour: Colour): boolean;
  protected abstract rest(): Promise<void>;

  start(): void {
    this.on = true;
    this.retryAt = 0;
    this.misses = 0;
  }

  offer(colour: Colour): void {
    if (!this.on || this.busy) return;
    if (this.state === "live" ? !this.due(colour) : performance.now() < this.retryAt) return;
    void this.run(async () => {
      if (this.state !== "live") {
        this.state = "connecting";
        await this.prepare();
        if (!this.on) return;
        this.state = "live";
        this.error = "";
      }
      await this.show(colour);
      this.shown = colour.screen;
      this.misses = 0;
    });
  }

  /** Stop following the screen and put the light in its paused state. */
  async stop(): Promise<void> {
    this.on = false;
    await this.busy;
    if (this.touched) {
      await this.run(async () => {
        await this.rest();
        this.touched = false;
        this.state = "standby";
      });
    } else if (this.state !== "error") {
      this.state = "standby";
    }
    this.shown = null;
  }

  /** Flash red, green, blue. */
  async test(): Promise<void> {
    await this.busy;
    await this.run(async () => {
      this.state = "connecting";
      await this.prepare();
      this.state = "live";
      this.error = "";
      for (const c of TEST_COLOURS) {
        await this.show({ screen: c, linear: c });
        this.shown = c;
        await wait(this.kind === "strip" ? 800 : 1200);
      }
    });
    if (!this.on) await this.stop();
  }

  /** True once the light shows our colours, so there is something to undo. Set it in `prepare`. */
  protected touched = false;

  protected drop(): void {
    if (this.state === "live") this.state = "connecting";
  }

  private run(work: () => Promise<void>): Promise<void> {
    const job = work()
      .catch((e) => {
        this.state = "error";
        this.error = messageOf(e);
        this.retryAt = performance.now() + Math.min(60_000, 1000 * 2 ** ++this.misses);
      })
      .finally(() => {
        if (this.busy === job) this.busy = null;
      });
    this.busy = job;
    return job;
  }
}
