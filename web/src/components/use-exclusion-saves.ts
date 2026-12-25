import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { refreshAi } from "../api/ai";
import { ApiFailure, api } from "../api/client";
import { aiExclusionsQuery } from "../api/queries";
import type { components } from "../api/schema";
import type { Target } from "./ai-exception-words";

type Exclusions = components["schemas"]["AiExclusionsOut"];
type ExclusionIn = components["schemas"]["AiExclusionIn"];

type Change = { target: Target; never: boolean };

/** The list as it was known before a save, and as the server answered. */
type Saved = { before: Exclusions | undefined; after: Exclusions };

/** Only this one choice: never a list, which somebody else may have changed. */
function bodyOf({ target, never }: Change): ExclusionIn {
  const body: ExclusionIn = {
    kind: target.kind,
    sender: "",
    code: "",
    never,
    // Only the question before it lets letters go again.
    confirmed: !never,
  };
  switch (target.kind) {
    case "person":
      return { ...body, person_id: target.id };
    case "sender":
      return { ...body, sender: target.name };
    default:
      return { ...body, code: target.code };
  }
}

/**
 * Saves choices "Nooit naar AI", one at a time. A save is over when everything about the AI has
 * been asked again, also after an error: when the answer got lost, nobody knows what the server
 * did, so the list is read before it shows a state.
 */
export function useExclusionSaves(workspaceId: string) {
  const queryClient = useQueryClient();
  const [sending, setSending] = useState<Change[]>([]);
  const { queryKey } = aiExclusionsQuery(workspaceId);
  const { mutateAsync } = useMutation({
    scope: { id: `ai-exclusions-${workspaceId}` },
    mutationFn: async (change: Change): Promise<Saved> => {
      const before = queryClient.getQueryData(queryKey);
      const { data, error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai/exclusions", {
        params: { path: { workspace_id: workspaceId } },
        body: bodyOf(change),
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return { before, after: data };
    },
    onSuccess: async ({ after }) => {
      // The server's own answer first: when reading again fails, a good save still shows.
      await queryClient.cancelQueries({ queryKey });
      queryClient.setQueryData(queryKey, after);
    },
    onSettled: () => refreshAi(queryClient, workspaceId),
  });

  return {
    save: async (target: Target, never: boolean): Promise<Saved> => {
      const change = { target, never };
      setSending((list) => [...list, change]);
      try {
        return await mutateAsync(change);
      } finally {
        setSending((list) => list.filter((item) => item !== change));
      }
    },
    sending,
  };
}
