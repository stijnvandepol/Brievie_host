import type { components } from "./api/schema";

type BackupStatus = components["schemas"]["BackupStatusOut"];

/** What is wrong with the back-up, the most serious first; null when nothing is. */
export type BackupProblem =
  | "none"
  | "invalid"
  | "not_ready"
  | "late"
  | "failed"
  | "first"
  | "never"
  | null;

/**
 * Pure. The server says `late` also when no back-up ever succeeded: that is calm (`first`)
 * until the first night, silent while one is being made (not for ever: the run can hang, or
 * wait for a back-up service that does not run) and wrong after that (`never`). It gives a
 * failure only when it is newer than the last success. A folder that is not ready explains the
 * rest, so it goes first.
 */
export function backupProblem(status: BackupStatus): BackupProblem {
  if (status.destination === "none") return "none";
  if (status.destination === "invalid") return "invalid";
  if (status.destination_ready === false) return "not_ready";
  if (status.late && status.last_success_at) return "late";
  if (status.last_failure_at) return "failed";
  if (!status.late) return null;
  if (status.running) return status.running_too_long ? "never" : null;
  return status.first_backup_at ? "first" : "never";
}

/** What a server admin may hide: that no back-up is set up can be a choice, and that the
 * first one is still to come is no problem yet. Each on its own. */
export const HIDEABLE = ["none", "first"] as const;
export type Hideable = (typeof HIDEABLE)[number];

export function isHideable(problem: BackupProblem): problem is Hideable {
  return problem === "none" || problem === "first";
}

/**
 * Who hid it, for this browser session (this tab, also after a reload). Only a user id.
 * Blocked storage only means it comes back on the next page.
 */
const storageKey = (problem: Hideable) => `brievie.backup-hidden.${problem}`;

export function hideBackupProblem(problem: Hideable, userId: string): void {
  try {
    window.sessionStorage.setItem(storageKey(problem), userId);
  } catch {
    // Blocked storage: see above.
  }
}

export function isBackupProblemHidden(problem: Hideable, userId: string): boolean {
  try {
    return window.sessionStorage.getItem(storageKey(problem)) === userId;
  } catch {
    return false;
  }
}

export function clearHiddenBackupProblems(): void {
  try {
    for (const problem of HIDEABLE) window.sessionStorage.removeItem(storageKey(problem));
  } catch {
    // Blocked storage: nothing was kept.
  }
}
