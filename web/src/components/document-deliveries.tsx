import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import type { components } from "../api/schema";
import { ConfirmDialog } from "./confirm-dialog";
import { failureText } from "./delivery-failure";
import { Icon } from "./icons";
import { ErrorAlert } from "./page";

type Delivery = components["schemas"]["DeliveryOut"];
type Target = components["schemas"]["SendTargetOut"];

// While Paperless works on a letter, the page asks again now and then; not after the
// server's own last look at Paperless (10 minutes after sending), with some room.
const ASK_AGAIN_MS = 15_000;
const STOP_ASKING_AFTER_MS = 15 * 60_000;

export const deliveriesQueryKey = (workspaceId: string, documentId: string) => [
  "workspaces",
  workspaceId,
  "documents",
  documentId,
  "deliveries",
];

function inPaperlessSoon(delivery: Delivery): boolean {
  // A failure code on a sent row: Brievie stopped asking Paperless (`paperless_unconfirmed`).
  return (
    delivery.kind === "paperless" &&
    delivery.state === "sent" &&
    !delivery.in_paperless &&
    !delivery.failure_code
  );
}

function underWay(delivery: Delivery): boolean {
  if (delivery.state === "waiting") return true;
  const since = Date.now() - new Date(delivery.finished_at ?? delivery.created_at).getTime();
  return inPaperlessSoon(delivery) && since < STOP_ASKING_AFTER_MS;
}

/** The status line of one delivery (export-integration spec S 12). */
function statusText(delivery: Delivery): string {
  const code = delivery.failure_code;
  switch (delivery.state) {
    case "waiting":
      return t`Wacht om verstuurd te worden`;
    case "sent":
      if (delivery.kind !== "paperless") return t`Verstuurd`;
      if (delivery.in_paperless) return t`In Paperless`;
      return code ? t`Verstuurd, niet bevestigd door Paperless` : t`Wordt verwerkt in Paperless`;
    case "skipped":
      return t`Niet verstuurd: ${failureText(code)}`;
    default:
      return t`Versturen mislukt: ${failureText(code)}`;
  }
}

/**
 * "Naar Paperless" and where the letter went (export-integration spec S 7.2, S 12). A
 * private letter goes only after the member's own yes. The link to the document in
 * Paperless comes for administrators only; the server leaves it out for others.
 */
export function DocumentDeliveries({
  workspaceId,
  documentId,
  isPrivate,
}: {
  workspaceId: string;
  documentId: string;
  isPrivate: boolean;
}) {
  const queryClient = useQueryClient();
  const queryKey = deliveriesQueryKey(workspaceId, documentId);
  const listed = useQuery({
    queryKey,
    queryFn: async () => {
      const { data, error } = await api.GET(
        "/api/v1/workspaces/{workspace_id}/documents/{document_id}/deliveries",
        { params: { path: { workspace_id: workspaceId, document_id: documentId } } },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    refetchInterval: (query) =>
      query.state.data?.deliveries.some(underWay) ? ASK_AGAIN_MS : false,
  });
  const [asking, setAsking] = useState<{ target: Target; again: boolean } | null>(null);
  const send = useMutation({
    mutationFn: async (input: { target: Target; again: boolean; confirmed: boolean }) => {
      const { error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/documents/{document_id}/send",
        {
          params: { path: { workspace_id: workspaceId, document_id: documentId } },
          body: {
            integration_id: input.target.id,
            private_confirmed: input.confirmed,
            again: input.again,
          },
        },
      );
      if (error !== undefined) throw new ApiFailure(error);
    },
    onError: (error, input) => {
      // Made private since this page loaded: ask the member's own yes first.
      if (
        !input.confirmed &&
        error instanceof ApiFailure &&
        error.code === "document_private_needs_confirm"
      ) {
        setAsking({ target: input.target, again: input.again });
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey }),
  });
  const data = listed.data;
  // A refusal that only asks for the member's yes is answered by the question, not shown.
  const asked =
    send.error instanceof ApiFailure && send.error.code === "document_private_needs_confirm";
  // Nothing to show or to do (also when the list cannot be read): no panel.
  if (!data || (data.deliveries.length === 0 && data.targets.length === 0)) return null;
  const several = data.targets.length > 1;
  const start = (target: Target, again: boolean) => {
    if (isPrivate) setAsking({ target, again });
    else send.mutate({ target, again, confirmed: false });
  };
  return (
    <section className="panel panel-pad" aria-labelledby="deliveries-heading">
      <h2 id="deliveries-heading">{t`Verstuurd`}</h2>
      {data.deliveries.length > 0 ? (
        <ul className="sentence-list" aria-label={t`Waar deze brief heen ging`}>
          {data.deliveries.map((delivery) => (
            <li key={delivery.id}>
              {delivery.integration_name ? `${delivery.integration_name}: ` : ""}
              {statusText(delivery)}
              {delivery.link ? (
                <>
                  {" · "}
                  <a href={delivery.link} target="_blank" rel="noopener noreferrer">
                    {t`bekijken`}
                  </a>
                </>
              ) : null}
            </li>
          ))}
        </ul>
      ) : null}
      <ErrorAlert error={asked ? null : send.error} />
      {data.targets.length > 0 ? (
        <div className="panel-actions">
          {data.targets.map((target) => {
            const last = data.deliveries.find((row) => row.integration_id === target.id);
            if (last?.state === "waiting") return null;
            const again = last !== undefined;
            const name = target.name;
            const label = again
              ? several
                ? t`Opnieuw sturen naar ${name}`
                : t`Opnieuw sturen`
              : several
                ? t`Naar ${name}`
                : t`Naar Paperless`;
            return (
              <Button
                key={target.id}
                className="button-text"
                isPending={send.isPending && send.variables?.target.id === target.id}
                onPress={() => start(target, again)}
              >
                <Icon name="share" />
                {label}
              </Button>
            );
          })}
        </div>
      ) : null}
      <ConfirmDialog
        isOpen={asking !== null}
        onOpenChange={(open) => (open ? null : setAsking(null))}
        title={t`Privé brief versturen?`}
        confirmLabel={t`Toch versturen`}
        tone="primary"
        onConfirm={async () => {
          if (asking) await send.mutateAsync({ ...asking, confirmed: true });
        }}
      >
        <p>{t`Deze brief is privé. In Paperless ziet iedereen met toegang hem.`}</p>
      </ConfirmDialog>
    </section>
  );
}
