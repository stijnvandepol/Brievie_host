import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import type { components } from "../api/schema";
import {
  API,
  annaPerson,
  asRole,
  HttpResponse,
  http,
  loggedInHandlers,
  papa,
  renderApp,
  server,
  user,
  workspace,
} from "../test-utils";

const base = `*${API}/workspaces/${workspace.id}`;

const organisation: components["schemas"]["VisibilityOut"] = {
  kind: "business",
  everyone_sees_all: false,
  departments_enabled: true,
  admins_read_all: false,
  sorter_user_ids: [],
  sentences: ["Je post zien alleen jij en wie hem gescand heeft."],
  summary: ["Iedereen ziet zijn eigen post en die van zijn afdelingen."],
};

describe("Zo is Brievie nu ingesteld", () => {
  it("the summary shows the sentences and the links for Organisatie", async () => {
    server.use(
      asRole("admin", "business"),
      http.get(`${base}/visibility`, () => HttpResponse.json(organisation)),
      ...loggedInHandlers(),
    );
    renderApp(`/w/${workspace.id}/ingesteld`);
    expect(
      await screen.findByText("Iedereen ziet zijn eigen post en die van zijn afdelingen."),
    ).toBeInTheDocument();
    const next = screen.getByRole("navigation", { name: "Wat nu?" });
    expect(within(next).getByRole("link", { name: "Afdelingen maken" })).toHaveAttribute(
      "href",
      `/w/${workspace.id}/afdelingen`,
    );
    expect(within(next).getByRole("link", { name: "Mensen uitnodigen" })).toBeInTheDocument();
    expect(
      within(next).getByRole("link", { name: "Iemand post laten verdelen" }),
    ).toBeInTheDocument();
    expect(within(next).getByText(/Back-up instellen/)).toBeInTheDocument();
  });

  it("the summary for Thuis offers its own next steps", async () => {
    server.use(...loggedInHandlers());
    renderApp(`/w/${workspace.id}/ingesteld`);
    const next = await screen.findByRole("navigation", { name: "Wat nu?" });
    expect(within(next).getByRole("link", { name: "Iemand uitnodigen" })).toBeInTheDocument();
    expect(within(next).getByRole("link", { name: "Mensen toevoegen" })).toBeInTheDocument();
    expect(within(next).getByRole("link", { name: "Wie ziet wat wijzigen" })).toBeInTheDocument();
  });
});

describe("Wie kan mijn post zien?", () => {
  it("Wie kan mijn post zien is in the account menu for a member", async () => {
    server.use(
      asRole("member", "business"),
      http.get(`${base}/post-access`, () =>
        HttpResponse.json({ sentences: ["Je post zien alleen jij en Finance."] }),
      ),
      http.get(`${base}/post-grants`, () => HttpResponse.json([])),
      ...loggedInHandlers(),
    );
    const u = userEvent.setup();
    renderApp(`/w/${workspace.id}/inbox`);
    await u.click(await screen.findByRole("button", { name: /^Account/ }));
    await u.click(await screen.findByRole("link", { name: "Wie kan mijn post zien?" }));
    expect(
      await screen.findByRole("heading", { level: 1, name: "Wie kan mijn post zien?" }),
    ).toBeInTheDocument();
    expect(await screen.findByText("Je post zien alleen jij en Finance.")).toBeInTheDocument();
  });

  it("no screen says Zakelijk", async () => {
    server.use(
      http.get(`*${API}/workspaces`, () =>
        HttpResponse.json([
          { ...workspace, kind: "business" },
          { ...workspace, id: "5d1e7c3a-2b4f-4a6e-9c8d-1f2a3b4c5555", name: "Thuis 2" },
        ]),
      ),
      ...loggedInHandlers(),
    );
    renderApp("/");
    expect(await screen.findByText("Organisatie")).toBeInTheDocument();
    expect(screen.queryByText(/Zakelijk/i)).toBeNull();
  });
});

type Grant = components["schemas"]["PostGrantOut"];

const anne = "9b2c1d3e-4f5a-4b6c-8d7e-0f1a2b3c4d55";

// Anna gave Anne access to her post until 12 January (the last moment of that day in the
// Netherlands); Papa gave Anna access to his.
const given: Grant = {
  id: "c1111111-1111-4111-8111-111111111111",
  person_id: annaPerson.id,
  person_name: "Anna",
  grantee_id: anne,
  grantee_name: "Anne",
  level: "see",
  includes_private: false,
  ends_at: "2027-01-12T22:59:59Z",
  origin: "person",
  suspended: false,
  last_opened_at: "2026-12-03T10:00:00Z",
  preset: "",
};
const received: Grant = {
  ...given,
  id: "c2222222-2222-4222-8222-222222222222",
  person_id: papa.id,
  person_name: "Papa",
  grantee_id: user.id,
  grantee_name: "Anna",
  ends_at: null,
  last_opened_at: null,
};
// An admin's list holds every grant: one between two others is no line of Anna's.
const others: Grant = {
  ...given,
  id: "c3333333-3333-4333-8333-333333333333",
  person_id: papa.id,
  person_name: "Papa",
  grantee_name: "Bert",
};

function grantHandlers(grants: Grant[] = [given, received, others]) {
  return [
    asRole("admin", "business"),
    http.get(`${base}/post-access`, () =>
      HttpResponse.json({ sentences: ["Je post zien alleen jij en Anne."] }),
    ),
    http.get(`${base}/post-grants`, () => HttpResponse.json(grants)),
    http.get(`${base}/persons`, () => HttpResponse.json([papa, annaPerson])),
    ...loggedInHandlers(),
  ];
}

const STOPPED_AFTER_BACKUP =
  "Had je deze toegang gestopt nadat de back-up gemaakt was? Kies dan Annuleren en daarna Stoppen.";

describe("Toegang tot je post", () => {
  it("lists the access Anna gave, with Wijzigen and Stoppen", async () => {
    server.use(...grantHandlers());
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    expect(
      within(block).getByText("Anne kan je post bekijken tot 12 januari."),
    ).toBeInTheDocument();
    expect(within(block).getByText("Laatst geopend: 3 december.")).toBeInTheDocument();
    expect(within(block).getByRole("button", { name: "Wijzigen" })).toBeInTheDocument();
    expect(within(block).getByRole("button", { name: "Stoppen" })).toBeInTheDocument();
    expect(screen.queryByText(/Bert/)).toBeNull();
  });

  it("lists the access Anna got, with Ik stop met helpen", async () => {
    server.use(...grantHandlers());
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij kreeg" });
    expect(within(block).getByText("Je kunt de post van Papa bekijken.")).toBeInTheDocument();
    expect(within(block).getByRole("button", { name: "Ik stop met helpen" })).toBeInTheDocument();
  });

  it("stopping asks once, then calls endPostGrant", async () => {
    const ended: string[] = [];
    server.use(
      http.post(`${base}/post-grants/:grantId/end`, ({ params }) => {
        ended.push(String(params.grantId));
        return new HttpResponse(null, { status: 204 });
      }),
      ...grantHandlers(),
    );
    const u = userEvent.setup();
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    await u.click(within(block).getByRole("button", { name: "Stoppen" }));
    const question = await screen.findByRole("alertdialog", { name: "Toegang van Anne stoppen?" });
    expect(ended).toEqual([]);
    await u.click(within(question).getByRole("button", { name: "Stoppen" }));
    await vi.waitFor(() => expect(ended).toEqual([given.id]));
  });

  it("a substitute is marked Vervanger", async () => {
    server.use(...grantHandlers([{ ...given, level: "handle", preset: "substitute" }]));
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    expect(within(block).getByText("Vervanger")).toBeInTheDocument();
  });

  it("a paused grant says Gepauzeerd na herstel", async () => {
    server.use(...grantHandlers([{ ...given, suspended: true }]));
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    expect(within(block).getByText("Gepauzeerd na herstel")).toBeInTheDocument();
  });

  it("a paused grant is confirmed again after the preview (Opnieuw bevestigen)", async () => {
    const bodies: Record<string, unknown>[] = [];
    const previews: Record<string, unknown>[] = [];
    server.use(
      http.patch(`${base}/post-grants/:grantId`, async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        return HttpResponse.json({ ...given, suspended: false });
      }),
      http.post(`${base}/post-grants/preview`, async ({ request }) => {
        previews.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({
          categories: [`person:${annaPerson.id}`],
          letter_count: 3,
          private_count: 0,
          preview_token: "token-1",
        });
      }),
      ...grantHandlers([{ ...given, suspended: true }]),
    );
    const u = userEvent.setup();
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    await u.click(within(block).getByRole("button", { name: "Opnieuw bevestigen" }));
    const dialog = await screen.findByRole("dialog", {
      name: "Toegang van Anne opnieuw bevestigen",
    });
    expect(
      within(dialog).getByText("Er is een back-up teruggezet. Daarom ziet Anne je post nu niet."),
    ).toBeInTheDocument();
    // B13: the one question a restore depends on, before anything is lifted.
    expect(within(dialog).getByText(STOPPED_AFTER_BACKUP)).toBeInTheDocument();
    await u.click(within(dialog).getByRole("button", { name: "Verder" }));
    // The preview first, nothing saved yet.
    expect(
      await within(dialog).findByText("Anne kan je post dan weer bekijken. Klopt dat?"),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText("Anne ziet dan 3 brieven op jouw naam, geen privépost."),
    ).toBeInTheDocument();
    expect(bodies).toEqual([]);
    const end = "2027-01-12T22:59:59.000Z";
    expect(previews).toEqual([
      { grant_id: given.id, level: "", ends_at: end, includes_private: false, preset: "" },
    ]);
    await u.click(within(dialog).getByRole("button", { name: "Bevestigen" }));
    await vi.waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({
      level: "",
      ends_at: end,
      no_end: false,
      confirmed: true,
      preview_token: "token-1",
    });
  });

  it("Wijzigen on a paused grant asks the restore question, says weer", async () => {
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.patch(`${base}/post-grants/:grantId`, async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json({ ...given, suspended: false });
      }),
      http.post(`${base}/post-grants/preview`, () =>
        HttpResponse.json({
          categories: [`person:${annaPerson.id}`],
          letter_count: 3,
          private_count: 0,
          preview_token: "token-1",
        }),
      ),
      ...grantHandlers([{ ...given, suspended: true }]),
    );
    const u = userEvent.setup();
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    await u.click(within(block).getByRole("button", { name: "Wijzigen" }));
    const dialog = await screen.findByRole("dialog", { name: "Toegang van Anne wijzigen" });
    expect(
      within(dialog).getByText("Er is een back-up teruggezet. Daarom ziet Anne je post nu niet."),
    ).toBeInTheDocument();
    expect(within(dialog).getByText(STOPPED_AFTER_BACKUP)).toBeInTheDocument();
    // A shorter end too: a paused grant always comes back, so the preview comes first.
    fireEvent.change(within(dialog).getByLabelText("Tot en met"), {
      target: { value: "2026-12-20" },
    });
    await u.click(within(dialog).getByRole("button", { name: "Verder" }));
    expect(
      await within(dialog).findByText("Anne kan je post dan weer bekijken. Klopt dat?"),
    ).toBeInTheDocument();
    expect(
      within(dialog).queryByText("Anne kan je post dan langer bekijken. Klopt dat?"),
    ).toBeNull();
    expect(bodies).toEqual([]);
    await u.click(within(dialog).getByRole("button", { name: "Bevestigen" }));
    await vi.waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ confirmed: true, preview_token: "token-1" });
  });

  it("only a paused grant offers Opnieuw bevestigen", async () => {
    server.use(...grantHandlers([given]));
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    expect(within(block).getByRole("button", { name: "Wijzigen" })).toBeInTheDocument();
    expect(within(block).queryByRole("button", { name: "Opnieuw bevestigen" })).toBeNull();
  });

  it("a later end is confirmed after the preview, as the last moment of that day", async () => {
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.patch(`${base}/post-grants/:grantId`, async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        bodies.push(body);
        if (!body.confirmed) {
          return HttpResponse.json(
            { code: "confirmation_required", message: "Bevestig eerst." },
            { status: 409 },
          );
        }
        return HttpResponse.json({ ...given, ends_at: body.ends_at });
      }),
      http.post(`${base}/post-grants/preview`, () =>
        HttpResponse.json({
          categories: [`person:${annaPerson.id}`],
          letter_count: 3,
          private_count: 0,
          preview_token: "token-1",
        }),
      ),
      ...grantHandlers([given]),
    );
    const u = userEvent.setup();
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    await u.click(within(block).getByRole("button", { name: "Wijzigen" }));
    const dialog = await screen.findByRole("dialog", { name: "Toegang van Anne wijzigen" });
    fireEvent.change(within(dialog).getByLabelText("Tot en met"), {
      target: { value: "2027-02-01" },
    });
    await u.click(within(dialog).getByRole("button", { name: "Opslaan" }));
    expect(
      await within(dialog).findByText("Anne kan je post dan langer bekijken. Klopt dat?"),
    ).toBeInTheDocument();
    // Review M10: the confirmation says how many letters that is.
    expect(
      within(dialog).getByText("Anne ziet dan 3 brieven op jouw naam, geen privépost."),
    ).toBeInTheDocument();
    await u.click(within(dialog).getByRole("button", { name: "Bevestigen" }));
    await vi.waitFor(() => expect(bodies).toHaveLength(2));
    const end = "2027-02-01T22:59:59.000Z";
    expect(bodies[0]).toEqual({
      level: "",
      ends_at: end,
      no_end: false,
      confirmed: false,
      preview_token: "",
    });
    expect(bodies[1]).toEqual({
      level: "",
      ends_at: end,
      no_end: false,
      confirmed: true,
      preview_token: "token-1",
    });
  });

  it("an emptied end date is sent as no_end, never as a null that keeps the end", async () => {
    const bodies: Record<string, unknown>[] = [];
    server.use(
      http.patch(`${base}/post-grants/:grantId`, async ({ request }) => {
        bodies.push((await request.json()) as Record<string, unknown>);
        return HttpResponse.json(
          { code: "confirmation_required", message: "Bevestig eerst." },
          { status: 409 },
        );
      }),
      http.post(`${base}/post-grants/preview`, () =>
        HttpResponse.json({
          categories: [],
          letter_count: 1,
          private_count: 0,
          preview_token: "token-1",
        }),
      ),
      ...grantHandlers([given]),
    );
    const u = userEvent.setup();
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    await u.click(within(block).getByRole("button", { name: "Wijzigen" }));
    const dialog = await screen.findByRole("dialog", { name: "Toegang van Anne wijzigen" });
    fireEvent.change(within(dialog).getByLabelText("Tot en met"), { target: { value: "" } });
    await u.click(within(dialog).getByRole("button", { name: "Opslaan" }));
    await vi.waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ ends_at: null, no_end: true });
    expect(
      await within(dialog).findByText("Anne ziet dan 1 brief op jouw naam, geen privépost."),
    ).toBeInTheDocument();
  });

  it("Iemand toegang geven is there before any access was given", async () => {
    server.use(...grantHandlers([]));
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    expect(
      within(block).getByText("Je hebt nog niemand toegang tot je post gegeven."),
    ).toBeInTheDocument();
    expect(within(block).getByRole("button", { name: "Iemand toegang geven" })).toBeInTheDocument();
  });

  it("a failed persons query says so instead of hiding the access given", async () => {
    server.use(
      http.get(`${base}/persons`, () =>
        HttpResponse.json({ code: "server_error", message: "Dat lukte niet." }, { status: 500 }),
      ),
      ...grantHandlers([given]),
    );
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    expect(await screen.findByText("Dat lukte niet.")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Toegang die jij gaf" })).toBeNull();
  });

  it("an outdated preview leaves the change dialog usable", async () => {
    let previews = 0;
    server.use(
      http.patch(`${base}/post-grants/:grantId`, async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        const code = body.confirmed ? "preview_outdated" : "confirmation_required";
        return HttpResponse.json({ code, message: `Fout ${code}.` }, { status: 409 });
      }),
      http.post(`${base}/post-grants/preview`, () => {
        previews += 1;
        return HttpResponse.json({
          categories: [],
          letter_count: 1,
          private_count: 0,
          preview_token: `token-${previews}`,
        });
      }),
      ...grantHandlers([given]),
    );
    const u = userEvent.setup();
    renderApp(`/w/${workspace.id}/wie-ziet-mijn-post`);
    const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
    await u.click(within(block).getByRole("button", { name: "Wijzigen" }));
    const dialog = await screen.findByRole("dialog", { name: "Toegang van Anne wijzigen" });
    await u.click(within(dialog).getByRole("button", { name: "Opslaan" }));
    await u.click(await within(dialog).findByRole("button", { name: "Bevestigen" }));
    expect(await within(dialog).findByText("Fout preview_outdated.")).toBeInTheDocument();
    expect(within(dialog).getByLabelText("Tot en met")).toBeEnabled();
    await u.click(within(dialog).getByRole("button", { name: "Opslaan" }));
    await within(dialog).findByRole("button", { name: "Bevestigen" });
    expect(previews).toBe(2);
  });
});
