import { screen, waitFor } from "@testing-library/react";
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
  twoWorkspaces,
  user,
  workspace,
} from "../test-utils";

function loggedOut() {
  server.use(
    http.get(`*${API}/setup`, () => HttpResponse.json({ needs_setup: false })),
    http.get(`*${API}/me`, () =>
      HttpResponse.json(errorBody("not_authenticated", "Je bent niet ingelogd."), { status: 401 }),
    ),
  );
}

describe("login", () => {
  it("shows the server host, one h1 and the lockout hint", async () => {
    loggedOut();
    renderApp("/login");
    expect(await screen.findByRole("heading", { level: 1, name: "Inloggen" })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.getByText(`Server: ${window.location.host}`)).toBeInTheDocument();
    expect(screen.getByText(/na vijf mislukte pogingen/i)).toBeInTheDocument();
  });

  it("shows the server's message on 401", async () => {
    loggedOut();
    server.use(
      http.post(`*${API}/auth/login`, () =>
        HttpResponse.json(
          errorBody("invalid_credentials", "Het e-mailadres of wachtwoord klopt niet."),
          { status: 401 },
        ),
      ),
    );
    const u = userEvent.setup();
    renderApp("/login");
    await u.type(await screen.findByRole("textbox", { name: /e-mailadres/i }), "anna@example.nl");
    await u.type(screen.getByLabelText(/wachtwoord/i), "fout");
    await u.click(screen.getByRole("button", { name: /^inloggen$/i }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Het e-mailadres of wachtwoord klopt niet.",
    );
  });

  it("logs in, sends JSON and lands on Mijn post", async () => {
    loggedOut();
    let body: unknown;
    let contentType: string | null = null;
    server.use(
      http.post(`*${API}/auth/login`, async ({ request }) => {
        body = await request.json();
        contentType = request.headers.get("content-type");
        // From now on the session exists.
        server.use(twoWorkspaces(), ...loggedInHandlers(), ...documentHandlers());
        return HttpResponse.json(user);
      }),
    );
    const u = userEvent.setup();
    const { router } = renderApp("/login");
    await u.type(await screen.findByRole("textbox", { name: /e-mailadres/i }), "anna@example.nl");
    await u.type(screen.getByLabelText(/wachtwoord/i), "een-lang-wachtwoord");
    await u.click(screen.getByRole("button", { name: /^inloggen$/i }));
    // Signed in, the start is Mijn post of the first workspace (spec S 4.4).
    expect(await screen.findByRole("heading", { name: "Mijn post" })).toBeInTheDocument();
    expect(body).toEqual({ email: "anna@example.nl", password: "een-lang-wachtwoord" });
    expect(contentType).toContain("application/json");
    expect(router.state.location.pathname).toBe(`/w/${workspace.id}/mijn-post`);
  });

  it("shows a calm message when the server cannot be reached", async () => {
    loggedOut();
    server.use(http.post(`*${API}/auth/login`, () => HttpResponse.error()));
    const u = userEvent.setup();
    renderApp("/login");
    await u.type(await screen.findByRole("textbox", { name: /e-mailadres/i }), "anna@example.nl");
    await u.type(screen.getByLabelText(/wachtwoord/i), "x");
    await u.click(screen.getByRole("button", { name: /^inloggen$/i }));
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(/niet bereiken/i));
  });

  it("sends a logged-out visitor of a protected page to the login screen", async () => {
    loggedOut();
    const { router } = renderApp("/koppel-app");
    expect(await screen.findByRole("button", { name: /^inloggen$/i })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
  });

  it("does not follow an address when it is not known whose it was (after a reload)", async () => {
    // The same person goes back to the page: `api/next-person.test.tsx`.
    loggedOut();
    server.use(
      http.post(`*${API}/auth/login`, () => {
        server.use(twoWorkspaces(), ...loggedInHandlers(), ...documentHandlers());
        return HttpResponse.json(user);
      }),
    );
    const u = userEvent.setup();
    const { router } = renderApp(`/login?redirect=${encodeURIComponent("/account/wachtwoord")}`);
    await u.type(await screen.findByRole("textbox", { name: /e-mailadres/i }), "anna@example.nl");
    await u.type(screen.getByLabelText(/wachtwoord/i), "een-lang-wachtwoord");
    await u.click(screen.getByRole("button", { name: /^inloggen$/i }));
    expect(await screen.findByRole("heading", { name: "Mijn post" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/w/${workspace.id}/mijn-post`);
  });
});
