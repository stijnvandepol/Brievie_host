import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  API,
  documentHandlers,
  documentSummary,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  user,
  workspace,
} from "../test-utils";

const REASON = "Deze server laat de afscherming van het lezen niet toe.";

function readingUnavailable() {
  return http.get(`*${API}/me`, () =>
    HttpResponse.json({
      ...user,
      reading_available: false,
      reading_unavailable_reason: REASON,
    }),
  );
}

describe("reading is unavailable on this server (owner decision E1)", () => {
  it("tells a member in the inbox, with the reason", async () => {
    server.use(readingUnavailable(), ...loggedInHandlers(), ...documentHandlers());
    renderApp(`/w/${workspace.id}/inbox`);
    expect(
      await screen.findByText("Brieven lezen is op deze server niet beschikbaar."),
    ).toBeVisible();
    expect(screen.getByText(REASON, { exact: false })).toBeVisible();
  });

  it("tells a member on the letter's page", async () => {
    server.use(readingUnavailable(), ...loggedInHandlers(), ...documentHandlers());
    renderApp(`/w/${workspace.id}/post/${documentSummary.id}`);
    expect(
      await screen.findByText("Brieven lezen is op deze server niet beschikbaar."),
    ).toBeVisible();
  });

  it("says nothing where reading works", async () => {
    server.use(...loggedInHandlers(), ...documentHandlers());
    renderApp(`/w/${workspace.id}/inbox`);
    await screen.findByRole("heading", { name: "Inbox" });
    expect(screen.queryByText("Brieven lezen is op deze server niet beschikbaar.")).toBeNull();
  });
});
