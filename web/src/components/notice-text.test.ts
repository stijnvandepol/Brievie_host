import { describe, expect, it } from "vitest";
import { splitTags } from "./ai-outgoing";
import { noticeBlocks } from "./notice-text";

describe("the server's notice as blocks", () => {
  it("makes lists of bullets, headings of short lead lines and paragraphs of the rest", () => {
    const blocks = noticeBlocks(
      "Je zet AI aan. Lees dit eerst.\n" +
        "\n" +
        "Wat er bij elke brief naar de AI-dienst gaat, hangt af van de privacy-instelling:\n" +
        "- Gemaskeerd (standaard): de tekst. Namen worden een code.\n" +
        "- Volledig: de hele tekst.\n" +
        "Nu gekozen: Gemaskeerd.\n" +
        "\n" +
        "Let op:\n" +
        "- Privébrieven, en brieven of labels die op niet naar AI staan.\n",
    );
    expect(blocks.map((block) => block.kind)).toEqual([
      "paragraph",
      "paragraph",
      "list",
      "paragraph",
      "heading",
      "list",
    ]);
    const [, lead, presets, chosen, heading, list] = blocks;
    expect(lead).toMatchObject({ text: expect.stringMatching(/privacy-instelling:$/) });
    expect(presets).toMatchObject({
      items: [
        { term: "Gemaskeerd (standaard)", text: "de tekst. Namen worden een code." },
        { term: "Volledig", text: "de hele tekst." },
      ],
    });
    expect(chosen).toMatchObject({ text: "Nu gekozen: Gemaskeerd." });
    expect(heading).toMatchObject({ text: "Let op" });
    expect(list).toMatchObject({
      items: [{ term: "", text: "Privébrieven, en brieven of labels die op niet naar AI staan." }],
    });
  });

  it("keeps a bullet whole when what comes before a colon is a sentence", () => {
    const [list] = noticeBlocks("- De dienst bewaart het. Zie: de voorwaarden.");
    expect(list).toMatchObject({
      items: [{ term: "", text: "De dienst bewaart het. Zie: de voorwaarden." }],
    });
  });
});

describe("codes in the outgoing text", () => {
  it("marks only the masker's own codes, each in its group", () => {
    const parts = splitTags("Aan [PERSOON_1] en [ONTVANGER], [IBAN_12] [BSN] [Kopie] [persoon_1]");
    expect(parts.filter((part) => part.group !== null)).toEqual([
      { start: 4, text: "[PERSOON_1]", group: "name" },
      { start: 19, text: "[ONTVANGER]", group: "role" },
      { start: 32, text: "[IBAN_12]", group: "number" },
      { start: 42, text: "[BSN]", group: "bsn" },
    ]);
    expect(parts.map((part) => part.text).join("")).toBe(
      "Aan [PERSOON_1] en [ONTVANGER], [IBAN_12] [BSN] [Kopie] [persoon_1]",
    );
  });

  it("leaves a number with a leading zero alone", () => {
    expect(splitTags("[TEL_01]")).toEqual([{ start: 0, text: "[TEL_01]", group: null }]);
  });
});
