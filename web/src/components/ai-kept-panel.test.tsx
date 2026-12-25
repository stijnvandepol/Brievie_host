/** "3. Welke brieven niet?" and "Dit staat altijd aan". */
import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { aiPageServer, aiPath, openBlock } from "../test-ai";
import {
  API,
  asRole,
  belasting,
  errorBody,
  HttpResponse,
  http,
  renderApp,
  sales,
  server,
  workspace,
} from "../test-utils";
import { AiAlways } from "./ai-always";

const TITLE = "3. Welke brieven niet?";
const zorg = { ...sales, id: "d5555555-5555-4555-8555-555555555555", name: "Zorg" };

async function show(labels: (typeof sales)[], role: "admin" | "member" = "admin") {
  aiPageServer({ labels });
  server.use(asRole(role));
  const user = userEvent.setup();
  renderApp(aiPath);
  return openBlock(user, TITLE);
}

describe("the letters no AI reads", () => {
  it("names private letters, marked letters and the labels, with a way to the labels", async () => {
    const block = await show([belasting, { ...zorg, never_to_ai: true }]);
    const marked = await within(block).findByRole("list", { name: "Labels op Nooit naar AI" });
    expect(marked).toHaveTextContent(/^Zorg$/);
    expect(within(block).getByText("Privébrieven")).toBeVisible();
    expect(within(block).getByText("Nooit naar internet")).toBeVisible();
    expect(
      within(block).getByText("Een AI op je eigen netwerk mag een privébrief wel lezen."),
    ).toBeVisible();
    expect(
      within(block).getByText(
        /^Wordt een brief pas privé nadat een AI-dienst op internet hem las\?/,
      ),
    ).toBeVisible();
    expect(
      within(block).getByText(/behalve als een regel het label al geeft zonder de AI/),
    ).toBeVisible();
    expect(
      within(block).getByText("Eigen documenten in het archief leest een AI nooit."),
    ).toBeVisible();
    expect(within(block).getByText("Brieven op Niet naar AI")).toBeVisible();
    expect(within(block).getAllByText("Naar geen enkele AI")).toHaveLength(2);
    expect(within(block).getByRole("link", { name: "Naar de labels" })).toHaveAttribute(
      "href",
      `/w/${workspace.id}/labels`,
    );
    expect(
      within(block).getByText("Privébrieven gaan niet naar internet. Nooit naar AI: label Zorg"),
    ).toBeVisible();
    // What comes with a later part is not promised.
    expect(within(block).queryByText(/eerst vragen/i)).not.toBeInTheDocument();
  });

  it("offers an administrator the labels that look sensitive", async () => {
    const block = await show([zorg]);
    expect(
      await within(block).findByRole("heading", { name: "Gevoelige labels", level: 3 }),
    ).toBeVisible();
    expect(within(block).getByText("Er staat nog geen label op Nooit naar AI.")).toBeVisible();
  });

  it("does not tell a member that there are no others than the labels they see", async () => {
    const block = await show([zorg], "member");
    expect(
      await within(block).findByText("Van de labels die jij ziet, staat er geen op Nooit naar AI."),
    ).toBeVisible();
    expect(within(block).queryByText("Gevoelige labels")).not.toBeInTheDocument();
    // Nor how much post anybody has.
    expect(block).not.toHaveTextContent(/\d+ (brief|brieven|privé)/);
  });

  it("claims nothing about labels that cannot be read", async () => {
    aiPageServer();
    server.use(
      http.get(`*${API}/workspaces/${workspace.id}/labels`, () =>
        HttpResponse.json(errorBody("server_error", "Er ging iets mis."), { status: 500 }),
      ),
    );
    const user = userEvent.setup();
    renderApp(aiPath);
    const block = await openBlock(user, TITLE);
    expect(
      await within(block).findByText(
        "Privébrieven gaan niet naar internet. De labels kunnen nu niet worden gelezen.",
      ),
    ).toBeVisible();
    expect(await within(block).findByRole("alert")).toHaveTextContent("Er ging iets mis.");
    expect(within(block).queryByText(/geen label op Nooit/)).not.toBeInTheDocument();
  });
});

describe("Dit staat altijd aan", () => {
  it("lists the six points, and does not promise more than the letter page shows", () => {
    render(<AiAlways />);
    const list = within(screen.getByRole("region", { name: "Dit staat altijd aan" }));
    const points = list.getAllByRole("listitem").map((point) => point.textContent);
    expect(points).toHaveLength(6);
    expect(points[0]).toBe("Een BSN dat Brievie herkent, gaat nooit mee.");
    expect(points[4]).toContain("wat er nu van die brief zou weggaan");
    expect(points[4]).not.toContain("precies");
    expect(points[5]).toBe("Een nieuwe AI-functie staat uit tot een beheerder hem aanzet.");
    // Releasing one letter comes later.
    expect(points.join(" ")).not.toMatch(/vrijgeven|goedkeuren/i);
  });
});
