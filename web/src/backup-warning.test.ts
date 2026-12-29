import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { forgetPerson } from "./api/person";
import {
  backupProblem,
  hideBackupProblem,
  isBackupProblemHidden,
  isHideable,
} from "./backup-warning";

const good = {
  destination: "folder",
  last_success_at: "2026-11-23T02:31:00Z",
  last_success_size_bytes: 1,
  last_failure_at: null,
  last_failure_reason: "",
  last_check_at: null,
  running: false,
  late: false,
  destination_ready: true,
  first_backup_at: null,
  running_too_long: false,
};
const fresh = {
  ...good,
  late: true,
  last_success_at: null,
  first_backup_at: "2026-11-25T01:30:00Z",
};
const failed = { last_failure_at: "2026-11-24T02:31:00Z", last_failure_reason: "Schijf vol." };

describe("backupProblem", () => {
  it.each([
    ["a good back-up", good, null],
    ["a good back-up on a remote destination", { ...good, destination: "remote" }, null],
    ["no destination", { ...good, destination: "none", last_success_at: null }, "none"],
    ["settings that contradict each other", { ...good, destination: "invalid" }, "invalid"],
    ["a late back-up", { ...good, late: true }, "late"],
    ["a late back-up whose last attempts failed", { ...good, ...failed, late: true }, "late"],
    ["a failure after the last success", { ...good, ...failed }, "failed"],
    [
      "a first back-up that failed",
      { ...good, ...failed, late: true, last_success_at: null },
      "failed",
    ],
    ["no back-up made yet", { ...good, late: true, last_success_at: null }, "never"],
    [
      "a first back-up that is running",
      { ...good, late: true, last_success_at: null, running: true },
      null,
    ],
    ["a new installation before its first night", fresh, "first"],
    ["a new installation whose first back-up failed", { ...fresh, ...failed }, "failed"],
    ["a new installation that makes its first back-up", { ...fresh, running: true }, null],
    [
      "a first back-up that is queued or running too long",
      { ...fresh, running: true, running_too_long: true },
      "never",
    ],
    ["a late back-up while one is running", { ...good, late: true, running: true }, "late"],
    ["a folder that is not ready", { ...good, destination_ready: false }, "not_ready"],
    [
      "a folder that is not ready, before what follows from it",
      { ...good, ...failed, late: true, destination_ready: false },
      "not_ready",
    ],
  ])("%s", (_name, status, problem) => {
    expect(backupProblem(status)).toBe(problem);
  });
});

describe("hiding", () => {
  it("holds for one problem and one person only, until they are forgotten", () => {
    hideBackupProblem("none", "u-1");
    expect(isBackupProblemHidden("none", "u-1")).toBe(true);
    expect(isBackupProblemHidden("first", "u-1")).toBe(false);
    expect(isBackupProblemHidden("none", "u-2")).toBe(false);
    hideBackupProblem("first", "u-1");
    forgetPerson(new QueryClient());
    expect(isBackupProblemHidden("none", "u-1")).toBe(false);
    expect(isBackupProblemHidden("first", "u-1")).toBe(false);
  });

  it.each([
    ["none", true],
    ["first", true],
    ["never", false],
    ["late", false],
    ["failed", false],
    ["not_ready", false],
    ["invalid", false],
  ] as const)("%s: %s", (problem, hideable) => {
    expect(isHideable(problem)).toBe(hideable);
  });
});
