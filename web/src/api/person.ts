import { hashKey, type QueryClient } from "@tanstack/react-query";
import type { RouterHistory } from "@tanstack/react-router";
import { clearHiddenBackupProblems } from "../backup-warning";
import { clearDismissed } from "../duplicate-notice";
import { clearLetterGone } from "../lost-letter";
import { resetSearch } from "../search-term";
import { clearUndo } from "../undo-trash";
import { clearUnsent, clearUploads } from "../upload-queues";
import { dropLateAnswers } from "./client";
import { backupStatusQuery, meQuery, setupStatusQuery } from "./queries";
import type { components } from "./schema";

type User = components["schemas"]["UserOut"];

const ME = hashKey(meQuery.queryKey);
const SETUP_STATUS = hashKey(setupStatusQuery.queryKey);
const BACKUP_STATUS = hashKey(backupStatusQuery.queryKey);

/** Who this tab was last signed in as: only the id, only in memory. It outlives the session,
 * to tell the same person coming back from somebody else. */
const lastPerson = new WeakMap<QueryClient, string>();

/** What is kept of a person outside the query cache, and the answers still on their way. */
function forgetTheRest(queryClient: QueryClient): void {
  dropLateAnswers();
  clearUploads();
  queryClient.getMutationCache().clear();
  resetSearch();
  clearUndo();
  clearDismissed();
  clearLetterGone();
  clearHiddenBackupProblems();
}

/**
 * Forgets everything this tab keeps of the person who used it. Not while one of their pages
 * is still open: that page would ask everything again.
 */
export function forgetPerson(queryClient: QueryClient): void {
  queryClient.getQueryCache().clear();
  forgetTheRest(queryClient);
}

/**
 * The login screen is open, so the pages of the person before are gone: forget them. Only
 * when something is left. The screen also mounts anew on a change of language, while its own
 * route guard is asking the server; that must go on.
 */
export function forgetAtLogin(queryClient: QueryClient): void {
  const left = queryClient
    .getQueryCache()
    .getAll()
    .some((query) => query.queryHash !== ME && query.queryHash !== SETUP_STATUS);
  if (left) forgetPerson(queryClient);
}

/**
 * The one way in after every kind of sign-in (password, code, reset link, invitation, setup):
 * forgets whoever was here before the new `me` is set. Returns whether this is the person
 * this tab was last signed in as; only they may go back to the page that was open.
 */
export function signedIn(queryClient: QueryClient, user: User): boolean {
  const samePerson = lastPerson.get(queryClient) === user.id;
  forgetPerson(queryClient);
  // How many files did not go is for the person who chose them.
  if (!samePerson) clearUnsent();
  lastPerson.set(queryClient, user.id);
  queryClient.setQueryData(meQuery.queryKey, user);
  return samePerson;
}

/**
 * The server answered who is signed in. Somebody else than before, without a sign-in in this
 * tab (they signed in in another one): forget what was loaded, also for the open page, and go
 * to the start page. What a workspace page itself holds (a typed term, a dialog) goes with it:
 * `WorkspaceOutlet` draws the page afresh for another person.
 */
export function checkPerson(queryClient: QueryClient, history: RouterHistory): void {
  const user = queryClient.getQueryData(meQuery.queryKey);
  if (!user) return;
  const before = lastPerson.get(queryClient);
  lastPerson.set(queryClient, user.id);
  if (before === undefined || before === user.id) return;
  forgetTheRest(queryClient);
  clearUnsent();
  // A reset, not a removal: a page that is open keeps showing the data of a removed query.
  // The back-up is emptied without asking again: the banner of a server admin is still on the
  // page, and the next person may be none.
  for (const query of queryClient.getQueryCache().findAll({ queryKey: backupStatusQuery.queryKey }))
    query.reset();
  void queryClient.resetQueries({
    predicate: (query) => query.queryHash !== ME && query.queryHash !== BACKUP_STATUS,
  });
  history.replace("/");
}

/** Whether this query is the one that asks who is signed in. */
export function asksWhoIsSignedIn(query: { queryHash: string }): boolean {
  return query.queryHash === ME;
}
