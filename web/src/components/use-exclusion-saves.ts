import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { doubtAiExclusions, readAiExclusions } from "../api/ai";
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
 * Saves choices "Nooit naar AI", one at a time. The answer of a good save is the whole list. After
 * an error nobody knows what the server did, so the list counts as unknown until it is read again,
 * and stays unknown when that fails too. A save is over when all of that is done.
 */
export function useExclusionSaves(workspaceId: string) {
  const queryClient = useQueryClient();
  const [sending, setSending] = useState<Change[]>([]);
  const { queryKey } = aiExclusionsQuery(workspaceId);
  const { mutateAsync } = useMutation({
    scope: { id: `ai-exclusions-${workspaceId}` },
    // Without a connection it fails and says so; by default it would wait, and look saved.
    networkMode: "always",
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
      await queryClient.cancelQueries({ queryKey });
      queryClient.setQueryData(queryKey, after);
    },
    onError: async (error) => {
      doubtAiExclusions(queryClient, workspaceId, error);
      // A failed read has already made the list unknown; the save reports its own error.
      await readAiExclusions(queryClient, workspaceId).catch(() => undefined);
    },
    // The rest of what the page shows about the AI; the list itself is already up to date.
    onSettled: () =>
      queryClient.invalidateQueries({
        queryKey: ["workspaces", workspaceId, "ai"],
        predicate: (query) => query.queryKey[3] !== "exclusions",
      }),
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
