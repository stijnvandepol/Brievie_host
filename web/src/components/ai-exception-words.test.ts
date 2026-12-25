import { describe, expect, it } from "vitest";
import "../i18n";
import { external, local, noExclusions, type Status } from "../test-ai";
import {
  exceptionLine,
  exceptionWords,
  goingAgain,
  readWithoutAi,
  senderAdded,
  type Target,
} from "./ai-exception-words";

type Full = NonNullable<Parameters<typeof goingAgain>[1]>;

const health: Target = { kind: "subject", code: "health" };
const jan = { id: "p1", name: "Jan de Vries" };
const some = {
  ...noExclusions,
  subjects: noExclusions.subjects.map((item) => ({ ...item, never: item.code === "health" })),
  persons: [jan, { id: "p2", name: "Eva" }],
  senders: ["Vattenfall"],
};

describe("what stands on Nooit naar AI, in words", () => {
  it("names the subjects and only counts the names", () => {
    expect(exceptionWords(some)).toEqual(["gezondheid", "2 personen", "1 afzender"]);
    expect(exceptionWords({ ...noExclusions, persons: [jan], scan_folder: true })).toEqual([
      "1 persoon",
      "de scanmap",
    ]);
    expect(exceptionWords(noExclusions)).toEqual([]);
  });

  it("counts them on top, and only says that there are some without the list", () => {
    expect(exceptionLine(some, true)).toBe("4 uitzonderingen: die brieven gaan niet naar de AI.");
    expect(exceptionLine({ ...noExclusions, scan_folder: true }, true)).toBe(
      "1 uitzondering: die brieven gaan niet naar de AI.",
    );
    expect(exceptionLine(noExclusions, false)).toBe("");
    expect(exceptionLine(undefined, true)).toBe("Er zijn uitzonderingen.");
    expect(exceptionLine(undefined, false)).toBe("");
  });

  it("knows the pause and no other code than those of a choice", () => {
    expect(readWithoutAi("paused")).toBe("Gelezen zonder AI: de AI stond op pauze.");
    expect(readWithoutAi("")).toBeNull();
    // The code of the choice itself is not the code on the letter.
    expect(readWithoutAi("health")).toBeNull();
  });
});

describe("which letters go again, and where to", () => {
  it.each<[Target, string]>([
    [health, "Nieuwe brieven over gezondheid gaan dan weer naar Mistral (Frankrijk)."],
    [
      { kind: "source", code: "watch_folder" },
      "Nieuwe brieven uit de scanmap gaan dan weer naar Mistral (Frankrijk).",
    ],
    [
      { kind: "person", ...jan },
      "Nieuwe brieven waarin Jan de Vries staat, gaan dan weer naar Mistral (Frankrijk).",
    ],
    [
      { kind: "sender", name: "Vattenfall" },
      "Nieuwe brieven van Vattenfall gaan dan weer naar Mistral (Frankrijk).",
    ],
  ])("names the letters (%#)", (target, sentence) => {
    expect(goingAgain(target, external as Full)).toBe(sentence);
  });

  it.each<[Status | undefined, string]>([
    [{ mode: "off" }, "weer naar de AI, zodra AI aan staat."],
    [local, "weer naar de AI op je eigen netwerk."],
    [{ ...external, paused: true }, "na de pauze weer naar Mistral (Frankrijk)."],
    [{ ...external, since: null }, "weer naar Mistral (Frankrijk), zodra er akkoord is."],
    [
      { ...external, since: null, paused: true },
      "weer naar Mistral (Frankrijk), na de pauze en na akkoord.",
    ],
    [{ ...local, cloud_model: true }, "weer naar de AI, zodra er een ander model is gekozen."],
    [
      { ...local, cloud_model: true, paused: true },
      "weer naar de AI, na de pauze en zodra er een ander model is gekozen.",
    ],
    [undefined, "weer naar de AI."],
  ])("says to whom and from when (%#)", (status, end) => {
    expect(goingAgain(health, status as Full | undefined)).toBe(
      `Nieuwe brieven over gezondheid gaan dan ${end}`,
    );
  });
});

describe("what adding a sender led to", () => {
  it.each<[string, string, string[], string[], string]>([
    ["a new one", " Vattenfall ", [], ["Vattenfall"], "Toegevoegd: Vattenfall."],
    // The server strips what nobody sees; that is no other spelling.
    ["a pasted one", "Vatten\u00adfall\u200b", [], ["Vattenfall"], "Toegevoegd: Vattenfall."],
    ["another spelling", "Ns", ["ns"], ["ns"], "Staat al op de lijst als ns."],
    // One dot, also after a name that ends in one.
    ["one that ends in a dot", "Nuon N.V.", [], ["Nuon N.V."], "Toegevoegd: Nuon N.V."],
    [
      "a known one with a dot",
      "nuon",
      ["Nuon B.V."],
      ["Nuon B.V."],
      "Staat al op de lijst als Nuon B.V.",
    ],
    // Also when this page did not know that yet.
    ["one added elsewhere", "Ns", [], ["ns"], "Staat al op de lijst als ns."],
    [
      "one with its legal form",
      "Vattenfall N.V.",
      ["Vattenfall"],
      ["ING", "Vattenfall"],
      "Staat al op de lijst als Vattenfall.",
    ],
    ["the same again", "ING", ["ING"], ["ING"], "Staat al op de lijst als ING."],
    ["one this page cannot match", "Iets KG", ["Iets"], ["Iets"], "Staat al op de lijst."],
  ])("%s", (_, typed, before, after, text) => {
    expect(senderAdded(typed, before, after)).toBe(text);
  });
});
