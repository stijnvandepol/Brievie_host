import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { API, HttpResponse, http, loggedInHandlers, renderApp, server, user } from "../test-utils";

const path = "/account/seintjes";

/** An account with a stored heads-up setting; `put` remembers what is sent. */
function account(days: number[], sent: unknown[] = []) {
  let current = days;
  return [
    http.get(`*${API}/me`, () =>
      HttpResponse.json({ ...user, alert_days: current, has_alert_setting: true }),
    ),
    http.put(`*${API}/me/alerts`, async ({ request }) => {
      const body = (await request.json()) as { alert_days: number[] };
      sent.push(body);
      current = body.alert_days;
      return HttpResponse.json({ ...user, alert_days: current, has_alert_setting: true });
    }),
  ];
}

describe("Seintjes", () => {
  it("shows the stored days as switches, longest first", async () => {
    server.use(...account([7, 2, 0]), ...loggedInHandlers());
    renderApp(path);
    expect(await screen.findByRole("heading", { level: 1, name: "Seintjes" })).toBeVisible();
    await waitFor(() => expect(screen.getByRole("switch", { name: "1 week" })).toBeChecked());
    expect(screen.getByRole("switch", { name: "2 dagen" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "Op de dag" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "2 weken" })).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "3 dagen" })).not.toBeChecked();
    expect(screen.getByRole("switch", { name: "1 dag" })).not.toBeChecked();
    expect(
      screen.getByText(
        "Je ziet het seintje in Mijn taken. Op je iPhone krijg je een melding. Brievie stuurt geen e-mail.",
      ),
    ).toBeVisible();
  });

  it("stores a switch that is turned on, the days longest first", async () => {
    const sent: unknown[] = [];
    server.use(...account([7, 0], sent), ...loggedInHandlers());
    renderApp(path);
    await userEvent.click(await screen.findByRole("switch", { name: "3 dagen" }));
    await waitFor(() => expect(sent).toEqual([{ alert_days: [7, 3, 0] }]));
    await waitFor(() => expect(screen.getByRole("switch", { name: "3 dagen" })).toBeChecked());
  });

  it("stores an empty set when the last switch is turned off", async () => {
    const sent: unknown[] = [];
    server.use(...account([0], sent), ...loggedInHandlers());
    renderApp(path);
    await userEvent.click(await screen.findByRole("switch", { name: "Op de dag" }));
    await waitFor(() => expect(sent).toEqual([{ alert_days: [] }]));
  });

  it("allows at most four: the others are disabled", async () => {
    server.use(...account([14, 7, 2, 0]), ...loggedInHandlers());
    renderApp(path);
    await waitFor(() => expect(screen.getByRole("switch", { name: "2 weken" })).toBeChecked());
    expect(screen.getByRole("switch", { name: "3 dagen" })).toBeDisabled();
    expect(screen.getByRole("switch", { name: "1 dag" })).toBeDisabled();
    expect(screen.getByRole("switch", { name: "2 dagen" })).toBeEnabled();
    expect(screen.getByText("Je kunt hoogstens vier momenten kiezen.")).toBeVisible();
  });

  it("shows the default of an older server that sends no setting", async () => {
    server.use(...loggedInHandlers());
    renderApp(path);
    await waitFor(() => expect(screen.getByRole("switch", { name: "1 week" })).toBeChecked());
    expect(screen.getByRole("switch", { name: "Op de dag" })).toBeChecked();
    expect(screen.getByRole("switch", { name: "1 dag" })).not.toBeChecked();
  });
});
