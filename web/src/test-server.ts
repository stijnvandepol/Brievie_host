import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";

/**
 * Answers every test may rely on without asking: a letter was sent nowhere and can be sent
 * nowhere (the letter page asks on every open), the AI send log is empty, the privacy
 * setting is the default Gemaskeerd and its sample sends nothing worth showing (the AI page
 * asks for these on every open). No letter went to the AI, and the AI does everything it can
 * and is not paused. A test's own handler goes first.
 */
export const server = setupServer(
  http.get("*/api/v1/workspaces/:workspaceId/documents/:documentId/deliveries", () =>
    HttpResponse.json({ deliveries: [], targets: [] }),
  ),
  http.get("*/api/v1/workspaces/:workspaceId/ai/request-log", () => HttpResponse.json([])),
  http.get("*/api/v1/workspaces/:workspaceId/ai/privacy", () =>
    HttpResponse.json({
      preset: "masked",
      categories: ["names", "addresses", "contact", "numbers"],
      in_force: "masked",
      applies: false,
      categories_in_force: ["names", "addresses", "contact", "numbers"],
      label_names: true,
      notice: "",
      more_notice: "",
      notice_outdated: false,
      notice_version: 3,
    }),
  ),
  http.get("*/api/v1/workspaces/:workspaceId/documents/:documentId/ai-requests", () =>
    HttpResponse.json([]),
  ),
  http.get("*/api/v1/workspaces/:workspaceId/ai/choices", () =>
    HttpResponse.json({
      summary: true,
      actions: true,
      payment: true,
      labels: true,
      persons: true,
      paused: false,
      differs: [],
    }),
  ),
  http.post("*/api/v1/workspaces/:workspaceId/ai/privacy/sample", () =>
    HttpResponse.json({ mode: "external", preset: "masked", sends: true, kept: "", text: "" }),
  ),
);
