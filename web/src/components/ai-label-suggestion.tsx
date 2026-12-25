import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { aiStatusQuery, labelsQuery } from "../api/queries";
import type { components } from "../api/schema";
import { whereOf } from "./ai-status-line";
import { Icon } from "./icons";
import { LabelChip } from "./label-chip";
import { ErrorAlert } from "./page";

type Label = components["schemas"]["LabelOut"];

/**
 * The beginnings of words that mark a label as sensitive post: care and health, debt and
 * collection, justice and fines. Short on purpose, so the suggestion stays explainable;
 * matched at the start of any word of the name, any case ("Zorgverzekering", "Schulden").
 * A few names match by accident ("Zorgvuldig"); it is only a suggestion, with Verbergen.
 */
const SENSITIVE_STEMS = [
  "zorg",
  "medisch",
  "ziekenhuis",
  "schuld",
  "incasso",
  "deurwaarder",
  "justitie",
  "cjib",
] as const;

/** Whether a label looks like it stands for sensitive post (the start set's "Zorg" does). */
export function looksSensitive(label: Pick<Label, "name" | "system_key">): boolean {
  if (label.system_key === "zorg") return true;
  const words = label.name.toLowerCase().split(/[^\p{L}\p{N}]+/u);
  return words.some((word) => SENSITIVE_STEMS.some((stem) => word.startsWith(stem)));
}

/** The labels the admin put aside, per browser: nothing on the server knows this. */
const key = (workspaceId: string) => `brievie.ai-label-suggestion.${workspaceId}`;

function readAside(workspaceId: string): string[] {
  try {
    const stored: unknown = JSON.parse(window.localStorage.getItem(key(workspaceId)) ?? "[]");
    return Array.isArray(stored) ? stored.filter((id): id is string => typeof id === "string") : [];
  } catch {
    return [];
  }
}

function writeAside(workspaceId: string, ids: string[]): void {
  try {
    window.localStorage.setItem(key(workspaceId), JSON.stringify(ids));
  } catch {
    // Storage blocked: the suggestion comes back on the next visit.
  }
}

/**
 * For a workspace that sends letters to an AI service on the internet: labels that look
 * sensitive (care, debt, justice) but are not "Nooit naar AI" yet, each with one button to
 * mark it. Admins only. Putting the suggestion aside is remembered per label in this
 * browser; a new sensitive label brings it back.
 */
export function AiLabelSuggestion({ workspaceId }: { workspaceId: string }) {
  const queryClient = useQueryClient();
  const status = useQuery(aiStatusQuery(workspaceId));
  const labels = useQuery(labelsQuery(workspaceId));
  const [aside, setAside] = useState(() => readAside(workspaceId));
  const mark = useMutation({
    mutationFn: async (label: Label) => {
      // The name is required: read it fresh, so a rename by someone else meanwhile stays.
      const fresh = await queryClient.fetchQuery({ ...labelsQuery(workspaceId), staleTime: 0 });
      const name = fresh.find((known) => known.id === label.id)?.name ?? label.name;
      const { error } = await api.PUT("/api/v1/workspaces/{workspace_id}/labels/{label_id}", {
        params: { path: { workspace_id: workspaceId, label_id: label.id } },
        // An empty colour keeps the label's own.
        body: { name, color: "", never_to_ai: true },
      });
      if (error !== undefined) throw new ApiFailure(error);
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: labelsQuery(workspaceId).queryKey }),
  });
  if (status.data?.mode !== "external" || !labels.data) return null;
  const open = labels.data.filter(
    (label) => !label.never_to_ai && looksSensitive(label) && !aside.includes(label.id),
  );
  if (open.length === 0) return null;
  return (
    <section className="ai-part" aria-labelledby="ai-label-suggestion-heading">
      <h3 id="ai-label-suggestion-heading">{t`Gevoelige labels`}</h3>
      {status.data.paused ? (
        <p>{t`De AI staat op pauze, dus er gaat nu niets weg. Deze labels lijken over gevoelige post te gaan, zoals zorg, schulden of justitie. Zet je een label op Nooit naar AI, dan gaat een brief met dat label ook na de pauze niet naar de AI-dienst. Een nieuwe brief krijgt een label dan vaak pas nadat de AI hem las, behalve als een regel het label geeft.`}</p>
      ) : whereOf(status.data) === "asleep" ? (
        <p>{t`Er is nog geen akkoord voor de AI-dienst, dus er gaat nu niets weg. Deze labels lijken over gevoelige post te gaan, zoals zorg, schulden of justitie. Zet je een label op Nooit naar AI, dan gaat een brief met dat label ook na akkoord niet naar de AI-dienst. Een nieuwe brief krijgt een label dan vaak pas nadat de AI hem las, behalve als een regel het label geeft.`}</p>
      ) : (
        <p>{t`Deze labels lijken over gevoelige post te gaan, zoals zorg, schulden of justitie. Zet je een label op Nooit naar AI, dan gaat een brief met dat label niet meer naar de AI-dienst. Een nieuwe brief krijgt een label vaak pas nadat de AI hem las. Alleen als een regel het label geeft op de afzender of op woorden in de brief, gaat een nieuwe brief er niet eerst heen.`}</p>
      )}
      <ul className="plain-list suggested-labels">
        {open.map((label) => {
          const name = label.name;
          return (
            <li key={label.id} className="suggested-label">
              <LabelChip label={label} />
              <Button
                className="button secondary"
                aria-label={t`${name} op Nooit naar AI zetten`}
                isPending={mark.isPending && mark.variables?.id === label.id}
                onPress={() => mark.mutate(label)}
              >
                <Icon name="shield" />
                {t`Zet op Nooit naar AI`}
              </Button>
            </li>
          );
        })}
      </ul>
      <ErrorAlert error={mark.error} />
      <div>
        <Button
          className="button-text"
          onPress={() => {
            const ids = [...aside, ...open.map((label) => label.id)];
            writeAside(workspaceId, ids);
            setAside(ids);
          }}
        >
          {t`Verbergen`}
        </Button>
      </div>
    </section>
  );
}
