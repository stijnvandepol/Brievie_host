import { HttpResponse, http } from "msw";
import { setupServer } from "msw/node";

/**
 * Answers every test may rely on without asking: a letter was sent nowhere and can be sent
 * nowhere (the letter page asks on every open), the AI send log is empty, the privacy
 * setting is the default Gemaskeerd and its sample sends nothing worth showing (the AI page
 * asks for these on every open). No letter went to the AI, and the AI does everything it can
 * and is not paused. Nothing stands on "Nooit naar AI", and the workspace has no persons (an
 * administrator's AI page asks for both). The back-up of the server is in order (every page of
 * a server admin asks). A test's own handler goes first.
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
  http.get("*/api/v1/workspaces/:workspaceId/ai/exclusions", () =>
    HttpResponse.json({
      persons: [],
      senders: [],
      subjects: [],
      scan_folder: false,
      known_senders: [],
    }),
  ),
  http.get("*/api/v1/server/backup-status", () =>
    HttpResponse.json({
      destination: "folder",
      last_success_at: "2026-11-23T02:31:00Z",
      last_success_size_bytes: 12_400_000,
      last_failure_at: null,
      last_failure_reason: "",
      last_check_at: null,
      running: false,
      late: false,
      destination_ready: true,
      first_backup_at: null,
      running_too_long: false,
    }),
  ),
  http.get("*/api/v1/workspaces/:workspaceId/persons", () => HttpResponse.json([])),
  http.post("*/api/v1/workspaces/:workspaceId/ai/privacy/sample", () =>
    HttpResponse.json({ mode: "external", preset: "masked", sends: true, kept: "", text: "" }),
  ),
);
