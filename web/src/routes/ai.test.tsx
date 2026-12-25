/** The page "AI en privacy" as a whole; its blocks have their own tests. */
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { aiBase, aiPageServer, aiPath, external, openWhere } from "../test-ai";
import { asRole, HttpResponse, http, renderApp, server, workspace } from "../test-utils";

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

  it("keeps the blocks below while AI is on the own network", async () => {
    aiPageServer({ status: { ...external, mode: "local", supplier: null, host: null } });
    renderApp(aiPath);
    expect(await screen.findByRole("heading", { name: "Privacy" })).toBeVisible();
    expect(await screen.findByRole("heading", { name: "Automatisch verwerken" })).toBeVisible();
    expect(await screen.findByRole("heading", { name: "Verzendlogboek AI" })).toBeVisible();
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
