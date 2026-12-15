import { fireEvent, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { dayFromNow, dayText, lastMomentOf } from "../grant-days";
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
const anne = "9b2c1d3e-4f5a-4b6c-8d7e-0f1a2b3c4d55";
const page = `/w/${workspace.id}/wie-ziet-mijn-post`;

type Options = {
  counts?: number[];
  previews?: Record<string, unknown>[];
  created?: Record<string, unknown>[];
  outdatedOnce?: boolean;
};

/** Anna (with her own person) on "Wie kan mijn post zien?"; Anne is another member. Every
 * preview answers the next count; `created` collects the bodies of `createPostGrant`. */
function handlers(kind: "home" | "business", options: Options = {}) {
  const { counts = [214], previews = [], created = [], outdatedOnce = false } = options;
  let outdated = outdatedOnce;
  return [
    asRole("member", kind),
    http.get(`${base}/post-access`, () => HttpResponse.json({ sentences: [] })),
    http.get(`${base}/post-grants`, () => HttpResponse.json([])),
    http.get(`${base}/persons`, () => HttpResponse.json([papa, annaPerson])),
    http.get(`${base}/members`, () =>
      HttpResponse.json([
        {
          user_id: user.id,
          name: "Anna",
          role: "member",
          person_id: annaPerson.id,
          can_manage_account: false,
          sorts_post: false,
        },
        {
          user_id: anne,
          name: "Anne",
          role: "member",
          person_id: null,
          can_manage_account: false,
          sorts_post: false,
        },
      ]),
    ),
    http.post(`${base}/post-grants/preview`, async ({ request }) => {
      previews.push((await request.json()) as Record<string, unknown>);
      const n = previews.length;
      return HttpResponse.json({
        categories: [`person:${annaPerson.id}`],
        letter_count: counts[Math.min(n, counts.length) - 1] ?? 0,
        private_count: 0,
        preview_token: `token-${n}`,
      });
    }),
    http.post(`${base}/post-grants`, async ({ request }) => {
      const body = (await request.json()) as Record<string, unknown>;
      created.push(body);
      if (outdated) {
        outdated = false;
        return HttpResponse.json(
          { code: "preview_outdated", message: "Er is iets veranderd. Kijk het nog eens na." },
          { status: 409 },
        );
      }
      return HttpResponse.json({}, { status: 201 });
    }),
    ...loggedInHandlers(),
  ];
}

async function openDialog() {
  const u = userEvent.setup();
  renderApp(page);
  const block = await screen.findByRole("region", { name: "Toegang die jij gaf" });
  await u.click(within(block).getByRole("button", { name: "Iemand toegang geven" }));
  const dialog = await screen.findByRole("dialog", { name: "Iemand toegang geven" });
  const select = await within(dialog).findByLabelText("Wie");
  await within(dialog).findByRole("option", { name: "Anne" });
  await u.selectOptions(select, anne);
  return { u, dialog };
}

describe("Iemand toegang geven", () => {
  it("Meekijken is open again once Vervanger is unticked", async () => {
    server.use(...handlers("business"));
    const { u, dialog } = await openDialog();
    await u.click(within(dialog).getByRole("checkbox", { name: /Vervanger/ }));
    const see = within(dialog).getByRole("radio", { name: "Meekijken" });
    expect(see).toBeEnabled();
    await u.click(see);
    expect(see).toBeChecked();
  });

  it("Thuis starts as Meekijken without an end, and the button says what happens", async () => {
    const previews: Record<string, unknown>[] = [];
    const created: Record<string, unknown>[] = [];
    server.use(...handlers("home", { previews, created }));
    const { u, dialog } = await openDialog();
    expect(within(dialog).getByRole("radio", { name: "Meekijken" })).toBeChecked();
    expect(within(dialog).getByRole("radio", { name: "Helpen" })).not.toBeChecked();
    expect(within(dialog).getByRole("checkbox", { name: "Geen einddatum" })).toBeChecked();
    expect(within(dialog).queryByRole("checkbox", { name: "Vervanger" })).toBeNull();
    expect(within(dialog).queryByLabelText("Tot en met")).toBeNull();
    // The receiver's own name is not offered.
    expect(within(dialog).queryByRole("option", { name: "Anna" })).toBeNull();
    await u.click(within(dialog).getByRole("button", { name: "Verder" }));
    expect(
      await within(dialog).findByText("Anne ziet dan 214 brieven op jouw naam, geen privépost."),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText(
        "Het zijn alle brieven op jouw naam, ook als er nog iemand op staat.",
      ),
    ).toBeInTheDocument();
    expect(previews[0]).toEqual({
      person_id: annaPerson.id,
      grantee_id: anne,
      level: "see",
      ends_at: null,
      includes_private: false,
      preset: "",
    });
    await u.click(within(dialog).getByRole("button", { name: "Ja, Anne mag meekijken" }));
    await vi.waitFor(() => expect(created).toHaveLength(1));
    expect(created[0]).toMatchObject({
      level: "see",
      ends_at: null,
      preset: "",
      confirmed: true,
      preview_token: "token-1",
    });
  });

  it("an end date names its day on the button", async () => {
    server.use(...handlers("home"));
    const { u, dialog } = await openDialog();
    await u.click(within(dialog).getByRole("checkbox", { name: "Geen einddatum" }));
    fireEvent.change(within(dialog).getByLabelText("Tot en met"), {
      target: { value: "2027-01-12" },
    });
    await u.click(within(dialog).getByRole("radio", { name: "Helpen" }));
    await u.click(within(dialog).getByRole("button", { name: "Verder" }));
    expect(
      await within(dialog).findByRole("button", { name: "Ja, Anne mag helpen tot 12 januari" }),
    ).toBeInTheDocument();
  });

  it("Organisatie starts as Vervanger: helpen, an end in two weeks", async () => {
    const previews: Record<string, unknown>[] = [];
    server.use(...handlers("business", { previews }));
    const { u, dialog } = await openDialog();
    expect(within(dialog).getByRole("checkbox", { name: /Vervanger/ })).toBeChecked();
    expect(within(dialog).getByRole("radio", { name: "Helpen" })).toBeChecked();
    // A vervanger helps: Meekijken comes back only without Vervanger.
    expect(within(dialog).getByRole("radio", { name: "Meekijken" })).toBeDisabled();
    expect(within(dialog).queryByRole("checkbox", { name: "Geen einddatum" })).toBeNull();
    const day = dayFromNow(14);
    expect(within(dialog).getByLabelText("Tot en met")).toHaveValue(day);
    await u.click(within(dialog).getByRole("button", { name: "Verder" }));
    const until = dayText.format(new Date(lastMomentOf(day)));
    expect(
      await within(dialog).findByRole("button", { name: `Ja, Anne mag helpen tot ${until}` }),
    ).toBeInTheDocument();
    expect(previews[0]).toMatchObject({
      level: "handle",
      ends_at: lastMomentOf(day),
      preset: "substitute",
    });
  });

  it("an outdated preview shows the new one and asks again", async () => {
    const created: Record<string, unknown>[] = [];
    server.use(...handlers("home", { counts: [214, 215], created, outdatedOnce: true }));
    const { u, dialog } = await openDialog();
    await u.click(within(dialog).getByRole("button", { name: "Verder" }));
    await u.click(await within(dialog).findByRole("button", { name: "Ja, Anne mag meekijken" }));
    expect(
      await within(dialog).findByText("Anne ziet dan 215 brieven op jouw naam, geen privépost."),
    ).toBeInTheDocument();
    expect(
      within(dialog).getByText("Er is iets veranderd. Kijk het nog eens na."),
    ).toBeInTheDocument();
    await u.click(within(dialog).getByRole("button", { name: "Ja, Anne mag meekijken" }));
    await vi.waitFor(() => expect(created).toHaveLength(2));
    expect(created[1]).toMatchObject({ confirmed: true, preview_token: "token-2" });
  });
});
