/** "Niet naar AI" on the letter page: the switch, who may switch it off, and the badges. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import {
  API,
  aiHandlers,
  asRole,
  belasting,
  documentDetail,
  documentHandlers,
  documentSummary,
  errorBody,
  HttpResponse,
  http,
  labelHandlers,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";

type Document = components["schemas"]["DocumentOut"];
type DetailsIn = components["schemas"]["DocumentDetailsIn"];

const path = `/w/${workspace.id}/post/${documentSummary.id}`;
const detailsUrl = `*${API}/workspaces/${workspace.id}/documents/${documentSummary.id}/details`;

/** The letter page with `letter`; every PATCH is recorded and answers `answer(body)`. */
function letterPage(letter: Document, answer: (body: DetailsIn) => Document = () => letter) {
  const sent: DetailsIn[] = [];
  let current = letter;
  server.use(
    http.get(`*${API}/workspaces/${workspace.id}/documents/${documentSummary.id}`, () =>
      HttpResponse.json(current),
    ),
    http.patch(detailsUrl, async ({ request }) => {
      const body = (await request.json()) as DetailsIn;
      sent.push(body);
      current = answer(body);
      return HttpResponse.json(current);
    }),
  );
  return sent;
}

const proposal: Document["proposals"][number] = {
  group: 0,
  field: "sender",
  value: "Gemeente",
  quote: "",
  confidence: "0.900",
  model: "m",
  needs_attention: false,
  deadline_rule: "",
  provider: "",
};

const flagged: Document = { ...documentDetail, never_to_ai: true };

describe("Niet naar AI on a letter", () => {
  it("a member switches it on with one change and the letter shows the badge", async () => {
    server.use(asRole("member"), ...loggedInHandlers(), ...documentHandlers());
    const sent = letterPage(documentDetail, (body) => ({
      ...documentDetail,
      never_to_ai: body.never_to_ai === true,
      can_switch_off_never_to_ai: body.never_to_ai === true,
    }));
    const user = userEvent.setup();
    renderApp(path);
    const box = await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(box).not.toBeChecked();
    expect(box).toHaveAccessibleDescription(/^Als dit aan staat, stuurt Brievie deze brief niet/);
    await user.click(box);
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({ never_to_ai: true, title: "", remind_days: 0 });
    expect(sent[0]).not.toHaveProperty("retain_until");
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: "Niet naar AI" })).toBeChecked(),
    );
    const status = screen.getByText("Status").closest("div") as HTMLElement;
    expect(await within(status).findByText("Niet naar AI")).toBeVisible();
  });

  it("says that a service on the internet already read the letter", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    letterPage({ ...flagged, proposals: [{ ...proposal, provider: "api.mistral.ai" }] });
    renderApp(path);
    expect(
      await screen.findByText(/al gelezen door een AI-dienst op internet \(api\.mistral\.ai\)/),
    ).toBeVisible();
  });

  it.each(["plain", "local"])(
    "says nothing of the kind for a letter read by %s",
    async (provider) => {
      server.use(...loggedInHandlers(), ...documentHandlers());
      letterPage({ ...documentDetail, proposals: [{ ...proposal, provider }] });
      renderApp(path);
      await screen.findByRole("checkbox", { name: "Niet naar AI" });
      expect(screen.queryByText(/al gelezen door een AI-dienst/)).not.toBeInTheDocument();
    },
  );

  it.each([
    ["person", "een persoon in deze brief staat op Nooit naar AI"],
    ["sender", "deze afzender staat op Nooit naar AI"],
    ["subject_health", "deze brief gaat over gezondheid"],
    ["subject_debt", "deze brief gaat over schulden"],
    ["subject_justice", "deze brief gaat over politie of justitie"],
    ["scan_folder", "deze brief komt uit de scanmap"],
  ])("tells a member why no AI read it (%s)", async (code, reason) => {
    server.use(asRole("member"), ...loggedInHandlers(), ...documentHandlers());
    letterPage({ ...documentDetail, ai_kept_reason: code });
    renderApp(path);
    expect(await screen.findByText(`Gelezen zonder AI: ${reason}.`)).toBeVisible();
  });

  it.each([
    ["an unknown code", { ai_kept_reason: "later_code" }],
    ["a failed letter", { ai_kept_reason: "person", status: "failed" }],
  ])("says nothing of the kind for %s", async (_, letter) => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    letterPage({ ...documentDetail, ...letter });
    renderApp(path);
    await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(screen.queryByText(/^Gelezen zonder AI/)).not.toBeInTheDocument();
  });

  it("is locked, with the reason, for a member who did not switch it on", async () => {
    server.use(asRole("member"), ...loggedInHandlers(), ...documentHandlers());
    letterPage({ ...flagged, can_switch_off_never_to_ai: false });
    renderApp(path);
    const box = await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(box).toBeChecked();
    expect(box).toBeDisabled();
    expect(box).toHaveAccessibleDescription(
      "Alleen wie dit aanzette of een beheerder kan het weer uitzetten.",
    );
  });

  it("whoever may switch it off does so with one change", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    const sent = letterPage({ ...flagged, can_switch_off_never_to_ai: true }, () => documentDetail);
    const user = userEvent.setup();
    renderApp(path);
    const box = await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(box).toBeEnabled();
    await user.click(box);
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]?.never_to_ai).toBe(false);
    await waitFor(() =>
      expect(screen.getByRole("checkbox", { name: "Niet naar AI" })).not.toBeChecked(),
    );
  });

  it("shows the server's sentence when it refuses", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    letterPage(documentDetail);
    server.use(
      http.patch(detailsUrl, () =>
        HttpResponse.json(errorBody("forbidden", "Je mag dit niet doen in deze werkruimte."), {
          status: 403,
        }),
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("checkbox", { name: "Niet naar AI" }));
    expect(await screen.findByText("Je mag dit niet doen in deze werkruimte.")).toBeVisible();
  });

  it("is read-only for a viewer", async () => {
    server.use(asRole("viewer"), ...loggedInHandlers(), ...documentHandlers());
    renderApp(path);
    const box = await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(box).toBeDisabled();
    expect(box).toHaveAccessibleDescription("Je kunt dit niet veranderen.");
  });

  it("is not there for an own document, which no AI reads", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, kind: "document", title: "Paspoort" }),
    );
    renderApp(path);
    await screen.findByRole("heading", { name: "Paspoort" });
    expect(screen.queryByRole("checkbox", { name: "Niet naar AI" })).not.toBeInTheDocument();
  });
});

describe("the badge", () => {
  it("says a private letter does not go to an AI service on the internet", async () => {
    server.use(
      ...aiHandlers("external", { supplier: "mistral", host: "api.mistral.ai" }),
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, visibility: "restricted", reader_names: ["Anne"] }),
    );
    renderApp(path);
    expect(await screen.findByText("Privé: niet naar AI op internet")).toBeVisible();
  });

  it("says nothing of the kind while a local AI may read the private letter", async () => {
    server.use(
      ...aiHandlers("local"),
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, visibility: "restricted", reader_names: ["Anne"] }),
    );
    renderApp(path);
    await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(screen.queryByText("Privé: niet naar AI op internet")).not.toBeInTheDocument();
  });

  it("names Niet naar AI first when the private letter is marked too", async () => {
    server.use(
      ...aiHandlers("external"),
      ...loggedInHandlers(),
      ...documentHandlers({ ...flagged, visibility: "restricted", reader_names: ["Anne"] }),
    );
    renderApp(path);
    await screen.findByRole("checkbox", { name: "Niet naar AI" });
    await waitFor(() => expect(screen.getAllByText("Niet naar AI")).toHaveLength(2));
    expect(screen.queryByText("Privé: niet naar AI op internet")).not.toBeInTheDocument();
  });

  it("says a letter with a label that never goes to the AI is kept from it", async () => {
    server.use(
      ...aiHandlers("external"),
      ...labelHandlers([{ ...belasting, never_to_ai: true }]),
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, label_ids: [belasting.id] }),
    );
    renderApp(path);
    expect(await screen.findByText("Nooit naar AI (label)")).toBeVisible();
    expect(screen.getByRole("checkbox", { name: "Niet naar AI" })).not.toBeChecked();
  });

  it("says nothing of labels while none of the letter's labels is marked", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, label_ids: [belasting.id] }),
    );
    renderApp(path);
    await screen.findByRole("checkbox", { name: "Niet naar AI" });
    expect(screen.queryByText("Nooit naar AI (label)")).not.toBeInTheDocument();
  });
});
