import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";

/**
 * Answers every test may rely on without asking: a letter was sent nowhere and can be sent
 * nowhere (the letter page asks on every open), and the AI send log is empty (an admin's AI
 * page asks on every open). A test's own handler goes first.
 */
export const server = setupServer(
  http.get("*/api/v1/workspaces/:workspaceId/documents/:documentId/deliveries", () =>
    HttpResponse.json({ deliveries: [], targets: [] }),
  ),
  http.get("*/api/v1/workspaces/:workspaceId/ai/request-log", () => HttpResponse.json([])),
);
