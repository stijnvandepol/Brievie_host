import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  API,
  errorBody,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  ticketsHook,
  workspace,
} from "../test-utils";

const path = `/w/${workspace.id}/instellingen/koppelingen`;
const settingsPath = `/w/${workspace.id}/instellingen`;
const base = `*${API}/workspaces/${workspace.id}`;
const SECRET = "made-up-webhook-secret-for-the-page-test";

type Body = Record<string, unknown>;

function hookServer(initial = [ticketsHook]) {
  const state = {
    list: initial,
    previews: [] as Body[],
    creates: [] as Body[],
    tests: 0,
    renews: 0,
    deletes: [] as string[],
    patches: [] as Body[],
  };
  server.use(
    ...loggedInHandlers(),
    http.get(`${base}/settings`, () => HttpResponse.json({ allow_member_export: true })),
    http.get(`${base}/integrations`, () => HttpResponse.json(state.list)),
    http.post(`${base}/integrations/preview`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.previews.push(body);
      return HttpResponse.json({
        address: body.address,
        host: "tickets.kantoor.lan",
        needs_consent: true,
        notice:
          "Brievie stuurt een bericht naar tickets.kantoor.lan als een regel dat zegt. Daarin staan alleen nummers en een link naar de brief, geen afzender, geen soort en geen inhoud.",
      });
    }),
    http.post(`${base}/integrations`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.creates.push(body);
      const made = { ...ticketsHook, id: "c5555555-5555-4555-8555-555555555555", name: "Kantoor" };
      state.list = [...state.list, made];
      return HttpResponse.json(
        { integration: made, webhook_secret: SECRET },
        { status: 201, headers: { "Cache-Control": "no-store" } },
      );
    }),
    http.post(`${base}/integrations/:id/test`, () => {
      state.tests += 1;
      return HttpResponse.json({ queued: true }, { status: 202 });
    }),
    http.post(`${base}/integrations/:id/renew-secret`, () => {
      state.renews += 1;
      return HttpResponse.json({ integration: ticketsHook, webhook_secret: SECRET });
    }),
    http.patch(`${base}/integrations/:id`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.patches.push(body);
      const restarted = { ...ticketsHook, state: "active", consent_in_force: true };
      state.list = [restarted];
      return HttpResponse.json({ integration: restarted, webhook_secret: "" });
    }),
    http.delete(`${base}/integrations/:id`, ({ params }) => {
      state.deletes.push(String(params.id));
      state.list = [];
      return new HttpResponse(null, { status: 204 });
    }),
  );
  return state;
}

describe("Koppelingen", () => {
  it("is offered to an admin on the settings page", async () => {
    hookServer();
    renderApp(settingsPath);
    expect(await screen.findByRole("link", { name: "Koppelingen" })).toHaveAttribute("href", path);
  });

  it("is not offered to a member", async () => {
    hookServer();
    server.use(
      http.get(`*${API}/workspaces`, () => HttpResponse.json([{ ...workspace, role: "member" }])),
    );
    renderApp(settingsPath);
    expect(await screen.findByRole("link", { name: "Wie kan mijn post zien?" })).toBeVisible();
    expect(screen.queryByRole("link", { name: "Koppelingen" })).not.toBeInTheDocument();
  });

  it("adds a webhook after the consent and shows its secret once", async () => {
    const state = hookServer([]);
    const user = userEvent.setup();
    renderApp(path);
    expect(await screen.findByText("Er zijn nog geen koppelingen.")).toBeVisible();
    const form = within(screen.getByRole("region", { name: "Webhook toevoegen" }));
    await user.type(form.getByRole("textbox", { name: "Naam" }), "Kantoor");
    await user.type(
      form.getByRole("textbox", { name: "Adres" }),
      "https://tickets.kantoor.lan/hook",
    );
    await user.click(form.getByRole("button", { name: "Verder" }));
    const dialog = await screen.findByRole("alertdialog", {
      name: "Versturen naar tickets.kantoor.lan?",
    });
    expect(within(dialog).getByText(/geen afzender, geen soort en geen inhoud/)).toBeVisible();
    const save = within(dialog).getByRole("button", { name: "Opslaan" });
    expect(save).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: "Ik ga akkoord" }));
    await user.click(save);
    expect(await screen.findByRole("textbox", { name: "Geheim" })).toHaveValue(SECRET);
    expect(screen.getByText(/Je ziet dit geheim maar één keer\./)).toBeVisible();
    expect(screen.getByRole("button", { name: "Kopieer" })).toBeVisible();
    expect(state.previews).toEqual([
      { kind: "webhook", address: "https://tickets.kantoor.lan/hook", plain_http: false },
    ]);
    expect(state.creates).toEqual([
      {
        kind: "webhook",
        name: "Kantoor",
        address: "https://tickets.kantoor.lan/hook",
        plain_http: false,
        ca_pem: "",
        consent_address: "https://tickets.kantoor.lan/hook",
        token: "",
      },
    ]);
    await user.click(screen.getByRole("button", { name: "Klaar" }));
    expect(screen.queryByRole("textbox", { name: "Geheim" })).not.toBeInTheDocument();
  });

  it("shows the server's sentence for an address Brievie may not use", async () => {
    hookServer([]);
    server.use(
      http.post(`${base}/integrations/preview`, () =>
        HttpResponse.json(errorBody("address_refused", "Dit adres mag Brievie niet gebruiken."), {
          status: 422,
        }),
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    const form = within(await screen.findByRole("region", { name: "Webhook toevoegen" }));
    await user.type(form.getByRole("textbox", { name: "Naam" }), "Lokaal");
    await user.type(form.getByRole("textbox", { name: "Adres" }), "https://127.0.0.1/");
    await user.click(form.getByRole("button", { name: "Verder" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Dit adres mag Brievie niet gebruiken.",
    );
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
  });

  it("tests, renews the secret and removes a webhook", async () => {
    const state = hookServer();
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Test: Tickets" }));
    expect(await screen.findByText(/Brievie stuurt een test\./)).toBeVisible();
    expect(state.tests).toBe(1);
    await user.click(screen.getByRole("button", { name: "Nieuw geheim: Tickets" }));
    // Asked first: the old secret stops at once (review of PR #129, N10).
    const renewDialog = await screen.findByRole("alertdialog", {
      name: "Nieuw geheim voor Tickets?",
    });
    expect(state.renews).toBe(0);
    await user.click(within(renewDialog).getByRole("button", { name: "Nieuw geheim" }));
    expect(await screen.findByRole("textbox", { name: "Geheim" })).toHaveValue(SECRET);
    expect(state.renews).toBe(1);
    await user.click(screen.getByRole("button", { name: "Klaar" }));
    expect(screen.queryByRole("textbox", { name: "Geheim" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Verwijderen: Tickets" }));
    const dialog = await screen.findByRole("alertdialog", {
      name: "Koppeling Tickets verwijderen?",
    });
    await user.click(within(dialog).getByRole("button", { name: "Verwijderen" }));
    await waitFor(() => expect(state.deletes).toEqual([ticketsHook.id]));
    expect(await screen.findByText("Er zijn nog geen koppelingen.")).toBeVisible();
  });

  it("starts a paused webhook again only after the consent is given again", async () => {
    const state = hookServer([{ ...ticketsHook, state: "paused", consent_in_force: false }]);
    const user = userEvent.setup();
    renderApp(path);
    expect(await screen.findByRole("button", { name: "Test: Tickets" })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Opnieuw akkoord geven: Tickets" }));
    const dialog = await screen.findByRole("alertdialog", {
      name: "Versturen naar tickets.kantoor.lan?",
    });
    expect(state.previews).toEqual([
      {
        kind: "webhook",
        address: ticketsHook.address,
        plain_http: false,
        integration_id: ticketsHook.id,
      },
    ]);
    const save = within(dialog).getByRole("button", { name: "Opslaan" });
    expect(save).toBeDisabled();
    await user.click(within(dialog).getByRole("checkbox", { name: "Ik ga akkoord" }));
    await user.click(save);
    await waitFor(() => expect(state.patches).toEqual([{ consent_address: ticketsHook.address }]));
    expect(await screen.findByRole("button", { name: "Test: Tickets" })).toBeEnabled();
    expect(
      screen.queryByRole("button", { name: "Opnieuw akkoord geven: Tickets" }),
    ).not.toBeInTheDocument();
  });

  it("explains a failure, also when Brievie could not check its own addresses", async () => {
    hookServer([
      {
        ...ticketsHook,
        last_failure_code: "own_addresses_unknown",
        last_failure_at: "2026-12-09T10:00:00Z",
        waiting_count: 3,
      },
    ]);
    renderApp(path);
    expect(
      await screen.findByText(/Brievie kon niet nagaan of het adres naar Brievie zelf wijst/),
    ).toBeVisible();
    expect(screen.getByText("3 brieven wachten")).toBeVisible();
  });

  it("never shows a secret in the list", async () => {
    hookServer();
    renderApp(path);
    expect(await screen.findByRole("heading", { name: "Tickets" })).toBeVisible();
    expect(screen.queryByRole("textbox", { name: "Geheim" })).not.toBeInTheDocument();
  });

  it("adds Paperless with its API key, which is never shown again", async () => {
    const state = hookServer([]);
    server.use(
      http.post(`${base}/integrations`, async ({ request }) => {
        const body = (await request.json()) as Body;
        state.creates.push(body);
        const made = { ...ticketsHook, kind: "paperless", name: "Archief" };
        state.list = [made];
        return HttpResponse.json({ integration: made, webhook_secret: "" }, { status: 201 });
      }),
    );
    const user = userEvent.setup();
    renderApp(path);
    const form = within(await screen.findByRole("region", { name: "Paperless toevoegen" }));
    await user.type(form.getByRole("textbox", { name: "Naam" }), "Archief");
    await user.type(form.getByRole("textbox", { name: "Adres" }), "https://paperless.thuis.lan/");
    const next = form.getByRole("button", { name: "Verder" });
    expect(next).toBeDisabled();
    await user.type(form.getByLabelText("API-sleutel van Paperless"), "made-up-paperless-key");
    await user.click(next);
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("checkbox", { name: "Ik ga akkoord" }));
    await user.click(within(dialog).getByRole("button", { name: "Opslaan" }));
    await waitFor(() => expect(state.creates).toHaveLength(1));
    expect(state.previews).toEqual([
      { kind: "paperless", address: "https://paperless.thuis.lan/", plain_http: false },
    ]);
    expect(state.creates[0]).toMatchObject({ kind: "paperless", token: "made-up-paperless-key" });
    expect(await screen.findByRole("heading", { name: "Archief" })).toBeVisible();
    // No secret to show once, and the key is gone from the form.
    expect(screen.queryByRole("textbox", { name: "Geheim" })).not.toBeInTheDocument();
    expect(form.getByLabelText("API-sleutel van Paperless")).toHaveValue("");
    expect(document.body.textContent).not.toContain("made-up-paperless-key");
  });
});
