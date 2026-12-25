import type { QueryClient } from "@tanstack/react-query";
import {
  aiAutopilotQuery,
  aiChoicesQuery,
  aiPrivacyQuery,
  aiStatusQuery,
  fetchAiAutopilot,
  fetchAiChoices,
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
