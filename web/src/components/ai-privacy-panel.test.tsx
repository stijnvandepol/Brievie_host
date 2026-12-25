/** "Privacy" on the AI page: the presets, the categories, Volledig's yes and the sample. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import {
  API,
  asRole,
  errorBody,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";

type Privacy = components["schemas"]["AiPrivacyOut"];
type Preview = components["schemas"]["AiRequestPreviewOut"];
type Body = Record<string, unknown>;

const path = `/w/${workspace.id}/ai`;
const base = `*${API}/workspaces/${workspace.id}`;
const ALL = ["names", "addresses", "contact", "numbers"];

/** The whole external notice, as an admin with consent in force gets it (shortened). */
const FULL_NOTICE =
  "Je kiest Volledig voor werkruimte Thuis. Lees dit eerst.\n" +
  "\n" +
  "Dit gaat er nooit naartoe:\n" +
  "- De foto's of scans van de pagina's.\n" +
  "\n" +
  "Let op:\n" +
  "- Je kunt AI altijd weer uitzetten. Wat al verstuurd is, haal je daarmee niet terug.\n";

/** The notice before any other choice that sends more (shortened). */
const MORE_NOTICE =
  "Je laat meer meesturen naar de AI-dienst voor werkruimte Thuis. Lees dit eerst.\n" +
  "Wat je nu kiest, geldt zodra je akkoord geeft.\n";

/** What each preset sends, as a member gets it (shortened). */
const PRESETS_NOTICE =
  "Wat er bij elke brief naar de AI-dienst gaat, hangt af van de privacy-instelling:\n" +
  "- Gemaskeerd (standaard): de tekst van de brief, met codes zoals [PERSOON_1].\n" +
  "- Volledig: de hele tekst van de brief.\n" +
  "Een BSN dat Brievie herkent, gaat nooit mee.\n";

const MASKED_TEXT =
  "Gemeente Voorbeeldstad\n[PERSOON_1]\n[ADRES_1]\n[POSTCODE_1] Voorbeeldstad\n" +
  "Klantnummer: [NUMMER_1]\nMaak € 312,40 over naar [IBAN_1]. Uw BSN [BSN] staat erop.\n" +
  "Bel [TEL_1]. Het staat [tussen haken].";

/** The sample as the server answers it for `preset`. */
function sampleFor(preset: string, categories: string[]): Preview {
  if (preset === "full") {
    return {
      mode: "external",
      preset,
      sends: true,
      kept: "",
      text: "Gemeente Voorbeeldstad\nJan de Vries\nUw BSN [BSN] staat erop.",
      persons: [{ alias: "P1", name: "Jan de Vries", also: ["J. de Vries"] }],
      labels: [{ alias: "L1", name: "Belasting" }],
      masked_counts: { bsn: 1 },
      found_counts: {},
    };
  }
  const strict = preset === "strict";
  return {
    mode: "external",
    preset,
    sends: true,
    kept: "",
    text: strict ? MASKED_TEXT.replace("Gemeente Voorbeeldstad", "[AFZENDER]") : MASKED_TEXT,
    persons: [{ alias: "P1", name: "[PERSOON_1]", also: [] }],
    labels: strict ? [] : [{ alias: "L1", name: "Belasting" }],
    masked_counts: {
      names: 2,
      ...(categories.includes("addresses") ? { addresses: 2 } : {}),
      ...(categories.includes("numbers") ? { numbers: 2 } : {}),
      bsn: 1,
    },
    found_counts: {},
  };
}

/**
 * A server with AI in `mode` and the privacy setting `initial`; it records the PUTs and
 * samples. `fullWaits`: Volledig is stored but not in force (no consent under notice 2 yet).
 */
function privacyServer(mode: string, initial: Partial<Privacy> = {}, fullWaits = false) {
  /** A server that refuses every choice without a yes, as the real one does when it sends more. */
  const asks = { always: false };
  const state = {
    current: {
      preset: "masked",
      categories: ALL,
      in_force: "masked",
      applies: mode === "external",
      categories_in_force: ALL,
      label_names: true,
      notice: FULL_NOTICE,
      more_notice: MORE_NOTICE,
      notice_outdated: false,
      notice_version: 3,
      ...initial,
    } as Privacy,
    puts: [] as Body[],
    samples: [] as Body[],
    asks,
  };
  server.use(
    ...loggedInHandlers(),
    http.get(`${base}/ai`, () => HttpResponse.json({ mode, has_api_key: mode === "external" })),
    http.get(`${base}/ai/suppliers`, () => HttpResponse.json([])),
    http.get(`${base}/ai/autopilot`, () =>
      HttpResponse.json({ allowed: true, auto_organise: false, auto_confirm: false, notice: "" }),
    ),
    http.get(`${base}/ai/privacy`, () => HttpResponse.json(state.current)),
    http.put(`${base}/ai/privacy`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.puts.push(body);
      const preset = String(body.preset);
      if ((preset === "full" || asks.always) && body.acknowledged !== true) {
        return HttpResponse.json(
          errorBody("ai_privacy_ack_required", "Lees eerst wat er bij Volledig naar de AI gaat."),
          { status: 409 },
        );
      }
      const waits = fullWaits && preset === "full";
      state.current = {
        ...state.current,
        preset,
        in_force: waits ? "masked" : preset,
        categories: body.categories as string[],
        categories_in_force: body.categories as string[],
        label_names: body.label_names === true,
        notice_outdated: waits,
      };
      return HttpResponse.json(state.current);
    }),
    http.post(`${base}/ai/privacy/sample`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.samples.push(body);
      return HttpResponse.json(sampleFor(String(body.preset), body.categories as string[]));
    }),
  );
  return state;
}

/** The first marked code `code` in the page (the sample's text comes first). */
async function sampleText(code: string) {
  const marks = await screen.findAllByText(code, { selector: "mark" });
  return marks[0] as HTMLElement;
}

describe("AI privacy presets", () => {
  it("offers the three presets, Gemaskeerd recommended, with a sample of what leaves", async () => {
    const state = privacyServer("external");
    renderApp(path);
    const masked = await screen.findByRole("radio", { name: /Gemaskeerd.*Aanbevolen/ });
    expect(masked).toBeChecked();
    // The card's title names the radio; its sentence describes it.
    expect(masked).toHaveAccessibleName("Gemaskeerd Aanbevolen");
    expect(masked).toHaveAccessibleDescription(/^De tekst gaat mee\. De namen van je personen/);
    expect(screen.getByRole("radio", { name: /^Streng/ })).not.toBeChecked();
    expect(screen.getByRole("radio", { name: /^Volledig/ })).not.toBeChecked();
    expect(screen.getByRole("button", { name: "Privacy opslaan" })).toBeDisabled();

    // The codes are marked per kind; brackets of the letter itself are no code.
    expect(await sampleText("[PERSOON_1]")).toHaveClass("ai-tag", "ai-tag-name");
    expect(await sampleText("[IBAN_1]")).toHaveClass("ai-tag-number");
    expect(await sampleText("[TEL_1]")).toHaveClass("ai-tag-contact");
    expect(await sampleText("[BSN]")).toHaveClass("ai-tag-bsn");
    expect(screen.queryByText("[tussen haken]", { selector: "mark" })).not.toBeInTheDocument();
    const legend = screen.getByRole("list", { name: "Wat de codes betekenen" });
    expect(within(legend).getByText("Naam van een persoon")).toBeVisible();
    expect(within(legend).getByText("Adres of postcode")).toBeVisible();
    expect(
      screen.getByText(
        "De laatste controle vond niets meer dat Brievie herkent en een code moest worden. Een naam die Brievie niet kent, kan blijven staan. Zo zou de brief naar de AI-dienst gaan.",
      ),
    ).toBeVisible();
    expect(
      screen.getByText("Vervangen door een code: namen 2, adressen 2, nummers 2, BSN 1."),
    ).toBeVisible();
    // The person and label lists as they go along.
    expect(screen.getByText("P1")).toBeVisible();
    expect(screen.getByText("Belasting")).toBeVisible();
    expect(state.samples[0]).toEqual({ preset: "masked", categories: ALL, label_names: true });
  });

  it("switches to Streng: a new sample, no label names, and one save", async () => {
    const state = privacyServer("external");
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /^Streng/ }));
    expect(await sampleText("[AFZENDER]")).toHaveClass("ai-tag-role");
    expect(screen.getByText("Bij Streng gaan de namen van labels niet mee.")).toBeVisible();
    expect(state.samples.at(-1)).toEqual({ preset: "strict", categories: ALL, label_names: false });
    expect(state.puts).toEqual([]);

    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    expect(await screen.findByText("Privacy-instelling opgeslagen.")).toBeVisible();
    expect(state.puts).toEqual([
      {
        preset: "strict",
        categories: ALL,
        label_names: false,
        acknowledged: false,
        consent_fingerprint: "",
      },
    ]);
    expect(screen.getByRole("button", { name: "Privacy opslaan" })).toBeDisabled();
  });

  it("keeps names and the BSN always on and sends the categories that are switched", async () => {
    const state = privacyServer("external");
    const user = userEvent.setup();
    renderApp(path);
    const names = await screen.findByRole("switch", { name: "Namen" });
    expect(names).toBeChecked();
    expect(names).toBeDisabled();
    expect(names).toHaveAccessibleDescription(/Wil je namen meesturen\? Kies dan Volledig\./);
    const bsn = screen.getByRole("switch", { name: "BSN" });
    expect(bsn).toBeChecked();
    expect(bsn).toBeDisabled();
    expect(bsn).toHaveAccessibleDescription(
      "Een BSN dat Brievie herkent, wordt altijd een code. Dat kun je niet uitzetten.",
    );

    await user.click(screen.getByRole("switch", { name: "Adressen en postcodes" }));
    expect(screen.getByRole("switch", { name: "Adressen en postcodes" })).not.toBeChecked();
    await waitFor(() =>
      expect(state.samples.at(-1)).toEqual({
        preset: "masked",
        categories: ["names", "contact", "numbers"],
        label_names: true,
      }),
    );
    expect(
      await screen.findByText("Vervangen door een code: namen 2, nummers 2, BSN 1."),
    ).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]).toEqual({
      preset: "masked",
      categories: ["names", "contact", "numbers"],
      label_names: true,
      acknowledged: false,
      consent_fingerprint: "",
    });
  });

  it("asks for the notice and an explicit yes before Volledig", async () => {
    const state = privacyServer("external");
    const user = userEvent.setup();
    renderApp(path);
    // A switch changed before Volledig is hidden under it, so it is not saved.
    await user.click(await screen.findByRole("switch", { name: "Adressen en postcodes" }));
    await user.click(screen.getByRole("radio", { name: /^Volledig/ }));
    // No categories under Volledig, a warning instead; the sample shows the names as they are.
    expect(screen.queryByRole("switch", { name: "Namen" })).not.toBeInTheDocument();
    expect(
      screen.getByText(
        "Bij Volledig leest de AI-dienst alles wat in de brief staat. Je geeft daar eerst apart akkoord voor.",
      ),
    ).toBeVisible();
    await waitFor(() => expect(state.samples.at(-1)).toMatchObject({ preset: "full" }));
    expect((await screen.findAllByText(/Jan de Vries/)).length).toBeGreaterThan(0);
    expect(screen.queryByText("[PERSOON_1]", { selector: "mark" })).not.toBeInTheDocument();
    // Under Volledig the last check looks for a BSN only: a warning, no "nothing found".
    expect(
      await screen.findByText(
        "Bij Volledig gaat de hele tekst naar de AI-dienst, met alle namen. Alleen een BSN dat Brievie herkent, is vervangen door een code.",
      ),
    ).toBeVisible();
    expect(screen.queryByText(/De laatste controle vond niets meer/)).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Volledig kiezen?" });
    expect(
      within(dialog).getByText("Je kiest Volledig voor werkruimte Thuis. Lees dit eerst."),
    ).toBeVisible();
    // The server's notice, readable: its headings and its lists.
    expect(
      within(dialog).getByRole("heading", { name: "Dit gaat er nooit naartoe" }),
    ).toBeVisible();
    expect(within(dialog).getByRole("heading", { name: "Let op" })).toBeVisible();
    expect(within(dialog).getByText("De foto's of scans van de pagina's.")).toBeVisible();
    expect(state.puts).toEqual([]);
    const choose = within(dialog).getByRole("button", { name: "Volledig kiezen" });
    expect(choose).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: /Ik heb dit gelezen/ }));
    await user.click(choose);

    expect(await screen.findByText("Privacy-instelling opgeslagen.")).toBeVisible();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([
      {
        preset: "full",
        categories: ALL,
        label_names: true,
        acknowledged: true,
        consent_fingerprint: "",
      },
    ]);
  });

  it("changes nothing when the administrator does not agree to Volledig", async () => {
    const state = privacyServer("external");
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /^Volledig/ }));
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([]);
    expect(screen.queryByText("Privacy-instelling opgeslagen.")).not.toBeInTheDocument();
    // Not chosen after all: the choice is back on what is stored.
    expect(screen.getByRole("radio", { name: /^Gemaskeerd/ })).toBeChecked();
  });

  it("keeps a stored Volledig's categories as they are when agreeing again", async () => {
    const state = privacyServer("external", {
      preset: "full",
      categories: ["addresses"],
      in_force: "masked",
      notice_outdated: true,
    });
    const user = userEvent.setup();
    renderApp(path);
    await user.click(
      await screen.findByRole("button", { name: "Nieuwe uitleg bij Volledig lezen" }),
    );
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("checkbox", { name: /Ik heb dit gelezen/ }));
    await user.click(within(dialog).getByRole("button", { name: "Akkoord" }));
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]).toEqual({
      preset: "full",
      categories: ["addresses"],
      label_names: true,
      acknowledged: true,
      consent_fingerprint: "",
    });
  });

  it("says Volledig waits for an agreement when the server stores it but it is not in force", async () => {
    const state = privacyServer("external", { notice: "Wat er bij elke brief meegaat." }, true);
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /^Volledig/ }));
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("checkbox", { name: /Ik heb dit gelezen/ }));
    await user.click(within(dialog).getByRole("button", { name: "Volledig kiezen" }));
    expect(
      await screen.findByText(
        /^Opgeslagen, maar Volledig geldt pas na akkoord voor de AI-dienst\./,
      ),
    ).toBeVisible();
    expect(screen.queryByText("Privacy-instelling opgeslagen.")).not.toBeInTheDocument();
    expect(state.puts).toHaveLength(1);
  });

  it("follows a change on the server while the form is untouched", async () => {
    const state = privacyServer("external");
    const { queryClient } = renderApp(path);
    expect(await screen.findByRole("radio", { name: /^Gemaskeerd/ })).toBeChecked();
    state.current = { ...state.current, preset: "strict", in_force: "strict" };
    await queryClient.invalidateQueries({
      queryKey: ["workspaces", workspace.id, "ai", "privacy"],
    });
    await waitFor(() => expect(screen.getByRole("radio", { name: /^Streng/ })).toBeChecked());
    expect(screen.getByRole("button", { name: "Privacy opslaan" })).toBeDisabled();
  });

  it("asks to agree again when Volledig was chosen under an older notice", async () => {
    const state = privacyServer("external", {
      preset: "full",
      in_force: "masked",
      notice_outdated: true,
    });
    const user = userEvent.setup();
    renderApp(path);
    expect(await screen.findByText(/de uitleg daarover is veranderd/)).toBeVisible();
    expect(screen.getByRole("radio", { name: /^Volledig/ })).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Nieuwe uitleg bij Volledig lezen" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Nieuwe uitleg bij Volledig" });
    await user.click(within(dialog).getByRole("checkbox", { name: /Ik heb dit gelezen/ }));
    await user.click(within(dialog).getByRole("button", { name: "Akkoord" }));
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]).toMatchObject({ preset: "full", acknowledged: true });
    await waitFor(() =>
      expect(screen.queryByText(/de uitleg daarover is veranderd/)).not.toBeInTheDocument(),
    );
  });

  it("shows the server's refusal and keeps the choice", async () => {
    privacyServer("external");
    server.use(
      http.put(`${base}/ai/privacy`, () =>
        HttpResponse.json(
          errorBody("ai_privacy_invalid", "Deze privacy-instelling bestaat niet."),
          {
            status: 422,
          },
        ),
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /^Streng/ }));
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Deze privacy-instelling bestaat niet.",
    );
    expect(screen.getByRole("radio", { name: /^Streng/ })).toBeChecked();
  });

  it("says when the last check would stop the sample, and what it still found", async () => {
    privacyServer("external");
    server.use(
      http.post(`${base}/ai/privacy/sample`, () =>
        HttpResponse.json({
          mode: "external",
          preset: "masked",
          sends: false,
          kept: "blocked_by_guard",
          text: "Beste Jan, uw nummer staat hieronder.",
          persons: [],
          labels: [],
          masked_counts: { names: 0, bsn: 0 },
          found_counts: { names: 1, bsn: 0 },
        } satisfies Preview),
      ),
    );
    renderApp(path);
    expect(
      await screen.findByText(/De laatste controle vond nog gegevens die niet weg mogen/),
    ).toBeVisible();
    expect(screen.getByText("Nog gevonden: namen 1.")).toBeVisible();
    expect(screen.getByRole("heading", { name: "De tekst zoals hij weg zou gaan" })).toBeVisible();
    expect(screen.getByText("Er gaan geen personen mee.")).toBeVisible();
  });

  it("shows why the sample could not be made", async () => {
    privacyServer("external");
    server.use(
      http.post(`${base}/ai/privacy/sample`, () =>
        HttpResponse.json(errorBody("throttled", "Even wachten en dan opnieuw proberen."), {
          status: 429,
        }),
      ),
    );
    renderApp(path);
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Even wachten en dan opnieuw proberen.",
    );
  });

  it("asks for the notice and a yes when the server says a choice sends more", async () => {
    const state = privacyServer("external");
    state.asks.always = true;
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Nummers" }));
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    // What goes along then, by name, and nothing else.
    expect(within(dialog).getByText("Nummers, zoals een IBAN")).toBeVisible();
    expect(within(dialog).queryByText("Adressen en postcodes")).not.toBeInTheDocument();
    expect(within(dialog).queryByText("Namen van labels")).not.toBeInTheDocument();
    expect(within(dialog).getByText(/^Je laat meer meesturen/)).toBeVisible();
    // The refusal is the question, no error.
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    const agree = within(dialog).getByRole("button", { name: "Akkoord" });
    expect(agree).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: /Ik heb dit gelezen/ }));
    await user.click(agree);

    expect(await screen.findByText("Privacy-instelling opgeslagen.")).toBeVisible();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts.at(-1)).toEqual({
      preset: "masked",
      categories: ["names", "addresses", "contact"],
      label_names: true,
      acknowledged: true,
      consent_fingerprint: "",
    });
  });

  it("names what is added against the setting of now, not of an old page", async () => {
    const state = privacyServer("external");
    state.asks.always = true;
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Namen van labels meesturen" }));
    // Meanwhile another admin chose Streng.
    state.current = { ...state.current, preset: "strict", in_force: "strict" };
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    expect(within(dialog).getByText(/^Bekende afzenders/)).toBeVisible();
  });

  it("asks for Volledig by its own dialog when another admin left Volledig", async () => {
    const state = privacyServer("external", { preset: "full", in_force: "full" });
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Namen van labels meesturen" }));
    state.current = { ...state.current, preset: "strict", in_force: "strict" };
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    expect(await screen.findByRole("alertdialog", { name: "Volledig kiezen?" })).toBeVisible();
  });

  it("asks about the label names only when Volledig is in force already", async () => {
    const state = privacyServer("external", {
      preset: "full",
      in_force: "full",
      label_names: false,
    });
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Namen van labels meesturen" }));
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    expect(within(dialog).getByText("Namen van labels")).toBeVisible();
    await user.click(within(dialog).getByRole("checkbox", { name: /Ik heb dit gelezen/ }));
    await user.click(within(dialog).getByRole("button", { name: "Akkoord" }));
    await waitFor(() => expect(state.current.label_names).toBe(true));
    expect(state.puts.at(-1)).toMatchObject({ preset: "full", acknowledged: true });
  });

  it("tells a member that the label names stay home", async () => {
    privacyServer("external", { label_names: false });
    server.use(asRole("member"));
    renderApp(path);
    expect(await screen.findByText(/^Een beheerder heeft uitgezet dat de namen/)).toBeVisible();
  });

  it("names the sender and the labels when going from Streng to Gemaskeerd", async () => {
    const state = privacyServer("external", { preset: "strict", in_force: "strict" });
    state.asks.always = true;
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("radio", { name: /^Gemaskeerd/ }));
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    expect(within(dialog).getByText(/^Bekende afzenders/)).toBeVisible();
    expect(within(dialog).getByText("Namen van labels")).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.current.preset).toBe("strict");
  });

  it("switches the label names off with one save, and has no such switch under Streng", async () => {
    const state = privacyServer("external");
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Namen van labels meesturen" }));
    await waitFor(() => expect(state.samples.at(-1)).toMatchObject({ label_names: false }));
    await user.click(screen.getByRole("button", { name: "Privacy opslaan" }));
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]).toMatchObject({ label_names: false, acknowledged: false });
    await user.click(screen.getByRole("radio", { name: /^Streng/ }));
    expect(
      screen.queryByRole("switch", { name: "Namen van labels meesturen" }),
    ).not.toBeInTheDocument();
  });

  it("says a switched-off kind is a code until the new notice is agreed to", async () => {
    const state = privacyServer("external", {
      categories: ["names", "addresses", "contact"],
      categories_in_force: ALL,
      notice_outdated: true,
    });
    state.asks.always = true;
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Nieuwe uitleg lezen" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    expect(within(dialog).getByText("Nummers, zoals een IBAN")).toBeVisible();
    await user.click(within(dialog).getByRole("checkbox", { name: /Ik heb dit gelezen/ }));
    await user.click(within(dialog).getByRole("button", { name: "Akkoord" }));
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]).toMatchObject({
      preset: "masked",
      categories: ["names", "addresses", "contact"],
      acknowledged: true,
      consent_fingerprint: "",
    });
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Nieuwe uitleg lezen" })).not.toBeInTheDocument(),
    );
  });

  it("says that health and money go along whatever is chosen", async () => {
    privacyServer("external");
    renderApp(path);
    expect(await screen.findByText(/^Bij elke keuze, ook bij Streng/)).toBeVisible();
  });

  it("explains that with AI on the own network nothing leaves", async () => {
    privacyServer("local", { applies: false });
    renderApp(path);
    expect(
      await screen.findByText(/Je AI draait op je eigen netwerk\. Er gaat niets naar internet/),
    ).toBeVisible();
    expect(
      screen.getByText(/geldt pas als je overstapt op een AI-dienst op internet/),
    ).toBeVisible();
    // The choice can still be made for later.
    expect(screen.getByRole("radio", { name: /^Gemaskeerd/ })).toBeChecked();
  });

  it("shows a member what applies and what each preset sends, with nothing to change", async () => {
    const state = privacyServer("external", { notice: PRESETS_NOTICE });
    server.use(asRole("member"));
    renderApp(path);
    expect(await screen.findByText("Privacy-instelling: Gemaskeerd.")).toBeVisible();
    expect(
      screen.getByText("Wordt een code: namen, adressen, contactgegevens, nummers, BSN."),
    ).toBeVisible();
    const presets = screen.getAllByRole("listitem");
    expect(presets.some((item) => item.textContent?.startsWith("Gemaskeerd (standaard): "))).toBe(
      true,
    );
    expect(screen.getByText("Gemaskeerd (standaard)", { selector: "strong" })).toBeVisible();
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: "Namen" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Privacy opslaan" })).not.toBeInTheDocument();
    expect(state.samples).toEqual([]);
  });
});
