/** The suggestion on the AI page to mark sensitive labels "Nooit naar AI". */
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import {
  API,
  asRole,
  belasting,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  sales,
  server,
  workspace,
} from "../test-utils";
import { looksSensitive } from "./ai-label-suggestion";

type Label = components["schemas"]["LabelOut"];

const path = `/w/${workspace.id}/ai`;
const base = `*${API}/workspaces/${workspace.id}`;

const zorg: Label = {
  ...sales,
  id: "d5555555-5555-4555-8555-555555555555",
  name: "Zorg",
  color: "red",
  system_key: "zorg",
};
const schulden: Label = {
  ...sales,
  id: "d6666666-6666-4666-8666-666666666666",
  name: "Schulden",
};

/** The AI page in `mode` with `labels` for an admin (or `role`); every label PUT is
 * recorded and saved. */
function aiPage(mode: string, labels: Label[], role: "admin" | "member" = "admin") {
  const puts: { id: string; body: Record<string, unknown> }[] = [];
  let current = labels;
  server.use(
    asRole(role),
    ...loggedInHandlers(),
    http.get(`${base}/ai`, () =>
      HttpResponse.json({
        mode,
        supplier: "mistral",
        host: "api.mistral.ai",
        since: "2026-11-17T14:39:59.238Z",
      }),
    ),
    http.get(`${base}/ai/suppliers`, () => HttpResponse.json([])),
    http.get(`${base}/ai/autopilot`, () =>
      HttpResponse.json({ allowed: true, auto_organise: false, auto_confirm: false, notice: "" }),
    ),
    http.get(`${base}/ai/request-log`, () => HttpResponse.json([])),
    http.get(`${base}/labels`, () => HttpResponse.json(current)),
    http.put(`${base}/labels/:labelId`, async ({ params, request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      const id = String(params.labelId);
      puts.push({ id, body });
      current = current.map((label) =>
        label.id === id ? { ...label, never_to_ai: body.never_to_ai === true } : label,
      );
      return HttpResponse.json(current.find((label) => label.id === id));
    }),
  );
  return puts;
}

afterEach(() => window.localStorage.clear());

describe("which labels look sensitive", () => {
  it("knows care, debt and justice by the start of a word, in any case", () => {
    for (const name of ["Zorg", "Zorgverzekering", "Medisch", "Ziekenhuis", "Schulden"]) {
      expect(looksSensitive({ name, system_key: "" })).toBe(true);
    }
    for (const name of ["Incasso", "Deurwaarder", "Justitie", "CJIB boetes", "Thuis: zorg"]) {
      expect(looksSensitive({ name, system_key: "" })).toBe(true);
    }
  });

  it("leaves everyday labels alone", () => {
    for (const name of ["Belastingdienst", "Bank", "Energie", "Wonen", "Verzekering"]) {
      expect(looksSensitive({ name, system_key: "" })).toBe(false);
    }
  });

  it("knows the start set's care label under any name", () => {
    expect(looksSensitive({ name: "Gezondheid", system_key: "zorg" })).toBe(true);
  });
});

describe("the suggestion", () => {
  it("offers to mark each sensitive label and marks one with one click", async () => {
    const puts = aiPage("external", [belasting, zorg, schulden]);
    const user = userEvent.setup();
    renderApp(path);
    expect(await screen.findByRole("heading", { name: "Gevoelige labels" })).toBeVisible();
    expect(
      screen.queryByRole("button", { name: "Belastingdienst op Nooit naar AI zetten" }),
    ).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Zorg op Nooit naar AI zetten" }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toEqual({
      id: zorg.id,
      body: { name: "Zorg", color: "", never_to_ai: true },
    });
    await waitFor(() =>
      expect(
        screen.queryByRole("button", { name: "Zorg op Nooit naar AI zetten" }),
      ).not.toBeInTheDocument(),
    );
    expect(screen.getByRole("button", { name: "Schulden op Nooit naar AI zetten" })).toBeVisible();
  });

  it("does not say during a pause that letters go to the AI now", async () => {
    aiPage("external", [zorg]);
    server.use(http.get(`${base}/ai`, () => HttpResponse.json({ mode: "external", paused: true })));
    renderApp(path);
    expect(
      await screen.findByText(/^De AI staat op pauze, dus er gaat nu niets weg\. Deze labels/),
    ).toBeVisible();
    expect(screen.queryByText(/^Deze labels lijken/)).not.toBeInTheDocument();
  });

  it("does not say without an agreement that letters go to the AI now", async () => {
    aiPage("external", [zorg]);
    server.use(http.get(`${base}/ai`, () => HttpResponse.json({ mode: "external", since: null })));
    renderApp(path);
    expect(
      await screen.findByText(
        /^Er is nog geen akkoord voor de AI-dienst, dus er gaat nu niets weg/,
      ),
    ).toBeVisible();
    expect(screen.queryByText(/^Deze labels lijken/)).not.toBeInTheDocument();
  });

  it("is gone once every sensitive label is marked", async () => {
    aiPage("external", [belasting, { ...zorg, never_to_ai: true }]);
    renderApp(path);
    await screen.findByRole("heading", { name: "4. Wat is er verstuurd?" });
    expect(screen.queryByRole("heading", { name: "Gevoelige labels" })).not.toBeInTheDocument();
  });

  it("is not shown while letters go to no AI service on the internet", async () => {
    aiPage("local", [zorg]);
    renderApp(path);
    await screen.findByRole("heading", { name: "4. Wat is er verstuurd?" });
    expect(screen.queryByRole("heading", { name: "Gevoelige labels" })).not.toBeInTheDocument();
  });

  it("can be put aside, and stays aside on the next visit", async () => {
    aiPage("external", [zorg]);
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Verbergen" }));
    expect(screen.queryByRole("heading", { name: "Gevoelige labels" })).not.toBeInTheDocument();
    cleanup();
    renderApp(path);
    await screen.findByRole("heading", { name: "4. Wat is er verstuurd?" });
    expect(screen.queryByRole("heading", { name: "Gevoelige labels" })).not.toBeInTheDocument();
  });

  it("is not there for a member", async () => {
    aiPage("external", [zorg], "member");
    renderApp(path);
    await screen.findByText("Alleen de beheerder van deze werkruimte kan dit veranderen.");
    expect(screen.queryByRole("heading", { name: "Gevoelige labels" })).not.toBeInTheDocument();
  });
});
