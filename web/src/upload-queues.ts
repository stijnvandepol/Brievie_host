/**
 * The upload queues that are running ("Brief toevoegen"). A queue outlives the page it was
 * started on, so whoever forgets a person must be able to reach it. Kept in memory only.
 */
const running = new Set<() => void>();

/** A queue has started: `forget` stops it and lets go of its files. */
export function queueStarted(forget: () => void): void {
  running.add(forget);
}

/** That queue has nothing left to do. */
export function queueDone(forget: () => void): void {
  running.delete(forget);
}

/** Stops every queue: nothing more is sent, and no file that was waiting is kept. */
export function clearUploads(): void {
  const all = [...running];
  running.clear();
  for (const forget of all) forget();
}
