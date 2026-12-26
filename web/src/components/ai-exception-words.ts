import { plural, t } from "@lingui/core/macro";
import type { components } from "../api/schema";
import { normaliseName } from "../names";
import { serviceLabel, whereOf } from "./ai-status-line";

type Status = components["schemas"]["AiStatusOut"];
type Exclusions = components["schemas"]["AiExclusionsOut"];

/*
 * The words about "Nooit naar AI": on the page "AI en privacy", on the letter and in "Wat ziet
 * de AI?". Pure.
 */

/** One choice, as `setAiExclusion` names it. The name of a person is only for the words. */
export type Target =
  | { kind: "subject"; code: string }
  | { kind: "source"; code: "watch_folder" }
  | { kind: "person"; id: string; name: string }
  | { kind: "sender"; name: string };

/** A subject in the middle of a sentence; a later one shows as it comes. */
export function subjectName(code: string): string {
  switch (code) {
    case "health":
      return t`gezondheid`;
    case "debt":
      return t`schulden`;
    case "justice":
      return t`politie en justitie`;
    default:
      return code;
  }
}

/** Which choice kept a letter home, by the code on the letter or of its preview: the kind,
 * never the name. Null for a code that is no such choice. */
export function exceptionReason(code: string): string | null {
  switch (code) {
    case "person":
      return t`een persoon in deze brief staat op Nooit naar AI`;
    case "sender":
      return t`deze afzender staat op Nooit naar AI`;
    case "subject_health":
      return t`deze brief gaat over gezondheid`;
    case "subject_debt":
      return t`deze brief gaat over schulden`;
    case "subject_justice":
      return t`deze brief gaat over politie of justitie`;
    case "scan_folder":
      return t`deze brief komt uit de scanmap`;
    default:
      return null;
  }
}

/** Why a letter was read without AI (`ai_kept_reason`); null when there is nothing to say. */
export function readWithoutAi(code: string): string | null {
  if (code === "paused") return t`Gelezen zonder AI: de AI stond op pauze.`;
  const reason = exceptionReason(code);
  return reason === null ? null : t`Gelezen zonder AI: ${reason}.`;
}

/** What stands on "Nooit naar AI", for the summary line: how many names, never which. */
export function exceptionWords(list: Exclusions): string[] {
  const words = list.subjects.filter(({ never }) => never).map(({ code }) => subjectName(code));
  if (list.persons.length > 0) {
    words.push(plural(list.persons.length, { one: "# persoon", other: "# personen" }));
  }
  if (list.senders.length > 0) {
    words.push(plural(list.senders.length, { one: "# afzender", other: "# afzenders" }));
  }
  if (list.scan_folder) words.push(t`de scanmap`);
  return words;
}

/** The line on top of the page, or "". `list` is only known to an administrator; `some` is all
 * a member learns. */
export function exceptionLine(list: Exclusions | undefined, some: boolean): string {
  if (!list) return some ? t`Er zijn uitzonderingen.` : "";
  const count =
    list.subjects.filter(({ never }) => never).length +
    list.persons.length +
    list.senders.length +
    (list.scan_folder ? 1 : 0);
  if (count === 0) return "";
  return plural(count, {
    one: "# uitzondering: die brieven gaan niet naar de AI.",
    other: "# uitzonderingen: die brieven gaan niet naar de AI.",
  });
}

/** The letters a choice is about, as the start of a sentence. */
function lettersOf(target: Target): string {
  switch (target.kind) {
    case "subject": {
      const subject = subjectName(target.code);
      return t`Nieuwe brieven over ${subject}`;
    }
    case "source":
      return t`Nieuwe brieven uit de scanmap`;
    case "person": {
      const { name } = target;
      return t`Nieuwe brieven waarin ${name} staat,`;
    }
    case "sender": {
      const { name } = target;
      return t`Nieuwe brieven van ${name}`;
    }
  }
}

/** What follows when `target` goes back to "Naar AI": which letters, to whom and from when. */
export function goingAgain(target: Target, status: Status | undefined): string {
  const letters = lettersOf(target);
  if (!status) return t`${letters} gaan dan weer naar de AI.`;
  const where = whereOf(status);
  if (where === "off") return t`${letters} gaan dan weer naar de AI, zodra AI aan staat.`;
  if (where === "cloud") {
    return status.paused
      ? t`${letters} gaan dan weer naar de AI, na de pauze en zodra er een ander model is gekozen.`
      : t`${letters} gaan dan weer naar de AI, zodra er een ander model is gekozen.`;
  }
  const service =
    where === "local"
      ? t`de AI op je eigen netwerk`
      : serviceLabel(status.supplier, status.host ?? "");
  if (where === "asleep") {
    return status.paused
      ? t`${letters} gaan dan weer naar ${service}, na de pauze en na akkoord.`
      : t`${letters} gaan dan weer naar ${service}, zodra er akkoord is.`;
  }
  return status.paused
    ? t`${letters} gaan dan na de pauze weer naar ${service}.`
    : t`${letters} gaan dan weer naar ${service}.`;
}

/** A name before the dot that ends a sentence: "Vattenfall N.V." brings that dot itself. */
export function beforeDot(name: string): string {
  return name.replace(/\.$/, "");
}

const LEGAL_FORM =
  /[ ,](?:n\.? ?v|b\.? ?v|v\.? ?o\.? ?f|c\.? ?v|u\.? ?a|b\.? ?a|b\.? ?v\.? ?b\.? ?a|gmbh|ag|s\.? ?a|inc|ltd|llc|plc)\.?$/;
const LEGAL_PREFIX = /^(?:stichting|vereniging|cooperatie|maatschap) (?=\S+ \S)/;

/** What makes two spellings one sender, as the server has it (`without_legal_form`). */
function senderKey(sender: string): string {
  const folded = normaliseName(sender);
  const bare = folded.replace(LEGAL_FORM, "").replace(/[ ,]+$/, "") || folded;
  return bare.replace(LEGAL_PREFIX, "");
}

/**
 * What adding a sender led to, told from the server's answer (`after`) and the list before it.
 * The server tidies what was typed, and keeps the spelling that was there: "Ns" while "ns" is
 * on the list changes nothing, and a short name counts only as it is written there.
 */
export function senderAdded(typed: string, before: string[], after: string[]): string {
  const own = typed
    .replace(/\p{Cf}/gu, "")
    .replace(/\s+/g, " ")
    .trim()
    .normalize("NFC");
  const name =
    after.find((sender) => sender === own) ??
    after.find((sender) => senderKey(sender) === senderKey(own));
  // The server knows a legal form that this page does not.
  if (name === undefined) return t`Staat al op de lijst.`;
  const isNew = name === own && !before.includes(name);
  const shown = beforeDot(name);
  return isNew ? t`Toegevoegd: ${shown}.` : t`Staat al op de lijst als ${shown}.`;
}
