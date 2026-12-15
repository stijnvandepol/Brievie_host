import { MutationCache, QueryCache, QueryClient } from "@tanstack/react-query";
import type { RouterHistory } from "@tanstack/react-router";
import { resetSearch } from "../search-term";
import { clearUndo } from "../undo-trash";
import { ApiFailure } from "./client";
import { meQuery } from "./queries";

/** The server says the session is gone (idle limit, signed out elsewhere, revoked). A wrong
 * password at the login form is another code (`invalid_credentials`). */
export function isSessionEnded(error: unknown): boolean {
  return error instanceof ApiFailure && error.code === "not_authenticated";
}

// Screens that are meant for somebody who is not signed in: nothing to go back to there.
const OPEN_SCREENS = ["/login", "/setup", "/invitation", "/password-reset", "/pair-app"];

function isOpenScreen(pathname: string): boolean {
  return OPEN_SCREENS.some((screen) => pathname === screen || pathname.startsWith(`${screen}/`));
}

/**
 * A session that ends while a page is open: forget what belongs to the person, mark nobody
 * as signed in and go to the login screen, with the page they were on as `redirect`
 * (path and query only: never the fragment, which can hold a one-time token). Many
 * requests can fail at once; only the first one moves the page.
 */
export function endSession(queryClient: QueryClient, history: RouterHistory): void {
  const { pathname, search } = history.location;
  if (isOpenScreen(pathname)) return;
  // The route guards ask `me` again on the way to the login screen and see nobody.
  queryClient.setQueryData(meQuery.queryKey, null);
  resetSearch();
  clearUndo();
  history.push(`/login?redirect=${encodeURIComponent(`${pathname}${search}`)}`);
}

/** The app's one QueryClient: any query or mutation that answers `not_authenticated` ends
 * the session in the browser too. */
export function createQueryClient(history: RouterHistory): QueryClient {
  const onError = (error: unknown) => {
    if (isSessionEnded(error)) endSession(queryClient, history);
  };
  const queryClient = new QueryClient({
    queryCache: new QueryCache({ onError }),
    mutationCache: new MutationCache({ onError }),
    defaultOptions: { queries: { retry: false } },
  });
  return queryClient;
}
