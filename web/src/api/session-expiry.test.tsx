import { createMemoryHistory } from "@tanstack/react-router";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  API,
  errorBody,
  HttpResponse,
  http,
  loggedInHandlers,
  renderRealApp,
  server,
  user,
} from "../test-utils";
import { ApiFailure } from "./client";
import { createQueryClient } from "./session-expiry";

const ended = () =>
  HttpResponse.json(errorBody("not_authenticated", "Je bent niet ingelogd."), { status: 401 });

describe("a session that ends while a page is open", () => {
  it("sends a rejected save to the login screen and keeps the page as the target", async () => {
    let signedIn = true;
    server.use(
      // First: the first handler that matches answers.
      http.get(`*${API}/me`, () => (signedIn ? HttpResponse.json(user) : ended())),
      ...loggedInHandlers(),
      http.post(`*${API}/me/password`, () => {
        signedIn = false;
        return ended();
      }),
    );
    const u = userEvent.setup();
    const { history } = renderRealApp("/account/wachtwoord");
    await u.type(await screen.findByLabelText("Huidig wachtwoord"), "oud wachtwoord 1");
    await u.type(screen.getByLabelText("Nieuw wachtwoord"), "nieuw wachtwoord 22");
    await u.type(screen.getByLabelText("Herhaal nieuw wachtwoord"), "nieuw wachtwoord 22");
    await u.click(screen.getByRole("button", { name: "Wachtwoord wijzigen" }));

    expect(await screen.findByRole("heading", { level: 1, name: "Inloggen" })).toBeInTheDocument();
    expect(history.location.pathname).toBe("/login");
    expect(history.location.search).toContain(
      `redirect=${encodeURIComponent("/account/wachtwoord")}`,
    );
  });

  it("does the same for a query that answers not_authenticated", async () => {
    const history = createMemoryHistory({ initialEntries: ["/account/wachtwoord?x=1#geheim"] });
    const queryClient = createQueryClient(history);

    await queryClient
      .fetchQuery({
        queryKey: ["any"],
        queryFn: () => {
          throw new ApiFailure({ code: "not_authenticated", message: "Je bent niet ingelogd." });
        },
      })
      .catch(() => undefined);

    expect(history.location.pathname).toBe("/login");
    // The path and query, never the fragment (it can hold a one-time token).
    expect(history.location.search).toBe(
      `?redirect=${encodeURIComponent("/account/wachtwoord?x=1")}`,
    );
    expect(queryClient.getQueryData(["me"])).toBeNull();
  });

  it("leaves other errors to the page", async () => {
    const history = createMemoryHistory({ initialEntries: ["/account/wachtwoord"] });
    const queryClient = createQueryClient(history);

    for (const code of ["wrong_password", "invalid_credentials", "forbidden"]) {
      await queryClient
        .fetchQuery({
          queryKey: ["other", code],
          queryFn: () => {
            throw new ApiFailure({ code, message: "Nee." });
          },
        })
        .catch(() => undefined);
    }

    expect(history.location.pathname).toBe("/account/wachtwoord");
  });

  it.each(["/login", "/setup", "/uitnodiging", "/wachtwoord-herstellen"])(
    "leaves a visitor on %s, which needs no sign-in",
    async (path) => {
      const history = createMemoryHistory({ initialEntries: [path] });
      const queryClient = createQueryClient(history);

      await queryClient
        .fetchQuery({
          queryKey: ["any"],
          queryFn: () => {
            throw new ApiFailure({ code: "not_authenticated", message: "Je bent niet ingelogd." });
          },
        })
        .catch(() => undefined);

      expect(history.location.href).toBe(path);
    },
  );
});
