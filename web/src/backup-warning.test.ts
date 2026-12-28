import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";
import { forgetPerson } from "./api/person";
import { backupProblem, hideNoBackup, isNoBackupHidden } from "./backup-warning";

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

describe("hiding that no back-up is set up", () => {
  it("holds for that person only, until they are forgotten", () => {
    expect(isNoBackupHidden("u-1")).toBe(false);
    hideNoBackup("u-1");
    expect(isNoBackupHidden("u-1")).toBe(true);
    expect(isNoBackupHidden("u-2")).toBe(false);
    forgetPerson(new QueryClient());
    expect(isNoBackupHidden("u-1")).toBe(false);
  });
});
