/** What went to the AI, per letter: asked on open, in plain words, on the letter page. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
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
const PAUSED_READING = "Gelezen zonder AI: de AI stond op pauze.";

/** 14:02 on the clock of whoever runs the test, whatever the time zone. */
const at = (minute = 2) => new Date(2026, 11, 23, 14, minute).toISOString();

function request(extra: Partial<Request> = {}): Request {
  return {
    created_at: at(),
    host: "api.mistral.ai",
    model: "mistral-small-latest",
    preset: "masked",
    outcome: "sent",
    masked_counts: { names: 3, addresses: 2, contact: 0, numbers: 1, bsn: 0 },
    shared: [],
    ...extra,
  };
}

describe("one request in words", () => {
  const sent = "Verstuurd op 23 december 2026 om 14:02 naar api.mistral.ai";

  it("counts the codes under Gemaskeerd", () => {
    expect(requestText(request())).toBe(`${sent}, Gemaskeerd. 6 gegevens waren een code.`);
    expect(requestText(request({ masked_counts: { names: 1 } }))).toBe(
      `${sent}, Gemaskeerd. 1 gegeven was een code.`,
    );
    expect(requestText(request({ masked_counts: { names: 0, bsn: 0 } }))).toBe(
      `${sent}, Gemaskeerd. Brievie herkende niets dat een code moest worden.`,
    );
  });

  it("says what could go along readable, never that nothing did", () => {
    expect(requestText(request({ shared: ["contact", "label_names", "persons", "sender"] }))).toBe(
      // The list of persons holds codes under Gemaskeerd.
      `${sent}, Gemaskeerd. 6 gegevens waren een code. Leesbaar mee kon gaan: afzender, telefoonnummers en e-mailadressen, namen van labels.`,
    );
    for (const shared of [[], ["persons"], undefined]) {
      expect(requestText(request({ shared }))).not.toMatch(/[Ll]eesbaar/);
    }
  });

  it("gives no number under Streng", () => {
    expect(requestText(request({ preset: "strict", masked_counts: {}, shared: ["persons"] }))).toBe(
      `${sent}, Streng. Wat Brievie herkende aan namen, adressen en nummers, was een code.`,
    );
  });

  it.each([
    [["addresses", "persons"], "namen en nummers", "adressen"],
    [["numbers"], "namen en adressen", "nummers"],
    [["contact"], "namen, adressen en nummers", "telefoonnummers en e-mailadressen"],
    [
      ["addresses", "contact", "numbers"],
      "namen",
      "adressen, telefoonnummers en e-mailadressen, nummers",
    ],
  ])("does not call %o a code under Streng when it was readable", (shared, codes, readable) => {
    expect(requestText(request({ preset: "strict", masked_counts: {}, shared }))).toBe(
      `${sent}, Streng. Wat Brievie herkende aan ${codes}, was een code. Leesbaar mee kon gaan: ${readable}.`,
    );
  });

  it("claims only the names under Streng for a row that does not say what was readable", () => {
    expect(requestText(request({ preset: "strict", masked_counts: {}, shared: [] }))).toBe(
      `${sent}, Streng. Wat Brievie herkende aan namen, was een code.`,
    );
  });

  it("says under Volledig that only a BSN was a code, or that all of it went", () => {
    const full = { preset: "full", shared: ["names", "sender", "persons"] };
    const readable = "Leesbaar mee kon gaan: namen, afzender, de lijst van personen.";
    expect(requestText(request({ ...full, masked_counts: { bsn: 2 } }))).toBe(
      `${sent}, Volledig. Alleen een BSN werd een code. ${readable}`,
    );
    expect(requestText(request({ ...full, masked_counts: { bsn: 0 } }))).toBe(
      `${sent}, Volledig. De hele tekst ging mee. ${readable}`,
    );
  });

  it("does not say that a failed request was sent, only that it can be", () => {
    const failed =
      "Geprobeerd op 23 december 2026 om 14:02 bij api.mistral.ai, Gemaskeerd. Geen bruikbaar antwoord. De tekst kan wel verstuurd zijn.";
    expect(requestText(request({ outcome: "failed" }))).toBe(
      `${failed} 6 gegevens waren een code.`,
    );
    expect(
      requestText(request({ outcome: "failed", preset: "full", masked_counts: { bsn: 0 } })),
    ).toMatch(/De tekst kan wel verstuurd zijn\. Het ging om de hele tekst\.$/);
  });

  it("says that the AI on the own network read it", () => {
    expect(requestText(request({ host: "local", preset: "full", masked_counts: { bsn: 0 } }))).toBe(
      "Gelezen op 23 december 2026 om 14:02 door de AI op je eigen netwerk.",
    );
    expect(requestText(request({ host: "local", outcome: "failed" }))).toBe(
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
  const asked = { count: 0 };
  server.use(
    asRole("member"),
    ...loggedInHandlers(),
    ...documentHandlers(letter),
    http.get(requestsUrl, () => {
      asked.count += 1;
      return answer();
    }),
  );
  renderApp(path);
  return asked;
}

async function open() {
  const summary = await screen.findByText(TITLE);
  await userEvent.setup().click(summary);
  return within(summary.closest("details") as HTMLElement);
}

describe("what went to the AI, on the letter page", () => {
  it("asks only when a member opens it, and lists every request", async () => {
    const asked = letterPage(() =>
      HttpResponse.json([request({ created_at: at(5), outcome: "failed" }), request()]),
    );
    await screen.findByText(TITLE);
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

  it("speaks of the last 180 days when there is nothing, never of never", async () => {
    letterPage(() => HttpResponse.json([]));
    const part = await open();
    expect(
      await part.findByText("In de laatste 180 dagen is deze brief niet naar een AI gestuurd."),
    ).toBeVisible();
    expect(part.queryByRole("list")).not.toBeInTheDocument();
    expect(part.queryByText(/nooit/i)).not.toBeInTheDocument();
  });

  it.each([
    [404, "document_not_found", "Deze brief bestaat niet (meer)."],
    [401, "not_authenticated", "Log opnieuw in."],
  ])("shows the server's sentence on a %i and keeps the page", async (status, code, message) => {
    letterPage(() => HttpResponse.json(errorBody(code, message), { status }));
    const part = await open();
    expect(await part.findByRole("alert")).toHaveTextContent(message);
    expect(part.queryByText(/laatste 180 dagen/)).not.toBeInTheDocument();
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
      ...aiHandlers("external", { host: "api.mistral.ai", paused: true }),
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
