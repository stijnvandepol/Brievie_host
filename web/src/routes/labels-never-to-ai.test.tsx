/** "Nooit naar AI" on a label: the marker in the list and the switch in the editor. */
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import {
  API,
  asRole,
  belasting,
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

const zorg = {
  ...sales,
  id: "d5555555-5555-4555-8555-555555555555",
  name: "Zorg",
  color: "red",
  system_key: "zorg",
  never_to_ai: true,
};

/** Records every PUT of `label` and answers it as saved. */
function watchPuts(label: typeof zorg) {
  const puts: Record<string, unknown>[] = [];
  server.use(
    http.put(`${base}/labels/${label.id}`, async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      puts.push(body);
      return HttpResponse.json({ ...label, ...body });
    }),
  );
  return puts;
}

describe("Nooit naar AI on labels", () => {
  it("marks a label that never goes to the AI in the list", async () => {
    server.use(...loggedInHandlers(), ...labelHandlers([belasting, zorg]));
    renderApp(path);
    expect(await screen.findByRole("rowheader", { name: /Zorg.*Nooit naar AI/ })).toBeVisible();
    expect(screen.getByRole("rowheader", { name: "Belastingdienst" })).toBeVisible();
  });

  it("adds a label that never goes to the AI", async () => {
    const posts: Record<string, unknown>[] = [];
    server.use(
      http.post(`${base}/labels`, async ({ request }) => {
        const body = (await request.json()) as Record<string, unknown>;
        posts.push(body);
        return HttpResponse.json({ ...zorg, ...body }, { status: 201 });
      }),
      ...loggedInHandlers(),
      ...labelHandlers([belasting]),
    );
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Label toevoegen" }));
    await user.type(screen.getByRole("textbox", { name: "Naam" }), "Schulden");
    const box = screen.getByRole("checkbox", { name: "Nooit naar AI" });
    expect(box).not.toBeChecked();
    expect(box).toHaveAccessibleDescription(/niet meer naar een AI/);
    await user.click(box);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({ name: "Schulden", never_to_ai: true });
  });

  it("sends nothing about it when it did not change", async () => {
    const puts = watchPuts(zorg);
    server.use(...loggedInHandlers(), ...labelHandlers([zorg]));
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Wijzigen: Zorg" }));
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).not.toHaveProperty("never_to_ai");
  });

  it("a member switches it on", async () => {
    const plain = { ...zorg, never_to_ai: false };
    const puts = watchPuts(plain);
    server.use(asRole("member"), ...loggedInHandlers(), ...labelHandlers([plain]));
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Wijzigen: Zorg" }));
    const box = screen.getByRole("checkbox", { name: "Nooit naar AI" });
    expect(box).toBeEnabled();
    await user.click(box);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ never_to_ai: true });
  });

  it("a member cannot switch it off and reads why", async () => {
    server.use(asRole("member"), ...loggedInHandlers(), ...labelHandlers([zorg]));
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Wijzigen: Zorg" }));
    const box = screen.getByRole("checkbox", { name: "Nooit naar AI" });
    expect(box).toBeChecked();
    expect(box).toBeDisabled();
    expect(box).toHaveAccessibleDescription("Alleen een beheerder kan dit weer uitzetten.");
  });

  it("an admin switches it off", async () => {
    const puts = watchPuts(zorg);
    server.use(...loggedInHandlers(), ...labelHandlers([zorg]));
    const user = userEvent.setup();
    renderApp(path);
    await user.click(await screen.findByRole("button", { name: "Wijzigen: Zorg" }));
    const box = screen.getByRole("checkbox", { name: "Nooit naar AI" });
    expect(box).toBeEnabled();
    await user.click(box);
    await user.click(screen.getByRole("button", { name: "Opslaan" }));
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toMatchObject({ never_to_ai: false });
  });
});
