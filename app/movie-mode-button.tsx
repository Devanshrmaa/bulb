"use client";

import { useState } from "react";
import styles from "./movie-mode.module.css";

type Failure = { event: string; brand: string; reason: string };

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "success" }
  | { status: "partial"; failed: Failure[] }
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
                {state.failed.map((f) => (
                  <li key={f.event}>
                    {f.brand}
                    {f.reason ? (
                      <span className={styles.failReason}>{f.reason}</span>
                    ) : null}
                  </li>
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
