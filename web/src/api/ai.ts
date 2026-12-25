import type { QueryClient } from "@tanstack/react-query";

/**
 * After a save on the page "AI en privacy", also one that failed: everything the page shows
 * about the AI (status, choices, privacy, autopilot, log) is asked again. Its queries all
 * start with this key. A stale autopilot panel could otherwise switch confirming on again.
 */
export async function refreshAi(queryClient: QueryClient, workspaceId: string): Promise<void> {
  await queryClient.invalidateQueries({ queryKey: ["workspaces", workspaceId, "ai"] });
}
