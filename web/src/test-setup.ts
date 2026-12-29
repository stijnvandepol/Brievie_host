import "./test-locale";
import "@testing-library/jest-dom/vitest";
import { cleanup, configure } from "@testing-library/react";
import { afterAll, afterEach, beforeAll, expect } from "vitest";
import { clearHiddenBackupProblems } from "./backup-warning";
import { setLocale } from "./i18n";
import { resetSearch } from "./search-term";
import { settleApps } from "./test-apps";
import { server } from "./test-server";
import { clearUndo } from "./undo-trash";
import { clearUnsent, clearUploads } from "./upload-queues";

beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
afterEach(async () => {
  const leftover = await settleApps();
  if (process.env.DEBUG_SETTLE && leftover.length > 0) {
    process.stderr.write(
      `UNSETTLED ${expect.getState().currentTestName}: ${leftover.join("; ")}\n`,
    );
  }
  cleanup();
  setLocale("nl");
  resetSearch();
  clearUndo();
  clearUploads();
  clearUnsent();
  clearHiddenBackupProblems();
  server.resetHandlers();
  document.cookie = "csrftoken=; Max-Age=0; path=/";
});
afterAll(() => server.close());

// A full suite runs many jsdom workers at once: the default 1 s for findBy/waitFor is too tight.
configure({ asyncUtilTimeout: 5000 });

// The router scrolls to the top after navigating; jsdom does not implement it.
window.scrollTo = () => {};
