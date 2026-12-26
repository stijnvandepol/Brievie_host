/** The page "AI en privacy" as a whole; its blocks have their own tests. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { aiBase, aiPageServer, aiPath, external, local, openWhere } from "../test-ai";
import {
  API,
  asRole,
  HttpResponse,
  http,
  renderApp,
  sales,
  server,
  workspace,
} from "../test-utils";

describe("AI en privacy", () => {
  it("has its title and says what it is about", async () => {
    aiPageServer();
    renderApp(aiPath);
    expect(await screen.findByRole("heading", { name: "AI en privacy", level: 1 })).toBeVisible();
    expect(
      screen.getByText("Wat leest de AI, wat gaat er mee, en wat blijft thuis?"),
    ).toBeVisible();
    await waitFor(() => expect(document.title).toMatch(/^AI en privacy/));
  });

  it("shows a member where the text goes and nothing to change", async () => {
    aiPageServer();
    server.use(asRole("member"));
    const user = userEvent.setup();
    renderApp(aiPath);
    await openWhere(user);
    expect(
      screen.getByText(
        "Dienst: Mistral in Frankrijk (api.mistral.ai), ingesteld op 17 november 2026.",
      ),
    ).toBeVisible();
    expect(
      screen.getByText("Alleen de beheerder van deze werkruimte kan dit veranderen."),
    ).toBeVisible();
    expect(screen.queryByRole("button", { name: "Opslaan" })).not.toBeInTheDocument();
    expect(screen.queryByRole("radiogroup")).not.toBeInTheDocument();
  });

  it("asks everything about the AI again after a save, the autopilot too", async () => {
    aiPageServer();
    let asked = 0;
    server.use(
      http.get(`${aiBase}/autopilot`, () => {
        asked += 1;
        return HttpResponse.json({
          allowed: true,
          auto_organise: false,
          // Switching off a task ends confirming on the server.
          auto_confirm: asked === 1,
          notice: "",
        });
      }),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    const confirm = await screen.findByRole("switch", { name: "Brieven zelf bevestigen" });
    expect(confirm).toBeChecked();
    await user.click(await screen.findByRole("radio", { name: "Streng" }));
    await waitFor(() => expect(confirm).not.toBeChecked());
  });

  it.each([
    ["an AI service", external, "admin"],
    ["the own network", local, "admin"],
    ["AI off", { mode: "off" }, "admin"],
    ["AI off", { mode: "off" }, "member"],
    ["an AI service", external, "member"],
  ] as const)("has the blocks in order with %s (%#)", async (_, status, role) => {
    aiPageServer({ status });
    server.use(asRole(role));
    renderApp(aiPath);
    await screen.findByRole("heading", { name: "Waar" });
    expect(
      screen.getAllByRole("heading", { level: 2 }).map((heading) => heading.textContent),
    ).toEqual([
      "Waar",
      "1. Wat doet de AI?",
      "2. Wat gaat mee?",
      "3. Welke brieven niet?",
      "4. Wat is er verstuurd?",
      "Dit staat altijd aan",
    ]);
  });

  it.each([
    ["an AI service", external],
    ["a service nobody agreed to", { ...external, since: null }],
    ["a pause", { ...external, paused: true }],
    ["the own network", local],
    ["AI off", { mode: "off" }],
  ])("gives a member nothing to press or fill in with %s", async (_, status) => {
    aiPageServer({
      status,
      labels: [{ ...sales, name: "Zorg", never_to_ai: true }],
      exclusions: { senders: ["Vattenfall"] },
    });
    // What only administrators may ask is not asked.
    const asked: string[] = [];
    const refuse = ({ request }: { request: Request }) => {
      asked.push(new URL(request.url).pathname);
      return HttpResponse.json({ code: "forbidden", message: "Mag niet." }, { status: 403 });
    };
    server.use(
      asRole("member"),
      http.get(`${aiBase}/request-log`, refuse),
      http.get(`${aiBase}/suppliers`, refuse),
      http.get(`${aiBase}/exclusions`, refuse),
      http.post(`*${API}/workspaces/${workspace.id}/ai/*`, refuse),
    );
    renderApp(aiPath);
    const main = await screen.findByRole("main");
    await within(main).findByText("Afzender, soort en datum");
    await within(main).findByText("Zorg", { selector: "li *" });
    await within(main).findByText("Brieven worden niet automatisch verwerkt.");
    for (const role of ["switch", "button", "checkbox", "radio", "textbox", "combobox"]) {
      expect(within(main).queryAllByRole(role)).toEqual([]);
    }
    expect(within(main).queryByRole("alert")).not.toBeInTheDocument();
    expect(asked).toEqual([]);
  });

  it("is reached from Instellingen by every member (decision B6)", async () => {
    aiPageServer({ status: { mode: "off" } });
    server.use(asRole("member"));
    renderApp(`/w/${workspace.id}/instellingen`);
    const nav = await screen.findByRole("navigation", { name: "Hoofdmenu" });
    await within(nav).findByRole("link", { name: "Instellingen" });
    expect(within(nav).queryByRole("link", { name: "AI en privacy" })).not.toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "AI en privacy" })).toHaveAttribute(
      "href",
      aiPath,
    );
  });
});
