import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { aiAutopilotQuery, aiStatusQuery } from "../api/queries";
import {
  API,
  asRole,
  errorBody,
  gate,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";

const path = `/w/${workspace.id}/ai`;
const base = `*${API}/workspaces/${workspace.id}`;
const NOTICE =
  "Niemand controleert deze brieven.\n\nFouten zijn mogelijk.\nDe termijnen staan in de brief.";

/** Without it nobody agreed, and nothing goes to the service. */
const SINCE = "2026-11-17T14:39:59.238Z";

type Body = Record<string, unknown>;

/** A server with AI in `mode` and the autopilot in `initial`; it records every PUT. */
function autopilotServer(mode: string, initial: Body = {}, paused = false) {
  const state = {
    current: {
      allowed: true,
      auto_organise: false,
      auto_confirm: false,
      notice: NOTICE,
      notice_outdated: false,
      ...initial,
    },
    puts: [] as Body[],
  };
  server.use(
    ...loggedInHandlers(),
    http.get(`${base}/ai`, () =>
      HttpResponse.json({
        mode,
        ...(mode === "external" ? { host: "api.mistral.ai", since: SINCE } : {}),
        has_api_key: false,
        autopilot_allowed: state.current.allowed,
        paused,
      }),
    ),
    http.get(`${base}/ai/suppliers`, () => HttpResponse.json([])),
    http.get(`${base}/labels`, () => HttpResponse.json([])),
    http.get(`${base}/ai/autopilot`, () => HttpResponse.json(state.current)),
    http.put(`${base}/ai/autopilot`, async ({ request }) => {
      const body = (await request.json()) as Body;
      state.puts.push(body);
      state.current = {
        ...state.current,
        // Only what is sent changes.
        ...(typeof body.auto_organise === "boolean" ? { auto_organise: body.auto_organise } : {}),
        ...(typeof body.auto_confirm === "boolean" ? { auto_confirm: body.auto_confirm } : {}),
      };
      return HttpResponse.json(state.current);
    }),
  );
  return state;
}

describe("automatisch verwerken", () => {
  it("is not shown while AI is off", async () => {
    autopilotServer("off");
    renderApp(path);
    await screen.findByRole("heading", { name: "AI en privacy", level: 1 });
    expect(
      screen.queryByRole("heading", { name: "Automatisch verwerken" }),
    ).not.toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: /^Brieven zelf/ })).not.toBeInTheDocument();
  });

  it("says the server's administrator switched it off, with no switches", async () => {
    autopilotServer("external", { allowed: false });
    renderApp(path);
    expect(
      await screen.findByText(
        "De beheerder van de server heeft automatisch verwerken uitgezet. Hier kun je het niet aanzetten.",
      ),
    ).toBeVisible();
    expect(screen.queryByRole("switch", { name: /^Brieven zelf/ })).not.toBeInTheDocument();
  });

  it("shows both switches with a label and a description, in their state", async () => {
    autopilotServer("external", { auto_organise: true });
    renderApp(path);
    const organise = await screen.findByRole("switch", {
      name: "Brieven zelf onder personen en labels zetten",
    });
    const confirm = screen.getByRole("switch", { name: "Brieven zelf bevestigen" });
    expect(organise).toBeChecked();
    expect(confirm).not.toBeChecked();
    expect(organise).toHaveAccessibleDescription(/\.$/);
    expect(confirm).toHaveAccessibleDescription(/\.$/);
  });

  it("asks to agree again to a newer notice and keeps the switches as they are", async () => {
    const state = autopilotServer("external", { auto_organise: true, notice_outdated: true });
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Nieuwe uitleg lezen" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Fouten zijn mogelijk.", { exact: false })).toBeVisible();
    await user.click(within(dialog).getByRole("button", { name: "Akkoord" }));
    await waitFor(() => expect(state.puts).toHaveLength(1));
    expect(state.puts[0]).toEqual({ acknowledged: true });
  });

  it("does not ask again while the notice is current", async () => {
    autopilotServer("external", { auto_organise: true });
    renderApp(path);
    await screen.findByRole("switch", { name: "Brieven zelf onder personen en labels zetten" });
    expect(screen.queryByRole("button", { name: "Nieuwe uitleg lezen" })).not.toBeInTheDocument();
  });

  it("says when a rule's proposed label is put on by itself", async () => {
    autopilotServer("external");
    renderApp(path);
    const organise = await screen.findByRole("switch", {
      name: "Brieven zelf onder personen en labels zetten",
    });
    expect(organise).toHaveAccessibleDescription(
      "Brievie zet een brief zelf bij de juiste persoon en het juiste label als de AI of de naam duidelijk is. Een label dat een regel voorstelt, zet Brievie er ook op als de regel het woord in de afzender of bovenaan de brief vond, of als de AI zeker is van hetzelfde label. Staat het woord alleen verderop in de brief en is de AI niet zeker? Dan blijft het een voorstel. Een regel die op 'Automatisch toepassen' staat, doet dat altijd.",
    );
  });

  it("shows the notice as paragraphs and sends nothing until 'Aanzetten'", async () => {
    const state = autopilotServer("external");
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" }));

    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Niemand controleert deze brieven.")).toBeVisible();
    expect(
      within(dialog).getByText(/Fouten zijn mogelijk\.\s*De termijnen staan in de brief\./),
    ).toBeVisible();
    expect(within(dialog).getByRole("button", { name: "Annuleren" })).toHaveFocus();
    expect(state.puts).toEqual([]);

    await user.click(within(dialog).getByRole("button", { name: "Aanzetten" }));
    await within(document.body).findByRole("switch", {
      name: "Brieven zelf bevestigen",
      checked: true,
    });
    expect(state.puts).toEqual([{ auto_confirm: true, acknowledged: true }]);
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  });

  it("changes nothing on 'Annuleren'", async () => {
    const state = autopilotServer("external");
    const user = userEvent.setup();
    renderApp(path);
    const organise = await screen.findByRole("switch", {
      name: "Brieven zelf onder personen en labels zetten",
    });
    await user.click(organise);
    await user.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Annuleren" }),
    );

    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    expect(state.puts).toEqual([]);
    expect(organise).not.toBeChecked();
  });

  it("switches off at once, without a question", async () => {
    const state = autopilotServer("external", { auto_organise: true, auto_confirm: true });
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" }));

    await screen.findByRole("switch", { name: "Brieven zelf bevestigen", checked: false });
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    await waitFor(() => expect(state.puts).toEqual([{ auto_confirm: false, acknowledged: false }]));
  });

  it("shows the switches of now after a save that failed, so the next one is right", async () => {
    const state = autopilotServer("external", { auto_organise: true, auto_confirm: true });
    server.use(
      http.put(`${base}/ai/autopilot`, () =>
        HttpResponse.json(errorBody("throttled", "Even wachten."), { status: 429 }),
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    const confirm = await screen.findByRole("switch", { name: "Brieven zelf bevestigen" });
    expect(confirm).toBeChecked();
    // Meanwhile another administrator switched confirming off.
    state.current = { ...state.current, auto_confirm: false };
    await user.click(
      screen.getByRole("switch", { name: "Brieven zelf onder personen en labels zetten" }),
    );
    expect(await screen.findByRole("alert")).toHaveTextContent("Even wachten.");
    await waitFor(() => expect(confirm).not.toBeChecked());
  });

  it("shows the server's Dutch message when it refuses", async () => {
    autopilotServer("external");
    server.use(
      http.put(`${base}/ai/autopilot`, () =>
        HttpResponse.json(
          errorBody("ai_autopilot_forbidden", "De serverbeheerder heeft dit uitgezet."),
          { status: 409 },
        ),
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" }));
    await user.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Aanzetten" }),
    );
    expect(await within(screen.getByRole("alertdialog")).findByRole("alert")).toHaveTextContent(
      "De serverbeheerder heeft dit uitgezet.",
    );
  });

  it.each([
    [{ auto_organise: true }, ["Brievie zet brieven zelf onder personen en labels."]],
    [{ auto_confirm: true }, ["Brievie bevestigt brieven zelf."]],
    [
      { auto_organise: true, auto_confirm: true },
      ["Brievie zet brieven zelf onder personen en labels.", "Brievie bevestigt brieven zelf."],
    ],
  ])("tells a member what is on (%o), with nothing to switch", async (initial, lines) => {
    autopilotServer("external", initial);
    server.use(asRole("member"));
    renderApp(path);
    for (const line of lines) {
      expect(await screen.findByText(line, { exact: false })).toBeVisible();
    }
    expect(screen.queryByText("Brieven worden niet automatisch verwerkt.")).not.toBeInTheDocument();
    expect(screen.queryByText(/automatisch verwerkt door de AI/)).not.toBeInTheDocument();
    expect(screen.queryByRole("switch", { name: /^Brieven zelf/ })).not.toBeInTheDocument();
  });

  it("tells a member that nothing is automatic during a pause", async () => {
    autopilotServer("external", { auto_organise: true, auto_confirm: true }, true);
    server.use(asRole("member"));
    renderApp(path);
    expect(
      await screen.findByText(
        "De AI staat op pauze. Daarom verwerkt Brievie nu geen brieven automatisch.",
      ),
    ).toBeVisible();
    expect(screen.queryByText(/Brievie bevestigt brieven zelf/)).not.toBeInTheDocument();
  });

  it("claims nothing to a member until it knows whether the AI is paused", async () => {
    autopilotServer("external", { auto_confirm: true });
    const { opened, open } = gate();
    server.use(
      asRole("member"),
      http.get(`${base}/ai`, async () => {
        await opened;
        return HttpResponse.json({ mode: "external", since: SINCE, paused: false });
      }),
    );
    const { queryClient } = renderApp(path);
    await screen.findByRole("heading", { name: "AI en privacy", level: 1 });
    await waitFor(() =>
      expect(queryClient.getQueryData(aiAutopilotQuery(workspace.id).queryKey)).toBeDefined(),
    );
    expect(screen.queryByText("Brievie bevestigt brieven zelf.")).not.toBeInTheDocument();
    open();
    expect(await screen.findByText("Brievie bevestigt brieven zelf.")).toBeVisible();
  });

  it("claims nothing to a member when the status cannot be read", async () => {
    autopilotServer("external", { auto_confirm: true });
    server.use(
      asRole("member"),
      http.get(`${base}/ai`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    const { queryClient } = renderApp(path);
    await waitFor(() => {
      expect(queryClient.getQueryData(aiAutopilotQuery(workspace.id).queryKey)).toBeDefined();
      expect(queryClient.getQueryState(aiStatusQuery(workspace.id).queryKey)?.status).toBe("error");
    });
    expect(await screen.findByText("Er ging iets mis.")).toBeVisible();
    expect(screen.queryByText("Brievie bevestigt brieven zelf.")).not.toBeInTheDocument();
  });

  it("does not tell a member that letters are confirmed while nobody agreed", async () => {
    autopilotServer("external", { auto_confirm: true });
    server.use(
      asRole("member"),
      http.get(`${base}/ai`, () => HttpResponse.json({ mode: "external", since: null })),
    );
    renderApp(path);
    expect(
      await screen.findByText(
        "Er gaat nu niets naar de AI. Daarom verwerkt Brievie nu geen brieven automatisch.",
      ),
    ).toBeVisible();
    expect(screen.queryByText(/Brievie bevestigt brieven zelf/)).not.toBeInTheDocument();
  });

  it("never switches confirming on again from an older page", async () => {
    const state = autopilotServer("external", { auto_confirm: true });
    const user = userEvent.setup();
    renderApp(path);
    expect(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" })).toBeChecked();
    // Another administrator switched it off, which this page does not show yet.
    state.current = { ...state.current, auto_confirm: false };
    await user.click(
      screen.getByRole("switch", { name: "Brieven zelf onder personen en labels zetten" }),
    );
    await user.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Aanzetten" }),
    );
    await waitFor(() => expect(state.puts).toEqual([{ auto_organise: true, acknowledged: true }]));
    await waitFor(() =>
      expect(screen.getByRole("switch", { name: "Brieven zelf bevestigen" })).not.toBeChecked(),
    );
  });

  it("agrees to nothing when somebody else already agreed to the newer notice", async () => {
    const state = autopilotServer("external", { auto_organise: true, notice_outdated: true });
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Nieuwe uitleg lezen" }));
    state.current = { ...state.current, notice_outdated: false };
    await user.click(
      within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Akkoord" }),
    );
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts).toEqual([]);
    expect(screen.queryByRole("button", { name: "Nieuwe uitleg lezen" })).not.toBeInTheDocument();
  });

  it("asks again when the notice changed after it was shown", async () => {
    const state = autopilotServer("external");
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" }));
    const dialog = await screen.findByRole("alertdialog");
    state.current = { ...state.current, notice: "Er staat nu iets anders." };
    await user.click(within(dialog).getByRole("button", { name: "Aanzetten" }));
    expect(await within(dialog).findByRole("alert")).toHaveTextContent(
      "Er is intussen iets veranderd. Lees de uitleg opnieuw voordat je akkoord geeft.",
    );
    await waitFor(() => expect(within(dialog).getByRole("alert")).toHaveFocus());
    expect(within(dialog).getByText("Er staat nu iets anders.")).toBeVisible();
    expect(state.puts).toEqual([]);
    await waitFor(async () => {
      // Pending for a moment longer than the notice needs; a press then does nothing.
      if (state.puts.length === 0) {
        await user.click(within(dialog).getByRole("button", { name: "Aanzetten" }));
      }
      expect(state.puts).toEqual([{ auto_confirm: true, acknowledged: true }]);
    });
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
  });

  it("saves nothing when the question is cancelled while the notice is read again", async () => {
    const state = autopilotServer("external");
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" }));
    const dialog = await screen.findByRole("alertdialog");
    const { opened, open } = gate();
    let answered = 0;
    server.use(
      http.get(`${base}/ai/autopilot`, async () => {
        await opened;
        answered += 1;
        return HttpResponse.json(state.current);
      }),
    );
    await user.click(within(dialog).getByRole("button", { name: "Aanzetten" }));
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));
    open();
    await waitFor(() => expect(answered).toBeGreaterThan(0));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(state.puts).toEqual([]);
    expect(screen.getByRole("switch", { name: "Brieven zelf bevestigen" })).not.toBeChecked();
  });

  it("saves both switches when they go off right after each other", async () => {
    const state = autopilotServer("external", { auto_organise: true, auto_confirm: true });
    const { opened, open } = gate();
    server.use(
      http.put(
        `${base}/ai/autopilot`,
        async () => {
          await opened;
        },
        { once: true },
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" }));
    await user.click(
      screen.getByRole("switch", { name: "Brieven zelf onder personen en labels zetten" }),
    );
    open();
    await waitFor(() =>
      expect(state.puts).toEqual([
        { auto_confirm: false, acknowledged: false },
        { auto_organise: false, acknowledged: false },
      ]),
    );
  });

  it("keeps the focus on the switch while it saves", async () => {
    autopilotServer("external", { auto_organise: true });
    const { opened, open } = gate();
    server.use(
      http.put(`${base}/ai/autopilot`, async () => {
        await opened;
        return HttpResponse.json(errorBody("throttled", "Even wachten."), { status: 429 });
      }),
    );
    const user = userEvent.setup();
    renderApp(path);
    const organise = await screen.findByRole("switch", {
      name: "Brieven zelf onder personen en labels zetten",
    });
    await user.click(organise);
    expect(organise).not.toBeChecked();
    expect(organise).toBeEnabled();
    expect(organise).toHaveFocus();
    open();
    // Refused: back to what is stored, with the reason.
    expect(await screen.findByRole("alert")).toHaveTextContent("Even wachten.");
    await waitFor(() => expect(organise).toBeChecked());
    expect(organise).toHaveFocus();
  });

  it("tells an admin that a switch that is on does nothing during a pause", async () => {
    autopilotServer("external", { auto_confirm: true }, true);
    renderApp(path);
    expect(
      await screen.findByText(
        "De AI staat op pauze. Zolang dat zo is, doen deze schakelaars niets.",
      ),
    ).toBeVisible();
    expect(screen.getByRole("switch", { name: "Brieven zelf bevestigen" })).toBeChecked();
  });

  it("tells a member that letters are not processed automatically", async () => {
    autopilotServer("external");
    server.use(asRole("member"));
    renderApp(path);
    expect(await screen.findByText("Brieven worden niet automatisch verwerkt.")).toBeVisible();
  });

  it("tells a member nothing is automatic while the server forbids it", async () => {
    autopilotServer("external", { allowed: false, auto_confirm: true });
    server.use(asRole("member"));
    renderApp(path);
    expect(await screen.findByText("Brieven worden niet automatisch verwerkt.")).toBeVisible();
  });

  it("lets an admin switch off a switch still stored on while the server forbids it", async () => {
    const state = autopilotServer("external", { allowed: false, auto_confirm: true });
    const user = userEvent.setup();
    renderApp(path);
    expect(
      await screen.findByText(
        "De beheerder van de server heeft automatisch verwerken uitgezet. Hier kun je het niet aanzetten.",
      ),
    ).toBeVisible();
    const confirm = await screen.findByRole("switch", { name: "Brieven zelf bevestigen" });
    expect(confirm).toBeChecked();
    // The one that is off cannot be switched on, so it is not offered.
    expect(
      screen.queryByRole("switch", { name: "Brieven zelf onder personen en labels zetten" }),
    ).not.toBeInTheDocument();

    await user.click(confirm);

    await waitFor(() => expect(state.puts).toEqual([{ auto_confirm: false, acknowledged: false }]));
    expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument();
    await waitFor(() =>
      expect(screen.queryByRole("switch", { name: /^Brieven zelf/ })).not.toBeInTheDocument(),
    );
  });

  it("clears a refusal when the question is cancelled", async () => {
    autopilotServer("external");
    server.use(
      http.put(`${base}/ai/autopilot`, () =>
        HttpResponse.json(
          errorBody("ai_autopilot_forbidden", "De serverbeheerder heeft dit uitgezet."),
          { status: 409 },
        ),
      ),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("switch", { name: "Brieven zelf bevestigen" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(within(dialog).getByRole("button", { name: "Aanzetten" }));
    await within(dialog).findByRole("alert");
    await user.click(within(dialog).getByRole("button", { name: "Annuleren" }));

    await waitFor(() => expect(screen.queryByRole("alertdialog")).not.toBeInTheDocument());
    expect(screen.queryByText("De serverbeheerder heeft dit uitgezet.")).not.toBeInTheDocument();
  });
});
