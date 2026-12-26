/** The top of "AI en privacy": the sentence, the pause, the stand and Uit. */
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  ALL,
  agree,
  aiBase,
  aiPageServer,
  aiPath,
  external,
  local,
  type Status,
  whereBlock,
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

type Setup = Parameters<typeof aiPageServer>[0];

const PAUSE_NOTE =
  "Zet je de AI op pauze? Dan leest Brievie nieuwe brieven zonder AI. Die brieven kan de AI ook later niet meer lezen. Een brief die op dat moment gelezen wordt, kan nog weggaan.";
const PAUSED_NOTE =
  "Brieven die nu binnenkomen, leest Brievie zonder AI. Die brieven kan de AI ook later niet meer lezen. Een brief die op dit moment gelezen wordt, kan nog weggaan.";
const PAUSED =
  "Gepauzeerd: er gaat niets naar de AI. Je dienst, akkoord en keuzes blijven bewaard.";
const PRESETS = ["Uit", "Streng", "Gemaskeerd Aanbevolen", "Volledig"];
const asleep: Status = { ...external, since: null };
const cloud: Status = { ...local, cloud_model: true };
const paused: Status = { ...external, paused: true };

const stand = () => screen.findByRole("region", { name: "Stand" });

describe("the stand of each workspace", () => {
  it.each<[string, Setup, string | RegExp, string | null, string[], boolean]>([
    [
      "off",
      { status: { mode: "off" } },
      "AI staat uit. Er gaat niets naar een AI.",
      null,
      [],
      true,
    ],
    ["external", {}, "Gemaskeerd, naar Mistral (Frankrijk).", "Pauze", PRESETS, false],
    [
      "external with something else than the standard",
      { choices: { differs: ["addresses_shown", "payment_off", "iets_nieuws"] } },
      "Gemaskeerd, aangepast, naar Mistral (Frankrijk).",
      "Pauze",
      PRESETS,
      false,
    ],
    [
      "external without consent",
      { status: asleep },
      "AI is ingesteld, maar niemand gaf akkoord.",
      "Pauze",
      PRESETS,
      true,
    ],
    [
      "external with an outdated notice",
      { privacy: { preset: "full", in_force: "masked", notice_outdated: true } },
      "Gemaskeerd, naar Mistral (Frankrijk).",
      "Pauze",
      PRESETS,
      false,
    ],
    [
      "the own network",
      { status: local },
      "AI op je eigen netwerk leest de tekst zonder codes, behalve een BSN.",
      "Pauze",
      ["Uit"],
      false,
    ],
    [
      "a stored cloud model",
      { status: cloud },
      /^Het gekozen AI-model draait op internet.*De beheerder kan bij Waar een ander model kiezen\.$/,
      null,
      ["Uit"],
      true,
    ],
    ["paused", { status: paused }, PAUSED, "Hervatten", PRESETS, false],
    // A pause wins, or nobody could end it.
    [
      "paused without consent",
      { status: { ...asleep, paused: true } },
      "Gepauzeerd: er gaat niets naar de AI. Je dienst en keuzes blijven bewaard.",
      "Hervatten",
      PRESETS,
      false,
    ],
  ])("%s", async (_, setup, sentence, button, radios, open) => {
    aiPageServer(setup);
    renderApp(aiPath);
    const top = await stand();
    expect(within(top).getByText(sentence)).toBeVisible();
    expect(within(top).queryAllByRole("radio")).toHaveLength(radios.length);
    for (const name of radios) expect(within(top).getByRole("radio", { name })).toBeEnabled();
    for (const name of ["Pauze", "Hervatten"]) {
      expect(within(top).queryAllByRole("button", { name })).toHaveLength(name === button ? 1 : 0);
    }
    expect((await whereBlock()).open).toBe(open);
  });

  it("tells where to begin while AI is off", async () => {
    aiPageServer({ status: { mode: "off" } });
    renderApp(aiPath);
    expect(await screen.findByText("Kies eerst bij Waar wie je brieven leest.")).toBeVisible();
  });

  it("says in words what differs from the standard, also a code it does not know", async () => {
    aiPageServer({ choices: { differs: ["addresses_shown", "payment_off", "iets_nieuws"] } });
    renderApp(aiPath);
    expect(
      await screen.findByText(
        "Anders dan standaard: adressen gaan mee, geen betaalgegevens, iets_nieuws.",
      ),
    ).toBeVisible();
  });

  it.each<[string, Setup, string]>([
    ["a pause", { status: paused }, "Na de pauze anders dan standaard: geen taken."],
    ["no agreement", { status: asleep }, "Na akkoord anders dan standaard: geen taken."],
    [
      "a pause and no agreement",
      { status: { ...asleep, paused: true } },
      "Na de pauze en na akkoord anders dan standaard: geen taken.",
    ],
  ])("says from when a difference counts with %s", async (_, setup, sentence) => {
    aiPageServer({ ...setup, choices: { differs: ["actions_off"] } });
    renderApp(aiPath);
    expect(await screen.findByText(sentence)).toBeVisible();
    expect(screen.queryByText(/^Anders dan standaard/)).not.toBeInTheDocument();
  });

  it("claims no standard when the choices cannot be read, and says what went wrong", async () => {
    aiPageServer();
    server.use(
      http.get(`${aiBase}/choices`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    renderApp(aiPath);
    const top = await stand();
    expect(within(top).getByText("Tekst van brieven gaat naar Mistral (Frankrijk).")).toBeVisible();
    expect(within(top).queryByText(/^Gemaskeerd, naar/)).not.toBeInTheDocument();
    // Another panel that mounts asks once more, and the error is gone for that moment.
    expect(await within(top).findByRole("alert")).toHaveTextContent("Er ging iets mis.");
  });

  it("stays while something that failed is asked again", async () => {
    aiPageServer();
    let fails = true;
    let release = () => {};
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    server.use(
      http.get(`${aiBase}/choices`, async () => {
        if (fails) {
          return HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 });
        }
        await gate;
        return HttpResponse.json({
          summary: true,
          actions: true,
          payment: true,
          labels: true,
          persons: true,
          paused: false,
          differs: [],
        });
      }),
    );
    const { queryClient } = renderApp(aiPath);
    const top = await stand();
    fails = false;
    const again = queryClient.invalidateQueries({ queryKey: ["workspaces", workspace.id, "ai"] });
    // The error goes when the new read starts; the stand is still the same element.
    await waitFor(() => expect(within(top).queryByRole("alert")).not.toBeInTheDocument());
    expect(screen.getByRole("region", { name: "Stand" })).toBe(top);
    release();
    await again;
    expect(await within(top).findByText("Gemaskeerd, naar Mistral (Frankrijk).")).toBeVisible();
  });

  it("shows no internet notice for the own network", async () => {
    aiPageServer({ status: local });
    renderApp(aiPath);
    await stand();
    expect(screen.queryByText(/leest de AI-dienst/)).not.toBeInTheDocument();
  });

  it.each<[Status, string]>([
    [external, "Bij Streng, Gemaskeerd en Volledig leest de AI-dienst waar een brief over gaat."],
    [
      paused,
      "Na de pauze leest de AI-dienst bij Streng, Gemaskeerd en Volledig waar een brief over gaat.",
    ],
    [
      asleep,
      "Na akkoord leest de AI-dienst bij Streng, Gemaskeerd en Volledig waar een brief over gaat.",
    ],
    [
      { ...asleep, paused: true },
      "Na de pauze en na akkoord leest de AI-dienst bij Streng, Gemaskeerd en Volledig waar een brief over gaat.",
    ],
  ])("says that health and money go along with every stand but Uit (%#)", async (status, start) => {
    aiPageServer({ status });
    renderApp(aiPath);
    expect(
      await screen.findByText(
        `${start} Gegevens over gezondheid, geld of schulden gaan dan mee, behalve bij brieven die je thuishoudt. Welke dat zijn, kies je bij "3. Welke brieven niet?".`,
      ),
    ).toBeVisible();
  });

  it("says what happens to new letters without an agreement, and the ways out", async () => {
    const state = aiPageServer({ status: asleep });
    const user = userEvent.setup();
    renderApp(aiPath);
    expect(
      await screen.findByText(
        "Geef akkoord bij Waar. Tot dan gaat er niets naar de AI-dienst en krijgt een nieuwe brief de status Verwerken mislukt. Nu nog geen akkoord geven? Kies dan Pauze of Uit: Brievie leest nieuwe brieven dan zonder AI.",
      ),
    ).toBeVisible();
    const pause = screen.getByRole("button", { name: "Pauze" });
    // Nothing is on its way to a service nobody agreed to.
    expect(pause).toHaveAccessibleDescription(
      "Zet je de AI op pauze? Dan leest Brievie nieuwe brieven zonder AI. Die brieven kan de AI ook later niet meer lezen.",
    );
    await user.click(pause);
    expect(
      await screen.findByText("Geef akkoord bij Waar. Tot dan gaat er niets naar de AI-dienst."),
    ).toBeVisible();
    expect(screen.queryByText(/Verwerken mislukt/)).not.toBeInTheDocument();
    expect(state.puts).toEqual([{ to: "pause", body: { paused: true } }]);
  });

  it("tells a member the same without what they cannot do", async () => {
    aiPageServer({ status: asleep });
    server.use(asRole("member"));
    renderApp(aiPath);
    expect(
      await screen.findByText(
        "Tot een beheerder akkoord geeft, gaat er niets naar de AI-dienst en krijgt een nieuwe brief de status Verwerken mislukt.",
      ),
    ).toBeVisible();
  });

  it.each<[string, Status, boolean, string | null]>([
    [
      "an admin",
      cloud,
      false,
      "Tot dan krijgt een nieuwe brief de status Verwerken mislukt. Nu nog geen ander model kiezen? Kies dan Uit: Brievie leest nieuwe brieven dan zonder AI.",
    ],
    ["a member", cloud, true, "Tot dan krijgt een nieuwe brief de status Verwerken mislukt."],
    // During a pause the letter is read without AI, whatever the model.
    ["an admin during a pause", { ...cloud, paused: true }, false, null],
  ])(
    "says what happens to new letters with a cloud model to %s",
    async (_, status, member, text) => {
      aiPageServer({ status });
      if (member) server.use(asRole("member"));
      renderApp(aiPath);
      const top = await stand();
      if (text === null)
        expect(within(top).queryByText(/Verwerken mislukt/)).not.toBeInTheDocument();
      else expect(within(top).getByText(text)).toBeVisible();
    },
  );

  it("describes each stand, Gemaskeerd recommended and chosen", async () => {
    aiPageServer();
    renderApp(aiPath);
    const masked = await screen.findByRole("radio", { name: "Gemaskeerd Aanbevolen" });
    expect(masked).toBeChecked();
    expect(masked).toHaveAccessibleDescription(
      "Namen, adressen en nummers die Brievie herkent, worden een code.",
    );
    expect(screen.getByRole("radio", { name: "Volledig" })).toHaveAccessibleDescription(
      "Namen en gegevens gaan gewoon mee. Alleen een BSN dat Brievie herkent, wordt een code.",
    );
    expect(screen.getByRole("radio", { name: "Streng" })).toHaveAccessibleDescription(
      "Ook afzenders die Brievie al kent en namen na een aanhef worden een code. Namen van labels gaan standaard niet mee. Dan stelt de AI geen labels voor.",
    );
  });

  it("gives a member the sentence and nothing to change", async () => {
    aiPageServer({ choices: { differs: ["persons_off"] } });
    server.use(asRole("member"));
    renderApp(aiPath);
    const top = await stand();
    expect(within(top).getByText("Gemaskeerd, aangepast, naar Mistral (Frankrijk).")).toBeVisible();
    expect(within(top).getByText(/^Anders dan standaard: de AI kiest geen persoon/)).toBeVisible();
    expect(screen.queryByRole("radio")).not.toBeInTheDocument();
    expect(within(top).queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Opslaan" })).not.toBeInTheDocument();
  });

  it("can still be paused and switched off when the privacy setting cannot be read", async () => {
    aiPageServer();
    server.use(
      http.get(`${aiBase}/privacy`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    renderApp(aiPath);
    const top = await stand();
    expect(within(top).getByText("Tekst van brieven gaat naar Mistral (Frankrijk).")).toBeVisible();
    expect(within(top).getByRole("button", { name: "Pauze" })).toBeEnabled();
    expect(within(top).getAllByRole("radio")).toHaveLength(1);
  });
});

describe("the pause", () => {
  it("starts at once, says what it does, and keeps the focus on the button", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    const button = await screen.findByRole("button", { name: "Pauze" });
    expect(button).toHaveAccessibleDescription(PAUSE_NOTE);
    await user.click(button);
    expect(await screen.findByText(PAUSED)).toBeVisible();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([{ to: "pause", body: { paused: true } }]);
    const resume = screen.getByRole("button", { name: "Hervatten" });
    expect(resume).toHaveFocus();
    expect(resume).toHaveAccessibleDescription(PAUSED_NOTE);
  });

  it("asks which service it is now before the question names it", async () => {
    const state = aiPageServer({ status: paused });
    const user = userEvent.setup();
    renderApp(aiPath);
    const button = await screen.findByRole("button", { name: "Hervatten" });
    // Meanwhile another administrator chose another service.
    state.status = { ...paused, supplier: "openai", host: "api.openai.com" };
    await user.click(button);
    const dialog = await screen.findByRole("alertdialog", { name: "AI hervatten?" });
    expect(
      within(dialog).getByText("Nieuwe brieven gaan weer naar OpenAI (Verenigde Staten)."),
    ).toBeVisible();
  });

  it.each([
    [paused, "Nieuwe brieven gaan weer naar Mistral (Frankrijk)."],
    [{ ...local, paused: true }, "Nieuwe brieven gaan weer naar de AI op je eigen netwerk."],
    [{ ...asleep, paused: true }, /^De pauze stopt, maar er gaat nog niets naar de AI\./],
  ])("asks before it ends (%#)", async (status, sentence) => {
    const state = aiPageServer({ status });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("button", { name: "Hervatten" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI hervatten?" });
    expect(within(dialog).getByText(sentence)).toBeVisible();
    expect(state.puts).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Hervatten" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts).toEqual([{ to: "pause", body: { paused: false } }]);
    expect(screen.queryByText(PAUSED)).not.toBeInTheDocument();
  });

  it.each<[string, Status, string]>([
    [
      "another service",
      { supplier: "openai", host: "api.openai.com" } as Status,
      "Nieuwe brieven gaan weer naar OpenAI (Verenigde Staten).",
    ],
    [
      // Another address at the same host shows only as a newer agreement.
      "a newer agreement",
      { since: "2026-12-01T09:00:00.000Z" } as Status,
      "Nieuwe brieven gaan weer naar Mistral (Frankrijk).",
    ],
  ])("does not go on to %s than the question named, but asks again", async (_, now, sentence) => {
    const state = aiPageServer({ status: paused });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("button", { name: "Hervatten" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI hervatten?" });
    state.status = { ...paused, ...now };
    const yes = within(dialog).getByRole("button", { name: "Hervatten" });
    await user.click(yes);

    const changed = await within(dialog).findByRole("alert");
    expect(changed).toHaveTextContent(
      "De AI is intussen anders ingesteld. Lees opnieuw wat er gebeurt als je hervat.",
    );
    await waitFor(() => expect(changed).toHaveFocus());
    expect(within(dialog).getByText(sentence)).toBeVisible();
    expect(state.puts).toEqual([]);
    await waitFor(() => expect(yes).not.toHaveAttribute("data-pending"));
    await user.click(yes);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts).toEqual([{ to: "pause", body: { paused: false } }]);
  });

  it("sends nothing when somebody else went on while the question was open", async () => {
    const state = aiPageServer({ status: paused });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("button", { name: "Hervatten" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI hervatten?" });
    state.status = external;
    await user.click(within(dialog).getByRole("button", { name: "Hervatten" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts).toEqual([]);
    expect(await screen.findByRole("button", { name: "Pauze" })).toBeVisible();
  });

  it("puts the focus on the stand when the AI was switched off meanwhile", async () => {
    const state = aiPageServer({ status: paused });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("button", { name: "Hervatten" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI hervatten?" });
    state.status = { mode: "off" };
    await user.click(within(dialog).getByRole("button", { name: "Hervatten" }));
    expect(await screen.findByText("AI staat uit. Er gaat niets naar een AI.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("region", { name: "Stand" })).toHaveFocus());
    expect(state.puts).toEqual([]);
  });

  it("does not go on when the question is cancelled while the status is read", async () => {
    const state = aiPageServer({ status: paused });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("button", { name: "Hervatten" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI hervatten?" });
    const { opened, open } = gate();
    let answered = 0;
    server.use(
      http.get(aiBase, async () => {
        await opened;
        answered += 1;
        return HttpResponse.json(state.status);
      }),
    );
    await user.click(within(dialog).getByRole("button", { name: "Hervatten" }));
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    open();
    await waitFor(() => expect(answered).toBeGreaterThan(0));
    // Long enough for a pause that would still end.
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(state.puts).toEqual([]);
    expect(screen.getByRole("button", { name: "Hervatten" })).toBeVisible();
  });

  it("goes on when Hervatten is cancelled, with the focus back on the button", async () => {
    const state = aiPageServer({ status: paused });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("button", { name: "Hervatten" }));
    await user.click(await screen.findByRole("button", { name: "Annuleren" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Hervatten" })).toHaveFocus());
    expect(state.puts).toEqual([]);
  });

  it("shows why it could not start", async () => {
    aiPageServer();
    server.use(
      http.put(`${aiBase}/pause`, () =>
        HttpResponse.json(errorBody("ai_pause_needs_ai", "Zet eerst AI aan."), { status: 409 }),
      ),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("button", { name: "Pauze" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Zet eerst AI aan.");
  });

  it("lets the stand be changed", async () => {
    const state = aiPageServer({ status: paused });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Streng" }));
    await waitFor(() => expect(state.privacy.preset).toBe("strict"));
    expect(screen.getByText(PAUSED)).toBeVisible();
  });
});

describe("Uit", () => {
  it("asks first, tells what is erased and that Pauze keeps it, and opens Waar", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Uit" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI uitzetten?" });
    expect(within(dialog).getByText(/^Brievie wist je sleutel en je akkoord\./)).toBeVisible();
    expect(within(dialog).getByText(/Kies dan Pauze\. Dan blijft alles bewaard\./)).toBeVisible();
    expect(state.puts).toEqual([]);

    await user.click(within(dialog).getByRole("button", { name: "AI uitzetten" }));
    expect(await screen.findByText("AI staat uit. Er gaat niets naar een AI.")).toBeVisible();
    expect(state.puts).toEqual([
      {
        to: "service",
        body: {
          mode: "off",
          supplier: "mistral",
          base_url: "",
          model: "",
          consent_address: null,
          consent_fingerprint: "",
        },
      },
    ]);
    // The radio that had the focus is gone, so the stand itself has it.
    await waitFor(() => expect(screen.getByRole("region", { name: "Stand" })).toHaveFocus());
    expect((await whereBlock()).open).toBe(true);
    expect(screen.getByRole("radio", { name: /Een AI-dienst op internet/ })).not.toBeChecked();
  });

  it("puts the choice and the focus back when it is cancelled", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Uit" }));
    await user.click(await screen.findByRole("button", { name: "Annuleren" }));
    expect(screen.getByRole("radio", { name: "Gemaskeerd Aanbevolen" })).toBeChecked();
    await waitFor(() => expect(screen.getByRole("radio", { name: "Uit" })).toHaveFocus());
    expect(state.puts).toEqual([]);
  });

  it("speaks of no agreement when nobody gave one", async () => {
    aiPageServer({ status: asleep });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Uit" }));
    const dialog = await screen.findByRole("alertdialog", { name: "AI uitzetten?" });
    expect(within(dialog).getByText(/^Brievie wist je sleutel\. Automatisch/)).toBeVisible();
    expect(within(dialog).queryByText(/je akkoord\. Automatisch/)).not.toBeInTheDocument();
  });

  it("speaks of the address, not of a key, on the own network", async () => {
    aiPageServer({ status: local });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Uit" }));
    expect(await screen.findByText(/^Brievie wist het adres en het model/)).toBeVisible();
  });
});

describe("the stand by keyboard", () => {
  it("moves the focus with the arrows, round and round, and chooses with Space only", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    const masked = await screen.findByRole("radio", { name: "Gemaskeerd Aanbevolen" });
    expect(
      screen.getByRole("radiogroup", { name: "Hoeveel van een brief gaat naar de AI-dienst?" }),
    ).toHaveAccessibleDescription("Met de pijltjes loop je langs de keuzes, met spatie kies je.");
    // The stored one: a click chooses nothing new and gives it the focus.
    await user.click(masked);
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("radio", { name: "Volledig" })).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("radio", { name: "Uit" })).toHaveFocus();
    await user.keyboard("{ArrowUp}");
    expect(screen.getByRole("radio", { name: "Volledig" })).toHaveFocus();
    await user.keyboard("{ArrowLeft}{ArrowLeft}");
    expect(screen.getByRole("radio", { name: "Streng" })).toHaveFocus();
    expect(masked).toBeChecked();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([]);

    await user.keyboard(" ");
    expect(await screen.findByText("Streng, naar Mistral (Frankrijk).")).toBeVisible();
    // The one save there is: walking past Volledig and Uit asked for nothing.
    expect(state.puts.map(({ body }) => body.preset)).toEqual(["strict"]);
  });

  it("does not ask to switch off by an arrow on the own network", async () => {
    aiPageServer({ status: local });
    const user = userEvent.setup();
    renderApp(aiPath);
    const off = await screen.findByRole("radio", { name: "Uit" });
    act(() => off.focus());
    await user.keyboard("{ArrowRight}{ArrowUp}");
    expect(off).toHaveFocus();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    await user.keyboard(" ");
    expect(await screen.findByRole("alertdialog", { name: "AI uitzetten?" })).toBeVisible();
  });
});

describe("another stand", () => {
  it("shows the service and autopilot of now after a refused yes that is cancelled", async () => {
    const state = aiPageServer();
    state.autopilot = { ...state.autopilot, auto_confirm: true };
    const user = userEvent.setup();
    renderApp(aiPath);
    expect(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" })).toBeChecked();
    await user.click(await screen.findByRole("radio", { name: "Volledig" }));
    await screen.findByRole("alertdialog", { name: "Volledig kiezen?" });
    // Another administrator moves to another service, which ends the autopilot.
    state.status = { ...external, supplier: "openai", host: "api.openai.com" };
    state.autopilot = { ...state.autopilot, auto_confirm: false };
    state.fingerprint = "f2";
    await agree(user, "Volledig kiezen");
    await screen.findByText(/^Er is intussen iets veranderd\./);
    await user.click(screen.getByRole("button", { name: "Annuleren" }));

    expect(await screen.findByText("Gemaskeerd, naar OpenAI (Verenigde Staten).")).toBeVisible();
    await waitFor(() =>
      expect(screen.getByRole("switch", { name: "Brieven zelf bevestigen" })).not.toBeChecked(),
    );
    expect(state.privacy.preset).toBe("masked");
  });

  it("asks everything again after a question that is only cancelled", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Volledig" }));
    await screen.findByRole("alertdialog", { name: "Volledig kiezen?" });
    state.status = { ...external, supplier: "openai", host: "api.openai.com" };
    await user.click(screen.getByRole("button", { name: "Annuleren" }));
    expect(await screen.findByText("Gemaskeerd, naar OpenAI (Verenigde Staten).")).toBeVisible();
  });

  it("says it when the yes replaced a stand that somebody else just chose", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Volledig" }));
    await screen.findByRole("alertdialog", { name: "Volledig kiezen?" });
    state.privacy = { ...state.privacy, preset: "strict", in_force: "strict" };
    await agree(user, "Volledig kiezen");
    expect(
      await screen.findByText(
        "Iemand anders koos intussen Streng. Jouw keuze Volledig is daarna opgeslagen.",
      ),
    ).toBeInTheDocument();
    expect(state.privacy.preset).toBe("full");
  });

  it.each<[string, Status, string]>([
    [
      "switched the AI off",
      { mode: "off" },
      "Iemand anders zette de AI intussen uit. Je keuze is niet opgeslagen.",
    ],
    [
      "moved to the own network",
      local,
      "Iemand anders koos intussen een andere AI. Deze keuze geldt daar niet en is niet opgeslagen.",
    ],
  ])("saves no yes when somebody else %s, says so and keeps the focus", async (_, now, text) => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Volledig" }));
    await screen.findByRole("alertdialog", { name: "Volledig kiezen?" });
    state.status = now;
    await agree(user, "Volledig kiezen");
    expect(await screen.findByText(text)).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await waitFor(() => expect(screen.getByRole("region", { name: "Stand" })).toHaveFocus());
    // Only the first try, which asked the question.
    expect(state.puts.map(({ body }) => body.acknowledged)).toEqual([false]);
    expect(state.privacy.preset).toBe("masked");
  });

  it("keeps the focus when the AI turns out to be off after a cancelled question", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Volledig" }));
    await screen.findByRole("alertdialog", { name: "Volledig kiezen?" });
    state.status = { mode: "off" };
    await user.click(screen.getByRole("button", { name: "Annuleren" }));
    expect(await screen.findByText("AI staat uit. Er gaat niets naar een AI.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("region", { name: "Stand" })).toHaveFocus());
  });

  it("sends the switches as they are stored now, not as an old page has them", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    const strict = await screen.findByRole("radio", { name: "Streng" });
    state.privacy = { ...state.privacy, categories: ["names", "contact"] };
    await user.click(strict);
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]?.body).toMatchObject({ categories: ["names", "contact"] });
  });

  it("saves Streng at once, keeps the switches and leaves the label names to the server", async () => {
    const state = aiPageServer({ privacy: { categories: ["names", "numbers"] } });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Streng" }));
    expect(await screen.findByText("Streng, naar Mistral (Frankrijk).")).toBeVisible();
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([
      {
        to: "privacy",
        body: {
          preset: "strict",
          categories: ["names", "numbers"],
          acknowledged: false,
          consent_fingerprint: "",
        },
      },
    ]);
    expect(screen.getByRole("radio", { name: "Streng" })).toBeChecked();
    expect(screen.getByRole("radio", { name: "Streng" })).toHaveFocus();
  });

  it("puts names back on when it leaves a Volledig stored without them", async () => {
    const state = aiPageServer({
      privacy: { preset: "full", in_force: "full", categories: ["addresses"] },
    });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Gemaskeerd Aanbevolen" }));
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]?.body).toMatchObject({ categories: ["names", "addresses"] });
  });

  it("shows the whole notice before Volledig is saved, and saves with its fingerprint", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Volledig" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Volledig kiezen?" });
    expect(
      within(dialog).getByRole("heading", { name: "Dit gaat er nooit naartoe" }),
    ).toBeVisible();
    expect(within(dialog).getByText("De foto's of scans van de pagina's.")).toBeVisible();
    expect(within(dialog).getByText("Namen van personen")).toBeVisible();
    expect(
      within(dialog).getByText("Volledig: alleen een BSN dat Brievie herkent, wordt een code."),
    ).toBeVisible();
    // The refusal is the question, no error; nothing is stored.
    expect(within(dialog).queryByRole("alert")).not.toBeInTheDocument();
    expect(state.privacy.preset).toBe("masked");
    // The notice is of exactly what is saved.
    expect(state.previews).toEqual([{ preset: "full", categories: ALL }]);
    await waitFor(() =>
      expect(state.samples).toContainEqual({
        preset: "full",
        categories: ALL,
        label_names: true,
        persons: true,
      }),
    );
    const choose = within(dialog).getByRole("button", { name: "Volledig kiezen" });
    expect(choose).toBeDisabled();
    await agree(user, "Volledig kiezen");

    expect(await screen.findByText("Volledig, naar Mistral (Frankrijk).")).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts.at(-1)).toEqual({
      to: "privacy",
      body: { preset: "full", categories: ALL, acknowledged: true, consent_fingerprint: "f1" },
    });
    await waitFor(() => expect(screen.getByRole("radio", { name: "Volledig" })).toHaveFocus());
  });

  it("puts the choice and the focus back when Volledig is cancelled", async () => {
    const state = aiPageServer();
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Volledig" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Gemaskeerd Aanbevolen" })).toBeChecked();
    await waitFor(() => expect(screen.getByRole("radio", { name: "Volledig" })).toHaveFocus());
    expect(state.privacy.preset).toBe("masked");
  });

  it("names the sender and the labels when going from Streng to Gemaskeerd", async () => {
    const state = aiPageServer({
      privacy: { preset: "strict", in_force: "strict", label_names: false },
      choices: { labels: false },
    });
    state.asks = (body) => body.preset === "masked";
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Gemaskeerd Aanbevolen" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    expect(within(dialog).getByText(/^Bekende afzenders/)).toBeVisible();
    expect(within(dialog).getByText("Namen van labels")).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    expect(state.privacy.preset).toBe("strict");
  });

  it("shows the server's refusal and puts the choice back", async () => {
    aiPageServer();
    server.use(
      http.put(`${aiBase}/privacy`, () =>
        HttpResponse.json(
          errorBody("ai_privacy_invalid", "Deze privacy-instelling bestaat niet."),
          { status: 422 },
        ),
      ),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("radio", { name: "Streng" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Deze privacy-instelling bestaat niet.",
    );
    expect(screen.getByRole("radio", { name: "Gemaskeerd Aanbevolen" })).toBeChecked();
  });

  it("follows a change on the server", async () => {
    const state = aiPageServer();
    const { queryClient } = renderApp(aiPath);
    expect(await screen.findByRole("radio", { name: "Gemaskeerd Aanbevolen" })).toBeChecked();
    state.privacy = { ...state.privacy, preset: "strict", in_force: "strict" };
    await queryClient.invalidateQueries({ queryKey: ["workspaces"] });
    await waitFor(() => expect(screen.getByRole("radio", { name: "Streng" })).toBeChecked());
  });
});

describe("a notice that changed", () => {
  it("asks to agree to Volledig again, with its categories as stored", async () => {
    const state = aiPageServer({
      privacy: {
        preset: "full",
        categories: ["addresses"],
        in_force: "masked",
        categories_in_force: ALL,
        notice_outdated: true,
      },
    });
    const user = userEvent.setup();
    renderApp(aiPath);
    expect(await screen.findByText(/^Volledig is gekozen, maar de uitleg/)).toBeVisible();
    expect(screen.getByRole("radio", { name: "Volledig" })).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Nieuwe uitleg lezen" }));
    await screen.findByRole("alertdialog", { name: "Nieuwe uitleg over wat er meegaat" });
    // The notice comes first: nothing was saved to get it.
    expect(state.puts).toEqual([]);
    await agree(user, "Akkoord");
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Nieuwe uitleg lezen" })).not.toBeInTheDocument(),
    );
    expect(state.puts).toEqual([
      {
        to: "privacy",
        body: {
          preset: "full",
          categories: ["addresses"],
          acknowledged: true,
          consent_fingerprint: "f1",
        },
      },
    ]);
    // The button is gone with its bar.
    await waitFor(() => expect(screen.getByRole("region", { name: "Stand" })).toHaveFocus());
  });

  it("lists everything that waits, labels under Streng too", async () => {
    const state = aiPageServer({
      privacy: {
        preset: "strict",
        in_force: "strict",
        categories: ["names", "addresses", "contact"],
        categories_in_force: ALL,
        label_names: true,
        notice_outdated: true,
      },
      choices: { labels: false },
    });
    state.asks = () => true;
    const user = userEvent.setup();
    renderApp(aiPath);
    const top = await stand();
    expect(within(top).getByText("Nummers, zoals een IBAN")).toBeVisible();
    expect(within(top).getByText("Namen van labels")).toBeVisible();
    await user.click(within(top).getByRole("button", { name: "Nieuwe uitleg lezen" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Nummers, zoals een IBAN")).toBeVisible();
    expect(within(dialog).getByText("Namen van labels")).toBeVisible();
    expect(within(dialog).queryByText("Adressen en postcodes")).not.toBeInTheDocument();
  });

  it("saves nothing when somebody else agreed meanwhile", async () => {
    const state = aiPageServer({
      privacy: { preset: "full", in_force: "masked", notice_outdated: true },
    });
    const user = userEvent.setup();
    renderApp(aiPath);
    const button = await screen.findByRole("button", { name: "Nieuwe uitleg lezen" });
    state.privacy = { ...state.privacy, in_force: "full", notice_outdated: false };
    await user.click(button);
    expect(await screen.findByText("Volledig, naar Mistral (Frankrijk).")).toBeVisible();
    expect(state.puts).toEqual([]);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    // The button is gone with its bar.
    await waitFor(() => expect(screen.getByRole("region", { name: "Stand" })).toHaveFocus());
  });

  it("gives the focus back to the button when the new notice is cancelled", async () => {
    const state = aiPageServer({
      privacy: { preset: "full", in_force: "masked", notice_outdated: true },
    });
    const user = userEvent.setup();
    renderApp(aiPath);
    const button = await screen.findByRole("button", { name: "Nieuwe uitleg lezen" });
    await user.click(button);
    await screen.findByRole("alertdialog", { name: "Nieuwe uitleg over wat er meegaat" });
    // jsdom leaves the focus on a button that becomes disabled and a browser does not, so the
    // focus alone cannot prove that the button is only pending: this does.
    expect(button).not.toHaveAttribute("disabled");
    await user.click(screen.getByRole("button", { name: "Annuleren" }));
    await waitFor(() => expect(button).toHaveFocus());
    expect(state.puts).toEqual([]);
  });

  it("does not put an older choice back when the yes came too late", async () => {
    const state = aiPageServer({
      privacy: { preset: "full", in_force: "masked", notice_outdated: true },
    });
    const user = userEvent.setup();
    renderApp(aiPath);
    await user.click(await screen.findByRole("button", { name: "Nieuwe uitleg lezen" }));
    await screen.findByRole("alertdialog", { name: "Nieuwe uitleg over wat er meegaat" });
    // Meanwhile another administrator chose Streng.
    state.privacy = {
      ...state.privacy,
      preset: "strict",
      in_force: "strict",
      notice_outdated: false,
    };
    state.fingerprint = "f2";
    await agree(user, "Akkoord");
    expect(await screen.findByText("Streng, naar Mistral (Frankrijk).")).toBeVisible();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    // The yes was for a choice that is gone, so it is not even sent.
    expect(state.puts).toEqual([]);
    expect(state.privacy.preset).toBe("strict");
    await waitFor(() => expect(screen.getByRole("region", { name: "Stand" })).toHaveFocus());
  });

  it.each([
    [
      { preset: "full", in_force: "masked", notice_outdated: true },
      "Volledig is gekozen, maar de uitleg daarover is veranderd. Na de pauze gaat elke brief Gemaskeerd naar de AI-dienst, tot een beheerder de nieuwe uitleg leest en akkoord geeft.",
    ],
    [
      { categories: ["names"], notice_outdated: true },
      "De uitleg over een deel van je keuze is veranderd. Na de pauze gaat dat deel niet mee, tot een beheerder de nieuwe uitleg leest en akkoord geeft.",
    ],
  ])("says during a pause what goes out after it (%#)", async (privacy, sentence) => {
    aiPageServer({ status: paused, privacy });
    renderApp(aiPath);
    expect(await screen.findByText(sentence)).toBeVisible();
    expect(screen.getByRole("button", { name: "Nieuwe uitleg lezen" })).toBeEnabled();
  });
});
