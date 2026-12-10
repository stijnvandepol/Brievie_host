import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  API,
  documentHandlers,
  errorBody,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  user,
  workspace,
  workspaceHandlers,
} from "../test-utils";

const serverAdmin = { ...user, is_server_admin: true };
const PATH = "/server/nieuwe-werkruimte";
const created = {
  id: "9a8b7c6d-5e4f-4a3b-8c2d-1e0f9a8b7777",
  name: "Werk",
  kind: "business",
  role: "admin",
};

async function openAccountMenu() {
  const u = userEvent.setup();
  await u.click(await screen.findByRole("button", { name: "Account" }));
  return screen.findByRole("dialog", { name: "Account" });
}

describe("new workspace", () => {
  it("is only in a server admin's menu", async () => {
    server.use(
      http.get(`*${API}/me`, () => HttpResponse.json(serverAdmin)),
      ...loggedInHandlers(),
    );
    renderApp("/koppel-app");
    const menu = await openAccountMenu();
    expect(within(menu).getByRole("link", { name: "Nieuwe werkruimte" })).toHaveAttribute(
      "href",
      PATH,
    );
  });

  it("is not in anybody else's menu", async () => {
    server.use(...loggedInHandlers());
    renderApp("/koppel-app");
    const menu = await openAccountMenu();
    expect(
      within(menu).queryByRole("link", { name: "Nieuwe werkruimte" }),
    ).not.toBeInTheDocument();
  });

  it("is not opened by a member who is no server admin", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    const { router } = renderApp(PATH);
    await waitFor(() => expect(router.state.location.pathname).not.toBe(PATH));
    expect(screen.queryByRole("heading", { level: 1, name: "Nieuwe werkruimte" })).toBeNull();
  });

  it("steers an organisation to departments", async () => {
    server.use(
      http.get(`*${API}/me`, () => HttpResponse.json(serverAdmin)),
      ...loggedInHandlers(),
    );
    renderApp(PATH);
    expect(
      await screen.findByRole("heading", { level: 1, name: "Nieuwe werkruimte" }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Wil je post scheiden binnen je organisatie? Maak afdelingen."),
    ).toBeVisible();
  });

  it("makes the workspace, then the switcher opens its Mijn post", async () => {
    let list = [workspace];
    let sent: unknown = null;
    server.use(
      http.get(`*${API}/me`, () => HttpResponse.json(serverAdmin)),
      // Before loggedInHandlers: the first matching handler answers.
      http.get(`*${API}/workspaces`, () => HttpResponse.json(list)),
      ...loggedInHandlers(),
      http.post(`*${API}/workspaces`, async ({ request }) => {
        sent = await request.json();
        list = [workspace, created];
        return HttpResponse.json(created, { status: 201 });
      }),
      ...documentHandlers(),
      ...workspaceHandlers(created.id),
    );
    const u = userEvent.setup();
    const { router } = renderApp(PATH);
    await u.click(await screen.findByRole("radio", { name: /Organisatie/ }));
    await u.type(screen.getByRole("textbox", { name: /Naam/ }), "Werk");
    await u.click(screen.getByRole("button", { name: "Werkruimte maken" }));

    await waitFor(() => expect(router.state.location.pathname).toBe(`/w/${created.id}/mijn-post`));
    expect(sent).toEqual({ name: "Werk", kind: "business" });
    expect(await screen.findByRole("button", { name: /Werkruimte: Werk/ })).toBeVisible();
  });

  it("shows the server's sentence when it refuses", async () => {
    server.use(
      http.get(`*${API}/me`, () => HttpResponse.json(serverAdmin)),
      ...loggedInHandlers(),
      http.post(`*${API}/workspaces`, () =>
        HttpResponse.json(
          errorBody("second_factor_session_required", "Log opnieuw in met je code om dit te doen."),
          { status: 403 },
        ),
      ),
    );
    const u = userEvent.setup();
    const { router } = renderApp(PATH);
    await u.click(await screen.findByRole("radio", { name: /Thuis/ }));
    await u.type(screen.getByRole("textbox", { name: /Naam/ }), "Thuis 2");
    await u.click(screen.getByRole("button", { name: "Werkruimte maken" }));

    expect(await screen.findByText("Log opnieuw in met je code om dit te doen.")).toBeVisible();
    expect(router.state.location.pathname).toBe(PATH);
  });
});
