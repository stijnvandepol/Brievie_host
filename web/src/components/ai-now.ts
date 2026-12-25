import { t } from "@lingui/core/macro";
import type { components } from "../api/schema";
import { formatList } from "../format";
import { asChosen, categoriesInForce, withNames } from "./ai-choice";
import { categoryLabel } from "./ai-send-log";
import { whereOf } from "./ai-status-line";

type Status = components["schemas"]["AiStatusOut"];
type Privacy = components["schemas"]["AiPrivacyOut"];

/*
 * The words of the blocks on "AI en privacy" that depend on whether the AI reads letters now.
 * Pure, so that no block says "now" while nothing goes out.
 */

/** The summary line of a block whose answer failed: no claim. */
export function unreadable(): string {
  return t`Dit kan nu niet worden gelezen.`;
}

/** Why the AI reads nothing now, for a summary line; "" while it reads letters. */
export function stillText(status: Status): string {
  switch (whereOf(status)) {
    case "off":
      return t`AI staat uit`;
    case "cloud":
      return t`Er gaat niets naar de AI`;
    case "asleep":
      return t`Nog geen akkoord`;
    default:
      return status.paused ? t`De AI staat op pauze` : "";
  }
}

/** From when what a block shows counts; "" while it counts already. */
export function whenText(status: Status): string {
  switch (whereOf(status)) {
    case "off":
      return t`AI staat uit. Wat hier staat, geldt pas als AI aan staat.`;
    case "cloud":
      return t`Er gaat niets naar de AI: het gekozen model draait op internet. Wat hier staat, geldt pas met een ander model.`;
    case "asleep":
      return status.paused
        ? t`De AI staat op pauze en er is nog geen akkoord voor de AI-dienst. Wat hier staat, geldt pas na de pauze en na akkoord.`
        : t`Er is nog geen akkoord voor de AI-dienst. Wat hier staat, geldt pas na akkoord.`;
    default:
      return status.paused ? t`De AI staat op pauze. Wat hier staat, geldt na de pauze.` : "";
  }
}

function capital(text: string): string {
  return text.slice(0, 1).toUpperCase() + text.slice(1);
}

/** `chosen` as it stands: what holds now, or what was only chosen. */
function nowOrChosen(status: Status, chosen: string): string {
  const still = stillText(status);
  return still ? t`${still}. Gekozen: ${chosen}` : capital(chosen);
}

/** Block 1: `words` are the tasks that are on. */
export function tasksSummary(status: Status, words: string[]): string {
  return nowOrChosen(status, words.join(", ") || t`alleen afzender, soort en datum`);
}

/** The kinds that become a code under `masked` and `strict`, the BSN last. */
export function codedKinds(privacy: Privacy): string[] {
  const [names = "names", ...others] = withNames(categoriesInForce(privacy));
  return [
    categoryLabel(names),
    ...(privacy.in_force === "strict" ? [t`bekende afzenders`] : []),
    ...others.map(categoryLabel),
    categoryLabel("bsn"),
  ];
}

/** Block 2. The own network gets no codes but the BSN, whatever is chosen. */
export function sharesSummary(status: Status, privacy: Privacy): string {
  const where = whereOf(status);
  if (where === "local" || where === "cloud") return t`Er gaat niets naar internet`;
  // "Gekozen" is what is stored, also what still waits for a newer notice.
  const said = stillText(status) ? asChosen(privacy) : privacy;
  if (said.in_force === "full") {
    return nowOrChosen(status, t`niets wordt een code, behalve een BSN dat Brievie herkent`);
  }
  const kinds = formatList(codedKinds(said));
  return nowOrChosen(status, t`wat Brievie herkent aan ${kinds}, wordt een code`);
}
