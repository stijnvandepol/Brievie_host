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

/** The most rows the server gives (`send_log.LETTER_LIMIT`). */
const LIMIT = 20;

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
 * What was a code under Streng. Never a number: the server gives none, it could tell about
 * someone else's post. A kind in `shared` was readable, so it is no code; with the contact
 * details readable the other two say which addresses and numbers they mean.
 */
function strictCodes(shared: string[]): string {
  const contact = shared.includes("contact");
  const kinds = [categoryLabel("names")];
  if (!shared.includes("addresses")) {
    kinds.push(contact ? t`postadressen` : categoryLabel("addresses"));
  }
  if (!shared.includes("numbers")) {
    kinds.push(contact ? t`andere nummers dan telefoonnummers` : categoryLabel("numbers"));
  }
  const list = formatList(kinds);
  return t`Wat Brievie herkende aan ${list}, was een code.`;
}

/** How much of the text was a code, or "" when the row cannot tell. Never that the whole
 * text went: a very long letter is cut before it is sent. */
function codesText({ preset, masked_counts, shared }: Request): string {
  if (preset === "strict") return strictCodes(shared ?? []);
  const counts = Object.values(masked_counts ?? {});
  if (counts.length === 0) return "";
  const total = counts.reduce((sum, count) => sum + count, 0);
  if (preset === "full") {
    return total > 0 ? t`Alleen een BSN werd een code.` : t`Brievie maakte niets tot een code.`;
  }
  if (preset !== "masked") return "";
  if (total === 0) return t`Brievie herkende niets dat een code moest worden.`;
  return plural(total, { one: "# gegeven was een code.", other: "# gegevens waren een code." });
}

/** Which kinds could go along readable, or "" for an empty list: that is Streng as it comes,
 * or a row from before this was recorded. The server names the list of persons only under
 * Volledig: with names masked it holds codes. */
function readableText(shared: string[]): string {
  const place = (code: string) => SHARED_ORDER.indexOf(code) + 1 || SHARED_ORDER.length + 1;
  const kinds = [...shared]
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
  return [...parts, codesText(request), readableText(request.shared ?? [])]
    .filter(Boolean)
    .join(" ");
}

/**
 * What went to the AI for one letter, newest first, for everyone who may read the letter.
 * Asked only when opened, and again when the letter's `status` changes: reading it can add a
 * row. Never text or names: the server keeps none of that. An empty list says only what the
 * log knows; the log is younger than the AI. Not for an own document (no AI reads those),
 * which the caller leaves out.
 */
export function AiLetterRequests({
  workspaceId,
  documentId,
  status,
}: {
  workspaceId: string;
  documentId: string;
  /** The letter's own status (`processing` while it is read). */
  status: string;
}) {
  const [open, setOpen] = useState(false);
  const requests = useQuery({
    queryKey: ["workspaces", workspaceId, "documents", documentId, "ai-requests", status],
    enabled: open,
    // A status that comes back (read again) must not show the list of the time before.
    gcTime: 0,
    queryFn: async () => {
      const { data, error } = await api.GET(
        "/api/v1/workspaces/{workspace_id}/documents/{document_id}/ai-requests",
        { params: { path: { workspace_id: workspaceId, document_id: documentId } } },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
  });
  const rows = requests.data;
  const reading = status === "processing";
  return (
    <details
      className="panel letter-access"
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>{t`Wat is er van deze brief naar de AI gestuurd?`}</summary>
      {open && requests.isPending ? <Loading /> : null}
      <ErrorAlert error={requests.error} />
      {rows && reading ? <p>{t`Deze brief wordt nog gelezen.`}</p> : null}
      {rows?.length === 0 && !reading ? (
        <p>{t`In het verzendlogboek van de laatste 180 dagen staat niet dat deze brief naar een AI is gestuurd. Brievie houdt dat logboek bij sinds versie 0.10.0.`}</p>
      ) : null}
      {rows && rows.length > 0 ? (
        <ul className="sentence-list">
          {rows.map((request) => (
            <li key={request.created_at}>{requestText(request)}</li>
          ))}
        </ul>
      ) : null}
      {rows && rows.length >= LIMIT ? <p>{t`Je ziet de nieuwste 20.`}</p> : null}
    </details>
  );
}
