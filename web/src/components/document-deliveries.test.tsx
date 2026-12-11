import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  API,
  asRole,
  documentDetail,
  documentHandlers,
  documentSummary,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";

const path = `/w/${workspace.id}/post/${documentSummary.id}`;
const base = `*${API}/workspaces/${workspace.id}/documents/${documentSummary.id}`;
const paperless = {
  id: "9a8b7c6d-5e4f-4321-8765-0123456789ab",
  kind: "paperless",
  name: "Archief",
};

function delivery(state: string, more: Record<string, unknown> = {}) {
  return {
    id: `d-${state}`,
    kind: "paperless",
    integration_id: paperless.id,
    integration_name: "Archief",
    state,
    failure_code: "",
    in_paperless: false,
    link: "",
    created_at: "2026-12-09T10:00:00Z",
    finished_at: null,
    ...more,
  };
}

function listing(deliveries: unknown[], targets: unknown[] = [paperless]) {
  return http.get(`${base}/deliveries`, () => HttpResponse.json({ deliveries, targets }));
}

describe("Naar Paperless on the letter page", () => {
  it("sends a letter as the member and shows that it waits", async () => {
    let sent: unknown = null;
    let rows: unknown[] = [];
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers(),
      http.get(`${base}/deliveries`, () =>
        HttpResponse.json({ deliveries: rows, targets: [paperless] }),
      ),
      http.post(`${base}/send`, async ({ request }) => {
        sent = await request.json();
        rows = [delivery("waiting")];
        return HttpResponse.json(delivery("waiting"), { status: 202 });
      }),
    );
    renderApp(path);
    await userEvent.click(await screen.findByRole("button", { name: "Naar Paperless" }));
    const list = await screen.findByRole("list", { name: "Waar deze brief heen ging" });
    expect(within(list).getByText(/Wacht om verstuurd te worden/)).toBeInTheDocument();
    expect(sent).toEqual({ integration_id: paperless.id, private_confirmed: false, again: false });
    // Waiting: no second button for the same integration.
    expect(screen.queryByRole("button", { name: "Naar Paperless" })).not.toBeInTheDocument();
  });

  it("asks before a private letter goes, and sends the member's yes", async () => {
    let sent: unknown = null;
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers({ ...documentDetail, visibility: "restricted" }),
      listing([]),
      http.post(`${base}/send`, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json(delivery("waiting"), { status: 202 });
      }),
    );
    renderApp(path);
    await userEvent.click(await screen.findByRole("button", { name: "Naar Paperless" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Privé brief versturen?" });
    expect(
      within(dialog).getByText("Deze brief is privé. In Paperless ziet iedereen met toegang hem."),
    ).toBeInTheDocument();
    expect(sent).toBeNull();
    await userEvent.click(within(dialog).getByRole("button", { name: "Toch versturen" }));
    await waitFor(() =>
      expect(sent).toEqual({ integration_id: paperless.id, private_confirmed: true, again: false }),
    );
  });

  it("asks after all when the letter turned private since the page loaded", async () => {
    const bodies: unknown[] = [];
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers(),
      listing([]),
      http.post(`${base}/send`, async ({ request }) => {
        const body = (await request.json()) as { private_confirmed: boolean };
        bodies.push(body);
        if (!body.private_confirmed) {
          return HttpResponse.json(
            {
              code: "document_private_needs_confirm",
              message: "Deze brief is privé. In Paperless ziet iedereen met toegang hem.",
            },
            { status: 409 },
          );
        }
        return HttpResponse.json(delivery("waiting"), { status: 202 });
      }),
    );
    renderApp(path);
    await userEvent.click(await screen.findByRole("button", { name: "Naar Paperless" }));
    const dialog = await screen.findByRole("alertdialog", { name: "Privé brief versturen?" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Toch versturen" }));
    await waitFor(() => expect(bodies).toHaveLength(2));
  });

  it("shows each state and offers to send again", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers(),
      listing([
        delivery("sent", { id: "a", in_paperless: true }),
        delivery("failed", { id: "b", failure_code: "paperless_consume_failed" }),
        delivery("skipped", { id: "c", failure_code: "no_longer_allowed" }),
        delivery("sent", { id: "d" }),
        delivery("sent", { id: "e", failure_code: "paperless_unconfirmed" }),
      ]),
    );
    renderApp(path);
    const list = await screen.findByRole("list", { name: "Waar deze brief heen ging" });
    const lines = within(list)
      .getAllByRole("listitem")
      .map((item) => item.textContent);
    expect(lines).toEqual([
      "Archief: In Paperless",
      "Archief: Versturen mislukt: Paperless kon het bestand niet verwerken.",
      "Archief: Niet verstuurd: Er is geen toestemming meer voor dit adres.",
      "Archief: Wordt verwerkt in Paperless",
      "Archief: Verstuurd, niet bevestigd door Paperless",
    ]);
    expect(within(list).queryByRole("link")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Opnieuw sturen" })).toBeInTheDocument();
  });

  it("shows a rule's webhook delivery as sent, not as in Paperless", async () => {
    server.use(
      ...loggedInHandlers(),
      ...documentHandlers(),
      listing(
        [delivery("sent", { kind: "webhook", integration_id: null, integration_name: "Tickets" })],
        [],
      ),
    );
    renderApp(path);
    expect(await screen.findByText("Tickets: Verstuurd")).toBeInTheDocument();
  });

  it("links to the document in Paperless where the server gives the link", async () => {
    const link = "https://paperless.thuis.lan/documents/42/details";
    server.use(
      asRole("admin"),
      ...loggedInHandlers(),
      ...documentHandlers(),
      listing([delivery("sent", { in_paperless: true, link })]),
    );
    renderApp(path);
    expect(await screen.findByRole("link", { name: "bekijken" })).toHaveAttribute("href", link);
  });

  it("shows a viewer where the letter went, without a button", async () => {
    server.use(
      asRole("viewer"),
      ...loggedInHandlers(),
      ...documentHandlers(),
      listing([delivery("sent", { in_paperless: true })], []),
    );
    renderApp(path);
    expect(await screen.findByText("Archief: In Paperless")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Paperless|Opnieuw/ })).not.toBeInTheDocument();
  });

  it("shows nothing when there is nothing to send to", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers(), listing([], []));
    renderApp(path);
    await screen.findByRole("button", { name: /Op naam van/ });
    expect(screen.queryByRole("heading", { name: "Verstuurd" })).not.toBeInTheDocument();
  });
});
