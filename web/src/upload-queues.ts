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

/**
 * How many files of whom did not go, for the page that person lands on after signing in
 * again. Only a number and a user id, never a file or its name: it outlives the session.
 */
let unsent: { userId: string; count: number } | null = null;

export function noteUnsent(userId: string | undefined, count: number): void {
  if (userId === undefined || count === 0) return;
  unsent = { userId, count: count + unsentOf(userId) };
}

/** What to tell this person; it stays until `clearUnsent`. */
export function unsentOf(userId: string | undefined): number {
  return unsent !== null && unsent.userId === userId ? unsent.count : 0;
}

export function clearUnsent(): void {
  unsent = null;
}
