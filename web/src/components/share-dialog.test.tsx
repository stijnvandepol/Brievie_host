import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import {
  API,
  documentDetail,
  errorBody,
  HttpResponse,
  homeVisibility,
  http,
  server,
  user,
  workspace,
} from "../test-utils";
import { ShareDialog } from "./share-dialog";

const bert = { user_id: "7c1d6a58-6a53-4b8b-9d2f-0a3f5d0a2222", name: "Bert" };
const member = { person_id: null, sorts_post: false };
const members = [
  { ...member, user_id: user.id, name: "Anna", role: "admin", can_manage_account: true },
  { ...member, ...bert, role: "member", can_manage_account: false },
];
const VISIBILITY = `*${API}/workspaces/${workspace.id}/documents/${documentDetail.id}/visibility`;

function backend() {
  server.use(
    http.get(`*${API}/me`, () => HttpResponse.json(user)),
    http.get(`*${API}/workspaces/${workspace.id}/members`, () => HttpResponse.json(members)),
    http.get(`*${API}/workspaces/${workspace.id}/visibility`, () =>
      HttpResponse.json(homeVisibility),
    ),
  );
}

function renderDialog(mode: "private" | "share", document: typeof documentDetail = documentDetail) {
  const onClose = vi.fn();
  const onGone = vi.fn();
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <ShareDialog
        workspaceId={workspace.id}
        document={document}
        mode={mode}
        onClose={onClose}
        onGone={onGone}
      />
    </QueryClientProvider>,
  );
  return { onClose, onGone };
}

describe("share dialog", () => {
  it("shares a letter with the ticked members only and closes", async () => {
    backend();
    let sent: unknown;
    server.use(
      http.put(VISIBILITY, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ ...documentDetail, can_read: true });
      }),
    );
    const u = userEvent.setup();
    const { onClose, onGone } = renderDialog("share");

    // Not yourself: on a letter that is not private you are no share of your own.
    await u.click(await screen.findByRole("checkbox", { name: "Bert" }));
    expect(screen.queryByRole("checkbox", { name: "Anna" })).not.toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Opslaan" }));

    await vi.waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(sent).toEqual({ visibility: "workspace", shared_user_ids: [bert.user_id] });
    expect(onGone).not.toHaveBeenCalled();
  });

  it("makes a letter private and keeps you in it, fixed and ticked", async () => {
    backend();
    let sent: unknown;
    server.use(
      http.put(VISIBILITY, async ({ request }) => {
        sent = await request.json();
        return HttpResponse.json({ ...documentDetail, can_read: true });
      }),
    );
    const u = userEvent.setup();
    const { onClose } = renderDialog("private");

    const own = await screen.findByRole("checkbox", { name: "Jij" });
    expect(own).toBeChecked();
    expect(own).toBeDisabled();
    await u.click(screen.getByRole("button", { name: "Privé maken" }));

    await vi.waitFor(() => expect(onClose).toHaveBeenCalledTimes(1));
    expect(sent).toEqual({ visibility: "restricted", shared_user_ids: [] });
  });

  it("warns before you take your own share away from a private letter and calls onGone", async () => {
    backend();
    server.use(
      http.put(VISIBILITY, () =>
        HttpResponse.json({ ...documentDetail, id: documentDetail.id, can_read: false }),
      ),
    );
    const u = userEvent.setup();
    const { onClose, onGone } = renderDialog("share", {
      ...documentDetail,
      visibility: "restricted",
      shared_user_ids: [user.id],
    });

    const own = await screen.findByRole("checkbox", { name: /^Jij/ });
    expect(own).toBeChecked();
    await u.click(own);
    expect(
      screen.getByText("Daarna kun je deze brief zelf misschien niet meer openen."),
    ).toBeInTheDocument();
    await u.click(screen.getByRole("button", { name: "Opslaan" }));

    await vi.waitFor(() => expect(onGone).toHaveBeenCalledTimes(1));
    expect(onClose).not.toHaveBeenCalled();
  });

  it("shows the server's sentence and stays open when saving is refused", async () => {
    backend();
    server.use(
      http.put(VISIBILITY, () =>
        HttpResponse.json(errorBody("member_not_found", "Dat lid bestaat niet (meer)."), {
          status: 404,
        }),
      ),
    );
    const u = userEvent.setup();
    const { onClose, onGone } = renderDialog("share");
    await u.click(await screen.findByRole("checkbox", { name: "Bert" }));
    await u.click(screen.getByRole("button", { name: "Opslaan" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Dat lid bestaat niet (meer).");
    expect(onClose).not.toHaveBeenCalled();
    expect(onGone).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Opslaan" })).toBeEnabled();
  });
});
