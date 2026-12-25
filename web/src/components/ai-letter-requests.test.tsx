/** What went to the AI, per letter: asked on open, in plain words, on the letter page. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { documentQuery } from "../api/queries";
import type { components } from "../api/schema";
import { setLocale } from "../i18n";
import {
  API,
  aiHandlers,
  asRole,
  documentDetail,
  documentHandlers,
  documentSummary,
  errorBody,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";
import { requestText } from "./ai-letter-requests";

type Request = components["schemas"]["AiLetterRequestOut"];
type Document = components["schemas"]["DocumentOut"];

const path = `/w/${workspace.id}/post/${documentSummary.id}`;
const requestsUrl = `*${API}/workspaces/${workspace.id}/documents/${documentSummary.id}/ai-requests`;
const TITLE = "Wat is er van deze brief naar de AI gestuurd?";
const NOT_IN_LOG =
  "In het verzendlogboek van de laatste 180 dagen staat niet dat deze brief naar een AI is gestuurd. Brievie houdt dat logboek bij sinds versie 0.10.0.";
const PAUSED_READING = "Gelezen zonder AI: de AI stond op pauze.";

/** 14:02 on the clock of whoever runs the test, whatever the time zone. */
const at = (minute = 2) => new Date(2026, 11, 23, 14, minute).toISOString();

/** What the server stores under Gemaskeerd: every kind counted. */
const none = { names: 0, addresses: 0, contact: 0, numbers: 0, bsn: 0 };

/** A row under Gemaskeerd from before `shared` was recorded. */
function request(extra: Partial<Request> = {}): Request {
  return {
    created_at: at(),
    host: "api.mistral.ai",
    model: "mistral-small-latest",
    preset: "masked",
    outcome: "sent",
    masked_counts: { ...none, names: 3, addresses: 2, numbers: 1 },
    shared: [],
    ...extra,
  };
}

/** Streng: the server gives no counts, and the standard choice shares nothing. */
const strict = { preset: "strict", masked_counts: {} };

/** Said of every letter under Streng, so it tells nothing about one sender. */
const UNKNOWN = "Een afzender die Brievie toen nog niet kende, kon leesbaar meegaan.";

/** Volledig: only the BSN is counted, and everything is shared. */
const full = {
  preset: "full",
  masked_counts: { bsn: 0 },
  shared: ["addresses", "contact", "label_names", "names", "numbers", "persons", "sender"],
};

/** Everything a row could say that the whole text went; a long letter is cut. */
const WHOLE = /hele tekst/i;

describe("one request in words", () => {
  const sent = "Verstuurd op 23 december 2026 om 14:02 naar api.mistral.ai";

  it("counts the codes under Gemaskeerd", () => {
    expect(requestText(request())).toBe(`${sent}, Gemaskeerd. 6 gegevens waren een code.`);
    expect(requestText(request({ masked_counts: { ...none, names: 1 } }))).toBe(
      `${sent}, Gemaskeerd. 1 gegeven was een code.`,
    );
    expect(requestText(request({ masked_counts: none }))).toBe(
      `${sent}, Gemaskeerd. Brievie herkende niets dat een code moest worden.`,
    );
  });

  it("says what could go along readable, and nothing about it for an empty list", () => {
    expect(requestText(request({ shared: ["contact", "label_names", "sender"] }))).toBe(
      `${sent}, Gemaskeerd. 6 gegevens waren een code. Leesbaar mee kon gaan: afzender, telefoonnummers en e-mailadressen, namen van labels.`,
    );
    expect(requestText(request())).not.toMatch(/leesbaar/i);
    expect(requestText(request({ shared: undefined }))).not.toMatch(/leesbaar/i);
  });

  it("gives no number under Streng", () => {
    expect(requestText(request(strict))).toBe(
      `${sent}, Streng. Wat Brievie herkende aan namen, adressen en nummers, was een code. ${UNKNOWN}`,
    );
  });

  it("says of an unknown sender only what Streng cannot do, and only for the internet", () => {
    expect(requestText(request({ ...strict, outcome: "failed" }))).toContain(UNKNOWN);
    expect(requestText(request({ ...strict, host: "local" }))).not.toContain(UNKNOWN);
    expect(requestText(request())).not.toContain(UNKNOWN);
    expect(requestText(request(full))).not.toContain(UNKNOWN);
  });

  it.each([
    [["addresses"], "namen en nummers", "adressen"],
    [["label_names", "numbers"], "namen en adressen", "nummers, namen van labels"],
    [
      ["contact"],
      "namen, postadressen en andere nummers dan telefoonnummers",
      "telefoonnummers en e-mailadressen",
    ],
    [
      ["addresses", "contact", "numbers"],
      "namen",
      "adressen, telefoonnummers en e-mailadressen, nummers",
    ],
  ])("does not call %o a code under Streng when it was readable", (shared, codes, readable) => {
    expect(requestText(request({ ...strict, shared }))).toBe(
      `${sent}, Streng. Wat Brievie herkende aan ${codes}, was een code. Leesbaar mee kon gaan: ${readable}. ${UNKNOWN}`,
    );
  });

  it("says under Volledig whether a BSN was a code, never that the whole text went", () => {
    const readable =
      "Leesbaar mee kon gaan: namen, afzender, adressen, telefoonnummers en e-mailadressen, nummers, namen van labels, de lijst van personen.";
    expect(requestText(request({ ...full, masked_counts: { bsn: 2 } }))).toBe(
      `${sent}, Volledig. Alleen een BSN werd een code. ${readable}`,
    );
    expect(requestText(request(full))).toBe(
      `${sent}, Volledig. Brievie maakte niets tot een code. ${readable}`,
    );
    expect(requestText(request({ ...full, outcome: "failed" }))).not.toMatch(WHOLE);
  });

  it("does not say that a failed request was sent, only that it can be", () => {
    const failed =
      "Geprobeerd op 23 december 2026 om 14:02 bij api.mistral.ai, Gemaskeerd. Geen bruikbaar antwoord. De tekst kan wel verstuurd zijn.";
    expect(requestText(request({ outcome: "failed" }))).toBe(
      `${failed} 6 gegevens waren een code.`,
    );
  });

  it("says that the AI on the own network read it", () => {
    expect(requestText(request({ ...full, host: "local", shared: [] }))).toBe(
      "Gelezen op 23 december 2026 om 14:02 door de AI op je eigen netwerk.",
    );
    expect(requestText(request({ ...full, host: "local", shared: [], outcome: "failed" }))).toBe(
      "Geprobeerd op 23 december 2026 om 14:02 met de AI op je eigen netwerk. Geen bruikbaar antwoord.",
    );
  });

  it("makes no claim about codes for a preset it does not know", () => {
    expect(requestText(request({ preset: "later" }))).toBe(`${sent}, later.`);
  });

  it("speaks English with an English date", () => {
    setLocale("en");
    // The time as the browser's region writes it: 14:02 or 2:02 PM.
    expect(requestText(request())).toMatch(
      /^Sent on .*December.*2026 at (14:02|2:02\s?PM) to api\.mistral\.ai, Masked\. 6 details were codes\.$/i,
    );
  });
});

/** The letter page for a member; counts how often the list is asked. */
function letterPage(answer: () => Response, letter: Document = documentDetail) {
  const asked = { count: 0, unread: (): boolean | undefined => undefined };
  server.use(
    asRole("member"),
    ...loggedInHandlers(),
    ...documentHandlers(letter),
    http.get(requestsUrl, () => {
      asked.count += 1;
      return answer();
    }),
  );
  const { queryClient } = renderApp(path);
  asked.unread = () =>
    queryClient.getQueryData(documentQuery(workspace.id, documentSummary.id).queryKey)?.unread;
  return asked;
}

async function open() {
  const summary = await screen.findByText(TITLE);
  await userEvent.setup().click(summary);
  return within(summary.closest("details") as HTMLElement);
}

describe("what went to the AI, on the letter page", () => {
  it("asks only when a member opens it, and lists every request", async () => {
    const asked = letterPage(
      () => HttpResponse.json([request({ created_at: at(5), outcome: "failed" }), request()]),
      { ...documentDetail, unread: true },
    );
    await screen.findByText(TITLE);
    // Opening the letter marks it read, and that asks an open list again: let it pass first.
    await waitFor(() => expect(asked.unread()).toBe(false));
    expect(asked.count).toBe(0);

    const part = await open();
    const items = await part.findAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent(/14:05.*De tekst kan wel verstuurd zijn\./);
    expect(items[1]).toHaveTextContent(
      "Verstuurd op 23 december 2026 om 14:02 naar api.mistral.ai, Gemaskeerd. 6 gegevens waren een code.",
    );
    expect(asked.count).toBe(1);
  });

  it("says of an empty list only what the log knows: a service may have read it before", async () => {
    letterPage(() => HttpResponse.json([]), {
      ...documentDetail,
      proposals: [
        {
          group: 0,
          field: "sender",
          value: "Gemeente",
          quote: "",
          confidence: "0.900",
          model: "m",
          needs_attention: false,
          deadline_rule: "",
          provider: "api.mistral.ai",
        },
      ],
    });
    const part = await open();
    expect(await part.findByText(NOT_IN_LOG)).toBeVisible();
    expect(part.queryByText(/niet naar een AI gestuurd|nooit/i)).not.toBeInTheDocument();
    expect(part.queryByRole("list")).not.toBeInTheDocument();
    expect(screen.getByText(/al gelezen door een AI-dienst op internet/)).toBeVisible();
  });

  it("makes no claim while the letter is read, and asks again when that is done", async () => {
    let status = "processing";
    let rows: Request[] = [];
    server.use(
      ...loggedInHandlers(),
      http.get(`*${API}/workspaces/${workspace.id}/documents/${documentSummary.id}`, () =>
        HttpResponse.json({ ...documentDetail, status }),
      ),
      http.get(requestsUrl, () => HttpResponse.json(rows)),
      ...documentHandlers(),
    );
    const { queryClient } = renderApp(path);
    const part = await open();
    expect(await part.findByText("Deze brief wordt nog gelezen.")).toBeVisible();
    expect(part.queryByText(NOT_IN_LOG)).not.toBeInTheDocument();

    status = "needs_review";
    rows = [request()];
    // Only the letter itself is asked again, as its own polling does.
    await queryClient.invalidateQueries({
      queryKey: documentQuery(workspace.id, documentSummary.id).queryKey,
      exact: true,
    });
    expect(await part.findByRole("listitem")).toHaveTextContent(/^Verstuurd op 23 december 2026/);
    expect(part.queryByText("Deze brief wordt nog gelezen.")).not.toBeInTheDocument();
  });

  it.each([
    [19, false],
    [20, true],
  ])("with %i rows says that these are the newest: %s", async (count, says) => {
    const rows = Array.from({ length: count }, (_, index) => request({ created_at: at(index) }));
    letterPage(() => HttpResponse.json(rows));
    const part = await open();
    expect(await part.findAllByRole("listitem")).toHaveLength(count);
    expect(part.queryAllByText("Je ziet de nieuwste 20.")).toHaveLength(says ? 1 : 0);
  });

  it.each([
    [404, "document_not_found", "Deze brief bestaat niet (meer)."],
    [401, "not_authenticated", "Log opnieuw in."],
  ])("shows the server's sentence on a %i and keeps the page", async (status, code, message) => {
    letterPage(() => HttpResponse.json(errorBody(code, message), { status }));
    const part = await open();
    expect(await part.findByRole("alert")).toHaveTextContent(message);
    expect(part.queryByText(NOT_IN_LOG)).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Niet naar AI" })).toBeInTheDocument();
  });

  it("is not there for an own document, which no AI reads", async () => {
    letterPage(() => HttpResponse.json([]), {
      ...documentDetail,
      kind: "document",
      title: "Paspoort",
    });
    await screen.findByText("Wie kan deze brief zien?");
    expect(screen.queryByText(TITLE)).not.toBeInTheDocument();
  });
});

describe("a letter that was read during a pause", () => {
  it("says that it was read without AI", async () => {
    letterPage(() => HttpResponse.json([]), { ...documentDetail, ai_kept_reason: "paused" });
    expect(await screen.findByText(PAUSED_READING)).toBeVisible();
  });

  it.each([
    ["it has no reason", { ai_kept_reason: "" }],
    ["reading failed", { ai_kept_reason: "paused", status: "failed" }],
  ])("says nothing of the kind when %s", async (_, change) => {
    letterPage(() => HttpResponse.json([]), { ...documentDetail, ...change });
    await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(screen.queryByText(PAUSED_READING)).not.toBeInTheDocument();
  });

  it("answers Wat ziet de AI? with the pause, and not with how it would be sent", async () => {
    server.use(
      // The page still holds the status from before the pause; the answer decides.
      ...aiHandlers("external", { host: "api.mistral.ai" }),
      ...loggedInHandlers(),
      http.get(
        `*${API}/workspaces/${workspace.id}/documents/${documentSummary.id}/ai-preview`,
        () =>
          HttpResponse.json({
            mode: "external",
            preset: "masked",
            sends: false,
            kept: "paused",
            text: "",
          }),
      ),
      ...documentHandlers(),
    );
    renderApp(path);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Wat ziet de AI?" }));
    const dialog = await screen.findByRole("dialog", { name: "Wat ziet de AI?" });
    expect(
      await within(dialog).findByText("De AI staat op pauze. Er gaat niets weg."),
    ).toBeVisible();
    expect(within(dialog).queryByText(/Zo zou Brievie deze brief nu/)).not.toBeInTheDocument();
  });
});
