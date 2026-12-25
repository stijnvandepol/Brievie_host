import { t } from "@lingui/core/macro";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import { ApiFailure, api } from "../api/client";
import type { components } from "../api/schema";
import { OutgoingView } from "./ai-outgoing";
import { ErrorAlert } from "./page";
import { Loading } from "./ui";

type SampleIn = components["schemas"]["AiPrivacySampleIn"];

/** How long the sample waits after the last change before it asks the server. */
export const SAMPLE_DELAY_MS = 400;

/** `value`, once it has not changed for `delay` ms. The timer stops when the view goes. */
function useSettled(value: string, delay: number): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

function sampleNote(live: boolean, waits: boolean): string {
  if (live) {
    return waits
      ? t`Een verzonnen brief aan de eerste persoon in deze werkruimte, zoals de AI-dienst hem krijgt tot er akkoord is voor de nieuwe uitleg. Er wordt niets opgeslagen of verstuurd.`
      : t`Een verzonnen brief aan de eerste persoon in deze werkruimte, zoals de AI-dienst hem krijgt met wat je nu kiest. Er wordt niets opgeslagen of verstuurd.`;
  }
  return waits
    ? t`Een verzonnen brief aan de eerste persoon in deze werkruimte, zoals een AI-dienst op internet hem zou krijgen tot er akkoord is voor de nieuwe uitleg. Er wordt niets opgeslagen of verstuurd.`
    : t`Een verzonnen brief aan de eerste persoon in deze werkruimte, zoals een AI-dienst op internet hem zou krijgen met wat je nu kiest. Er wordt niets opgeslagen of verstuurd.`;
}

/**
 * "Wat ziet de AI?" beside the choice: a made-up letter as the AI service would get it under
 * the choice made now, before it is saved. Asked again a moment after
 * the last change; the previous answer stays in view meanwhile. Nothing is kept once the
 * page is left (`gcTime: 0`), nothing is stored on the server.
 */
export function AiSample({
  workspaceId,
  preset,
  categories,
  labelNames,
  persons,
  waits = false,
  live = true,
}: {
  workspaceId: string;
  preset: string;
  categories: string[];
  /** Left out: as saving the preset would set it. */
  labelNames?: boolean;
  /** Whether the list of persons goes along; left out: as stored. */
  persons?: boolean;
  /** Part of what is chosen waits for a newer notice: this is the letter until then. */
  waits?: boolean;
  /** Letters go to an AI service on the internet now; else this is how it would be. */
  live?: boolean;
}) {
  const headingId = useId();
  const choice = useSettled(
    JSON.stringify({ preset, categories, label_names: labelNames, persons } satisfies SampleIn),
    SAMPLE_DELAY_MS,
  );
  const sample = useQuery({
    // Its own key, outside the workspace's: invalidating the workspace must not ask the
    // server again (the sample is throttled).
    queryKey: ["ai-privacy-sample", workspaceId, choice],
    queryFn: async () => {
      const body: SampleIn = JSON.parse(choice);
      const { data, error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/ai/privacy/sample",
        { params: { path: { workspace_id: workspaceId } }, body },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    gcTime: 0,
    staleTime: Number.POSITIVE_INFINITY,
    placeholderData: keepPreviousData,
    retry: false,
  });
  return (
    <section
      className="ai-sample"
      aria-labelledby={headingId}
      aria-busy={sample.isFetching || undefined}
    >
      <h3 id={headingId} className="ai-sample-title">{t`Wat ziet de AI?`}</h3>
      <p className="muted small ai-sample-note">{sampleNote(live, waits)}</p>
      <ErrorAlert error={sample.error} />
      {sample.data ? <OutgoingView preview={sample.data} level={4} /> : null}
      {!sample.data && !sample.error ? <Loading /> : null}
    </section>
  );
}
