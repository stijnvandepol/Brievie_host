/** "2. Wat gaat mee?": the kinds that become a code, the made-up letter, and what a member
 * reads. The stand itself is `AiStand`; label names and persons are `AiTasksPanel`. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import {
  ALL,
  agree,
  aiBase,
  aiPageServer,
  aiPath,
  type Body,
  external,
  local,
  openBlock,
} from "../test-ai";
import {
  asRole,
  errorBody,
  gate,
  HttpResponse,
  http,
  renderApp,
  server,
  workspace,
} from "../test-utils";

type Preview = components["schemas"]["AiRequestPreviewOut"];
type Setup = Parameters<typeof aiPageServer>[0];

const TITLE = "2. Wat gaat mee?";
const MOVED = /^Iemand anders koos intussen een andere stand\./;
const FULL = "Brievie maakt niets tot een code, behalve een BSN dat Brievie herkent.";
const STRICT = { preset: "strict", in_force: "strict", label_names: false };
const NONE = { acknowledged: false, consent_fingerprint: "" };

const MASKED_TEXT =
  "Gemeente Voorbeeldstad\n[PERSOON_1]\n[ADRES_1]\n[POSTCODE_1] Voorbeeldstad\n" +
  "Klantnummer: [NUMMER_1]\nMaak € 312,40 over naar [IBAN_1]. Uw BSN [BSN] staat erop.\n" +
  "Bel [TEL_1]. Het staat [tussen haken].";

/** The made-up letter as the server answers it for `preset`. */
function sampleFor(preset: string, categories: string[] = ALL): Preview {
  const full = preset === "full";
  const strict = preset === "strict";
  const masked = strict ? MASKED_TEXT.replace("Gemeente Voorbeeldstad", "[AFZENDER]") : MASKED_TEXT;
  return {
    mode: "external",
    preset,
    sends: true,
    kept: "",
    text: full ? "Jan de Vries\nUw BSN [BSN] staat erop." : masked,
    persons: [{ alias: "P1", name: full ? "Jan de Vries" : "[PERSOON_1]", also: [] }],
    labels: strict ? [] : [{ alias: "L1", name: "Belasting" }],
    masked_counts: full
      ? { bsn: 1 }
      : {
          names: 2,
          ...(categories.includes("addresses") ? { addresses: 2 } : {}),
          ...(categories.includes("numbers") ? { numbers: 2 } : {}),
          bsn: 1,
        },
    found_counts: {},
  };
}

/** The page with the block open. A kind that goes along and did not before needs a yes. */
async function show(
  setup: Setup = {},
  role: "admin" | "member" = "admin",
  sample?: () => Response,
) {
  const state = aiPageServer(setup);
  state.asks = (body: Body) => {
    const after = body.categories;
    return (
      Array.isArray(after) &&
      (state.privacy.categories_in_force ?? ALL).some((kind) => !after.includes(kind))
    );
  };
  server.use(
    asRole(role),
    http.post(`${aiBase}/privacy/sample`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.samples.push(body);
      return (
        sample?.() ?? HttpResponse.json(sampleFor(String(body.preset), body.categories as string[]))
      );
    }),
  );
  const user = userEvent.setup();
  const app = renderApp(aiPath);
  const block = await openBlock(user, TITLE);
  const toggle = (name: string) => within(block).findByRole("switch", { name });
  return { state, user, block, toggle, ...app };
}

describe("the kinds that become a code", () => {
  it("has names and the BSN always on, as facts and not as switches", async () => {
    const { block, toggle } = await show();
    expect(await toggle("Adressen en postcodes")).toBeChecked();
    expect(await toggle("Telefoonnummers en e-mailadressen")).toBeChecked();
    expect(await toggle("Nummers")).toHaveAccessibleDescription(/^Zoals een IBAN/);
    expect(within(block).queryByRole("switch", { name: "Namen" })).not.toBeInTheDocument();
    expect(within(block).queryByRole("switch", { name: "BSN" })).not.toBeInTheDocument();
    expect(within(block).getAllByText("Altijd aan")).toHaveLength(2);
    expect(
      within(block).getByText(
        "Altijd aan bij Gemaskeerd en Streng. Wil je namen meesturen? Kies dan Volledig.",
      ),
    ).toBeVisible();
    expect(
      within(block).getByText(
        "Een BSN dat Brievie herkent, wordt altijd een code. Dat kun je niet uitzetten.",
      ),
    ).toBeVisible();
    expect(
      within(block).getByText(
        "Wat Brievie herkent aan namen, adressen, contactgegevens, nummers en BSN, wordt een code",
      ),
    ).toBeVisible();
  });

  it("asks before a kind goes along, and sends that kind only", async () => {
    const { state, user, toggle } = await show();
    const numbers = await toggle("Nummers");
    await user.click(numbers);
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    // What goes along then, by name, and nothing else.
    expect(within(dialog).getByText("Nummers, zoals een IBAN")).toBeVisible();
    expect(within(dialog).queryByText("Adressen en postcodes")).not.toBeInTheDocument();
    expect(within(dialog).queryByText("Namen van labels")).not.toBeInTheDocument();
    // The refusal is the question, no error.
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    expect(within(dialog).getByRole("button", { name: "Akkoord" })).toBeDisabled();
    await agree(user, "Akkoord");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    // Nobody touched the label names, so nothing is said about them.
    expect(state.puts.at(-1)).toEqual({
      to: "privacy",
      body: {
        preset: "masked",
        categories: ["names", "addresses", "contact"],
        acknowledged: true,
        consent_fingerprint: "f1",
      },
    });
    await waitFor(() => expect(numbers).not.toBeChecked());
    // The made-up letter follows.
    await waitFor(() =>
      expect(state.samples.at(-1)).toMatchObject({ categories: ["names", "addresses", "contact"] }),
    );
  });

  it("saves at once when a kind becomes a code again", async () => {
    const some = ["names", "addresses", "contact"];
    const { state, user, block, toggle } = await show({
      privacy: { categories: some, categories_in_force: some },
    });
    const numbers = await toggle("Nummers");
    expect(numbers).not.toBeChecked();
    await user.click(numbers);
    await waitFor(() =>
      expect(state.puts).toEqual([
        { to: "privacy", body: { preset: "masked", categories: ALL, ...NONE } },
      ]),
    );
    await waitFor(() => expect(numbers).toBeChecked());
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    // Without a question only the page's own letter can follow: its request and its text.
    await waitFor(() =>
      expect(state.samples.at(-1)).toEqual({
        preset: "masked",
        categories: ALL,
        label_names: true,
        persons: true,
      }),
    );
    expect(
      await within(block).findByText(
        "Vervangen door een code: namen 2, adressen 2, nummers 2, BSN 1.",
      ),
    ).toBeVisible();
  });

  it("saves a second kind after the first, built on what the first stored", async () => {
    const { state, user, block, toggle } = await show({
      privacy: { categories: ["names"], categories_in_force: ["names"] },
    });
    const { opened, open } = gate();
    server.use(
      http.put(
        `${aiBase}/privacy`,
        async () => {
          await opened;
        },
        { once: true },
      ),
    );
    await user.click(await toggle("Nummers"));
    await user.click(await toggle("Adressen en postcodes"));
    expect(within(block).getByText("Bezig met opslaan")).toHaveAttribute("role", "status");
    open();
    await waitFor(() =>
      expect(state.puts.map(({ body }) => body.categories)).toEqual([
        ["names", "numbers"],
        ["names", "addresses", "numbers"],
      ]),
    );
  });

  it("says that a choice waits when it is stored but not in force", async () => {
    const { state, user, block, toggle } = await show();
    server.use(
      http.put(`${aiBase}/privacy`, async ({ request }) => {
        const body = (await request.json()) as Body;
        state.privacy = {
          ...state.privacy,
          categories: body.categories as string[],
          notice_outdated: true,
        };
        return HttpResponse.json(state.privacy);
      }),
    );
    await user.click(await toggle("Nummers"));
    expect(
      await within(block).findByText(
        "Dit gaat pas mee na akkoord voor de nieuwe uitleg: Nummers, zoals een IBAN.",
      ),
    ).toBeVisible();
  });

  it("puts the switch back when the question is cancelled", async () => {
    const { state, user, toggle } = await show();
    const numbers = await toggle("Nummers");
    await user.click(numbers);
    await user.click(await screen.findByRole("button", { name: "Annuleren" }));
    await waitFor(() => expect(numbers).toBeChecked());
    await waitFor(() => expect(numbers).toHaveFocus());
    expect(state.privacy.categories).toEqual(ALL);
  });

  it("keeps the focus while it saves, and goes back with the reason when it is refused", async () => {
    const { user, block, toggle } = await show();
    const { opened, open } = gate();
    server.use(
      http.put(`${aiBase}/privacy`, async () => {
        await opened;
        return HttpResponse.json(
          errorBody("ai_privacy_invalid", "Deze privacy-instelling bestaat niet."),
          { status: 422 },
        );
      }),
    );
    const numbers = await toggle("Nummers");
    await user.click(numbers);
    expect(numbers).not.toBeChecked();
    expect(numbers).toHaveFocus();
    open();
    expect(await within(block).findByRole("alert")).toHaveTextContent(
      "Deze privacy-instelling bestaat niet.",
    );
    await waitFor(() => expect(numbers).toBeChecked());
    expect(numbers).toHaveFocus();
  });

  it("follows a change on the server", async () => {
    const { state, toggle, queryClient } = await show();
    const numbers = await toggle("Nummers");
    expect(numbers).toBeChecked();
    state.privacy = { ...state.privacy, categories: ["names", "addresses", "contact"] };
    await queryClient.invalidateQueries({ queryKey: ["workspaces", workspace.id, "ai"] });
    await waitFor(() => expect(numbers).not.toBeChecked());
  });

  it("changes only the kind that was switched, whatever else changed meanwhile", async () => {
    const { state, user, toggle } = await show();
    const numbers = await toggle("Nummers");
    // Another admin let the addresses go along, which this page does not show yet.
    const other = ["names", "contact", "numbers"];
    state.privacy = { ...state.privacy, categories: other, categories_in_force: other };
    await user.click(numbers);
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]?.body).toMatchObject({ categories: ["names", "contact"] });
  });

  it("saves nothing when another admin chose another stand, and says so", async () => {
    const { state, user, toggle, queryClient } = await show();
    const numbers = await toggle("Nummers");
    state.privacy = { ...state.privacy, preset: "strict", in_force: "strict" };
    await user.click(numbers);
    expect(await screen.findByText(MOVED)).toBeVisible();
    expect(state.puts).toEqual([]);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Streng" })).toBeChecked();
    await waitFor(() => expect(numbers).toBeChecked());

    // Another stand and back: the old message does not return.
    for (const [preset, name] of [
      ["masked", "Gemaskeerd Aanbevolen"],
      ["strict", "Streng"],
    ] as const) {
      state.privacy = { ...state.privacy, preset, in_force: preset };
      await queryClient.invalidateQueries({ queryKey: ["workspaces", workspace.id, "ai"] });
      await waitFor(() => expect(screen.getByRole("radio", { name })).toBeChecked());
      expect(screen.queryByText(MOVED)).not.toBeInTheDocument();
    }
  });

  it("does not put a late yes over the stand another admin just chose", async () => {
    const { state, user, toggle } = await show();
    await user.click(await toggle("Nummers"));
    await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    const late: Body[] = [];
    server.use(
      http.put(
        `${aiBase}/privacy`,
        async ({ request }) => {
          late.push((await request.json()) as Body);
          // Meanwhile another admin chose Volledig, so this yes is for an older notice.
          state.privacy = { ...state.privacy, preset: "full", in_force: "full" };
          return HttpResponse.json(errorBody("ai_consent_required", "Lees eerst wat er gaat."), {
            status: 409,
          });
        },
        { once: true },
      ),
    );
    // From here on the server would take Gemaskeerd without a yes.
    state.asks = () => false;
    await agree(user, "Akkoord");
    expect(await screen.findByText(MOVED)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    // The yes was for exactly what was asked, and nothing followed it.
    expect(late).toEqual([
      {
        preset: "masked",
        categories: ["names", "addresses", "contact"],
        acknowledged: true,
        consent_fingerprint: "f1",
      },
    ]);
    expect(state.puts).toHaveLength(1);
    expect(state.privacy.preset).toBe("full");
  });

  it("saves no yes at all once another admin chose Streng while the question was open", async () => {
    const { state, user, toggle } = await show();
    await user.click(await toggle("Adressen en postcodes"));
    await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    state.privacy = { ...state.privacy, preset: "strict", in_force: "strict", label_names: false };
    await agree(user, "Akkoord");
    expect(await screen.findByText(MOVED)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    // Only the first try, which asked the question.
    expect(state.puts.map(({ body }) => body.acknowledged)).toEqual([false]);
    expect(state.privacy).toMatchObject({ preset: "strict", categories: ALL });
  });

  it("asks again when another kind was switched while the question was open", async () => {
    const { state, user, toggle } = await show();
    await user.click(await toggle("Nummers"));
    await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    const other = ["names", "contact", "numbers"];
    state.privacy = { ...state.privacy, categories: other, categories_in_force: other };
    await agree(user, "Akkoord");
    expect(await screen.findByText(/^Er is intussen iets veranderd\./)).toBeVisible();
    expect(state.puts).toHaveLength(1);
    await agree(user, "Akkoord");
    await waitFor(() => expect(state.puts).toHaveLength(2));
    expect(state.puts[1]?.body).toMatchObject({
      categories: ["names", "contact"],
      acknowledged: true,
    });
  });

  it("does not promise under Streng that every sender becomes a code", async () => {
    const { block } = await show({ privacy: STRICT });
    expect(
      await within(block).findByText(
        "Dit hoort bij Streng. Een afzender die Brievie nog niet kent, kan leesbaar meegaan.",
      ),
    ).toBeVisible();
  });

  it("has no kinds to choose under Volledig, and does not say that everything goes", async () => {
    const { state, block } = await show({ privacy: { preset: "full", in_force: "full" } });
    expect(await within(block).findByText(FULL)).toBeVisible();
    expect(within(block).queryByRole("switch")).not.toBeInTheDocument();
    expect((await within(block).findAllByText(/Jan de Vries/)).length).toBeGreaterThan(0);
    expect(state.samples.at(-1)).toMatchObject({ preset: "full" });
    // Under Volledig the last check looks for a BSN only: a warning, no "nothing found".
    expect(
      within(block).getByText(
        "Bij Volledig gaat de tekst naar de AI-dienst met alle namen en gegevens die erin staan. Alleen een BSN dat Brievie herkent, is vervangen door een code.",
      ),
    ).toBeVisible();
    expect(within(block).queryByText(/De laatste controle vond niets meer/)).toBeNull();
    expect(within(block).queryByText(/hele tekst/i)).not.toBeInTheDocument();
  });
});

describe("what waits for the newer notice", () => {
  it("names the kinds, and shows the letter as it goes until then", async () => {
    const { state, block } = await show({
      privacy: { categories: ["names", "addresses", "contact"], notice_outdated: true },
    });
    expect(
      await within(block).findByText(
        "Dit gaat pas mee na akkoord voor de nieuwe uitleg: Nummers, zoals een IBAN.",
      ),
    ).toBeVisible();
    expect(await within(block).findByText(/tot er akkoord is voor de nieuwe uitleg/)).toBeVisible();
    await waitFor(() => expect(state.samples).toHaveLength(1));
    expect(state.samples[0]).toMatchObject({ preset: "masked", categories: ALL });
  });

  it("says what still becomes a code while Volledig waits", async () => {
    const { block } = await show({
      privacy: { preset: "full", in_force: "masked", notice_outdated: true },
    });
    expect(
      await within(block).findByText(
        "Volledig wacht op akkoord voor de nieuwe uitleg. Tot dan wordt wat Brievie herkent aan namen, adressen, contactgegevens, nummers en BSN een code.",
      ),
    ).toBeVisible();
    expect(within(block).queryByText(FULL)).not.toBeInTheDocument();
  });
});

describe("the made-up letter", () => {
  it("shows what leaves under the stored choices, asked once", async () => {
    const { state, block } = await show();
    const mark = async (code: string) =>
      (await within(block).findAllByText(code, { selector: "mark" }))[0];
    // The codes are marked per kind; brackets of the letter itself are no code.
    expect(await mark("[PERSOON_1]")).toHaveClass("ai-tag", "ai-tag-name");
    expect(await mark("[IBAN_1]")).toHaveClass("ai-tag-number");
    expect(await mark("[TEL_1]")).toHaveClass("ai-tag-contact");
    expect(await mark("[BSN]")).toHaveClass("ai-tag-bsn");
    expect(within(block).queryByText("[tussen haken]", { selector: "mark" })).toBeNull();
    const legend = within(block).getByRole("list", { name: "Wat de codes betekenen" });
    expect(within(legend).getByText("Naam van een persoon")).toBeVisible();
    expect(
      within(block).getByText("Vervangen door een code: namen 2, adressen 2, nummers 2, BSN 1."),
    ).toBeVisible();
    // The person and label lists as they go along.
    expect(within(block).getByText("P1")).toBeVisible();
    expect(within(block).getByText("Belasting")).toBeVisible();
    expect(state.samples).toEqual([
      { preset: "masked", categories: ALL, label_names: true, persons: true },
    ]);
  });

  it("follows the switches for label names and persons of the first block", async () => {
    const { state, block } = await show({
      privacy: STRICT,
      choices: { labels: false, persons: false },
    });
    expect((await within(block).findAllByText("[AFZENDER]", { selector: "mark" }))[0]).toHaveClass(
      "ai-tag-role",
    );
    expect(within(block).getByText("Er gaan geen labels mee.")).toBeVisible();
    expect(state.samples).toEqual([
      { preset: "strict", categories: ALL, label_names: false, persons: false },
    ]);
  });

  it("says when the last check would stop it, and what it still found", async () => {
    const { block } = await show({}, "admin", () =>
      HttpResponse.json({
        ...sampleFor("masked"),
        sends: false,
        kept: "blocked_by_guard",
        text: "Beste Jan, uw nummer staat hieronder.",
        persons: [],
        labels: [],
        masked_counts: { names: 0, bsn: 0 },
        found_counts: { names: 1, bsn: 0 },
      } satisfies Preview),
    );
    expect(
      await within(block).findByText(/De laatste controle vond nog gegevens die niet weg mogen/),
    ).toBeVisible();
    expect(within(block).getByText("Nog gevonden: namen 1.")).toBeVisible();
  });

  it("shows why it could not be made", async () => {
    const { block } = await show({}, "admin", () =>
      HttpResponse.json(errorBody("throttled", "Even wachten en dan opnieuw proberen."), {
        status: 429,
      }),
    );
    expect(await within(block).findByRole("alert")).toHaveTextContent(
      "Even wachten en dan opnieuw proberen.",
    );
  });
});

describe("while nothing goes to the internet", () => {
  it("says so with AI on the own network, and keeps the choice for later", async () => {
    const { state, block, toggle } = await show({
      status: local,
      privacy: { ...STRICT, label_names: true },
    });
    expect(
      await within(block).findByText(
        /^Je AI draait op je eigen netwerk\. Er gaat niets naar internet/,
      ),
    ).toBeVisible();
    expect(within(block).getByText("Er gaat niets naar internet")).toBeVisible();
    expect(await toggle("Nummers")).toBeEnabled();
    // Volledig cannot be chosen here, so nothing sends to it.
    expect(within(block).getByText("Altijd aan bij Gemaskeerd en Streng.")).toBeVisible();
    // Moving to a service switches the label names off under Streng.
    await waitFor(() => expect(state.samples).toHaveLength(1));
    expect(state.samples[0]).toMatchObject({ preset: "strict", label_names: false });
  });

  it("does not say during a pause that the own AI reads on", async () => {
    const { block } = await show({ status: { ...local, paused: true } });
    expect(
      await within(block).findByText(/Tijdens de pauze gaat er ook niets naar die AI\.$/),
    ).toBeVisible();
  });

  it.each([
    [
      { ...local, cloud_model: true },
      /^Er gaat niets naar de AI: het gekozen model draait op internet\./,
    ],
    [{ mode: "off" }, /^AI staat uit\. Wat hier staat, geldt pas met een AI-dienst op internet\.$/],
    [{ ...external, since: null }, /geldt pas na akkoord\.$/],
    [{ ...external, paused: true }, /geldt na de pauze\.$/],
  ])("says from when the choice counts (%#)", async (status, sentence) => {
    const { block } = await show({ status });
    expect(await within(block).findByText(sentence)).toBeVisible();
  });
});

describe("for a member", () => {
  it("says of each kind whether it becomes a code, and what each stand sends", async () => {
    const { state, block } = await show(
      {
        privacy: {
          categories: ["names", "addresses", "numbers"],
          categories_in_force: ["names", "addresses", "numbers"],
        },
      },
      "member",
    );
    await within(block).findByText("Namen");
    const lines = within(block)
      .getAllByRole("listitem")
      .map((line) => line.textContent);
    expect(lines.slice(0, 5)).toEqual([
      "NamenWordt een code als Brievie het herkent",
      "Adressen en postcodesWordt een code als Brievie het herkent",
      "Telefoonnummers en e-mailadressenGaat leesbaar mee",
      "NummersWordt een code als Brievie het herkentZoals een IBAN, klantnummer, polisnummer, kenteken, KvK- of btw-nummer.",
      "BSNAltijd een code als Brievie het herkent",
    ]);
    expect(within(block).getByText("De foto's of scans van de pagina's.")).toBeVisible();
    expect(within(block).queryByRole("switch")).not.toBeInTheDocument();
    expect(state.samples).toEqual([]);
  });

  it("says under Streng that an unknown sender can go along", async () => {
    const { block } = await show({ privacy: STRICT }, "member");
    expect(
      await within(block).findByText(
        "Een afzender die Brievie nog niet kent, kan leesbaar meegaan.",
      ),
    ).toBeVisible();
  });

  it.each([
    ["a pause", { ...external, paused: true }],
    ["no agreement", { ...external, since: null }],
    ["an AI service", external],
  ])("names the stand with %s", async (_, status) => {
    const { block } = await show({ status }, "member");
    expect(await within(block).findByText("Privacy-instelling: Gemaskeerd.")).toBeVisible();
  });

  it("does not list codes for the AI on the own network, which gets none", async () => {
    const { block } = await show({ status: local }, "member");
    expect(await within(block).findByText(/^De AI draait op het eigen netwerk\./)).toBeVisible();
    expect(within(block).queryByText(/^Wordt een code/)).not.toBeInTheDocument();
  });

  it("claims nothing when the setting cannot be read, and says what went wrong", async () => {
    aiPageServer();
    server.use(
      asRole("member"),
      http.get(`${aiBase}/privacy`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    const block = await openBlock(user, TITLE);
    expect(await within(block).findByText("Dit kan nu niet worden gelezen.")).toBeVisible();
    expect(await within(block).findByRole("alert")).toHaveTextContent("Er ging iets mis.");
    expect(within(block).queryByText(/^Wordt een code/)).not.toBeInTheDocument();
  });
});
