"use client";

import { useState } from "react";
import styles from "./movie-mode.module.css";

// The route's 207 response returns `failed` as an array of IFTTT event names
// (e.g. ["movie_mode_wipro"]). Map those to human brand labels for the UI.
const BRAND_LABELS: Record<string, string> = {
  movie_mode_havells: "Havells DigiTap",
  movie_mode_wipro: "Wipro Next Smart Home",
};

const brandLabel = (event: string) => BRAND_LABELS[event] ?? event;

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "success" }
  | { status: "partial"; failed: string[] }
  | { status: "error"; message: string };

export default function MovieModeButton() {
  const [state, setState] = useState<State>({ status: "idle" });
  const loading = state.status === "loading";

  async function fire() {
    setState({ status: "loading" });
    try {
      const res = await fetch("/api/scenes/movie-mode", { method: "POST" });
      const data = await res.json().catch(() => ({}));

      if (res.status === 200) {
        setState({ status: "success" });
      } else if (res.status === 207) {
        setState({
          status: "partial",
          failed: Array.isArray(data.failed) ? data.failed : [],
        });
      } else {
        setState({
          status: "error",
          message: data.error ?? `Request failed (HTTP ${res.status}).`,
        });
      }
    } catch (err) {
      setState({
        status: "error",
        message:
          err instanceof Error ? err.message : "Could not reach the server.",
      });
    }
  }

  return (
    <>
      <button className={styles.button} onClick={fire} disabled={loading}>
        {loading ? (
          <>
            <span className={styles.spinner} aria-hidden />
            Firing scenes…
          </>
        ) : (
          "🎬 Movie Mode"
        )}
      </button>

      {state.status === "success" && (
        <div className={`${styles.status} ${styles.success}`} role="status">
          <div className={styles.statusHead}>Movie Mode is on ✓</div>
          Both scenes fired — Havells DigiTap and Wipro Next Smart Home.
        </div>
      )}

      {state.status === "partial" && (
        <div className={`${styles.status} ${styles.partial}`} role="status">
          <div className={styles.statusHead}>Partially fired</div>
          {state.failed.length > 0 ? (
            <>
              These scene(s) didn&apos;t fire:
              <ul className={styles.failList}>
                {state.failed.map((event) => (
                  <li key={event}>{brandLabel(event)}</li>
                ))}
              </ul>
            </>
          ) : (
            "At least one scene didn't fire."
          )}
        </div>
      )}

      {state.status === "error" && (
        <div className={`${styles.status} ${styles.error}`} role="alert">
          <div className={styles.statusHead}>Couldn&apos;t fire Movie Mode</div>
          {state.message}
        </div>
      )}
    </>
  );
}
