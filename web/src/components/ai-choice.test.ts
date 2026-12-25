import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import { type AiChange, addedKinds, choiceAfter, waitingKinds } from "./ai-choice";

type Privacy = components["schemas"]["AiPrivacyOut"];
type Choices = components["schemas"]["AiChoicesOut"];

const ALL = ["names", "addresses", "contact", "numbers"];
const NAMES = "Namen van personen";
const SENDER = "Bekende afzenders, en namen na meneer, mevrouw of Geachte";
const ADDRESSES = "Adressen en postcodes";
const CONTACT = "Telefoonnummers en e-mailadressen";
const NUMBERS = "Nummers, zoals een IBAN";
const LABELS = "Namen van labels";
const AS_CODE = "De lijst van personen die Brievie in de brief herkent, als code";
const BY_NAME = "De lijst van personen die Brievie in de brief herkent, met hun namen";

function privacy(change: Partial<Privacy> = {}): Privacy {
  return {
    preset: "masked",
    categories: ALL,
    in_force: "masked",
    applies: true,
    categories_in_force: ALL,
    label_names: true,
    notice: "",
    more_notice: "",
    notice_outdated: false,
    notice_version: 4,
    ...change,
  };
}

function choices(change: Partial<Choices> = {}): Choices {
  return {
    summary: true,
    actions: true,
    payment: true,
    labels: true,
    persons: true,
    paused: false,
    differs: [],
    exceptions: false,
    ...change,
  };
}

const strict = { preset: "strict", in_force: "strict", label_names: false };

describe("what goes along after the yes and does not now", () => {
  it.each<[string, Partial<Privacy>, Partial<Choices>, AiChange, string[]]>([
    [
      "Gemaskeerd to Volledig: everything, and the persons by name",
      {},
      {},
      { privacy: { preset: "full", categories: ALL } },
      [NAMES, ADDRESSES, CONTACT, NUMBERS, BY_NAME],
    ],
    [
      "Streng to Gemaskeerd: the sender, and the labels by default",
      strict,
      { labels: false },
      { privacy: { preset: "masked", categories: ALL } },
      [SENDER, LABELS],
    ],
    [
      "a kind switched off",
      {},
      {},
      { privacy: { preset: "masked", categories: ["names", "addresses", "contact"] } },
      [NUMBERS],
    ],
    [
      "label names on under Streng",
      strict,
      { labels: false },
      { privacy: { preset: "strict", categories: ALL, label_names: true } },
      [LABELS],
    ],
    [
      "label names that were stored under Streng and still wait",
      { ...strict, label_names: true, notice_outdated: true },
      { labels: false },
      { privacy: { preset: "strict", categories: ALL } },
      [LABELS],
    ],
    [
      "the switch for persons, with a kind that waited",
      { categories: ["names", "contact", "numbers"], notice_outdated: true },
      { persons: false },
      { switches: { persons: true } },
      [ADDRESSES, AS_CODE],
    ],
    [
      "Volledig that waited: as Gemaskeerd now",
      { preset: "full", notice_outdated: true },
      {},
      { switches: {} },
      [NAMES, ADDRESSES, CONTACT, NUMBERS, BY_NAME],
    ],
    ["less than now: nothing", {}, {}, { privacy: { preset: "strict", categories: ALL } }, []],
  ])("%s", (_, before, tasks, change, expected) => {
    const now = privacy(before);
    const does = choices(tasks);
    expect(addedKinds(now, does, choiceAfter(now, does, change))).toEqual(expected);
  });

  it("leaves the persons out when that switch is off", () => {
    const does = choices({ persons: false });
    const after = choiceAfter(privacy(), does, { privacy: { preset: "full", categories: ALL } });
    expect(addedKinds(privacy(), does, after)).not.toContain(BY_NAME);
  });

  it("names what waits, and nothing when nothing does", () => {
    expect(waitingKinds(privacy(), choices())).toEqual([]);
    expect(
      waitingKinds(privacy({ ...strict, label_names: true }), choices({ labels: false })),
    ).toEqual([LABELS]);
  });
});
