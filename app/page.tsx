import MovieModeButton from "./movie-mode-button";
import styles from "./movie-mode.module.css";

export default function Home() {
  return (
    <main className={styles.wrap}>
      <div className={styles.card}>
        <h1 className={styles.title}>Movie Mode</h1>
        <p className={styles.subtitle}>
          Dims the room by firing your Havells &amp; Wipro scenes together.
        </p>
        <MovieModeButton />
      </div>
    </main>
  );
}
