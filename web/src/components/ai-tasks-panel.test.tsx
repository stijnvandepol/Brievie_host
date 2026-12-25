/** "1. Wat doet de AI?": the five switches, what they need, and what a member reads. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  agree,
  aiBase,
  aiPageServer,
  aiPath,
  type Body,
  external,
  local,
  openBlock,
  type Status,
} from "../test-ai";
import { asRole, errorBody, gate, HttpResponse, http, renderApp, server } from "../test-utils";

type Setup = Parameters<typeof aiPageServer>[0];

const TITLE = "1. Wat doet de AI?";
const HINTS = {
  Samenvatting: "Uit? De AI maakt geen samenvatting. Er gaat evenveel tekst mee.",
  "Taken en termijnen":
    "Uit? Dan maakt de AI geen taken en bevestigt Brievie geen brieven zelf. Er gaat evenveel tekst mee.",
  Betaalgegevens:
    "Uit? Dan komt er geen betaalblok. Een samenvatting of taak kan een bedrag nog noemen. Brievie bevestigt dan geen brieven zelf. Er gaat evenveel tekst mee.",
  "Labels voorstellen": "Uit? Dan gaan de namen van je labels niet mee. Je regels blijven werken.",
  "Personen herkennen":
    "Uit? Dan gaat er geen personenlijst mee. Brievie herkent bekende namen zelf. Brievie bevestigt dan geen brieven zelf.",
};

/** As the server: label names and persons that go on send more. */
const sendsMore = (body: Body) =>
  body.labels === true || body.label_names === true || body.persons === true;

async function show(setup: Setup = {}) {
  const state = aiPageServer(setup);
  const user = userEvent.setup();
  const app = renderApp(aiPath);
  const block = await openBlock(user, TITLE);
  const toggle = (name: string) => within(block).findByRole("switch", { name });
  await within(block).findByText("Afzender, soort en datum");
  return { state, user, block, toggle, ...app };
}

describe("the five switches", () => {
  it("stand on with a hint that says what changes, and the reading itself has none", async () => {
    const { block, toggle } = await show();
    for (const [name, hint] of Object.entries(HINTS)) {
      const control = await toggle(name);
      expect(control).toBeChecked();
      expect(control).toBeEnabled();
      expect(control.getAttribute("aria-describedby")).toBeTruthy();
      expect(control).toHaveAccessibleDescription(expect.stringContaining(hint));
    }
    expect(within(block).getByText("Hoort bij het lezen")).toBeVisible();
    expect(
      within(block).queryByRole("switch", { name: /Afzender, soort en datum/ }),
    ).not.toBeInTheDocument();
    expect(
      await within(block).findByText(
        "Samenvatting, taken en termijnen, betaalgegevens, labels, personen herkennen",
      ),
    ).toBeVisible();
  });

  it.each([
    ["Samenvatting", "summary"],
    ["Taken en termijnen", "actions"],
    ["Betaalgegevens", "payment"],
  ] as const)("saves %s at once, off and on, and sends only that", async (name, task) => {
    const { state, user, toggle } = await show();
    state.asks = sendsMore;
    const control = await toggle(name);
    for (const on of [false, true]) {
      // A click while the last save is still busy does nothing, so it is given again.
      await waitFor(async () => {
        if (state.choices[task] !== on) await user.click(control);
        expect(state.choices[task]).toBe(on);
      });
      await waitFor(() => (on ? expect(control).toBeChecked() : expect(control).not.toBeChecked()));
    }
    const none = { acknowledged: false, consent_fingerprint: "" };
    await waitFor(() =>
      expect(state.puts).toEqual([
        { to: "choices", body: { [task]: false, ...none } },
        { to: "choices", body: { [task]: true, ...none } },
      ]),
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it.each([
    ["Labels voorstellen", { labels: true }, { label_names: true }, "Namen van labels"],
    [
      "Personen herkennen",
      { persons: true },
      { persons: true },
      "De lijst van personen die Brievie in de brief herkent, als code",
    ],
  ])("asks before %s goes on", async (name, sent, previewed, added) => {
    const { state, user, toggle } = await show({
      choices: { labels: false, persons: false },
      privacy: { label_names: false },
    });
    state.asks = sendsMore;
    const control = await toggle(name);
    expect(control).not.toBeChecked();
    await user.click(control);
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    expect(within(dialog).getByText(added)).toBeVisible();
    expect(state.previews).toEqual([{ preset: "", ...previewed }]);
    await agree(user, "Akkoord");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts.at(-1)).toEqual({
      to: "choices",
      body: { ...sent, acknowledged: true, consent_fingerprint: "f1" },
    });
    await waitFor(() => expect(control).toBeChecked());
  });

  it.each([
    ["Labels voorstellen", "labels"],
    ["Personen herkennen", "persons"],
  ] as const)("switches %s off without a question, and sends only that", async (name, task) => {
    const { state, user, toggle } = await show();
    state.asks = sendsMore;
    const control = await toggle(name);
    await user.click(control);
    await waitFor(() => expect(state.choices[task]).toBe(false));
    await waitFor(() => expect(control).not.toBeChecked());
    expect(state.puts).toEqual([
      {
        to: "choices",
        body: { [task]: false, acknowledged: false, consent_fingerprint: "" },
      },
    ]);
    expect(state.previews).toEqual([]);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it.each(["strict", "full"])("asks about the label names only, under %s", async (preset) => {
    const { state, user, toggle } = await show({
      privacy: { preset, in_force: preset, label_names: false },
      choices: { labels: false },
    });
    state.asks = sendsMore;
    const control = await toggle("Labels voorstellen");
    await user.click(control);
    const dialog = await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    expect(within(dialog).getByText("Namen van labels")).toBeVisible();
    expect(within(dialog).queryByText("Namen van personen")).not.toBeInTheDocument();
    await agree(user, "Akkoord");
    await waitFor(() => expect(state.privacy.label_names).toBe(true));
    expect(state.puts.at(-1)).toEqual({
      to: "choices",
      body: { labels: true, acknowledged: true, consent_fingerprint: "f1" },
    });
    expect(state.privacy.preset).toBe(preset);
    await waitFor(() => expect(control).toBeChecked());
  });

  it.each(["Labels voorstellen", "Personen herkennen"])(
    "saves no late yes to %s under a stand that somebody else chose meanwhile",
    async (name) => {
      const { state, user, block, toggle } = await show({
        choices: { labels: false, persons: false },
        privacy: { label_names: false },
      });
      state.asks = sendsMore;
      const control = await toggle(name);
      await user.click(control);
      await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
      state.privacy = { ...state.privacy, preset: "strict", in_force: "strict" };
      await agree(user, "Akkoord");
      expect(
        await within(block).findByText(/^Iemand anders koos intussen een andere stand\. Er is/),
      ).toBeInTheDocument();
      await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
      // Only the first try, which asked the question.
      expect(state.puts.map(({ body }) => body.acknowledged)).toEqual([false]);
      expect(state.privacy.preset).toBe("strict");
      await waitFor(() => expect(control).not.toBeChecked());
    },
  );

  it("saves a second switch after the first, and says that it is saving", async () => {
    const { state, user, block, toggle } = await show();
    const { opened, open } = gate();
    // Holds the first save only; then the usual handler answers.
    server.use(
      http.put(
        `${aiBase}/choices`,
        async () => {
          await opened;
        },
        { once: true },
      ),
    );
    const summary = await toggle("Samenvatting");
    const labels = await toggle("Labels voorstellen");
    await user.click(summary);
    await user.click(labels);
    // Both show as pressed, and nothing is lost without a word.
    expect(summary).not.toBeChecked();
    expect(labels).not.toBeChecked();
    expect(within(block).getByText("Bezig met opslaan")).toHaveAttribute("role", "status");
    expect(state.puts).toEqual([]);
    open();
    const none = { acknowledged: false, consent_fingerprint: "" };
    await waitFor(() =>
      expect(state.puts).toEqual([
        { to: "choices", body: { summary: false, ...none } },
        { to: "choices", body: { labels: false, ...none } },
      ]),
    );
    await waitFor(() =>
      expect(within(block).queryByText("Bezig met opslaan")).not.toBeInTheDocument(),
    );
    expect(summary).not.toBeChecked();
    expect(labels).not.toBeChecked();
    expect(within(block).queryByText(/^Niet opgeslagen/)).not.toBeInTheDocument();
  });

  it("drops the second switch and says so when the first is refused", async () => {
    const { state, user, block, toggle } = await show();
    const { opened, open } = gate();
    server.use(
      http.put(
        `${aiBase}/choices`,
        async () => {
          await opened;
          return HttpResponse.json(errorBody("throttled", "Even wachten."), { status: 429 });
        },
        { once: true },
      ),
    );
    const labels = await toggle("Labels voorstellen");
    await user.click(await toggle("Samenvatting"));
    await user.click(labels);
    open();
    expect(
      await within(block).findByText("Niet opgeslagen: Labels voorstellen. Kies dit opnieuw."),
    ).toBeVisible();
    expect(within(block).getByRole("alert")).toHaveTextContent("Even wachten.");
    await waitFor(() => expect(labels).toBeChecked());
    expect(state.puts).toEqual([]);
  });

  it("drops the second switch and says so when the first opens a question", async () => {
    const { state, user, block, toggle } = await show({ choices: { persons: false } });
    state.asks = sendsMore;
    const { opened, open } = gate();
    server.use(
      http.put(
        `${aiBase}/choices`,
        async () => {
          await opened;
        },
        { once: true },
      ),
    );
    const summary = await toggle("Samenvatting");
    await user.click(await toggle("Personen herkennen"));
    await user.click(summary);
    open();
    await screen.findByRole("alertdialog", { name: "Meer laten meesturen?" });
    await user.click(screen.getByRole("button", { name: "Annuleren" }));
    expect(
      await within(block).findByText("Niet opgeslagen: Samenvatting. Kies dit opnieuw."),
    ).toBeVisible();
    await waitFor(() => expect(summary).toBeChecked());
    expect(state.puts).toHaveLength(1);
  });

  it("shows a good save also when reading again fails", async () => {
    const { user, block, toggle } = await show();
    const control = await toggle("Samenvatting");
    server.use(
      http.get(`${aiBase}/choices`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    await user.click(control);
    expect(await within(block).findByRole("alert")).toHaveTextContent("Er ging iets mis.");
    await waitFor(() =>
      expect(within(block).queryByText("Bezig met opslaan")).not.toBeInTheDocument(),
    );
    expect(control).not.toBeChecked();
    // The summary says the same as the switch.
    expect(
      await within(block).findByText(
        "Taken en termijnen, betaalgegevens, labels, personen herkennen",
      ),
    ).toBeVisible();
  });

  it("puts the switch and the focus back when the question is cancelled", async () => {
    const { state, user, toggle } = await show({ choices: { persons: false } });
    state.asks = sendsMore;
    const control = await toggle("Personen herkennen");
    await user.click(control);
    await user.click(await screen.findByRole("button", { name: "Annuleren" }));
    await waitFor(() => expect(control).not.toBeChecked());
    await waitFor(() => expect(control).toHaveFocus());
    expect(state.choices.persons).toBe(false);
  });

  it("keeps the focus while it saves, and goes back with the reason when that fails", async () => {
    const { user, block, toggle } = await show();
    const { opened, open } = gate();
    server.use(
      http.put(`${aiBase}/choices`, async () => {
        await opened;
        return HttpResponse.json(errorBody("throttled", "Even wachten."), { status: 429 });
      }),
    );
    const control = await toggle("Samenvatting");
    await user.click(control);
    expect(control).not.toBeChecked();
    expect(control).toBeEnabled();
    expect(control).toHaveFocus();
    open();
    expect(await within(block).findByRole("alert")).toHaveTextContent("Even wachten.");
    await waitFor(() => expect(control).toBeChecked());
    expect(control).toHaveFocus();
  });

  it("can switch off label names that still wait for the newer notice", async () => {
    const { state, user, block, toggle } = await show({
      privacy: {
        preset: "strict",
        in_force: "strict",
        label_names: true,
        notice_outdated: true,
      },
      choices: { labels: false },
    });
    const control = await toggle("Labels voorstellen");
    await waitFor(() => expect(control).toBeChecked());
    expect(within(block).getByText(/^Labels voorstellen wacht op akkoord/)).toBeVisible();
    // The summary names what is in force.
    expect(
      await within(block).findByText(
        "Samenvatting, taken en termijnen, betaalgegevens, personen herkennen",
      ),
    ).toBeVisible();
    await user.click(control);
    await waitFor(() => expect(state.privacy.label_names).toBe(false));
    await waitFor(() =>
      expect(within(block).queryByText(/^Labels voorstellen wacht/)).not.toBeInTheDocument(),
    );
  });
});

describe("what a hint says of what goes along", () => {
  it.each<[string, Setup, RegExp, RegExp]>([
    [
      "Gemaskeerd",
      {},
      /met codes in plaats van namen\.$/,
      /een gegeven dat in die brief een code is\? Dan gaat dat label ook niet mee\.$/,
    ],
    [
      "Streng",
      { privacy: { preset: "strict", in_force: "strict" } },
      /met codes in plaats van namen\.$/,
      /Bij Streng staat dit standaard uit\.$/,
    ],
    [
      "Volledig",
      { privacy: { preset: "full", in_force: "full" } },
      /met elke schrijfwijze die is opgeslagen\. Ook die van naamgenoten gaan mee\.$/,
      /Labels op Nooit naar AI gaan niet mee\.$/,
    ],
    [
      "the own network",
      { status: local },
      /krijgt de AI op je eigen netwerk de namen van de personen in deze werkruimte\.$/,
      /Labels op Nooit naar AI gaan niet mee\.$/,
    ],
    [
      "AI off",
      { status: { mode: "off" } },
      /bevestigt dan geen brieven zelf\.$/,
      /Labels op Nooit naar AI gaan niet mee\.$/,
    ],
  ])("is true for %s", async (_, setup, persons, labels) => {
    const { toggle } = await show(setup);
    const control = await toggle("Personen herkennen");
    await waitFor(() => expect(control).toHaveAccessibleDescription(persons));
    expect(await toggle("Labels voorstellen")).toHaveAccessibleDescription(labels);
  });

  it.each<[Status, string]>([
    [{ mode: "off" }, "AI staat uit. Wat hier staat, geldt pas als AI aan staat."],
    [
      { ...external, since: null },
      "Er is nog geen akkoord voor de AI-dienst. Wat hier staat, geldt pas na akkoord.",
    ],
    [{ ...external, paused: true }, "De AI staat op pauze. Wat hier staat, geldt na de pauze."],
  ])("says from when a choice counts while nothing goes out (%#)", async (status, sentence) => {
    const { block } = await show({ status });
    expect(within(block).getByText(sentence)).toBeVisible();
  });
});

describe("confirming letters by itself", () => {
  it("is off and cannot go on right after a task it needs goes off, with the reason", async () => {
    const state = aiPageServer();
    state.autopilot = { ...state.autopilot, auto_confirm: true };
    const user = userEvent.setup();
    renderApp(aiPath);
    const confirm = await screen.findByRole("switch", { name: "Brieven zelf bevestigen" });
    expect(confirm).toBeChecked();
    const payment = await screen.findByRole("switch", { name: "Betaalgegevens" });
    await user.click(payment);
    await waitFor(() => expect(confirm).toBeDisabled());
    expect(confirm).not.toBeChecked();
    expect(confirm).toHaveAccessibleDescription(
      /^Dit kan pas als dit ook aan staat: betaalgegevens\./,
    );
    expect(payment).toHaveFocus();
    await waitFor(() => expect(payment).not.toBeChecked());

    // The task comes back; confirming does not start again by itself.
    await waitFor(async () => {
      if (!state.choices.payment) await user.click(payment);
      expect(state.choices.payment).toBe(true);
    });
    await waitFor(() => expect(confirm).toBeEnabled());
    expect(confirm).not.toBeChecked();
    expect(state.puts.filter(({ to }) => to === "autopilot")).toEqual([]);
  });

  it("names every task that is missing", async () => {
    const { toggle } = await show({ choices: { actions: false, persons: false } });
    expect(await toggle("Brieven zelf bevestigen")).toHaveAccessibleDescription(
      /^Dit kan pas als dit ook aan staat: taken en termijnen en personen herkennen\./,
    );
    expect(await toggle("Brieven zelf onder personen en labels zetten")).toBeEnabled();
  });

  it("does not look possible when only the choices could be read again", async () => {
    const state = aiPageServer();
    state.autopilot = { ...state.autopilot, auto_confirm: true };
    const user = userEvent.setup();
    renderApp(aiPath);
    const confirm = await screen.findByRole("switch", { name: "Brieven zelf bevestigen" });
    expect(confirm).toBeChecked();
    server.use(
      http.get(`${aiBase}/autopilot`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    await user.click(await screen.findByRole("switch", { name: "Taken en termijnen" }));
    await waitFor(() => expect(confirm).toBeDisabled());
    expect(confirm).not.toBeChecked();
  });
});

describe("what the block tells", () => {
  it("claims nothing when the choices cannot be read, and says what went wrong", async () => {
    aiPageServer();
    server.use(
      http.get(`${aiBase}/choices`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    const block = await openBlock(user, TITLE);
    expect(await within(block).findByText("Dit kan nu niet worden gelezen.")).toBeVisible();
    expect(await within(block).findByRole("alert")).toHaveTextContent("Er ging iets mis.");
    expect(within(block).queryByRole("switch", { name: "Samenvatting" })).not.toBeInTheDocument();
  });

  it("does not name the autopilot before it is known, nor when it cannot be read", async () => {
    aiPageServer();
    const { opened, open } = gate();
    server.use(
      http.get(`${aiBase}/autopilot`, async () => {
        await opened;
        return HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 });
      }),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    const block = await openBlock(user, TITLE);
    await within(block).findByRole("switch", { name: "Samenvatting" });
    expect(within(block).getByText("Even laden...", { selector: ".ai-section-now" })).toBeVisible();
    open();
    expect(
      await within(block).findByText(
        /personen herkennen\. Automatisch verwerken kan nu niet worden gelezen\.$/,
      ),
    ).toBeVisible();
  });

  it("shows an administrator that the privacy setting cannot be read", async () => {
    aiPageServer();
    server.use(
      http.get(`${aiBase}/privacy`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    const block = await openBlock(user, TITLE);
    expect(await within(block).findByRole("alert")).toHaveTextContent("Er ging iets mis.");
  });

  it("tells a member the same in words", async () => {
    const state = aiPageServer({ choices: { payment: false, labels: false } });
    state.autopilot = { ...state.autopilot, auto_organise: true };
    server.use(asRole("member"));
    const user = userEvent.setup();
    renderApp(aiPath);
    const block = await openBlock(user, TITLE);
    await within(block).findByText("Samenvatting");
    const lines = within(block)
      .getAllByRole("listitem")
      .map((line) => line.textContent);
    expect(lines).toEqual([
      "SamenvattingAan",
      "Taken en termijnenAan",
      "BetaalgegevensUit",
      "Labels voorstellenUit",
      "Personen herkennenAan",
      "Afzender, soort en datumHoort bij het lezen",
    ]);
    expect(
      await within(block).findByText("Brievie zet brieven zelf onder personen en labels."),
    ).toBeVisible();
  });
});
