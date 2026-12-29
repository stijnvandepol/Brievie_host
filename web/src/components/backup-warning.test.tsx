import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { BACKUP_WATCH_RUNNING_MS, backupWatchQuery } from "../api/queries";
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
  first_backup_at: null,
  running_too_long: false,
};
const none = { ...quiet, destination: "none", last_success_at: null };
const NO_BACKUP = /Brievie maakt geen back-ups, omdat er nog geen plek voor is gekozen/;
const never = { ...quiet, late: true, last_success_at: null };
const first = { ...never, first_backup_at: "2026-12-30T12:00:00Z" };
const LINK = { name: "Bekijk de back-up" };
const REGION = { name: "Stand van de back-up" };
const KEY = ["server", "backup-status"];
const refused = (status: number, code: string) =>
  HttpResponse.json({ code, message: "Er ging iets mis." }, { status });

afterEach(() => vi.useRealTimers());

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
    ["no back-up made yet", never, /Er is nog geen back-up gelukt/],
    [
      "the first back-up that is still to come",
      first,
      /nog geen back-up gemaakt: de eerste komt op 30 december 2026/,
    ],
  ])("tells a server admin about %s, with a link", async (_name, status, text) => {
    signedIn(true, () => HttpResponse.json(status));
    renderApp("/koppel-app");
    const link = await screen.findByRole("link", LINK);
    expect(link).toHaveAttribute("href", "/server/back-up");
    const region = screen.getByRole("region", REGION);
    expect(region).toContainElement(link);
    expect(region).toHaveTextContent(text);
    // Every page draws it anew: no live role, or a screen reader says it on each page.
    expect(region.querySelector('[role="status"], [role="alert"]')).toBeNull();
  });

  it("says nothing when the back-up is in order", async () => {
    const asked = signedIn(true, () => HttpResponse.json(quiet));
    const { queryClient } = renderApp("/koppel-app");
    await pageOpen("Apparaten");
    await waitFor(() => expect(queryClient.getQueryState(KEY)?.status).toBe("success"));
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
    expect(queryClient.getQueryState(KEY)).toBeUndefined();
    expect(asked.times).toBe(0);
    expect(screen.queryByRole("link", LINK)).not.toBeInTheDocument();
  });

  it("shows nothing when the first call fails, and does not ask again on every page", async () => {
    const asked = signedIn(true, () => refused(500, "internal_error"));
    const { queryClient, router } = renderApp("/koppel-app");
    await pageOpen("Apparaten");
    await waitFor(() => expect(queryClient.getQueryState(KEY)?.status).toBe("error"));
    expect(screen.queryByRole("region", REGION)).not.toBeInTheDocument();
    expect(screen.queryByText("Er ging iets mis.")).not.toBeInTheDocument();
    await act(() => router.navigate({ to: "/account/taal" }));
    await pageOpen("Taal");
    expect(queryClient.isFetching({ queryKey: KEY })).toBe(0);
    expect(asked.times).toBe(1);
  });

  it("keeps the last answer when the server fails, and shows nothing once it refuses", async () => {
    let answer = (): Response => HttpResponse.json({ ...quiet, late: true });
    signedIn(true, () => answer());
    const { queryClient } = renderApp("/koppel-app");
    await screen.findByRole("region", REGION);
    const failures = [() => refused(500, "internal_error"), () => HttpResponse.error()];
    for (const failure of failures) {
      answer = failure;
      await act(() => queryClient.refetchQueries({ queryKey: KEY }));
      expect(queryClient.getQueryState(KEY)?.status).toBe("error");
      expect(screen.getByRole("region", REGION)).toBeInTheDocument();
    }
    answer = () => refused(403, "forbidden");
    await act(() => queryClient.refetchQueries({ queryKey: KEY }));
    await waitFor(() => expect(screen.queryByRole("region", REGION)).not.toBeInTheDocument());
  });

  it("goes soon after a back-up that was started on the back-up page succeeds", async () => {
    let status: object = { ...quiet, late: true };
    signedIn(true, () => HttpResponse.json(status));
    server.use(
      http.post(`*${API}/server/backup-runs`, () => {
        status = { ...quiet, late: true, running: true };
        return HttpResponse.json(
          { run_id: "00000000-0000-4000-8000-000000000001" },
          { status: 202 },
        );
      }),
    );
    // Only the poll is faked: the interval of the query, not the timers of the test tools.
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const u = userEvent.setup();
    const { router } = renderApp("/server/back-up");
    await u.click(await screen.findByRole("button", { name: "Nu back-uppen" }));
    await screen.findByText(/Er loopt een back-up/);
    await act(() => router.navigate({ to: "/koppel-app" }));
    expect(await screen.findByRole("region", REGION)).toBeInTheDocument();
    status = quiet;
    await vi.advanceTimersByTimeAsync(BACKUP_WATCH_RUNNING_MS);
    await waitFor(() => expect(screen.queryByRole("region", REGION)).not.toBeInTheDocument());
  });

  it("comes back when the first back-up stays queued for hours", async () => {
    let status: object = { ...first, running: true };
    signedIn(true, () => HttpResponse.json(status));
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    const { queryClient } = renderApp("/koppel-app");
    await pageOpen("Apparaten");
    await act(() => queryClient.ensureQueryData(backupWatchQuery));
    expect(screen.queryByRole("region", REGION)).not.toBeInTheDocument();
    status = { ...never, running: true, running_too_long: true };
    await vi.advanceTimersByTimeAsync(BACKUP_WATCH_RUNNING_MS);
    expect(await screen.findByRole("region", REGION)).toHaveTextContent(
      "Er is nog geen back-up gelukt.",
    );
  });

  it("hides the calm first message apart from the others", async () => {
    let status: object = first;
    signedIn(true, () => HttpResponse.json(status));
    const u = userEvent.setup();
    const { queryClient } = renderApp("/koppel-app");
    await u.click(await screen.findByRole("button", { name: "Verberg voor nu" }));
    expect(screen.queryByRole("region", REGION)).not.toBeInTheDocument();
    for (const next of [none, never]) {
      status = next;
      await act(() => queryClient.refetchQueries({ queryKey: KEY }));
      expect(await screen.findByRole("region", REGION)).toBeInTheDocument();
    }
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
      await act(() => queryClient.refetchQueries({ queryKey: KEY }));
      expect(await screen.findByRole("link", LINK)).toBeInTheDocument();
      expect(screen.queryByRole("button", { name: "Verberg voor nu" })).not.toBeInTheDocument();
    }
  });
});
