import type { components } from "./api/schema";

type BackupStatus = components["schemas"]["BackupStatusOut"];

/** What is wrong with the back-up, the most serious first; null when nothing is. */
export type BackupProblem = "none" | "invalid" | "not_ready" | "late" | "failed" | "never" | null;

/**
 * Pure. The server says `late` also when no back-up ever succeeded, which needs another
 * sentence (`never`; not while the first one is being made), and gives a failure only when it is
 * newer than the last success. A folder that is not ready explains the rest, so it goes first.
 */
export function backupProblem(status: BackupStatus): BackupProblem {
  if (status.destination === "none") return "none";
  if (status.destination === "invalid") return "invalid";
  if (status.destination_ready === false) return "not_ready";
  if (status.late && status.last_success_at) return "late";
  if (status.last_failure_at) return "failed";
  return status.late && !status.running ? "never" : null;
}

/**
 * Who hid "no back-up is set up", for this browser session (this tab, also after a reload).
 * Only a user id. Blocked storage only means the warning comes back on the next page.
 */
const KEY = "brievie.no-backup-hidden";

export function hideNoBackup(userId: string): void {
  try {
    window.sessionStorage.setItem(KEY, userId);
  } catch {
    // Blocked storage: see above.
  }
}

export function isNoBackupHidden(userId: string): boolean {
  try {
    return window.sessionStorage.getItem(KEY) === userId;
  } catch {
    return false;
  }
}

export function clearNoBackupHidden(): void {
  try {
    window.sessionStorage.removeItem(KEY);
  } catch {
    // Blocked storage: nothing was kept.
  }
}
