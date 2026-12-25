import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  API,
  aiHandlers,
  asRole,
  HttpResponse,
  http,
  loggedInHandlers,
  personHandlers,
  renderApp,
  server,
  workspace,
} from "../test-utils";
import { AiStatusSentence } from "./ai-status-line";

const base = `*${API}/workspaces/${workspace.id}`;

function post() {
  return [
    ...loggedInHandlers(),
    ...personHandlers(),
    http.get(`${base}/documents`, () => HttpResponse.json([])),
  ];
}

describe("AI status line", () => {
  it("says where the text of letters goes and since when", async () => {
    server.use(
      ...aiHandlers("external", {
        supplier: "mistral",
        host: "api.mistral.ai",
        since: "2026-11-17T14:39:59.238Z",
      }),
      ...post(),
    );
    renderApp(`/w/${workspace.id}/post`);
    expect(
      await screen.findByText(
        "AI aan: tekst van brieven gaat naar Mistral in Frankrijk (api.mistral.ai), ingesteld op 17 november 2026.",
      ),
    ).toBeInTheDocument();
  });

  it("names only the address of a service it does not know", async () => {
    server.use(
      ...aiHandlers("external", {
        supplier: "custom",
        host: "llm.example.com",
        since: "2026-11-17T14:39:59.238Z",
      }),
      ...post(),
    );
    renderApp(`/w/${workspace.id}/post`);
    expect(
      await screen.findByText(
        "AI aan: tekst van brieven gaat naar llm.example.com, ingesteld op 17 november 2026.",
      ),
    ).toBeInTheDocument();
  });

  it("says that no letter is read when nobody agreed", async () => {
    server.use(...aiHandlers("external", { host: "api.mistral.ai" }), ...post());
    renderApp(`/w/${workspace.id}/post`);
    expect(await screen.findByText(/niemand heeft daar akkoord voor gegeven/)).toBeInTheDocument();
  });

  it("says that nothing leaves the own network", async () => {
    server.use(...aiHandlers("local", { since: "2026-11-17T14:39:59.238Z" }), ...post());
    renderApp(`/w/${workspace.id}/post`);
    expect(await screen.findByText(/AI aan op je eigen netwerk/)).toBeInTheDocument();
  });

  it("warns when the model of the own network runs on the internet", async () => {
    server.use(...aiHandlers("local", { cloud_model: true }), ...post());
    renderApp(`/w/${workspace.id}/post`);
    expect(await screen.findByText(/^Het gekozen AI-model draait op internet/)).toBeInTheDocument();
    expect(screen.queryByText(/AI aan op je eigen netwerk/)).not.toBeInTheDocument();
  });

  it.each([
    ["external", { host: "api.mistral.ai", since: "2026-11-17T14:39:59.238Z" }],
    ["external", { host: "api.mistral.ai" }],
    ["local", {}],
    ["local", { cloud_model: true }],
  ])("says only that the AI is paused (%s, %o)", async (mode, rest) => {
    server.use(...aiHandlers(mode, { ...rest, paused: true }), ...post());
    renderApp(`/w/${workspace.id}/post`);
    expect(
      await screen.findByText(
        "AI staat op pauze. Er gaat niets naar de AI; Brievie leest nieuwe brieven zonder AI.",
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/^AI aan/)).not.toBeInTheDocument();
  });

  it("says that the AI is off, also for a server that only knows the mode", async () => {
    server.use(...aiHandlers("off"), ...post());
    renderApp(`/w/${workspace.id}/post`);
    expect(
      await screen.findByText("AI uit: de tekst van brieven gaat naar geen enkele AI-dienst."),
    ).toBeInTheDocument();
  });
});

describe("the way to AI en privacy", () => {
  it.each(["admin", "member"] as const)("is there for the role %s", async (role) => {
    server.use(asRole(role), ...aiHandlers("off"), ...post());
    renderApp(`/w/${workspace.id}/post`);
    expect(await screen.findByRole("link", { name: "Naar AI en privacy" })).toHaveAttribute(
      "href",
      `/w/${workspace.id}/ai`,
    );
  });
});

describe("AiStatusSentence", () => {
  it("says where the text goes for a status it is given", () => {
    render(
      <AiStatusSentence
        status={{
          mode: "external",
          supplier: "openai",
          host: "api.openai.com",
          since: "2026-11-17T14:39:59.238Z",
          has_api_key: false,
          auto_confirm: false,
          auto_organise: false,
          autopilot_allowed: true,
          cloud_model: false,
          paused: false,
        }}
      />,
    );
    expect(
      screen.getByText(
        "AI aan: tekst van brieven gaat naar OpenAI in de Verenigde Staten (api.openai.com), ingesteld op 17 november 2026.",
      ),
    ).toBeInTheDocument();
  });

  it("warns when nobody agreed", () => {
    render(
      <AiStatusSentence
        status={{
          mode: "external",
          host: "x.example",
          has_api_key: false,
          auto_confirm: false,
          auto_organise: false,
          autopilot_allowed: true,
          cloud_model: false,
          paused: false,
        }}
      />,
    );
    expect(screen.getByText(/niemand heeft daar akkoord voor gegeven/)).toBeInTheDocument();
  });

  it("says that the AI is off", () => {
    render(
      <AiStatusSentence
        status={{
          mode: "off",
          has_api_key: false,
          auto_confirm: false,
          auto_organise: false,
          autopilot_allowed: true,
          cloud_model: false,
          paused: false,
        }}
      />,
    );
    expect(screen.getByText(/AI uit/)).toBeInTheDocument();
    // Also read by somebody who is no member yet.
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });
});
