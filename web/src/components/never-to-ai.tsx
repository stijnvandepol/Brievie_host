import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiFailure, api } from "../api/client";
import { aiStatusQuery, labelsQuery } from "../api/queries";
import type { components } from "../api/schema";
import { readWithoutAi } from "./ai-exception-words";
import { AiLetterPreview } from "./ai-letter-preview";
import { ErrorAlert } from "./page";
import { Badge, CheckRow, MessageBar } from "./ui";

type Document = components["schemas"]["DocumentOut"];
type DetailsIn = components["schemas"]["DocumentDetailsIn"];

/** A details change that only sets "Niet naar AI": every other field says "unchanged". */
function neverToAiBody(on: boolean): DetailsIn {
  return {
    title: "",
    document_type: "",
    clear_expires_on: false,
    clear_retain_until: false,
    remind_days: 0,
    never_to_ai: on,
  };
}

/**
 * Why a letter does not go to the AI, as a badge on the letter: "Niet naar AI" when it is
 * marked so, "Nooit naar AI (label)" when one of its labels is "Nooit naar AI", or "Privé:
 * niet naar AI op internet" for a private letter while the workspace uses an AI service on the
 * internet (a local AI may read it). Nothing for an own document: no AI reads those.
 */
export function AiExclusionBadge({
  workspaceId,
  document,
}: {
  workspaceId: string;
  document: Pick<Document, "kind" | "never_to_ai" | "visibility" | "label_ids">;
}) {
  const status = useQuery(aiStatusQuery(workspaceId));
  const labels = useQuery(labelsQuery(workspaceId));
  if (document.kind === "document") return null;
  if (document.never_to_ai) return <Badge icon="shield">{t`Niet naar AI`}</Badge>;
  const ids = document.label_ids ?? [];
  if ((labels.data ?? []).some((label) => label.never_to_ai && ids.includes(label.id))) {
    return <Badge icon="shield">{t`Nooit naar AI (label)`}</Badge>;
  }
  if (document.visibility === "restricted" && status.data?.mode === "external") {
    return <Badge icon="lock">{t`Privé: niet naar AI op internet`}</Badge>;
  }
  return null;
}

/** The services on the internet that read this letter, by the letter's own proposals: not plain
 * reading ("plain") and not an AI on the own network ("local"). */
export function outsideReaders(document: Pick<Document, "proposals">): string[] {
  const names = (document.proposals ?? []).map((proposal) => proposal.provider);
  return [...new Set(names)].filter((name) => name !== "" && name !== "plain" && name !== "local");
}

/**
 * "Niet naar AI" of a letter, saved at once. Anyone who may change the letter switches it
 * on; off only who switched it on or an admin (`can_switch_off_never_to_ai`), so for anyone
 * else the box is locked and says why. The server decides either way. Below it, while AI is
 * on, "Wat ziet de AI?" shows what would go to the AI for this letter now. A letter that a
 * service on the internet already read says so: the switch works from the next reading on.
 * So does a letter that was read without AI, by a pause or by a choice "Nooit naar AI".
 */
export function NeverToAiSwitch({
  workspaceId,
  document,
  canEdit,
}: {
  workspaceId: string;
  document: Document;
  canEdit: boolean;
}) {
  const queryClient = useQueryClient();
  const save = useMutation({
    mutationFn: async (on: boolean) => {
      const { data, error } = await api.PATCH(
        "/api/v1/workspaces/{workspace_id}/documents/{document_id}/details",
        {
          params: { path: { workspace_id: workspaceId, document_id: document.id } },
          body: neverToAiBody(on),
        },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: async (saved) => {
      queryClient.setQueryData(["workspaces", workspaceId, "documents", document.id], saved);
      // The history has a new line.
      await queryClient.invalidateQueries({ queryKey: ["workspaces", workspaceId] });
    },
  });
  if (document.kind === "document") return null;
  const on = document.never_to_ai;
  const locked = on && !document.can_switch_off_never_to_ai;
  let hint = t`Als dit aan staat, stuurt Brievie deze brief niet naar een AI, ook niet naar een AI op je eigen netwerk. Dat geldt vanaf nu: wat al verstuurd is, haal je niet terug. Wat de AI al voorstelde, blijft staan.`;
  if (!canEdit) {
    hint = t`Je kunt dit niet veranderen.`;
  } else if (locked) {
    hint = t`Alleen wie dit aanzette of een beheerder kan het weer uitzetten.`;
  }
  // A failed letter was not read at all, so not "without AI" either.
  const without = document.status === "failed" ? null : readWithoutAi(document.ai_kept_reason);
  const readers = outsideReaders(document).join(", ");
  return (
    <section className="panel panel-pad" aria-label={t`AI`}>
      <CheckRow
        checked={on}
        onChange={(checked) => save.mutate(checked)}
        disabled={!canEdit || locked || save.isPending}
        hint={hint}
      >
        {t`Niet naar AI`}
      </CheckRow>
      <ErrorAlert error={save.error} />
      {readers ? (
        <MessageBar intent="info">
          {t`Deze brief is al gelezen door een AI-dienst op internet (${readers}). Niet naar AI haalt die tekst daar niet weg.`}
        </MessageBar>
      ) : null}
      {without ? <MessageBar intent="info">{without}</MessageBar> : null}
      <AiLetterPreview
        workspaceId={workspaceId}
        documentId={document.id}
        isPrivate={document.visibility === "restricted"}
      />
    </section>
  );
}
