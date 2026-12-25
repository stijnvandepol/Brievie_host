import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import "../i18n";
import { AUDIT_CODES, auditDetail, auditLabel } from "./audit-codes";
import { auditParams } from "./audit-table";

describe("audit table helpers", () => {
  it("puts only the set filters in the query", () => {
    expect(auditParams({ userId: "", code: "", since: "", until: "" }).toString()).toBe("");
    expect(
      auditParams({ userId: "u-1", code: "rule_run", since: "2026-11-01", until: "" }).toString(),
    ).toBe("user_id=u-1&code=rule_run&since=2026-11-01");
  });

  it("labels every known code in Dutch and falls back to the server's label", () => {
    for (const code of AUDIT_CODES) expect(auditLabel(code, "")).not.toBe(code);
    expect(auditLabel("member_removed", "x")).toBe("Lid verwijderd");
    expect(auditLabel("a_newer_code", "Iets nieuws")).toBe("Iets nieuws");
    expect(auditLabel("a_newer_code", "")).toBe("a_newer_code");
  });

  it("says what the AI privacy changed to", () => {
    expect(auditDetail("ai_privacy_changed", { preset: "full", notice_version: "2" })).toBe(
      "Naar Volledig (akkoord op uitleg 2)",
    );
    expect(auditDetail("ai_privacy_changed", { preset: "strict" })).toBe("Naar Streng");
    expect(auditDetail("ai_privacy_changed", { category: "addresses", on: "false" })).toBe(
      "Adressen en postcodes: uit",
    );
    expect(auditDetail("ai_privacy_changed", { category: "numbers", on: "true" })).toBe(
      "Nummers: aan",
    );
    expect(auditDetail("member_removed", { preset: "full" })).toBe("");
  });

  it.each([
    ["ai_task_summary", "Samenvatting door AI"],
    ["ai_task_actions", "Taken en termijnen door AI"],
    ["ai_task_payment", "Betaalgegevens door AI"],
    ["ai_task_persons", "Personen herkennen door AI"],
    ["ai_paused", "AI op pauze"],
  ])("names the AI switch %s, on or off", (setting, name) => {
    const detail = (value: string) => auditDetail("workspace_setting_changed", { setting, value });
    expect(detail("true")).toBe(`${name}: aan`);
    expect(detail("false")).toBe(`${name}: uit`);
  });

  it("adds nothing for a setting it has no words for", () => {
    expect(auditDetail("workspace_setting_changed", { setting: "later", value: "true" })).toBe("");
  });

  it("knows every event code of the server", () => {
    // Vitest runs from web/; the server's closed list is `AuditCode` in apps.audit.codes.
    const source = readFileSync(
      join(process.cwd(), "..", "backend", "apps", "audit", "codes.py"),
      "utf8",
    );
    const body = source.slice(source.indexOf("class AuditCode"), source.indexOf("class ActorKind"));
    const server = [...body.matchAll(/^\s+(?:[A-Z_]+ = \(?\s*)?"([a-z_]+)",/gm)].map((m) => m[1]);
    expect(server.length).toBeGreaterThan(50);
    expect(
      server.filter((code) => !(AUDIT_CODES as readonly string[]).includes(code ?? "")),
    ).toEqual([]);
  });
});
