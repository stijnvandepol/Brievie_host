/** "Nooit naar AI" in block 3: the four rows, the question before letters go again, and what a
 * member reads. */

import { focusManager, onlineManager } from "@tanstack/react-query";
import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { aiExclusionsQuery } from "../api/queries";
import {
  aiBase,
  aiPageServer,
  aiPath,
  type Body,
  external,
  noExclusions,
  openBlock,
} from "../test-ai";
import {
  annaPerson,
  asRole,
  errorBody,
  gate,
  HttpResponse,
  http,
  papa,
  renderApp,
  sales,
  server,
  workspace,
} from "../test-utils";

const TITLE = "3. Welke brieven niet?";
const UNREAD = "De uitzonderingen kunnen nu niet worden gelezen.";
const jan = { ...papa, id: "a7777777-7777-4777-8777-777777777777", display_name: "Jan de Vries" };
const withHealth = noExclusions.subjects.map((item) => ({
  ...item,
  never: item.code === "health",
}));

async function show(setup: Parameters<typeof aiPageServer>[0] = {}) {
  const state = aiPageServer(setup);
  const user = userEvent.setup();
  const { queryClient } = renderApp(aiPath);
  const block = await openBlock(user, TITLE);
  await within(block).findByRole("region", { name: "Scanmap" });
  const row = (name: string) => within(block).getByRole("region", { name });
  const toggle = (name: string) =>
    within(block).getByRole("switch", { name: `Nooit naar AI: ${name}` });
  return { state, user, block, row, toggle, queryClient };
}

/** The body of a choice as the page sends it. */
const body = (choice: Body): { to: string; body: Body } => ({
  to: "exclusions",
  body: { sender: "", code: "", confirmed: choice.never !== true, ...choice },
});

describe("the four rows of an administrator", () => {
  it("stand below what is fixed, with what they mean", async () => {
    const { block, row, toggle } = await show();
    expect(
      within(block)
        .getAllByRole("heading", { level: 3 })
        .map((heading) => heading.textContent),
    ).toEqual(["Onderwerpen", "Personen", "Afzenders", "Scanmap"]);
    const above = within(block).getByText(
      "Dit geldt voor nieuwe brieven, ook bij een AI op je eigen netwerk. Wat al verstuurd is, haal je niet terug.",
    );
    const fixed = within(block).getByText("Privébrieven");
    const follows = Node.DOCUMENT_POSITION_FOLLOWING;
    expect(fixed.compareDocumentPosition(above) & follows).toBeTruthy();
    expect(above.compareDocumentPosition(row("Onderwerpen")) & follows).toBeTruthy();
    for (const name of ["gezondheid", "schulden", "politie en justitie", "scanmap"]) {
      expect(toggle(name)).not.toBeChecked();
    }
    expect(
      within(row("Onderwerpen")).getByText(
        "Brievie zoekt naar woorden en mist soms een brief. Dit werkt alleen bij Nederlandse brieven.",
      ),
    ).toBeVisible();
    // The one measured number that is bad enough to say.
    expect(toggle("politie en justitie")).toHaveAccessibleDescription(
      "Brievie mist hier ongeveer 1 op de 4 brieven.",
    );
    expect(toggle("gezondheid")).not.toHaveAccessibleDescription();
    expect(
      within(row("Personen")).getByText(
        "Telt als de naam in de brief staat. Hebben meer mensen hier dezelfde achternaam? Dan telt die alleen met een voorletter erbij. Bij andere brieven kan de naam nog wel meegaan naar de AI, in de lijst met personen.",
      ),
    ).toBeVisible();
    expect(
      within(row("Afzenders")).getByText("Telt als de naam bovenaan de brief staat."),
    ).toBeVisible();
    expect(toggle("scanmap")).toHaveAccessibleDescription(
      "Brieven die Brievie zelf uit de scanmap haalt.",
    );
  });

  it("shows the words folded, per way they count, and no empty part", async () => {
    const { user, row } = await show();
    const subjects = within(row("Onderwerpen"));
    expect(subjects.getByText("psychiat…, ziekenhuis")).not.toBeVisible();
    await user.click(subjects.getByText("Bekijk de woorden over schulden"));
    const words = subjects
      .getByText("Bekijk de woorden over schulden")
      .closest("details") as HTMLDetailsElement;
    expect([...words.querySelectorAll("p")].map((part) => part.textContent)).toEqual([
      "Eén van deze woorden is genoeg: deurwaarder",
      "Deze tellen alleen samen met een ander woord: incasso",
      "Deze tellen niet: automatische incasso",
    ]);
    expect(within(words).getByText("deurwaarder")).toBeVisible();
    // Health has nothing that is ignored, justice only words that are enough.
    expect(subjects.getAllByText("Deze tellen niet:")).toHaveLength(1);
    expect(subjects.getAllByText(/^Deze tellen alleen samen/)).toHaveLength(2);
  });

  it("suggests debts and justice until both stay home", async () => {
    const { user, block, toggle } = await show();
    const advice = (which: string) =>
      `Wil je brieven over ${which} ook thuishouden? Er staan vaak termijnen in. Die zoek je dan zelf op.`;
    expect(within(block).getByText(advice("schulden of politie en justitie"))).toBeVisible();
    await user.click(toggle("schulden"));
    expect(await within(block).findByText(advice("politie en justitie"))).toBeVisible();
    await user.click(toggle("politie en justitie"));
    await waitFor(() =>
      expect(within(block).queryByText(/ook thuishouden/)).not.toBeInTheDocument(),
    );
  });

  it("sums up what stands on it, the names only counted", async () => {
    const { block } = await show({
      labels: [{ ...sales, name: "Zorg", never_to_ai: true }],
      persons: [papa, annaPerson],
      exclusions: {
        subjects: withHealth,
        persons: [
          { id: papa.id, name: "Papa" },
          { id: annaPerson.id, name: "Anna" },
        ],
        senders: ["Vattenfall"],
      },
    });
    expect(
      await within(block).findByText(
        "Privébrieven gaan niet naar internet. Nooit naar AI: gezondheid, 2 personen, 1 afzender, label Zorg",
      ),
    ).toBeVisible();
    // The label is no choice of this list.
    expect(
      await screen.findByText("4 uitzonderingen: die brieven gaan niet naar de AI."),
    ).toBeVisible();
  });

  it.each([
    ["the server fails", true],
    ["there is no connection", false],
  ])("does not show an earlier list as true when reading it again fails: %s", async (_, online) => {
    const { block, queryClient } = await show({ exclusions: { subjects: withHealth } });
    const stand = await screen.findByRole("region", { name: "Stand" });
    await within(stand).findByText(/^1 uitzondering:/);
    server.use(http.get(`${aiBase}/exclusions`, () => HttpResponse.error()));
    onlineManager.setOnline(online);
    try {
      // As when somebody comes back to the page. Not awaited: it may not wait for a connection.
      void queryClient.invalidateQueries({
        queryKey: aiExclusionsQuery(workspace.id).queryKey,
      });
      await waitFor(() => expect(within(block).getByRole("alert")).toHaveTextContent(UNREAD));
      expect(within(block).queryByRole("switch")).not.toBeInTheDocument();
      expect(within(stand).getByText(UNREAD)).toBeVisible();
      expect(within(stand).queryByText(/uitzondering:/)).not.toBeInTheDocument();
    } finally {
      onlineManager.setOnline(true);
    }
  });

  it.each([
    ["left alone", false],
    ["looked at while offline", true],
  ])("reads the list again when the connection is back: %s", async (_, looks) => {
    const { state, block, toggle } = await show({
      exclusions: {
        subjects: noExclusions.subjects.map((item) => ({ ...item, never: item.code === "debt" })),
      },
    });
    expect(toggle("schulden")).toBeChecked();
    // Another administrator lets them go again.
    state.exclusions = { ...noExclusions };
    let down = true;
    server.use(
      http.get(`${aiBase}/exclusions`, () =>
        down ? HttpResponse.error() : HttpResponse.json(state.exclusions),
      ),
    );
    onlineManager.setOnline(false);
    try {
      if (looks) {
        focusManager.setFocused(false);
        focusManager.setFocused(true);
        await waitFor(() => expect(within(block).getByRole("alert")).toHaveTextContent(UNREAD));
        expect(within(block).queryByRole("switch")).not.toBeInTheDocument();
      }
      down = false;
      onlineManager.setOnline(true);
      await waitFor(() => expect(toggle("schulden")).not.toBeChecked());
      expect(screen.queryByText(UNREAD)).not.toBeInTheDocument();
    } finally {
      onlineManager.setOnline(true);
      focusManager.setFocused(undefined);
    }
  });

  it("says that the list cannot be read, and claims nothing about it", async () => {
    aiPageServer({ choices: { exceptions: true } });
    server.use(
      http.get(`${aiBase}/exclusions`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    const block = await openBlock(user, TITLE);
    expect(
      await within(block).findByText(
        "Privébrieven gaan niet naar internet. De uitzonderingen kunnen nu niet worden gelezen.",
      ),
    ).toBeVisible();
    expect(within(block).getByRole("alert")).toHaveTextContent(UNREAD);
    expect(within(block).queryByRole("switch")).not.toBeInTheDocument();
    const stand = await screen.findByRole("region", { name: "Stand" });
    expect(within(stand).getByText(UNREAD)).toBeVisible();
  });
});

describe("with AI off", () => {
  it("the top of the page names no exceptions: nothing goes to an AI at all", async () => {
    const { block } = await show({ status: { mode: "off" }, exclusions: { scan_folder: true } });
    expect(await within(block).findByText(/Nooit naar AI: de scanmap$/)).toBeVisible();
    const stand = await screen.findByRole("region", { name: "Stand" });
    expect(within(stand).queryByText(/uitzondering/)).not.toBeInTheDocument();
  });
});

describe("without exceptions", () => {
  it("the top of the page tells an administrator of none", async () => {
    await show();
    await screen.findByRole("region", { name: "Stand" });
    expect(screen.queryByText(/uitzondering/)).not.toBeInTheDocument();
  });
});

describe("a subject and the scan folder", () => {
  it("go on at once, each with only itself", async () => {
    const { state, user, toggle } = await show();
    await user.click(toggle("gezondheid"));
    await user.click(toggle("scanmap"));
    await waitFor(() => expect(state.puts).toHaveLength(2));
    expect(state.puts).toEqual([
      body({ kind: "subject", code: "health", never: true }),
      body({ kind: "source", code: "watch_folder", never: true }),
    ]);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(
      await screen.findByText("2 uitzonderingen: die brieven gaan niet naar de AI."),
    ).toBeVisible();
    expect(toggle("gezondheid")).toBeChecked();
    expect(toggle("scanmap")).toBeChecked();
  });

  it("ask before letters go again; cancel leaves the switch on, with the focus", async () => {
    const { state, user, toggle } = await show({ exclusions: { subjects: withHealth } });
    const health = toggle("gezondheid");
    await user.click(health);
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent(
      "Nieuwe brieven over gezondheid gaan dan weer naar Mistral (Frankrijk). Doorgaan?",
    );
    // Nothing has changed yet.
    expect(health).toBeChecked();
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(health).toBeChecked();
    await waitFor(() => expect(health).toHaveFocus());
    expect(state.puts).toEqual([]);
  });

  /** Every save waits for `open`, and then does what it says. */
  function slowly(state: ReturnType<typeof aiPageServer>, subjects: typeof withHealth) {
    const { opened, open } = gate();
    const saves = { count: 0, open };
    server.use(
      http.put(`${aiBase}/exclusions`, async () => {
        saves.count += 1;
        await opened;
        state.exclusions = { ...state.exclusions, subjects };
        return HttpResponse.json(state.exclusions);
      }),
    );
    return saves;
  }

  it("stand on only when the server has saved it", async () => {
    const { state, user, row, toggle } = await show();
    const saves = slowly(state, withHealth);
    const health = toggle("gezondheid");
    await user.click(health);
    await waitFor(() => expect(saves.count).toBe(1));
    expect(health).not.toBeChecked();
    expect(within(row("Onderwerpen")).getByRole("status")).toHaveTextContent("Bezig met opslaan");
    // Pressed again meanwhile: the save that runs is the one.
    await user.click(health);
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    saves.open();
    await waitFor(() => expect(health).toBeChecked());
    expect(within(row("Onderwerpen")).getByRole("status")).toBeEmptyDOMElement();
    expect(saves.count).toBe(1);
  });

  it("stand off only when the server has saved it", async () => {
    const { state, user, row, toggle } = await show({ exclusions: { subjects: withHealth } });
    const saves = slowly(state, noExclusions.subjects);
    const health = toggle("gezondheid");
    await user.click(health);
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Doorgaan" }));
    await waitFor(() => expect(saves.count).toBe(1));
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(health).toBeChecked();
    expect(within(row("Onderwerpen")).getByRole("status")).toHaveTextContent("Bezig met opslaan");
    saves.open();
    await waitFor(() => expect(health).not.toBeChecked());
  });

  it("save once when the yes is pressed twice", async () => {
    const { state, user, toggle } = await show({ exclusions: { subjects: withHealth } });
    const saves = slowly(state, noExclusions.subjects);
    await user.click(toggle("gezondheid"));
    const dialog = await screen.findByRole("alertdialog");
    const yes = within(dialog).getByRole("button", { name: "Doorgaan" });
    // Both before the page can show that it is busy.
    fireEvent.click(yes);
    fireEvent.click(yes);
    await waitFor(() => expect(saves.count).toBe(1));
    saves.open();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    await waitFor(() => expect(toggle("gezondheid")).not.toBeChecked());
    expect(saves.count).toBe(1);
  });

  it("let letters go after the yes, which the server gets too", async () => {
    const { state, user, toggle } = await show({
      status: { mode: "off" },
      exclusions: { scan_folder: true },
    });
    const scan = toggle("scanmap");
    await user.click(scan);
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent(
      "Nieuwe brieven uit de scanmap gaan dan weer naar de AI, zodra AI aan staat. Doorgaan?",
    );
    await user.click(within(dialog).getByRole("button", { name: "Doorgaan" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts).toEqual([body({ kind: "source", code: "watch_folder", never: false })]);
    expect(scan).not.toBeChecked();
    await waitFor(() => expect(scan).toHaveFocus());
    await waitFor(() => expect(screen.queryByText(/uitzondering:/)).not.toBeInTheDocument());
  });

  it("ask again when the AI is another one than the question named", async () => {
    const { state, user, toggle } = await show({ exclusions: { subjects: withHealth } });
    await user.click(toggle("gezondheid"));
    const dialog = await screen.findByRole("alertdialog");
    state.status = { ...external, supplier: "openai", host: "api.openai.com" };
    const yes = within(dialog).getByRole("button", { name: "Doorgaan" });
    await user.click(yes);
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "De AI is intussen anders ingesteld. Lees opnieuw wat er gebeurt als je doorgaat.",
    );
    expect(dialog).toHaveTextContent(/gaan dan weer naar OpenAI \(Verenigde Staten\)\./);
    expect(state.puts).toEqual([]);
    await waitFor(() => expect(yes).not.toHaveAttribute("data-pending"));
    await user.click(yes);
    await waitFor(() => expect(state.puts).toHaveLength(1));
  });

  it("read the list again when the answer got lost, before a state shows", async () => {
    const { state, user, row, toggle } = await show();
    const { opened, open } = gate();
    let reads = 0;
    server.use(
      http.put(`${aiBase}/exclusions`, () => {
        // Saved, but nobody hears it.
        state.exclusions = { ...state.exclusions, subjects: withHealth };
        return HttpResponse.error();
      }),
      http.get(`${aiBase}/exclusions`, async () => {
        reads += 1;
        await opened;
        return HttpResponse.json(state.exclusions);
      }),
    );
    const health = toggle("gezondheid");
    await user.click(health);
    await waitFor(() => expect(reads).toBe(1));
    expect(within(row("Onderwerpen")).getByRole("status")).toHaveTextContent("Bezig met opslaan");
    expect(within(row("Onderwerpen")).queryByRole("alert")).not.toBeInTheDocument();
    open();
    expect(await within(row("Onderwerpen")).findByRole("alert")).toHaveTextContent(
      /We kunnen de server niet bereiken/,
    );
    expect(health).toBeChecked();
  });
});

describe("a save nobody heard the answer of", () => {
  /** From now on every save arrives without an answer, and the list cannot be read. */
  function breakDown(state: ReturnType<typeof aiPageServer>) {
    const network = { down: true, reads: 0 };
    server.use(
      http.put(`${aiBase}/exclusions`, () => {
        state.exclusions = { ...noExclusions };
        return HttpResponse.error();
      }),
      http.get(`${aiBase}/exclusions`, () => {
        network.reads += 1;
        return network.down ? HttpResponse.error() : HttpResponse.json(state.exclusions);
      }),
    );
    return network;
  }

  it("shows no state after a release until the list can be read", async () => {
    const { state, user, block, toggle } = await show({ exclusions: { subjects: withHealth } });
    const stand = await screen.findByRole("region", { name: "Stand" });
    await within(stand).findByText(/^1 uitzondering:/);
    const network = breakDown(state);
    await user.click(toggle("gezondheid"));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Doorgaan" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      /We kunnen de server niet bereiken/,
    );
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    // Not in the rows, not in the summary and not on top.
    expect(within(block).queryByRole("switch")).not.toBeInTheDocument();
    expect(within(block).getByRole("alert")).toHaveTextContent(UNREAD);
    expect(block).not.toHaveTextContent("gezondheid");
    expect(within(stand).getByText(UNREAD)).toBeVisible();
    expect(within(stand).queryByText(/uitzondering:/)).not.toBeInTheDocument();
    const place = within(block).getByRole("region", { name: "Nooit naar AI" });
    await waitFor(() => expect(place).toHaveFocus());

    // Still nothing: the button stays, with the focus.
    const again = within(block).getByRole("button", { name: "Opnieuw proberen" });
    const before = network.reads;
    await user.click(again);
    await waitFor(() => expect(network.reads).toBe(before + 1));
    await waitFor(() => expect(again).not.toHaveAttribute("data-pending"));
    expect(again).toHaveFocus();
    network.down = false;
    await user.click(again);
    // It did arrive.
    expect(
      await within(block).findByRole("switch", { name: "Nooit naar AI: gezondheid" }),
    ).not.toBeChecked();
    await waitFor(() => expect(place).toHaveFocus());
    expect(screen.queryByText(UNREAD)).not.toBeInTheDocument();
  });

  it("says why, and keeps the focus on the block, when a switch went on", async () => {
    const { state, user, block, toggle } = await show();
    breakDown(state);
    await user.click(toggle("schulden"));
    expect(await within(block).findByText(/^We kunnen de server niet bereiken/)).toBeVisible();
    expect(within(block).getByRole("button", { name: "Opnieuw proberen" })).toBeVisible();
    expect(within(block).queryByRole("switch")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(within(block).getByRole("region", { name: "Nooit naar AI" })).toHaveFocus(),
    );
  });

  it("fails at once without a connection, instead of waiting for one", async () => {
    const { state, user, block, toggle } = await show({ exclusions: { subjects: withHealth } });
    breakDown(state);
    onlineManager.setOnline(false);
    try {
      await user.click(toggle("scanmap"));
      expect(await within(block).findByText(/^We kunnen de server niet bereiken/)).toBeVisible();
      expect(within(block).queryByRole("switch")).not.toBeInTheDocument();
    } finally {
      onlineManager.setOnline(true);
    }
  });
});

it("fails a release without a connection in its own question", async () => {
  const { state, user, toggle } = await show({ exclusions: { subjects: withHealth } });
  server.use(http.put(`${aiBase}/exclusions`, () => HttpResponse.error()));
  await user.click(toggle("gezondheid"));
  const dialog = await screen.findByRole("alertdialog");
  onlineManager.setOnline(false);
  try {
    await user.click(within(dialog).getByRole("button", { name: "Doorgaan" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      /We kunnen de server niet bereiken/,
    );
  } finally {
    onlineManager.setOnline(true);
  }
  expect(state.puts).toEqual([]);
});

describe("a release cancelled while it is being saved", () => {
  async function cancelHalfway(answer: (state: ReturnType<typeof aiPageServer>) => Response) {
    const shown = await show({ exclusions: { senders: ["Vattenfall"] } });
    const { state, user, row } = shown;
    const { opened, open } = gate();
    let asked = 0;
    server.use(
      http.put(`${aiBase}/exclusions`, async () => {
        asked += 1;
        await opened;
        return answer(state);
      }),
    );
    const senders = row("Afzenders");
    await user.click(within(senders).getByRole("button", { name: "Haal Vattenfall van de lijst" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Van de lijst halen" }));
    await waitFor(() => expect(asked).toBe(1));
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(within(senders).getByRole("status")).toHaveTextContent("Bezig met opslaan");
    open();
    return senders;
  }

  it("says that it was saved after all", async () => {
    const senders = await cancelHalfway((state) => {
      state.exclusions = { ...noExclusions };
      return HttpResponse.json(state.exclusions);
    });
    await waitFor(() =>
      expect(within(senders).getByRole("status")).toHaveTextContent(
        "Annuleren kwam te laat: je keuze is al opgeslagen.",
      ),
    );
    expect(within(senders).queryByRole("listitem")).not.toBeInTheDocument();
    await waitFor(() => expect(senders).toHaveFocus());
  });

  it("says that it failed", async () => {
    const senders = await cancelHalfway(() =>
      HttpResponse.json(errorBody("try_again", "Probeer het opnieuw."), { status: 409 }),
    );
    expect(await within(senders).findByRole("alert")).toHaveTextContent("Probeer het opnieuw.");
    expect(within(senders).getByRole("listitem")).toHaveTextContent("Vattenfall");
  });
});

it("keeps what one row said when another row is used", async () => {
  const { state, user, row, toggle } = await show();
  await user.type(within(row("Afzenders")).getByRole("combobox"), "X{Enter}");
  const refused = await within(row("Afzenders")).findByRole("alert");
  await user.click(toggle("scanmap"));
  await waitFor(() => expect(state.puts).toHaveLength(2));
  await waitFor(() => expect(within(row("Scanmap")).getByRole("status")).toBeEmptyDOMElement());
  expect(refused).toBeVisible();
  expect(refused).toHaveTextContent("Deze keuze bestaat niet.");
});

describe("persons", () => {
  it("are chosen from the workspace's own, and the focus stays in the field", async () => {
    const { state, user, row } = await show({
      persons: [jan, papa],
      exclusions: { persons: [{ id: papa.id, name: "Papa" }] },
    });
    const field = await within(row("Personen")).findByRole("combobox", {
      name: "Persoon toevoegen",
    });
    // Not who stands on the list already.
    await user.type(field, "a");
    const options = await screen.findAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual(["Jan de Vries"]);
    await user.click(options[0] as HTMLElement);
    await waitFor(() =>
      expect(within(row("Personen")).getByRole("status")).toHaveTextContent(
        "Toegevoegd: Jan de Vries.",
      ),
    );
    expect(state.puts).toEqual([body({ kind: "person", person_id: jan.id, never: true })]);
    expect(field).toHaveFocus();
    expect(field).toHaveValue("");
    expect(screen.queryByRole("option")).not.toBeInTheDocument();
    expect(
      within(row("Personen"))
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["Papa", "Jan de Vries"]);
  });

  it("can be archived ones, which say so", async () => {
    const { state, user, row } = await show({
      persons: [jan, { ...annaPerson, archived: true }],
    });
    const personen = within(row("Personen"));
    const field = await personen.findByRole("combobox");
    await user.type(field, "a");
    const options = await screen.findAllByRole("option");
    expect(options.map((option) => option.textContent)).toEqual([
      "Jan de Vries",
      "Anna (gearchiveerd)",
    ]);
    // The mark is no part of the name.
    await user.clear(field);
    await user.type(field, "anna{Enter}");
    await waitFor(() => expect(personen.getByText("Toegevoegd: Anna.")).toBeInTheDocument());
    expect(state.puts).toEqual([body({ kind: "person", person_id: annaPerson.id, never: true })]);
  });

  it("are not made from free text", async () => {
    const { state, user, row } = await show({ persons: [jan] });
    const personen = within(row("Personen"));
    const field = await personen.findByRole("combobox");
    await user.type(field, "Iemand anders{Enter}");
    // Not emptied, which would look as if it was added.
    expect(field).toHaveValue("Iemand anders");
    expect(personen.getByRole("status")).toHaveTextContent("Kies een naam uit de lijst.");
    expect(state.puts).toEqual([]);
    expect(personen.queryByRole("button", { name: "Toevoegen" })).not.toBeInTheDocument();
    // The whole name typed out is a choice.
    await user.clear(field);
    await user.type(field, "jan de vries{Enter}");
    await waitFor(() =>
      expect(state.puts).toEqual([body({ kind: "person", person_id: jan.id, never: true })]),
    );
  });

  it.each([
    ["the whole name", "Jan de Vries"],
    ["a suggestion the arrows chose", "jan{ArrowDown}"],
    ["nobody's name", "Iemand anders"],
  ])("are not added by leaving the field, which keeps the text: %s", async (_, keys) => {
    const { state, user, row } = await show({ persons: [jan] });
    const personen = within(row("Personen"));
    const field = await personen.findByRole("combobox");
    await user.type(field, keys);
    await user.tab();
    expect(field).not.toHaveFocus();
    expect(field).toHaveValue(keys.replace("{ArrowDown}", ""));
    expect(await personen.findByText("Kies een naam uit de lijst.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("option")).not.toBeInTheDocument());
    expect(state.puts).toEqual([]);
    // Back in the field Enter still works.
    if (keys !== "Jan de Vries") return;
    await user.click(field);
    await user.keyboard("{Enter}");
    await waitFor(() => expect(state.puts).toHaveLength(1));
  });

  it("say nothing when an empty field is left", async () => {
    const { user, row } = await show({ persons: [jan] });
    const personen = within(row("Personen"));
    await user.click(await personen.findByRole("combobox"));
    await user.tab();
    expect(personen.getByRole("status")).toBeEmptyDOMElement();
  });

  it("are not guessed when two have the typed name", async () => {
    const other = { ...jan, id: "a8888888-8888-4888-8888-888888888888" };
    const { state, user, row } = await show({ persons: [jan, other] });
    const personen = within(row("Personen"));
    const field = await personen.findByRole("combobox");
    await user.type(field, "Jan de Vries{Enter}");
    expect(field).toHaveValue("Jan de Vries");
    // The list opens again to choose from, and hides the row behind it from a screen reader.
    expect(personen.getByText("Kies een naam uit de lijst.")).toBeInTheDocument();
    expect(await screen.findAllByRole("option")).toHaveLength(2);
    expect(state.puts).toEqual([]);
  });

  it("ask before one comes off the list", async () => {
    const { state, user, row } = await show({
      persons: [jan],
      exclusions: { persons: [{ id: jan.id, name: "Jan de Vries" }] },
    });
    await user.click(
      within(row("Personen")).getByRole("button", { name: "Haal Jan de Vries van de lijst" }),
    );
    const dialog = await screen.findByRole("alertdialog", {
      name: "Jan de Vries van de lijst halen?",
    });
    expect(
      within(dialog).getByText(
        "Nieuwe brieven waarin Jan de Vries staat, gaan dan weer naar Mistral (Frankrijk).",
      ),
    ).toBeVisible();
    expect(state.puts).toEqual([]);
    await user.click(within(dialog).getByRole("button", { name: "Van de lijst halen" }));
    await waitFor(() =>
      expect(state.puts).toEqual([body({ kind: "person", person_id: jan.id, never: false })]),
    );
  });
});

describe("senders", () => {
  it("are chosen from the known ones by keyboard", async () => {
    const { state, user, row } = await show({
      exclusions: { known_senders: ["Vattenfall", "Waternet"] },
    });
    const field = within(row("Afzenders")).getByRole("combobox", { name: "Afzender toevoegen" });
    await user.type(field, "vat");
    await screen.findByRole("option", { name: "Vattenfall" });
    await user.keyboard("{ArrowDown}{Enter}");
    await waitFor(() =>
      expect(within(row("Afzenders")).getByRole("status")).toHaveTextContent(
        "Toegevoegd: Vattenfall.",
      ),
    );
    expect(state.puts).toEqual([body({ kind: "sender", sender: "Vattenfall", never: true })]);
    expect(field).toHaveFocus();
    expect(field).toHaveValue("");
  });

  it("can be any text, by Enter and by the button", async () => {
    // A suggestion that also fits does not take the place of what was typed.
    const { state, user, row } = await show({ exclusions: { known_senders: ["ING Bank"] } });
    const field = within(row("Afzenders")).getByRole("combobox");
    await user.type(field, "ING{Enter}");
    await waitFor(() => expect(state.puts).toHaveLength(1));
    await waitFor(() => expect(field).toHaveValue(""));
    await user.type(field, "Nuon");
    await user.click(await within(row("Afzenders")).findByRole("button", { name: "Toevoegen" }));
    await waitFor(() =>
      expect(within(row("Afzenders")).getByRole("status")).toHaveTextContent("Toegevoegd: Nuon."),
    );
    expect(state.puts).toEqual([
      body({ kind: "sender", sender: "ING", never: true }),
      body({ kind: "sender", sender: "Nuon", never: true }),
    ]);
    expect(field).toHaveFocus();
  });

  it("are not added by leaving the field, which keeps the text", async () => {
    const { state, user, row } = await show({ exclusions: { known_senders: ["Vattenfall"] } });
    const field = within(row("Afzenders")).getByRole("combobox");
    await user.type(field, "vat");
    await screen.findByRole("option", { name: "Vattenfall" });
    await user.keyboard("{ArrowDown}");
    await user.tab();
    expect(field).not.toHaveFocus();
    expect(field).toHaveValue("vat");
    expect(state.puts).toEqual([]);
  });

  it("say which spelling stands there already", async () => {
    const { user, row } = await show({ exclusions: { senders: ["ns"] } });
    await user.type(within(row("Afzenders")).getByRole("combobox"), "Ns{Enter}");
    await waitFor(() =>
      expect(within(row("Afzenders")).getByRole("status")).toHaveTextContent(
        "Staat al op de lijst als ns.",
      ),
    );
    expect(within(row("Afzenders")).getAllByRole("listitem")).toHaveLength(1);
  });

  it("give the text back when the server refuses it", async () => {
    const { user, row } = await show();
    const field = within(row("Afzenders")).getByRole("combobox");
    await user.type(field, "X{Enter}");
    expect(await within(row("Afzenders")).findByRole("alert")).toHaveTextContent(
      "Deze keuze bestaat niet.",
    );
    await waitFor(() => expect(field).toHaveValue("X"));
  });

  it("ask before one comes off the list, and then the row has the focus", async () => {
    const { state, user, row } = await show({ exclusions: { senders: ["Vattenfall"] } });
    const senders = row("Afzenders");
    await user.click(within(senders).getByRole("button", { name: "Haal Vattenfall van de lijst" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(
      within(dialog).getByText(
        "Nieuwe brieven van Vattenfall gaan dan weer naar Mistral (Frankrijk).",
      ),
    ).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Van de lijst halen" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts).toEqual([body({ kind: "sender", sender: "Vattenfall", never: false })]);
    expect(within(senders).queryByRole("listitem")).not.toBeInTheDocument();
    expect(within(senders).getByRole("status")).toHaveTextContent(
      "Van de lijst gehaald: Vattenfall.",
    );
    await waitFor(() => expect(senders).toHaveFocus());
  });
});

describe("a member", () => {
  const SENTENCE =
    "Een beheerder heeft uitzonderingen ingesteld. Op de brief zelf staat het als dat zo is.";

  async function asMember(
    setup: Parameters<typeof aiPageServer>[0],
    seed?: Parameters<typeof renderApp>[1],
  ) {
    aiPageServer(setup);
    server.use(asRole("member"));
    const user = userEvent.setup();
    renderApp(aiPath, seed);
    const block = await openBlock(user, TITLE);
    await screen.findByRole("region", { name: "Stand" });
    return block;
  }

  it("reads only that there are exceptions", async () => {
    const block = await asMember({
      exclusions: { subjects: withHealth, senders: ["Vattenfall"] },
    });
    expect(await within(block).findByText(SENTENCE)).toBeVisible();
    expect(screen.getByText("Er zijn uitzonderingen.")).toBeVisible();
    expect(screen.queryByText(/Vattenfall|\d uitzondering/)).not.toBeInTheDocument();
    expect(block).not.toHaveTextContent(/gezondheid|Onderwerpen|Afzenders|Scanmap|1 afzender/);
  });

  it("reads no more when an administrator used this browser before", async () => {
    const exclusions = { ...noExclusions, subjects: withHealth, senders: ["Vattenfall"] };
    const block = await asMember({ exclusions }, (queryClient) => {
      queryClient.setQueryData(aiExclusionsQuery(workspace.id).queryKey, exclusions);
    });
    expect(await within(block).findByText(SENTENCE)).toBeVisible();
    expect(screen.getByText("Er zijn uitzonderingen.")).toBeVisible();
    expect(screen.queryByText(/\d uitzondering/)).not.toBeInTheDocument();
    expect(block).not.toHaveTextContent(/gezondheid|1 afzender/);
  });

  it("reads nothing about an unreadable list of an administrator before them", async () => {
    const block = await asMember({}, (queryClient) => {
      const { queryKey } = aiExclusionsQuery(workspace.id);
      queryClient.setQueryData(queryKey, noExclusions);
      queryClient
        .getQueryCache()
        .find({ queryKey, exact: true })
        ?.setState({ status: "error", error: new Error("x") });
    });
    expect(block).not.toHaveTextContent(UNREAD);
    expect(screen.queryByText(UNREAD)).not.toBeInTheDocument();
  });

  it("reads nothing about them when there are none", async () => {
    const block = await asMember({});
    expect(within(block).queryByText(SENTENCE)).not.toBeInTheDocument();
    expect(screen.queryByText(/uitzondering/)).not.toBeInTheDocument();
  });
});
