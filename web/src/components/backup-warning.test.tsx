import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { API, HttpResponse, http, loggedInHandlers, renderApp, server, user } from "../test-utils";

const quiet = {
  destination: "folder",
  last_success_at: "2026-11-23T12:00:00Z",
  last_success_size_bytes: 12_400_000,
  last_failure_at: null,
  last_failure_reason: "",
  last_check_at: null,
  running: false,
  late: false,
  destination_ready: true,
};
const none = { ...quiet, destination: "none", last_success_at: null };
const NO_BACKUP = /Brievie maakt geen back-ups, omdat er nog geen plek voor is gekozen/;
const LINK = { name: "Bekijk de back-up" };

/** Signs in and counts how often the back-up status is asked. */
function signedIn(serverAdmin: boolean, answer: () => Response) {
  const asked = { times: 0 };
  server.use(
    http.get(`*${API}/me`, () => HttpResponse.json({ ...user, is_server_admin: serverAdmin })),
    ...loggedInHandlers(),
    http.get(`*${API}/server/backup-status`, () => {
      asked.times += 1;
      return answer();
    }),
  );
  return asked;
}

const pageOpen = (name: string) => screen.findByRole("heading", { level: 1, name });

describe("the back-up warning on every page", () => {
  it.each([
    ["no destination", none, NO_BACKUP],
    ["contradicting settings", { ...none, destination: "invalid" }, /instellingen .* kloppen niet/],
    [
      "a folder that is not ready",
      { ...quiet, destination_ready: false },
      /De back-upmap is niet klaar: misschien is de schijf niet aangesloten/,
    ],
    ["a late back-up", { ...quiet, late: true }, /te laat: de laatste gelukte is van 23 november/],
    [
      "a failed back-up",
      { ...quiet, last_failure_at: "2026-11-24T12:00:00Z", last_failure_reason: "Schijf vol." },
      /De laatste back-up is mislukt/,
    ],
    [
      "no back-up made yet",
      { ...quiet, late: true, last_success_at: null },
      /Er is nog geen back-up gelukt/,
    ],
  ])("tells a server admin about %s, with a link", async (_name, status, text) => {
    signedIn(true, () => HttpResponse.json(status));
    renderApp("/koppel-app");
    const link = await screen.findByRole("link", LINK);
    expect(link).toHaveAttribute("href", "/server/back-up");
    expect(link.closest('[role="status"]')).toHaveTextContent(text);
  });

  it("says nothing when the back-up is in order", async () => {
    const asked = signedIn(true, () => HttpResponse.json(quiet));
    const { queryClient } = renderApp("/koppel-app");
    await pageOpen("Apparaten");
    await waitFor(() =>
      expect(queryClient.getQueryState(["server", "backup-status"])?.status).toBe("success"),
    );
    expect(asked.times).toBe(1);
    expect(screen.queryByRole("link", LINK)).not.toBeInTheDocument();
  });

  it("is not on the back-up page, which says it itself", async () => {
    signedIn(true, () => HttpResponse.json(none));
    renderApp("/server/back-up");
    expect(await screen.findByText(/Er is nog geen back-up ingesteld/)).toBeInTheDocument();
    expect(screen.queryByRole("link", LINK)).not.toBeInTheDocument();
  });

  it("neither asks for nor shows it to somebody who is no server admin", async () => {
    const asked = signedIn(false, () => HttpResponse.json(none));
    const { queryClient } = renderApp("/koppel-app");
    await pageOpen("Apparaten");
    // The account menu shows the name once `me` is known.
    await screen.findByRole("button", { name: /^Account.*Anna/ });
    expect(queryClient.getQueryState(["server", "backup-status"])).toBeUndefined();
    expect(asked.times).toBe(0);
    expect(screen.queryByRole("link", LINK)).not.toBeInTheDocument();
  });

  it("shows nothing when the first status call fails", async () => {
    signedIn(true, () =>
      HttpResponse.json({ code: "internal_error", message: "Er ging iets mis." }, { status: 500 }),
    );
    const { queryClient } = renderApp("/koppel-app");
    await pageOpen("Apparaten");
    await waitFor(() =>
      expect(queryClient.getQueryState(["server", "backup-status"])?.status).toBe("error"),
    );
    expect(screen.queryByRole("link", LINK)).not.toBeInTheDocument();
    expect(screen.queryByText("Er ging iets mis.")).not.toBeInTheDocument();
  });

  it("shows nothing when the status cannot be read, also after an earlier answer", async () => {
    let broken = false;
    signedIn(true, () =>
      broken
        ? HttpResponse.json(
            { code: "internal_error", message: "Er ging iets mis." },
            { status: 500 },
          )
        : HttpResponse.json({ ...quiet, late: true }),
    );
    const { queryClient } = renderApp("/koppel-app");
    await screen.findByRole("link", LINK);
    broken = true;
    await act(() => queryClient.refetchQueries({ queryKey: ["server", "backup-status"] }));
    await waitFor(() => expect(screen.queryByRole("link", LINK)).not.toBeInTheDocument());
    expect(screen.queryByText("Er ging iets mis.")).not.toBeInTheDocument();
  });

  it("can be hidden without a destination, also on the next page, without asking again", async () => {
    const asked = signedIn(true, () => HttpResponse.json(none));
    const u = userEvent.setup();
    const { router } = renderApp("/koppel-app");
    await u.click(await screen.findByRole("button", { name: "Verberg voor nu" }));
    expect(screen.queryByText(NO_BACKUP)).not.toBeInTheDocument();
    const heading = await pageOpen("Apparaten");
    await waitFor(() => expect(heading).toHaveFocus());
    await act(() => router.navigate({ to: "/account/taal" }));
    await pageOpen("Taal");
    expect(screen.queryByText(NO_BACKUP)).not.toBeInTheDocument();
    expect(asked.times).toBe(1);
  });

  it("cannot be hidden when the back-up is late, failed or not ready, also after hiding the other", async () => {
    let status: object = none;
    signedIn(true, () => HttpResponse.json(status));
    const u = userEvent.setup();
    const { queryClient } = renderApp("/koppel-app");
    await u.click(await screen.findByRole("button", { name: "Verberg voor nu" }));
    for (const next of [
      { ...quiet, late: true },
      { ...quiet, last_failure_at: "2026-11-24T12:00:00Z" },
      { ...quiet, destination_ready: false },
    ]) {
      status = next;
      await act(() => queryClient.refetchQueries({ queryKey: ["server", "backup-status"] }));
      expect(await screen.findByRole("link", LINK)).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Verberg voor nu" })).not.toBeInTheDocument();
    }
  });
});
