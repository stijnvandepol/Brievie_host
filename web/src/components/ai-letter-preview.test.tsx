/** "Wat ziet de AI?" on the letter page: asked on press, the request as sent, or why not. */
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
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

type Preview = components["schemas"]["AiRequestPreviewOut"];

const path = `/w/${workspace.id}/post/${documentSummary.id}`;
const previewUrl = `*${API}/workspaces/${workspace.id}/documents/${documentSummary.id}/ai-preview`;

const sent: Preview = {
  mode: "external",
  preset: "masked",
  sends: true,
  kept: "",
  text: "Belastingdienst\nBeste [PERSOON_1],\nBetaal € 120 naar [IBAN_1] vóór 1 januari.",
  persons: [{ alias: "P1", name: "[PERSOON_1]", also: ["[PERSOON_1]"] }],
  labels: [{ alias: "L1", name: "Belasting" }],
  masked_counts: { names: 2, addresses: 0, contact: 0, numbers: 1, bsn: 0 },
  found_counts: {},
};

/** The letter page with AI in `mode`; `answer` is the preview; counts how often it is asked. */
function letterWithPreview(answer: Preview | (() => Response), mode = "external") {
  const asked = { count: 0 };
  server.use(
    asRole("member"),
    ...aiHandlers(mode),
    ...loggedInHandlers(),
    ...documentHandlers(),
    http.get(previewUrl, () => {
      asked.count += 1;
      return typeof answer === "function" ? answer() : HttpResponse.json(answer);
    }),
  );
  return asked;
}

async function openPreview() {
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Wat ziet de AI?" }));
  return { user, dialog: await screen.findByRole("dialog", { name: "Wat ziet de AI?" }) };
}

describe("Wat ziet de AI? on a letter", () => {
  it("shows a member the text, the codes and the lists as they would go, asked only on press", async () => {
    const asked = letterWithPreview(sent);
    renderApp(path);
    await screen.findByRole("button", { name: "Wat ziet de AI?" });
    expect(asked.count).toBe(0);

    const { user, dialog } = await openPreview();
    expect(
      await within(dialog).findByText(
        "De laatste controle vond niets meer dat Brievie herkent en een code moest worden. Een naam die Brievie niet kent, kan blijven staan. Zo zou de brief naar de AI-dienst gaan.",
      ),
    ).toBeVisible();
    expect(
      within(dialog).getByText(/^Zo zou Brievie deze brief nu naar de AI sturen/),
    ).toBeVisible();
    expect(within(dialog).getByText("Privacy-instelling: Gemaskeerd.")).toBeVisible();
    expect(within(dialog).getByText("Vervangen door een code: namen 2, nummers 1.")).toBeVisible();
    const codes = within(dialog).getAllByText("[PERSOON_1]", { selector: "mark" });
    expect(codes[0]).toHaveClass("ai-tag-name");
    expect(within(dialog).getAllByText("[IBAN_1]", { selector: "mark" })[0]).toHaveClass(
      "ai-tag-number",
    );
    expect(
      within(dialog).getByRole("heading", { name: "De tekst zoals hij weggaat" }),
    ).toBeVisible();
    expect(within(dialog).getByRole("heading", { name: "Personen die meegaan" })).toBeVisible();
    expect(within(dialog).getByText("Belasting")).toBeVisible();
    expect(asked.count).toBe(1);

    await user.click(within(dialog).getByRole("button", { name: "Sluiten" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it.each([
    // The letter is not private (yet): a rule would make it so, a proposed Zorg label say.
    ["excluded_private", /Deze brief is nu niet privé\. Een regel maakt hem waarschijnlijk privé/],
    ["excluded_flag", /Deze brief staat op Niet naar AI/],
    ["excluded_label", /een label dat op Nooit naar AI staat/],
    ["no_consent", /Er is nog geen akkoord voor deze AI-dienst/],
    [
      "person",
      /^Brievie stuurt deze brief naar geen enkele AI: een persoon in deze brief staat op Nooit naar AI\. Er gaat niets weg\.$/,
    ],
    ["sender", /: deze afzender staat op Nooit naar AI\. Er gaat niets weg\.$/],
    ["subject_health", /: deze brief gaat over gezondheid\./],
    ["subject_debt", /: deze brief gaat over schulden\./],
    ["subject_justice", /: deze brief gaat over politie of justitie\./],
    ["scan_folder", /: deze brief komt uit de scanmap\./],
    ["something_new", /Brievie stuurt deze brief nu niet naar een AI/],
  ])("says nothing would be sent when the letter is kept back (%s)", async (kept, reason) => {
    letterWithPreview({ mode: "external", preset: "masked", sends: false, kept, text: "" });
    renderApp(path);
    const { dialog } = await openPreview();
    expect(await within(dialog).findByText(reason)).toBeVisible();
    expect(
      within(dialog).queryByRole("heading", { name: /De tekst zoals hij/ }),
    ).not.toBeInTheDocument();
    expect(within(dialog).queryByText(/Vervangen door een code/)).not.toBeInTheDocument();
  });

  it("shows what the last check still found when it would stop the letter", async () => {
    letterWithPreview({
      ...sent,
      sends: false,
      kept: "blocked_by_guard",
      text: "Beste Jan, betaal naar [IBAN_1].",
      found_counts: { names: 1, numbers: 0, bsn: 0 },
    });
    renderApp(path);
    const { dialog } = await openPreview();
    expect(
      await within(dialog).findByText(/De laatste controle vond nog gegevens die niet weg mogen/),
    ).toBeVisible();
    expect(within(dialog).getByText("Nog gevonden: namen 1.")).toBeVisible();
    expect(
      within(dialog).getByRole("heading", { name: "De tekst zoals hij weg zou gaan" }),
    ).toBeVisible();
  });

  it("says a local AI reads the letter on the own network", async () => {
    letterWithPreview(
      { ...sent, mode: "local", preset: "full", masked_counts: { bsn: 0 } },
      "local",
    );
    renderApp(path);
    const { dialog } = await openPreview();
    expect(
      await within(dialog).findByText(
        /De AI op je eigen netwerk leest deze tekst\. Er gaat niets naar internet/,
      ),
    ).toBeVisible();
    expect(within(dialog).queryByText(/Privacy-instelling/)).not.toBeInTheDocument();
  });

  it("shows the server's refusal", async () => {
    letterWithPreview(() =>
      HttpResponse.json(errorBody("document_not_found", "Deze brief bestaat niet (meer)."), {
        status: 404,
      }),
    );
    renderApp(path);
    const { dialog } = await openPreview();
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Deze brief bestaat niet (meer).",
    );
  });

  it("is not offered while AI is off", async () => {
    const asked = letterWithPreview(sent, "off");
    renderApp(path);
    await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(screen.queryByRole("button", { name: "Wat ziet de AI?" })).not.toBeInTheDocument();
    expect(asked.count).toBe(0);
  });

  it("is not offered on an own document, which no AI reads", async () => {
    server.use(
      ...aiHandlers("external"),
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, kind: "document", title: "Paspoort" }),
    );
    renderApp(path);
    await screen.findByRole("heading", { name: "Paspoort" });
    expect(screen.queryByRole("button", { name: "Wat ziet de AI?" })).not.toBeInTheDocument();
  });
});
