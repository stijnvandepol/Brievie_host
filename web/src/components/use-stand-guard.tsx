import { t } from "@lingui/core/macro";
import { useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { readAiPrivacy } from "../api/ai";
import type { components } from "../api/schema";
import { isPreset } from "./ai-choice";
import { MessageBar } from "./ui";

type Privacy = components["schemas"]["AiPrivacyOut"];

/**
 * For a switch that means something under the stand the page shows (`preset`): when somebody
 * else chose another stand before it is saved, also while its question was open, nothing is
 * saved and `message` says so.
 */
export function useStandGuard(
  workspaceId: string,
  preset: string | undefined,
  isSaving: boolean,
): {
  /** At a press. What it gives reads the setting as it is by then; null: another stand. */
  hold: () => () => Promise<Privacy | null>;
  message: ReactNode;
} {
  const queryClient = useQueryClient();
  const [movedTo, setMovedTo] = useState<string | null>(null);
  // The stand changed once more: what was said about the last change is over.
  if (movedTo !== null && movedTo !== preset && !isSaving) setMovedTo(null);
  return {
    hold: () => {
      setMovedTo(null);
      // Not known on the page: the first one that is read.
      let shown = preset;
      return async () => {
        const now = await readAiPrivacy(queryClient, workspaceId);
        shown ??= now.preset;
        if (now.preset === shown && isPreset(now.preset)) return now;
        setMovedTo(now.preset);
        return null;
      };
    },
    message:
      movedTo !== null && movedTo === preset ? (
        <MessageBar intent="warning" role="status">
          {t`Iemand anders koos intussen een andere stand. Er is niets opgeslagen. Kijk de keuzes na en kies opnieuw.`}
        </MessageBar>
      ) : null,
  };
}
