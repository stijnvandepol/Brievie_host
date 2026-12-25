import { plural, t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { ApiFailure, api } from "../api/client";
import type { components } from "../api/schema";
import { dateFormat, formatList } from "../format";
import { categoryLabel, presetLabel } from "./ai-send-log";
import { ErrorAlert } from "./page";
import { Loading } from "./ui";

type Request = components["schemas"]["AiLetterRequestOut"];

const day = dateFormat({ dateStyle: "long" });
const clock = dateFormat({ timeStyle: "short" });

/** What `shared` can hold, in the order it is read out; a later code comes after these. */
const SHARED_ORDER = [
  "names",
  "sender",
  "addresses",
  "contact",
  "numbers",
  "label_names",
  "persons",
];

/** A kind that could go along readable; a later one shows as it comes. */
function sharedLabel(code: string): string {
  switch (code) {
    case "sender":
      return t`afzender`;
    case "contact":
      return t`telefoonnummers en e-mailadressen`;
    case "label_names":
      return t`namen van labels`;
    case "persons":
      return t`de lijst van personen`;
    default:
      return categoryLabel(code);
  }
}

/**
 * How much of the text was a code, or "" when the row cannot tell. Under Streng never a
 * number (the server gives none: it could tell about someone else's post), and only the
 * kinds the row shows were masked. An empty `shared` can be a row from before it was
 * recorded: then only the names, which Streng always masks.
 */
function codesText({ preset, outcome, masked_counts, shared = [] }: Request): string {
  if (preset === "strict") {
    const kinds = ["names", "addresses", "numbers"].filter(
      (kind) => kind === "names" || (shared.length > 0 && !shared.includes(kind)),
    );
    const list = formatList(kinds.map(categoryLabel));
    return t`Wat Brievie herkende aan ${list}, was een code.`;
  }
  const counts = Object.values(masked_counts ?? {});
  if (counts.length === 0) return "";
  const total = counts.reduce((sum, count) => sum + count, 0);
  if (preset === "full") {
    if (total > 0) return t`Alleen een BSN werd een code.`;
    return outcome === "failed" ? t`Het ging om de hele tekst.` : t`De hele tekst ging mee.`;
  }
  if (preset !== "masked") return "";
  if (total === 0) return t`Brievie herkende niets dat een code moest worden.`;
  return plural(total, { one: "# gegeven was een code.", other: "# gegevens waren een code." });
}

/** Which kinds could go along readable, or "" for an empty list: that says nothing (see
 * `codesText`). The list of persons holds codes, except under Volledig. */
function readableText({ preset, shared = [] }: Request): string {
  const place = (code: string) => SHARED_ORDER.indexOf(code) + 1 || SHARED_ORDER.length + 1;
  const kinds = shared
    .filter((code) => code !== "persons" || preset === "full")
    .sort((a, b) => place(a) - place(b))
    .map(sharedLabel)
    .join(", ");
  return kinds ? t`Leesbaar mee kon gaan: ${kinds}.` : "";
}

/** One request of the letter in plain words: when, to which service, and what was a code. */
export function requestText(request: Request): string {
  const at = new Date(request.created_at);
  const date = day.format(at);
  const time = clock.format(at);
  const failed = request.outcome === "failed";
  if (request.host === "local") {
    return failed
      ? t`Geprobeerd op ${date} om ${time} met de AI op je eigen netwerk. Geen bruikbaar antwoord.`
      : t`Gelezen op ${date} om ${time} door de AI op je eigen netwerk.`;
  }
  const host = request.host;
  const preset = presetLabel(request.preset);
  const parts = failed
    ? [
        t`Geprobeerd op ${date} om ${time} bij ${host}, ${preset}.`,
        t`Geen bruikbaar antwoord. De tekst kan wel verstuurd zijn.`,
      ]
    : [t`Verstuurd op ${date} om ${time} naar ${host}, ${preset}.`];
  return [...parts, codesText(request), readableText(request)].filter(Boolean).join(" ");
}

/**
 * What went to the AI for one letter, newest first, for everyone who may read the letter.
 * Asked only when opened. Never text or names: the server keeps none of that. Not for an own
 * document (no AI reads those), which the caller leaves out.
 */
export function AiLetterRequests({
  workspaceId,
  documentId,
}: {
  workspaceId: string;
  documentId: string;
}) {
  const [open, setOpen] = useState(false);
  const requests = useQuery({
    queryKey: ["workspaces", workspaceId, "documents", documentId, "ai-requests"],
    enabled: open,
    queryFn: async () => {
      const { data, error } = await api.GET(
        "/api/v1/workspaces/{workspace_id}/documents/{document_id}/ai-requests",
        { params: { path: { workspace_id: workspaceId, document_id: documentId } } },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
  });
  return (
    <details
      className="panel letter-access"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>{t`Wat is er van deze brief naar de AI gestuurd?`}</summary>
      {open && requests.isPending ? <Loading /> : null}
      <ErrorAlert error={requests.error} />
      {requests.data?.length === 0 ? (
        <p>{t`In de laatste 180 dagen is deze brief niet naar een AI gestuurd.`}</p>
      ) : null}
      {requests.data && requests.data.length > 0 ? (
        <ul className="sentence-list">
          {requests.data.map((request) => (
            <li key={request.created_at}>{requestText(request)}</li>
          ))}
        </ul>
      ) : null}
    </details>
  );
}
