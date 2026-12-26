import type { QueryClient } from "@tanstack/react-query";
import {
  aiAutopilotQuery,
  aiChoicesQuery,
  aiExclusionsQuery,
  aiPrivacyQuery,
  aiStatusQuery,
  fetchAiAutopilot,
  fetchAiChoices,
  fetchAiExclusions,
  fetchAiPrivacy,
  fetchAiStatus,
} from "./queries";

/**
 * After a save on the page "AI en privacy", also one that failed: everything the page shows
 * about the AI (status, choices, privacy, autopilot, log) is asked again. Its queries all
 * start with this key. A stale autopilot panel could otherwise switch confirming on again.
 */
export async function refreshAi(queryClient: QueryClient, workspaceId: string): Promise<void> {
  await queryClient.invalidateQueries({ queryKey: ["workspaces", workspaceId, "ai"] });
}

/*
 * The status, privacy setting, choices and autopilot as the server has them now. The server is
 * asked directly: a read through the cache that something else cancels hands back the old
 * answer. An older read under way is ended first, so it cannot come in over this one.
 */

export async function readAiStatus(queryClient: QueryClient, workspaceId: string) {
  const { queryKey } = aiStatusQuery(workspaceId);
  await queryClient.cancelQueries({ queryKey, exact: true });
  const now = await fetchAiStatus(workspaceId);
  queryClient.setQueryData(queryKey, now);
  return now;
}

export async function readAiPrivacy(queryClient: QueryClient, workspaceId: string) {
  const { queryKey } = aiPrivacyQuery(workspaceId);
  await queryClient.cancelQueries({ queryKey, exact: true });
  const now = await fetchAiPrivacy(workspaceId);
  queryClient.setQueryData(queryKey, now);
  return now;
}

export async function readAiChoices(queryClient: QueryClient, workspaceId: string) {
  const { queryKey } = aiChoicesQuery(workspaceId);
  await queryClient.cancelQueries({ queryKey, exact: true });
  const now = await fetchAiChoices(workspaceId);
  queryClient.setQueryData(queryKey, now);
  return now;
}

export async function readAiAutopilot(queryClient: QueryClient, workspaceId: string) {
  const { queryKey } = aiAutopilotQuery(workspaceId);
  await queryClient.cancelQueries({ queryKey, exact: true });
  const now = await fetchAiAutopilot(workspaceId);
  queryClient.setQueryData(queryKey, now);
  return now;
}

/** The list is no fact any more: a save got no answer. What was known stays in the cache for
 * the rows that show the save; `useExclusionList` hides it from everything else. */
export function doubtAiExclusions(queryClient: QueryClient, workspaceId: string, error: Error) {
  const { queryKey } = aiExclusionsQuery(workspaceId);
  queryClient.getQueryCache().find({ queryKey, exact: true })?.setState({ status: "error", error });
}

/** The list "Nooit naar AI" as the server has it now. When that fails the cached one goes too:
 * nobody knows what stands on it. */
export async function readAiExclusions(queryClient: QueryClient, workspaceId: string) {
  const { queryKey } = aiExclusionsQuery(workspaceId);
  await queryClient.cancelQueries({ queryKey, exact: true });
  try {
    const now = await fetchAiExclusions(workspaceId);
    queryClient.setQueryData(queryKey, now);
    return now;
  } catch (reason) {
    const error = reason instanceof Error ? reason : new Error("unreadable");
    queryClient
      .getQueryCache()
      .find({ queryKey, exact: true })
      ?.setState({ data: undefined, status: "error", error });
    throw error;
  }
}
