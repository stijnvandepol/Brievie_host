import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  API,
  aiHandlers,
  asRole,
  belasting,
  errorBody,
  HttpResponse,
  http,
  labelHandlers,
  loggedInHandlers,
  renderApp,
  sales,
  server,
  workspace,
} from "../test-utils";

const path = `/w/${workspace.id}/labels`;
const base = `*${API}/workspaces/${workspace.id}`;

const presetKeys = [
  "belastingdienst",
  "zorg",
  "verzekering",
  "wonen",
  "woning",
  "energie",
  "auto",
  "bank",
  "inkomen",
  "gemeente",
  "abonnementen",
];
const fullPreset = presetKeys.map((key, index) => ({
  id: `f000000${index}-0000-4000-8000-000000000000`,
  name: key,
  color: "grey",
  system_key: key,
  document_count: 0,
  never_to_ai: false,
}));

function asViewer() {
  return http.get(`*${API}/workspaces`, () =>
    HttpResponse.json([{ ...workspace, role: "viewer" }]),
  );
}

/** Since when an administrator agreed to the AI service. */
const SINCE = "2026-11-17T14:39:59.238Z";

describe("labels", () => {
  it("lists the labels with their number of letters", async () => {
    server.use(...loggedInHandlers(), ...labelHandlers());
    renderApp(path);
    const row = (await screen.findByRole("rowheader", { name: /Belastingdienst/ })).closest("tr");
    expect(within(row as HTMLElement).getAllByRole("cell")[0]).toHaveTextContent("2");
    expect(screen.getByRole("rowheader", { name: /Sales/ })).toBeInTheDocument();
  });

  it("adds a label with a colour", async () => {
    const posts: unknown[] = [];
    const list = [belasting];
    server.use(
      http.post(`${base}/labels`, async ({ request }) => {
        const body = (await request.json()) as { name: string; color: string };
        posts.push(body);
        const label = { ...sales, id: "d3333333-3333-4333-8333-333333333333", ...body };
        list.push(label);
        return HttpResponse.json(label, { status: 201 });
      }),
      http.get(`${base}/labels`, () => HttpResponse.json(list)),
      ...loggedInHandlers(),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Label toevoegen" }));
    await user.type(screen.getByRole("textbox", { name: "Naam" }), "Garantie");
    const colours = within(screen.getByRole("radiogroup", { name: "Kleur" }))
      .getAllByRole("radio")
      .map((radio) => (radio as HTMLInputElement).value);
    expect(colours).toEqual(["grey", "blue", "teal", "green", "yellow", "orange", "red", "purple"]);
    await user.click(screen.getByRole("radio", { name: "Oranje" }));
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    expect(await screen.findByRole("rowheader", { name: /Garantie/ })).toBeInTheDocument();
    expect(posts).toEqual([{ name: "Garantie", color: "orange" }]);
  });

  it("an admin gives a label retention years; only a change is sent", async () => {
    const puts: unknown[] = [];
    server.use(
      http.put(`${base}/labels/${belasting.id}`, async ({ request }) => {
        puts.push(await request.json());
        return HttpResponse.json({ ...belasting, retention_years: 10 });
      }),
      ...loggedInHandlers(),
      ...labelHandlers(),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: `Wijzigen: ${belasting.name}` }));
    await user.type(screen.getByRole("spinbutton", { name: /Bewaartermijn in jaren/ }), "10");
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ retention_years: 10 });
    expect(puts[0]).not.toHaveProperty("clear_retention_years");
  });

  it("a member does not see the retention field of a label", async () => {
    server.use(asRole("member"), ...loggedInHandlers(), ...labelHandlers());
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: `Wijzigen: ${belasting.name}` }));
    expect(screen.queryByRole("spinbutton")).not.toBeInTheDocument();
  });

  it("adds several labels at once and skips the ones that exist", async () => {
    const posts: string[] = [];
    const list = [belasting, sales];
    server.use(
      http.post(`${base}/labels`, async ({ request }) => {
        const body = (await request.json()) as { name: string; color: string };
        posts.push(body.name);
        list.push({ ...sales, id: `n-${body.name}`, ...body });
        return HttpResponse.json({ ...sales, ...body }, { status: 201 });
      }),
      http.get(`${base}/labels`, () => HttpResponse.json(list)),
      ...loggedInHandlers(),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Meerdere tegelijk toevoegen" }));
    await user.type(
      screen.getByRole("textbox", { name: "Namen" }),
      "sales, Finance, HR{Enter}Legal",
    );
    await user.click(screen.getByRole("button", { name: "Toevoegen" }));
    expect(await screen.findByText("3 labels toegevoegd, 1 bestond al")).toBeInTheDocument();
    expect(posts).toEqual(["Finance", "HR", "Legal"]);
    await user.click(screen.getByRole("button", { name: "Sluiten" }));
    expect(await screen.findByRole("rowheader", { name: /Finance/ })).toBeInTheDocument();
  });

  it("asks for confirmation before deleting and names the number of letters", async () => {
    let deleted = false;
    server.use(
      http.delete(`${base}/labels/${belasting.id}`, () => {
        deleted = true;
        return new HttpResponse(null, { status: 204 });
      }),
      ...loggedInHandlers(),
      ...labelHandlers(),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: /Verwijderen: Belastingdienst/ }));
    const dialog = await screen.findByRole("alertdialog");
    expect(dialog).toHaveTextContent("2 brieven");
    expect(deleted).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Verwijderen" }));
    await waitFor(() => expect(deleted).toBe(true));
  });

  it("moves focus to the page heading after a delete, as the row is gone", async () => {
    let deleted = false;
    server.use(
      http.delete(`${base}/labels/${belasting.id}`, () => {
        deleted = true;
        return new HttpResponse(null, { status: 204 });
      }),
      http.get(`${base}/labels`, () => HttpResponse.json(deleted ? [sales] : [belasting, sales])),
      ...loggedInHandlers(),
      ...labelHandlers(),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: /Verwijderen: Belastingdienst/ }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Verwijderen" }));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: /Verwijderen: Belastingdienst/ })).toBeNull(),
    );
    await waitFor(() =>
      expect(screen.getByRole("heading", { level: 1, name: "Labels" })).toHaveFocus(),
    );
  });

  it("shows the server's sentence when a label is in use by a rule", async () => {
    server.use(
      http.delete(`${base}/labels/${sales.id}`, () =>
        HttpResponse.json(errorBody("label_in_use", "Regel 'Sales' gebruikt dit label."), {
          status: 409,
        }),
      ),
      ...loggedInHandlers(),
      ...labelHandlers(),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: /Verwijderen: Sales/ }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Verwijderen" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Regel 'Sales' gebruikt dit label.");
  });

  it("offers the start set while preset labels are missing and applies it", async () => {
    let applied = 0;
    server.use(
      http.post(`${base}/labels/preset`, () => {
        applied += 1;
        server.use(http.get(`${base}/labels`, () => HttpResponse.json(fullPreset)));
        return HttpResponse.json(fullPreset);
      }),
      ...loggedInHandlers(),
      ...labelHandlers(),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Startset toevoegen" }));
    await waitFor(() => expect(applied).toBe(1));
    await waitFor(() =>
      expect(screen.queryByRole("button", { name: "Startset toevoegen" })).not.toBeInTheDocument(),
    );
  });

  it("hides the start set when every preset key exists", async () => {
    server.use(...loggedInHandlers(), ...labelHandlers(fullPreset));
    renderApp(path);
    await screen.findByRole("rowheader", { name: /zorg/ });
    expect(screen.queryByRole("button", { name: "Startset toevoegen" })).not.toBeInTheDocument();
  });

  it("counts a business start set as ten labels", async () => {
    server.use(
      http.get(`*${API}/workspaces`, () => HttpResponse.json([{ ...workspace, kind: "business" }])),
      ...loggedInHandlers(),
      ...labelHandlers(fullPreset.slice(0, 10)),
    );
    renderApp(path);
    await screen.findByRole("rowheader", { name: /zorg/ });
    expect(screen.queryByRole("button", { name: "Startset toevoegen" })).not.toBeInTheDocument();
  });

  it("hides the start set for a member who is not an admin", async () => {
    server.use(
      http.get(`*${API}/workspaces`, () => HttpResponse.json([{ ...workspace, role: "member" }])),
      ...loggedInHandlers(),
      ...labelHandlers(),
    );
    renderApp(path);
    await screen.findByRole("rowheader", { name: /Belastingdienst/ });
    expect(screen.getByRole("button", { name: "Label toevoegen" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Startset toevoegen" })).not.toBeInTheDocument();
  });

  it("gives a viewer no controls to change labels", async () => {
    server.use(asViewer(), ...loggedInHandlers(), ...labelHandlers());
    renderApp(path);
    await screen.findByRole("rowheader", { name: /Belastingdienst/ });
    for (const name of [
      "Label toevoegen",
      "Meerdere tegelijk toevoegen",
      "Startset toevoegen",
      /Wijzigen/,
      /Verwijderen/,
    ]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it.each([
    [
      "full",
      true,
      "Je gebruikt een AI-dienst op internet. De namen op deze pagina gaan mee met elke brief die de AI leest, behalve labels op Nooit naar AI.",
    ],
    [
      "masked",
      true,
      "Je gebruikt een AI-dienst op internet. De namen van labels gaan mee met elke brief die de AI leest, behalve labels op Nooit naar AI en labels met in de naam iets dat een code moet worden, of een gegeven dat in die brief een code is.",
    ],
    [
      "strict",
      false,
      "Je gebruikt een AI-dienst op internet. Bij de privacy-instelling Streng gaan de namen van labels niet mee.",
    ],
    [
      "strict",
      true,
      "Je gebruikt een AI-dienst op internet. De namen van labels gaan mee met elke brief die de AI leest, behalve labels op Nooit naar AI en labels met in de naam iets dat een code moet worden, of een gegeven dat in die brief een code is.",
    ],
  ])("says what of the label names goes along under %s, switch %s", async (preset, on, text) => {
    server.use(
      ...aiHandlers("external", { since: SINCE }),
      ...loggedInHandlers(),
      ...labelHandlers(),
      http.get(`*${API}/workspaces/${workspace.id}/ai/privacy`, () =>
        HttpResponse.json({
          preset,
          categories: ["names", "addresses", "contact", "numbers"],
          in_force: preset,
          applies: true,
          label_names: on,
          notice: "",
          notice_outdated: false,
          notice_version: 3,
        }),
      ),
    );
    renderApp(path);
    expect(await screen.findByText(text)).toBeInTheDocument();
  });

  it("says that no label names go along when the admin switched them off", async () => {
    server.use(
      ...aiHandlers("external", { since: SINCE }),
      ...loggedInHandlers(),
      ...labelHandlers(),
      http.get(`*${API}/workspaces/${workspace.id}/ai/privacy`, () =>
        HttpResponse.json({
          preset: "masked",
          categories: ["names", "addresses", "contact", "numbers"],
          in_force: "masked",
          applies: true,
          label_names: false,
          notice: "",
          notice_outdated: false,
          notice_version: 3,
        }),
      ),
    );
    renderApp(path);
    expect(
      await screen.findByText(/De namen van labels gaan niet mee: een beheerder/),
    ).toBeInTheDocument();
  });

  it("says during a pause that no names go now", async () => {
    server.use(
      ...aiHandlers("external", { paused: true }),
      ...loggedInHandlers(),
      ...labelHandlers(),
    );
    renderApp(path);
    expect(
      await screen.findByText(
        "De AI staat op pauze. Er gaan nu geen namen naar de AI-dienst. Wat er na de pauze meegaat, staat bij AI en privacy.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/gaan (als code )?mee/)).not.toBeInTheDocument();
  });

  it("says without an agreement that no names go, and leads to AI en privacy", async () => {
    server.use(...aiHandlers("external"), ...loggedInHandlers(), ...labelHandlers());
    renderApp(path);
    expect(
      await screen.findByText(
        "Er is nog geen akkoord voor de AI-dienst. Er gaat niets naar een AI, ook geen namen, tot een beheerder akkoord geeft.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/gaan (als code )?mee/)).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Naar AI en privacy" })).toHaveAttribute(
      "href",
      `/w/${workspace.id}/ai`,
    );
  });

  it("says what Volledig sends when the privacy setting cannot be read", async () => {
    server.use(
      ...aiHandlers("external", { since: SINCE }),
      ...loggedInHandlers(),
      ...labelHandlers(),
      http.get(`*${API}/workspaces/${workspace.id}/ai/privacy`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    renderApp(path);
    expect(
      await screen.findByText(
        "Je gebruikt een AI-dienst op internet. De namen op deze pagina gaan mee met elke brief die de AI leest, behalve labels op Nooit naar AI.",
      ),
    ).toBeInTheDocument();
  });

  it.each(["off", "local"])("says nothing about names when the AI is %s", async (mode) => {
    server.use(...aiHandlers(mode), ...loggedInHandlers(), ...labelHandlers());
    renderApp(path);
    await screen.findByRole("heading", { level: 1, name: "Labels" });
    await screen.findByRole("region", { name: "Labels" });
    expect(screen.queryByText(/AI-dienst op internet/)).not.toBeInTheDocument();
  });
});
