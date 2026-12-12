import type { components } from "./api/schema";

export type SetupChecklist = components["schemas"]["SetupChecklistOut"];

/**
 * "Alleen ik" (spec S 11): somebody who runs Brievie for themselves ticks the people line
 * without adding anybody. Nothing on the server knows this, so it is a per-browser
 * convenience in `localStorage`; blocked storage only means the line stays open.
 */
const key = (workspaceId: string) => `brievie.setup-alone.${workspaceId}`;

export function isAlone(workspaceId: string): boolean {
  try {
    return window.localStorage.getItem(key(workspaceId)) === "1";
  } catch {
    return false;
  }
}

export function setAlone(workspaceId: string, alone: boolean): void {
  try {
    if (alone) window.localStorage.setItem(key(workspaceId), "1");
    else window.localStorage.removeItem(key(workspaceId));
  } catch {
    // Storage blocked: the tick is not remembered.
  }
}

/** The required lines and whether each is done. The optional lines are never in here. */
export function requiredLines(checklist: SetupChecklist, alone: boolean) {
  return {
    recoverySheet: checklist.recovery_sheet,
    backup: checklist.backup,
    device: checklist.device_paired,
    people: checklist.people > 0 || alone,
    firstLetter: checklist.first_letter,
  };
}

/** How many required lines are still open. */
export function openRequiredCount(checklist: SetupChecklist, alone: boolean): number {
  return Object.values(requiredLines(checklist, alone)).filter((done) => !done).length;
}
