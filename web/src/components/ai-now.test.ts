import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import { ALL, external, local, type Status } from "../test-ai";
import { sharesSummary, stillText, tasksSummary, whenText } from "./ai-now";

type AiStatus = components["schemas"]["AiStatusOut"];
type Privacy = components["schemas"]["AiPrivacyOut"];

const as = (status: Status) => status as AiStatus;
const asleep: Status = { ...external, since: null };
const cloud: Status = { ...local, cloud_model: true };
const off: Status = { mode: "off" };
const pause = (status: Status): Status => ({ ...status, paused: true });

const masked = {
  preset: "masked",
  in_force: "masked",
  categories: ALL,
  categories_in_force: ALL,
} as Privacy;

describe("the words of the blocks", () => {
  it.each([
    [external, "", "Samenvatting, labels"],
    [local, "", "Samenvatting, labels"],
    [off, "AI staat uit", "AI staat uit. Gekozen: samenvatting, labels"],
    [asleep, "Nog geen akkoord", "Nog geen akkoord. Gekozen: samenvatting, labels"],
    [cloud, "Er gaat niets naar de AI", "Er gaat niets naar de AI. Gekozen: samenvatting, labels"],
    [
      pause(external),
      "De AI staat op pauze",
      "De AI staat op pauze. Gekozen: samenvatting, labels",
    ],
    [pause(asleep), "Nog geen akkoord", "Nog geen akkoord. Gekozen: samenvatting, labels"],
  ])(
    "claims only while letters are read that the AI does something (%#)",
    (status, still, line) => {
      expect(stillText(as(status))).toBe(still);
      expect(tasksSummary(as(status), ["samenvatting", "labels"])).toBe(line);
    },
  );

  it("names what is left with everything off", () => {
    expect(tasksSummary(as(external), [])).toBe("Alleen afzender, soort en datum");
  });

  it.each([
    [external, /^$/],
    [local, /^$/],
    [off, /^AI staat uit\./],
    [asleep, /geldt pas na akkoord\.$/],
    [cloud, /geldt pas met een ander model\.$/],
    [pause(external), /geldt na de pauze\.$/],
    [pause(local), /geldt na de pauze\.$/],
    [pause(asleep), /geldt pas na de pauze en na akkoord\.$/],
    [pause(cloud), /geldt pas met een ander model\.$/],
  ])("says from when a choice counts (%#)", (status, text) => {
    expect(whenText(as(status))).toMatch(text);
  });

  it.each<[Status, Partial<Privacy>, string]>([
    [
      external,
      {},
      "Wat Brievie herkent aan namen, adressen, contactgegevens, nummers en BSN, wordt een code",
    ],
    [
      external,
      { in_force: "strict", categories_in_force: ["names", "contact"] },
      "Wat Brievie herkent aan namen, bekende afzenders, contactgegevens en BSN, wordt een code",
    ],
    [external, { in_force: "full" }, "Niets wordt een code, behalve een BSN dat Brievie herkent"],
    // Stored, but it waits for a newer notice.
    [
      external,
      { categories: ["names"] },
      "Wat Brievie herkent aan namen, adressen, contactgegevens, nummers en BSN, wordt een code",
    ],
    [
      // What is stored, also when it still waits for a newer notice.
      pause(external),
      { preset: "full", in_force: "masked" },
      "De AI staat op pauze. Gekozen: niets wordt een code, behalve een BSN dat Brievie herkent",
    ],
    [
      off,
      { categories: ["names"] },
      "AI staat uit. Gekozen: wat Brievie herkent aan namen en BSN, wordt een code",
    ],
    [local, {}, "Er gaat niets naar internet"],
    [cloud, { in_force: "full" }, "Er gaat niets naar internet"],
  ])("says what becomes a code (%#)", (status, privacy, line) => {
    expect(sharesSummary(as(status), { ...masked, ...privacy })).toBe(line);
  });
});
