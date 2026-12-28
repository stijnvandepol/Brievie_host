import { t } from "@lingui/core/macro";
import { useInfiniteQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { Button } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import type { components } from "../api/schema";
import { dateFormat } from "../format";
import { ErrorAlert } from "./page";
import { EmptyState, Loading } from "./ui";

type Entry = components["schemas"]["AiRequestLogEntryOut"];

/** The server's default page; a shorter page is the last one. */
export const SEND_LOG_PAGE = 50;

const dateTime = dateFormat({ dateStyle: "medium", timeStyle: "short" });

/** What happened to the letter, in plain words; a later code shows as it comes. The own network
 * (`host` "local") may read a private letter, so "privébrief" is not the reason there. */
export function outcomeLabel(outcome: string, host = ""): string {
  switch (outcome) {
    case "sent":
      return t`Verstuurd`;
    case "failed":
      return t`Geen bruikbaar antwoord. De tekst kan wel verstuurd zijn.`;
    case "excluded_private":
      return host === "local"
        ? t`Niet verstuurd: deze brief mag niet naar de AI`
        : t`Niet verstuurd: privébrief`;
    case "excluded_flag":
      return t`Niet verstuurd: Niet naar AI`;
    case "excluded_label":
      return t`Niet verstuurd: label Nooit naar AI`;
    case "blocked_by_guard":
      return t`Niet verstuurd: de laatste controle vond persoonsgegevens`;
    default:
      return outcome;
  }
}

/**
 * How much of the letter the setting sends, by the names of the AI page; a later code shows
 * as it comes. The own network (`host` "local") reads the whole text whatever is chosen.
 */
export function presetLabel(preset: string, host = ""): string {
  if (host === "local") return t`Hele tekst (eigen netwerk)`;
  switch (preset) {
    case "full":
      return t`Volledig`;
    case "masked":
      return t`Gemaskeerd`;
    case "strict":
      return t`Streng`;
    default:
      return preset;
  }
}

/** A category of masked values; a later one shows as it comes. */
export function categoryLabel(category: string): string {
  switch (category) {
    case "bsn":
      return t`BSN`;
    case "names":
      return t`namen`;
    case "addresses":
      return t`adressen`;
    case "contact":
      return t`contactgegevens`;
    case "numbers":
      return t`nummers`;
    default:
      return category;
  }
}

/** "BSN 2, namen 3", or "Geen" when nothing was masked. */
export function maskedText(counts: Record<string, number> | undefined): string {
  const parts = Object.entries(counts ?? {})
    .filter(([, count]) => count > 0)
    .map(([category, count]) => `${categoryLabel(category)} ${count}`);
  return parts.length > 0 ? parts.join(", ") : t`Geen`;
}

/** Whether any category has a count above zero. */
function anyCount(counts: Record<string, number> | undefined): boolean {
  return Object.values(counts ?? {}).some((count) => count > 0);
}

function Row({ workspaceId, entry }: { workspaceId: string; entry: Entry }) {
  const time = dateTime.format(new Date(entry.created_at));
  const found = maskedText(entry.masked_counts);
  return (
    <tr>
      <th scope="row" className="num">
        <time dateTime={entry.created_at}>{time}</time>
      </th>
      <td>
        {/* A letter the admin may not see, or one that is gone, says so on its own page.
            The name holds the time: a list of links must not be fifty equal names. */}
        <Link
          to="/w/$workspaceId/post/$documentId"
          params={{ workspaceId, documentId: entry.document_id }}
          aria-label={t`Brief bekijken (gelezen op ${time})`}
        >
          {t`Brief bekijken`}
        </Link>
      </td>
      <td>{entry.host === "local" ? t`Eigen netwerk` : entry.host}</td>
      <td>{entry.model}</td>
      <td>{presetLabel(entry.preset, entry.host)}</td>
      <td>{outcomeLabel(entry.outcome, entry.host)}</td>
      {/* A row the last check stopped holds what it found, not codes that went along. */}
      <td>
        {entry.outcome === "blocked_by_guard" && anyCount(entry.masked_counts)
          ? t`Gevonden: ${found}`
          : maskedText(entry.masked_counts)}
      </td>
    </tr>
  );
}

/**
 * "Verzendlogboek AI" (admins): per request to the AI, or letter kept from it, when, which service and model,
 * what was sent or why not, and how many values were masked. Never text, names or a key:
 * the server keeps none of that. Newest first, "Meer laden" for the next page (keyset: the
 * last row's time and id). The server leaves out that a letter was kept home when the
 * administrator may not see it or it is in the trash; the last line says so.
 */
export function AiSendLog({ workspaceId }: { workspaceId: string }) {
  const log = useInfiniteQuery({
    queryKey: ["workspaces", workspaceId, "ai", "request-log"],
    initialPageParam: null as { before: string; before_id: string } | null,
    queryFn: async ({ pageParam }) => {
      const { data, error } = await api.GET("/api/v1/workspaces/{workspace_id}/ai/request-log", {
        params: {
          path: { workspace_id: workspaceId },
          query: { limit: SEND_LOG_PAGE, ...(pageParam ?? {}) },
        },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    getNextPageParam: (last) => {
      const end = last[last.length - 1];
      return last.length >= SEND_LOG_PAGE && end
        ? { before: end.created_at, before_id: end.id }
        : undefined;
    },
  });
  const entries = log.data?.pages.flat() ?? [];
  return (
    <section className="panel panel-pad">
      <h2>{t`Verzendlogboek AI`}</h2>
      <p className="muted">{t`Elke keer dat Brievie een brief met AI las: wanneer, naar welke dienst, en of de tekst wegging. Vraagt Brievie het nog een keer, dan staat de brief er twee keer. De tekst zelf staat hier nooit. Brievie bewaart dit logboek 180 dagen.`}</p>
      {log.isPending ? <Loading /> : null}
      <ErrorAlert error={log.error} />
      {log.data && entries.length === 0 ? (
        <EmptyState icon="document">{t`Er staat nog niets in het verzendlogboek.`}</EmptyState>
      ) : null}
      {entries.length > 0 ? (
        // biome-ignore lint/a11y/noNoninteractiveTabindex: a scrolling box must be reachable by keyboard (WCAG 2.1.1).
        <section className="table-scroll" aria-label={t`Verzendlogboek AI`} tabIndex={0}>
          <table className="table table-wide">
            <thead>
              <tr>
                <th scope="col">{t`Tijdstip`}</th>
                <th scope="col">{t`Brief`}</th>
                <th scope="col">{t`Dienst`}</th>
                <th scope="col">{t`Model`}</th>
                <th scope="col">{t`Instelling`}</th>
                <th scope="col">{t`Uitkomst`}</th>
                <th scope="col">{t`Codes`}</th>
              </tr>
            </thead>
            <tbody>
              {entries.map((entry) => (
                <Row key={entry.id} workspaceId={workspaceId} entry={entry} />
              ))}
            </tbody>
          </table>
        </section>
      ) : null}
      {log.hasNextPage ? (
        <div>
          <Button
            className="button secondary"
            isPending={log.isFetchingNextPage}
            onPress={() => log.fetchNextPage()}
          >
            {t`Meer laden`}
          </Button>
        </div>
      ) : null}
      {log.data ? (
        <p className="muted">
          {t`Mag je een brief niet zien, of staat hij in de prullenbak? Dan staat hier niet dat hij thuisbleef.`}
        </p>
      ) : null}
    </section>
  );
}
