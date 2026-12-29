/** "Wat is er verstuurd?" on the AI page: the log for admins only, plain words, keyset pages,
 * no content. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import { openBlock } from "../test-ai";
import {
  API,
  asRole,
  errorBody,
  HttpResponse,
  http,
  labelHandlers,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";
import { maskedText, outcomeLabel, presetLabel, readableText, SEND_LOG_PAGE } from "./ai-send-log";

type Entry = components["schemas"]["AiRequestLogEntryOut"];

const path = `/w/${workspace.id}/ai`;
const base = `*${API}/workspaces/${workspace.id}`;
const TITLE = "4. Wat is er verstuurd?";
const letterId = "0a0a0a0a-0a0a-4a0a-8a0a-0a0a0a0a0a0a";

function entry(n: number, extra: Partial<Entry> = {}): Entry {
  return {
    id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    created_at: `2026-12-20T10:${String(59 - (n % 60)).padStart(2, "0")}:00.000Z`,
    document_id: letterId,
    host: "api.mistral.ai",
    model: "mistral-small-latest",
    preset: "full",
    outcome: "sent",
    masked_counts: { bsn: 0 },
    notice_version: 1,
    ...extra,
  };
}

/** The AI page with external AI on, for an admin (or `role`); the log answers `pages` in
 * turn and records each query. */
function aiPage(pages: Entry[][], role: "admin" | "member" = "admin") {
  const asked: URLSearchParams[] = [];
  server.use(
    asRole(role),
    ...loggedInHandlers(),
    ...labelHandlers(),
    http.get(`${base}/ai`, () =>
      HttpResponse.json({ mode: "external", supplier: "mistral", host: "api.mistral.ai" }),
    ),
    http.get(`${base}/ai/suppliers`, () => HttpResponse.json([])),
    http.get(`${base}/ai/autopilot`, () =>
      HttpResponse.json({ allowed: true, auto_organise: false, auto_confirm: false, notice: "" }),
    ),
    http.get(`${base}/ai/request-log`, ({ request }) => {
      const query = new URL(request.url).searchParams;
      asked.push(query);
      return HttpResponse.json(pages[asked.length - 1] ?? []);
    }),
  );
  return asked;
}

describe("the words of the send log", () => {
  it("says each outcome in plain words and shows an unknown one as it comes", () => {
    expect(outcomeLabel("sent")).toBe("Verstuurd");
    expect(outcomeLabel("excluded_private")).toBe("Niet verstuurd: privébrief");
    // The own network reads private letters: there something else holds the letter back.
    expect(outcomeLabel("excluded_private", "local")).toBe(
      "Niet verstuurd: deze brief mag niet naar de AI",
    );
    expect(outcomeLabel("excluded_flag")).toBe("Niet verstuurd: Niet naar AI");
    expect(outcomeLabel("excluded_label")).toBe("Niet verstuurd: label Nooit naar AI");
    expect(outcomeLabel("excluded_choice")).toBe("Niet verstuurd: keuze van de werkruimte");
    expect(outcomeLabel("blocked_by_guard")).toBe(
      "Niet verstuurd: de laatste controle vond persoonsgegevens",
    );
    // What to do is in the line itself: every new letter fails until it is done.
    expect(outcomeLabel("address_refused", "local")).toBe(
      "Niet verstuurd: het adres van de AI ligt niet op je eigen netwerk. Vul bij Waar het IP-adres van je AI in, zoals 192.168.1.20.",
    );
    expect(outcomeLabel("failed")).toBe(
      "Geen bruikbaar antwoord. De tekst kan wel verstuurd zijn.",
    );
    expect(outcomeLabel("later_code")).toBe("later_code");
  });

  it("names the settings and the masked counts", () => {
    expect(presetLabel("full")).toBe("Volledig");
    expect(presetLabel("masked")).toBe("Gemaskeerd");
    expect(presetLabel("strict")).toBe("Streng");
    expect(presetLabel("full", "local")).toBe("Zonder codes, behalve een BSN");
    expect(presetLabel("new_preset")).toBe("new_preset");
    expect(maskedText({ bsn: 2, names: 0, phones: 1 })).toBe("BSN 2, phones 1");
    expect(maskedText({ bsn: 0 })).toBe("Geen");
    expect(maskedText(undefined)).toBe("Geen");
  });

  it("names what could go along readable in a fixed order, and says nothing without it", () => {
    expect(readableText(["persons", "later_kind", "sender", "names"])).toBe(
      "Leesbaar mee kon gaan: namen, afzender, de lijst van personen, later_kind.",
    );
    expect(readableText([])).toBe("");
  });
});

describe("4. Wat is er verstuurd?", () => {
  it("shows when, which service, what happened and what was masked", async () => {
    aiPage([
      [
        entry(1, { masked_counts: { bsn: 2 } }),
        entry(2, { outcome: "excluded_private", masked_counts: {} }),
        entry(3, { host: "local", model: "llama3", outcome: "excluded_label", notice_version: 0 }),
        entry(4, { preset: "masked", outcome: "blocked_by_guard", masked_counts: { names: 1 } }),
        entry(5, { host: "local", outcome: "excluded_private", masked_counts: {} }),
      ],
    ]);
    renderApp(path);
    const log = await screen.findByRole("region", { name: "Verzendlogboek AI" });
    const rows = within(log).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(5);
    const [sent, kept, local, blocked, localKept] = rows.map((row) =>
      within(row).getAllByRole("cell"),
    );
    const links = within(log).getAllByRole("link");
    const names = links.map((link) => link.getAttribute("aria-label"));
    expect(new Set(names).size).toBe(5);
    expect(within(log).getByRole("columnheader", { name: "Codes" })).toBeInTheDocument();
    expect(sent?.map((cell) => cell.textContent)).toEqual([
      "Brief bekijken",
      "api.mistral.ai",
      "mistral-small-latest",
      "Volledig",
      "Verstuurd",
      "BSN 2",
    ]);
    expect(kept?.[4]).toHaveTextContent("Niet verstuurd: privébrief");
    expect(kept?.[5]).toHaveTextContent("Geen");
    expect(local?.[1]).toHaveTextContent("Eigen netwerk");
    expect(local?.[3]).toHaveTextContent("Zonder codes, behalve een BSN");
    expect(local?.[4]).toHaveTextContent("Niet verstuurd: label Nooit naar AI");
    expect(localKept?.[4]).toHaveTextContent("Niet verstuurd: deze brief mag niet naar de AI");
    expect(blocked?.[3]).toHaveTextContent("Gemaskeerd");
    expect(blocked?.[5]).toHaveTextContent("Gevonden: namen 1");
    const top = rows[0] as HTMLElement;
    const named = /^Brief bekijken \(.*2026.*\)$/;
    const link = within(top).getByRole("link", { name: named });
    expect(link).toHaveAttribute("href", `/w/${workspace.id}/post/${letterId}`);
    expect(within(top).getByRole("rowheader")).toHaveTextContent(/2026/);
  });

  it("names under the codes what could go along readable, only where the server knows", async () => {
    aiPage([
      [
        entry(1, { preset: "masked", masked_counts: { names: 2 }, shared: ["numbers", "sender"] }),
        entry(2, { preset: "strict", masked_counts: { names: 1 }, shared: [] }),
      ],
    ]);
    renderApp(path);
    const log = await screen.findByRole("region", { name: "Verzendlogboek AI" });
    const rows = within(log).getAllByRole("row").slice(1);
    const [first, second] = rows.map((row) => within(row).getAllByRole("cell").at(-1));
    expect(first).toHaveTextContent("namen 2Leesbaar mee kon gaan: afzender, nummers.");
    expect(second?.textContent).toBe("namen 1");
  });

  it("tells in its summary line when the newest row was written, never how many went", async () => {
    aiPage([[entry(1), entry(2)]]);
    renderApp(path);
    expect(
      await screen.findByText(/^Laatst bijgewerkt: .*2026.*\. Bewaard: 180 dagen$/),
    ).toBeVisible();
  });

  it("claims nothing in its summary line when the log cannot be read", async () => {
    aiPage([[]]);
    server.use(
      http.get(`${base}/ai/request-log`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    expect(await screen.findByText("Het logboek kan nu niet worden gelezen.")).toBeVisible();
    const block = await openBlock(user, TITLE);
    expect(await within(block).findByRole("alert")).toHaveTextContent("Er ging iets mis.");
    expect(within(block).queryByText(/Bewaard: 180 dagen$/)).not.toBeInTheDocument();
  });

  it("says when the log is empty", async () => {
    aiPage([[]]);
    const user = userEvent.setup();
    renderApp(path);
    await openBlock(user, TITLE);
    expect(await screen.findByText("Er staat nog niets in het verzendlogboek.")).toBeVisible();
    expect(screen.getByText("Het logboek is leeg. Bewaard: 180 dagen")).toBeVisible();
    // It also lists letters that were kept, and a letter can stand there more than twice.
    expect(
      screen.getByText(/^Elke keer dat Brievie een brief naar een AI stuurde of hem juist tegen/),
    ).toHaveTextContent("Probeert Brievie het opnieuw, dan staat dezelfde brief er vaker.");
    // The log can also look empty because the server left rows out.
    expect(
      screen.getByText(
        "Mag je een brief niet zien, of staat hij in de prullenbak? Dan staat hier niet dat hij thuisbleef.",
      ),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "Meer laden" })).not.toBeInTheDocument();
  });

  it("loads the next page after the last row's time and id", async () => {
    const first = Array.from({ length: SEND_LOG_PAGE }, (_, index) => entry(index + 1));
    const asked = aiPage([first, [entry(99, { outcome: "failed" })]]);
    const user = userEvent.setup();
    renderApp(path);
    await openBlock(user, TITLE);
    await user.click(await screen.findByRole("button", { name: "Meer laden" }));
    expect(
      await screen.findByText("Geen bruikbaar antwoord. De tekst kan wel verstuurd zijn."),
    ).toBeVisible();
    const last = first[first.length - 1] as Entry;
    expect(asked[0]?.get("before")).toBeNull();
    expect(asked[1]?.get("before")).toBe(last.created_at);
    expect(asked[1]?.get("before_id")).toBe(last.id);
    expect(asked[1]?.get("limit")).toBe(String(SEND_LOG_PAGE));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Meer laden" })).not.toBeInTheDocument(),
    );
  });

  it("says under the log that it does not tell of letters the reader may not see", async () => {
    aiPage([[entry(1, { outcome: "excluded_choice", masked_counts: {} })]]);
    const user = userEvent.setup();
    renderApp(path);
    const block = await openBlock(user, TITLE);
    expect(await within(block).findByText("Niet verstuurd: keuze van de werkruimte")).toBeVisible();
    expect(
      within(block).getByText(
        "Mag je een brief niet zien, of staat hij in de prullenbak? Dan staat hier niet dat hij thuisbleef.",
      ),
    ).toBeVisible();
  });

  it("tells a member where to read it, and does not ask for the log", async () => {
    const asked = aiPage([[entry(1)]], "member");
    const user = userEvent.setup();
    renderApp(path);
    const block = await openBlock(user, TITLE);
    expect(
      within(block).getByText(
        "Op de pagina van een brief zie je wat er van die brief is verstuurd.",
      ),
    ).toBeVisible();
    await screen.findByText("Alleen de beheerder van deze werkruimte kan dit veranderen.");
    expect(screen.queryByRole("region", { name: "Verzendlogboek AI" })).not.toBeInTheDocument();
    expect(asked).toHaveLength(0);
  });
});
