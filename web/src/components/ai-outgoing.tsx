import { t } from "@lingui/core/macro";
import type { components } from "../api/schema";
import { exceptionReason } from "./ai-exception-words";
import { maskedText } from "./ai-send-log";
import { MessageBar } from "./ui";

export type RequestPreview = components["schemas"]["AiRequestPreviewOut"];
type Choice = components["schemas"]["AiRequestChoiceOut"];

/**
 * The codes the masker writes (`apps.pipeline.masking.tags.TagKind`) and the BSN's, each in
 * the group whose colour it gets. Only these are marked: under Volledig a letter's own text
 * in square brackets is no code and shows as it is.
 */
const KINDS: Record<string, TagGroup> = {
  PERSOON: "name",
  PARTNER: "name",
  KIND: "name",
  ONTVANGER: "role",
  AFZENDER: "role",
  ADRES: "address",
  POSTCODE: "address",
  TEL: "contact",
  EMAIL: "contact",
  IBAN: "number",
  NUMMER: "number",
  KENTEKEN: "number",
  BSN: "bsn",
  GEBOORTEDATUM: "other",
  TEKST: "other",
};

export type TagGroup = "name" | "role" | "address" | "contact" | "number" | "bsn" | "other";

const GROUPS: TagGroup[] = ["name", "role", "address", "contact", "number", "bsn", "other"];

// A code: a kind word and, optionally, `_` and a number without a leading zero.
const TAG = new RegExp(`\\[(${Object.keys(KINDS).join("|")})(?:_[1-9][0-9]{0,3})?\\]`, "g");

export type TextPart = { start: number; text: string; group: TagGroup | null };

/** `text` cut into plain runs and codes, in order. */
export function splitTags(text: string): TextPart[] {
  const parts: TextPart[] = [];
  let last = 0;
  for (const match of text.matchAll(TAG)) {
    const start = match.index ?? 0;
    if (start > last) parts.push({ start: last, text: text.slice(last, start), group: null });
    parts.push({ start, text: match[0], group: KINDS[match[1] ?? ""] ?? "other" });
    last = start + match[0].length;
  }
  if (last < text.length) parts.push({ start: last, text: text.slice(last), group: null });
  return parts;
}

/** What a group of codes stands for, in the legend. */
function groupLabel(group: TagGroup): string {
  switch (group) {
    case "name":
      return t`Naam van een persoon`;
    case "role":
      return t`Rol: de ontvanger of de afzender`;
    case "address":
      return t`Adres of postcode`;
    case "contact":
      return t`Telefoonnummer of e-mailadres`;
    case "number":
      return t`Nummer, zoals een IBAN of klantnummer`;
    case "bsn":
      return t`BSN`;
    default:
      return t`Andere code`;
  }
}

/** Text with each code marked in the colour of its group; the code itself is the text read out. */
export function TaggedText({ text }: { text: string }) {
  return (
    <>
      {splitTags(text).map((part) =>
        part.group === null ? (
          <span key={part.start}>{part.text}</span>
        ) : (
          <mark key={part.start} className={`ai-tag ai-tag-${part.group}`}>
            {part.text}
          </mark>
        ),
      )}
    </>
  );
}

/** One example code per group that occurs, in a fixed order. */
function legendOf(texts: string[]): { group: TagGroup; example: string }[] {
  const first = new Map<TagGroup, string>();
  for (const text of texts) {
    for (const part of splitTags(text)) {
      if (part.group !== null && !first.has(part.group)) first.set(part.group, part.text);
    }
  }
  return GROUPS.filter((group) => first.has(group)).map((group) => ({
    group,
    example: first.get(group) ?? "",
  }));
}

/** The codes in `texts`, counted. */
function tagCount(texts: string[]): number {
  return texts.reduce(
    (sum, text) => sum + splitTags(text).filter((part) => part.group !== null).length,
    0,
  );
}

/** Whether anything was counted at all. */
function anyCount(counts: Record<string, number> | undefined): boolean {
  return Object.values(counts ?? {}).some((count) => count > 0);
}

/** The name of a privacy preset as the AI page writes it; a later one shows as it comes. */
export function presetName(preset: string): string {
  switch (preset) {
    case "masked":
      return t`Gemaskeerd`;
    case "strict":
      return t`Streng`;
    case "full":
      return t`Volledig`;
    default:
      return preset;
  }
}

/**
 * Why nothing would go to the AI, in plain words; an unknown reason still says nothing goes.
 * `isPrivate`: whether the letter is private now, where the caller knows. `excluded_private`
 * also holds a letter that a rule would make private (a proposed Zorg label, for one): it
 * must not read as private when everyone who sees the workspace's post can read it.
 * `local`: the AI is on the own network, which may read a private letter. The server still says
 * `excluded_private` for a private letter there, but what holds it back is "Niet naar AI" or a label.
 */
function keptText(kept: string, isPrivate: boolean | undefined, local: boolean): string {
  switch (kept) {
    case "excluded_private":
      if (local) {
        return t`Deze brief staat op Niet naar AI, heeft een label dat op Nooit naar AI staat, of krijgt zo'n label van een regel. Brievie stuurt hem naar geen enkele AI, ook niet naar de AI op je eigen netwerk. Er gaat niets weg.`;
      }
      return isPrivate === false
        ? t`Deze brief is nu niet privé. Een regel maakt hem waarschijnlijk privé, bijvoorbeeld omdat hij het label Zorg krijgt. Daarom stuurt Brievie hem niet naar een AI-dienst op internet. Er gaat niets weg.`
        : t`Deze brief is privé. Brievie stuurt hem niet naar een AI-dienst op internet. Er gaat niets weg.`;
    case "excluded_flag":
      return t`Deze brief staat op Niet naar AI. Brievie stuurt hem naar geen enkele AI. Er gaat niets weg.`;
    case "excluded_label":
      return t`Deze brief heeft een label dat op Nooit naar AI staat, of krijgt zo'n label van een regel. Brievie stuurt hem naar geen enkele AI. Er gaat niets weg.`;
    case "blocked_by_guard":
      return t`De laatste controle vond nog gegevens die niet weg mogen. Daarom stuurt Brievie deze brief niet naar de AI-dienst: hij wordt gelezen zonder AI.`;
    case "ai_off":
      return t`AI staat uit in deze werkruimte. Er gaat niets naar een AI.`;
    case "paused":
      return t`De AI staat op pauze. Er gaat niets weg.`;
    case "no_consent":
      return t`Er is nog geen akkoord voor deze AI-dienst. Er gaat niets weg tot een beheerder akkoord geeft.`;
    case "cloud_model":
      return t`Het model dat bij AI en privacy is ingesteld, draait op internet en niet op je eigen netwerk. Brievie stuurt er niets heen. Een beheerder moet een ander model kiezen.`;
    case "own_document":
      return t`Dit is een eigen document. Een AI leest eigen documenten niet.`;
    default: {
      const reason = exceptionReason(kept);
      return reason === null
        ? t`Brievie stuurt deze brief nu niet naar een AI. Er gaat niets weg.`
        : t`Brievie stuurt deze brief naar geen enkele AI: ${reason}. Er gaat niets weg.`;
    }
  }
}

/** The person or label list as it goes along under the letter. */
function ChoiceList({ items, empty }: { items: Choice[]; empty: string }) {
  if (items.length === 0) return <p className="muted small">{empty}</p>;
  return (
    <ul className="ai-choices">
      {items.map((choice) => {
        const also = (choice.also ?? []).join(", ");
        return (
          <li key={choice.alias} className="ai-choice">
            <code className="ai-alias">{choice.alias}</code>
            <span>
              <TaggedText text={choice.name} />
              {also ? (
                <span className="muted">
                  {" "}
                  {t`ook:`} <TaggedText text={also} />
                </span>
              ) : null}
            </span>
          </li>
        );
      })}
    </ul>
  );
}

/**
 * "Wat ziet de AI?": what would go to the AI service, as the server computed it just now.
 * First the verdict (and the counts) in a polite live region, so a new answer is announced
 * without the whole letter being read out; then the text with every code marked, a legend,
 * and the person and label lists as they go along. A letter that is kept back for another
 * reason than the last check shows only why. Nothing of it is kept beyond this view.
 * `level`: the level of the view's own headings.
 */
export function OutgoingView({
  preview,
  level,
  isPrivate,
}: {
  preview: RequestPreview;
  level: 3 | 4;
  /** Whether the letter is private now; left out for the made-up sample. */
  isPrivate?: boolean;
}) {
  const Heading = level === 3 ? "h3" : "h4";
  const blocked = preview.kept === "blocked_by_guard";
  const shows = preview.sends || blocked;
  const persons = preview.persons ?? [];
  const labels = preview.labels ?? [];
  const texts = [
    preview.text,
    ...persons.flatMap((choice) => [choice.name, ...(choice.also ?? [])]),
    ...labels.map((choice) => choice.name),
  ];
  const legend = legendOf(texts);
  const codes = String(tagCount(texts));
  const preset = presetName(preview.preset);
  const masked = maskedText(preview.masked_counts);
  const found = maskedText(preview.found_counts);
  const local = preview.mode === "local";

  // Under Volledig the last check looks for a BSN only: no green "nothing found" there.
  const whole = preview.sends && !local && preview.preset === "full";
  let verdict = keptText(preview.kept, isPrivate, local);
  if (preview.sends) {
    if (local) {
      verdict = t`De AI op je eigen netwerk leest deze tekst. Er gaat niets naar internet. Alleen een BSN dat Brievie herkent, is vervangen door een code.`;
    } else if (whole) {
      verdict = t`Bij Volledig gaat de tekst naar de AI-dienst met alle namen en gegevens die erin staan. Alleen een BSN dat Brievie herkent, is vervangen door een code.`;
    } else {
      verdict = t`De laatste controle vond niets meer dat Brievie herkent en een code moest worden. Een naam die Brievie niet kent, kan blijven staan. Zo zou de brief naar de AI-dienst gaan.`;
    }
  }
  // Green only for the own network: on the internet a name Brievie does not know can stay.
  let intent: "warning" | "success" | "info" = local && preview.sends ? "success" : "info";
  if (blocked || whole) intent = "warning";
  return (
    <div className="ai-outgoing">
      <div className="ai-outgoing-summary" aria-live="polite">
        <MessageBar intent={intent}>{verdict}</MessageBar>
        {shows ? (
          <p className="ai-outgoing-counts">
            {local ? null : <span>{t`Privacy-instelling: ${preset}.`} </span>}
            {blocked ? <span>{t`Nog gevonden: ${found}.`}</span> : null}
            {!blocked && anyCount(preview.masked_counts) ? (
              <span>{t`Vervangen door een code: ${masked}.`}</span>
            ) : null}
            {!blocked && !anyCount(preview.masked_counts) ? (
              <span>{t`Niets vervangen door een code.`}</span>
            ) : null}{" "}
            <span>{t`Codes in wat weggaat: ${codes}.`}</span>
          </p>
        ) : null}
      </div>
      {shows ? (
        <>
          <Heading className="ai-outgoing-heading">
            {blocked ? t`De tekst zoals hij weg zou gaan` : t`De tekst zoals hij weggaat`}
          </Heading>
          <div className="ai-text">
            <TaggedText text={preview.text} />
          </div>
          {legend.length > 0 ? (
            <ul className="ai-legend" aria-label={t`Wat de codes betekenen`}>
              {legend.map(({ group, example }) => (
                <li key={group} className="ai-legend-item">
                  <mark className={`ai-tag ai-tag-${group}`}>{example}</mark>
                  <span>{groupLabel(group)}</span>
                </li>
              ))}
            </ul>
          ) : null}
          <Heading className="ai-outgoing-heading">{t`Personen die meegaan`}</Heading>
          <ChoiceList items={persons} empty={t`Er gaan geen personen mee.`} />
          <Heading className="ai-outgoing-heading">{t`Labels die meegaan`}</Heading>
          <ChoiceList items={labels} empty={t`Er gaan geen labels mee.`} />
        </>
      ) : null}
    </div>
  );
}
