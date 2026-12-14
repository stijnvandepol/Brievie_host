import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { API, errorBody, HttpResponse, http, server, workspace } from "../test-utils";
import { DocumentAccess } from "./document-access";

const documentId = "9a1b2c3d-4e5f-4a6b-8c7d-0e1f2a3b9999";
const ACCESS = `*${API}/workspaces/${workspace.id}/documents/${documentId}/access`;

function renderAccess() {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={queryClient}>
      <DocumentAccess workspaceId={workspace.id} documentId={documentId} />
    </QueryClientProvider>,
  );
}

describe("who can see this letter", () => {
  it("asks the server only when opened and lists each viewer with the reasons", async () => {
    let asked = 0;
    server.use(
      http.get(ACCESS, () => {
        asked += 1;
        return HttpResponse.json({
          viewers: [
            {
              name: "Anna",
              user_id: "7c1d6a58-6a53-4b8b-9d2f-0a3f5d0a1111",
              reasons: ["op naam van", "is gedeeld"],
            },
            {
              name: "Bert",
              user_id: "7c1d6a58-6a53-4b8b-9d2f-0a3f5d0a2222",
              reasons: ["beheerder"],
            },
          ],
        });
      }),
    );
    const u = userEvent.setup();
    renderAccess();
    expect(asked).toBe(0);

    await u.click(screen.getByText("Wie kan deze brief zien?"));

    const items = await screen.findAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(items[0]).toHaveTextContent("Anna: op naam van, is gedeeld");
    expect(items[1]).toHaveTextContent("Bert: beheerder");
    expect(asked).toBe(1);
  });

  it("shows the server's sentence when the answer fails", async () => {
    server.use(
      http.get(ACCESS, () =>
        HttpResponse.json(errorBody("document_not_found", "Deze brief bestaat niet."), {
          status: 404,
        }),
      ),
    );
    const u = userEvent.setup();
    renderAccess();
    await u.click(screen.getByText("Wie kan deze brief zien?"));

    expect(await screen.findByRole("alert")).toHaveTextContent("Deze brief bestaat niet.");
    expect(screen.queryByRole("listitem")).not.toBeInTheDocument();
  });
});
