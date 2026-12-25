import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { components } from "../api/schema";
import {
  API,
  asRole,
  HttpResponse,
  http,
  loggedInHandlers,
  renderApp,
  server,
  user,
  workspace,
} from "../test-utils";

type Checklist = components["schemas"]["SetupChecklistOut"];

const nothingDone: Checklist = {
  recovery_sheet: false,
  backup: false,
  device_paired: false,
  people: 0,
  first_letter: false,
  scan_folder_mounted: false,
  scan_folder_on: false,
  ai_mode: "off",
  ai_paused: false,
  sso_enabled: false,
};

const summary = `/w/${workspace.id}/ingesteld`;

function asServerAdmin(checklist: Partial<Checklist> = {}) {
  server.use(
    http.get(`*${API}/me`, () => HttpResponse.json({ ...user, is_server_admin: true })),
    http.get(`*${API}/server/setup-checklist`, () =>
      HttpResponse.json({ ...nothingDone, ...checklist }),
    ),
    ...loggedInHandlers(),
  );
}

async function required() {
  const section = (await screen.findByRole("heading", { name: "Dit moet nog" })).closest("section");
  if (!section) throw new Error("no checklist section");
  return within(section);
}

describe("the setup checklist on the summary page", () => {
  beforeEach(() => window.localStorage.clear());

  it("shows every required line as not done with a link to its page", async () => {
    asServerAdmin();
    renderApp(summary);
    const list = await required();
    const lines: [string, string][] = [
      ["Herstelblad bewaard", "/server/herstelblad"],
      ["Back-up gemaakt", "/server/back-up"],
      ["App gekoppeld", "/koppel-app"],
      ["Mensen toegevoegd", `/w/${workspace.id}/mensen`],
      ["Eerste brief binnen", `/w/${workspace.id}/inbox`],
    ];
    for (const [name, href] of lines) {
      const item = list.getByRole("link", { name }).closest("li");
      expect(item).not.toBeNull();
      expect(list.getByRole("link", { name })).toHaveAttribute("href", href);
      expect(within(item as HTMLElement).getByText("Nog te doen")).toBeInTheDocument();
    }
    // Browser test of 0.9.8, B5: the one-day rule is said before it bites.
    expect(list.getByText(/pas een dag nadat je tweestapsverificatie/)).toBeInTheDocument();
  });

  it("shows a line as done when the server says so", async () => {
    asServerAdmin({ recovery_sheet: true, backup: true, device_paired: true, people: 2 });
    renderApp(summary);
    const list = await required();
    const doneLines = [
      "Herstelblad bewaard",
      "Back-up gemaakt",
      "App gekoppeld",
      "Mensen toegevoegd",
    ];
    for (const name of doneLines) {
      const item = list.getByRole("link", { name }).closest("li") as HTMLElement;
      expect(within(item).getByText("Klaar")).toBeInTheDocument();
    }
    const letter = list.getByRole("link", { name: "Eerste brief binnen" }).closest("li");
    expect(within(letter as HTMLElement).getByText("Nog te doen")).toBeInTheDocument();
    expect(list.queryByText(/pas een dag nadat/)).not.toBeInTheDocument();
    // Others are there: nothing to tick.
    expect(list.queryByRole("checkbox", { name: "Alleen ik" })).not.toBeInTheDocument();
  });

  it("ticks the people line with Alleen ik and remembers it", async () => {
    asServerAdmin();
    const u = userEvent.setup();
    renderApp(summary);
    const list = await required();
    const people = () => list.getByRole("link", { name: "Mensen toegevoegd" }).closest("li");
    expect(within(people() as HTMLElement).getByText("Nog te doen")).toBeInTheDocument();
    await u.click(list.getByRole("checkbox", { name: "Alleen ik" }));
    expect(within(people() as HTMLElement).getByText("Klaar")).toBeInTheDocument();
    expect(window.localStorage.getItem(`brievie.setup-alone.${workspace.id}`)).toBe("1");
    await u.click(list.getByRole("checkbox", { name: "Alleen ik" }));
    expect(within(people() as HTMLElement).getByText("Nog te doen")).toBeInTheDocument();
  });

  it("leaves the people line out for a server admin who is only a member", async () => {
    asServerAdmin();
    server.use(
      asRole("member", "home"),
      http.get(`*${API}/me`, () => HttpResponse.json({ ...user, is_server_admin: true })),
    );
    renderApp(summary);
    const list = await required();
    expect(list.getByRole("link", { name: "App gekoppeld" })).toBeInTheDocument();
    expect(list.queryByRole("link", { name: "Mensen toegevoegd" })).not.toBeInTheDocument();
    expect(list.queryByRole("checkbox", { name: "Alleen ik" })).not.toBeInTheDocument();
  });

  it("never shows an optional line as not done", async () => {
    asServerAdmin({ scan_folder_mounted: true });
    renderApp(summary);
    const heading = await screen.findByRole("heading", { name: "Als je wilt" });
    const optional = within(heading.closest("section") as HTMLElement);
    expect(optional.getByRole("link", { name: "Scanmap" })).toHaveAttribute(
      "href",
      `/w/${workspace.id}/instellingen/scanmap`,
    );
    expect(optional.getByRole("link", { name: "AI en privacy" })).toHaveAttribute(
      "href",
      `/w/${workspace.id}/ai`,
    );
    expect(optional.queryByText("Nog te doen")).not.toBeInTheDocument();
  });

  it("offers the Scanmap only when the server has a scan folder", async () => {
    asServerAdmin({ scan_folder_mounted: false });
    renderApp(summary);
    const heading = await screen.findByRole("heading", { name: "Als je wilt" });
    const optional = within(heading.closest("section") as HTMLElement);
    expect(optional.queryByRole("link", { name: "Scanmap" })).not.toBeInTheDocument();
    expect(optional.getByText("Uit")).toBeInTheDocument();
  });

  it("names the AI mode", async () => {
    asServerAdmin({ ai_mode: "local" });
    renderApp(summary);
    expect(await screen.findByText("Aan, op het eigen netwerk")).toBeInTheDocument();
  });

  it("does not call a paused AI on", async () => {
    asServerAdmin({ ai_mode: "external", ai_paused: true });
    renderApp(summary);
    expect(await screen.findByText("Op pauze")).toBeInTheDocument();
    expect(screen.queryByText("Aan, met een AI-dienst op internet")).not.toBeInTheDocument();
  });

  it("is the old page, without the checklist, for somebody who is no server admin", async () => {
    let asked = false;
    server.use(
      http.get(`*${API}/server/setup-checklist`, () => {
        asked = true;
        return HttpResponse.json(nothingDone);
      }),
      ...loggedInHandlers(),
    );
    renderApp(summary);
    await screen.findByRole("navigation", { name: "Wat nu?" });
    expect(screen.queryByRole("heading", { name: "Dit moet nog" })).not.toBeInTheDocument();
    expect(asked).toBe(false);
  });
});

describe("the checklist in Instellingen", () => {
  beforeEach(() => window.localStorage.clear());

  const settings = `/w/${workspace.id}/instellingen`;

  it("stays reachable while a required line is open", async () => {
    asServerAdmin({ recovery_sheet: true });
    renderApp(settings);
    const link = await screen.findByRole("link", { name: "Bekijk wat nog open staat" });
    expect(link).toHaveAttribute("href", summary);
  });

  it("does not count the people line for a member who is no admin", async () => {
    asServerAdmin({
      recovery_sheet: true,
      backup: true,
      device_paired: true,
      first_letter: true,
    });
    server.use(asRole("member", "home"));
    renderApp(settings);
    await screen.findByRole("heading", { name: "Jouw account" });
    expect(
      screen.queryByRole("link", { name: "Bekijk wat nog open staat" }),
    ).not.toBeInTheDocument();
  });

  it("goes away when every required line is done", async () => {
    asServerAdmin({
      recovery_sheet: true,
      backup: true,
      device_paired: true,
      people: 1,
      first_letter: true,
    });
    renderApp(settings);
    await screen.findByRole("heading", { name: "Jouw account" });
    expect(
      screen.queryByRole("link", { name: "Bekijk wat nog open staat" }),
    ).not.toBeInTheDocument();
  });

  it("is not offered to somebody who is no server admin", async () => {
    server.use(...loggedInHandlers());
    renderApp(settings);
    await screen.findByRole("heading", { name: "Jouw account" });
    expect(
      screen.queryByRole("link", { name: "Bekijk wat nog open staat" }),
    ).not.toBeInTheDocument();
  });
});
