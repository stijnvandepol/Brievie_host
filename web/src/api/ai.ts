import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { aiAutopilotQuery, aiChoicesQuery, aiPrivacyQuery, aiStatusQuery } from "./queries";

/**
 * After a save on the page "AI en privacy", also one that failed: everything the page shows
 * about the AI (status, choices, privacy, autopilot, log) is asked again. Its queries all
 * start with this key. A stale autopilot panel could otherwise switch confirming on again.
 */
export async function refreshAi(queryClient: QueryClient, workspaceId: string): Promise<void> {
  await queryClient.invalidateQueries({ queryKey: ["workspaces", workspaceId, "ai"] });
}

/** Ends a read that is under way, so the next one starts now and does not join it. */
async function endRead(queryClient: QueryClient, queryKey: QueryKey): Promise<void> {
  await queryClient.cancelQueries({ queryKey, exact: true });
}

/** The status, privacy setting, choices and autopilot as the server has them now, never from the cache. */
export async function readAiStatus(queryClient: QueryClient, workspaceId: string) {
  const query = aiStatusQuery(workspaceId);
  await endRead(queryClient, query.queryKey);
  return queryClient.fetchQuery({ ...query, staleTime: 0 });
}

export async function readAiPrivacy(queryClient: QueryClient, workspaceId: string) {
  const query = aiPrivacyQuery(workspaceId);
  await endRead(queryClient, query.queryKey);
  return queryClient.fetchQuery({ ...query, staleTime: 0 });
}

export async function readAiChoices(queryClient: QueryClient, workspaceId: string) {
  const query = aiChoicesQuery(workspaceId);
  await endRead(queryClient, query.queryKey);
  return queryClient.fetchQuery({ ...query, staleTime: 0 });
}

export async function readAiAutopilot(queryClient: QueryClient, workspaceId: string) {
  const query = aiAutopilotQuery(workspaceId);
  await endRead(queryClient, query.queryKey);
  return queryClient.fetchQuery({ ...query, staleTime: 0 });
}
