import { t } from "@lingui/core/macro";
import type { components } from "../api/schema";

type Privacy = components["schemas"]["AiPrivacyOut"];
type Choices = components["schemas"]["AiChoicesOut"];

export const PRESETS = ["strict", "masked", "full"] as const;
export type Preset = (typeof PRESETS)[number];

/** The categories `masked` and `strict` can switch; names are always on there. */
const CATEGORIES = ["names", "addresses", "contact", "numbers"] as const;

export function isPreset(value: string): value is Preset {
  return (PRESETS as readonly string[]).includes(value);
}

/** `categories` with names, in a fixed order: names are always a code but under Volledig. */
export function withNames(categories: readonly string[]): string[] {
  return CATEGORIES.filter((name) => name === "names" || categories.includes(name));
}

/** The kinds that become a code now, without what waits for a newer notice. An older answer has
 * no `categories_in_force`. */
export function categoriesInForce(privacy: Privacy): string[] {
  return privacy.categories_in_force?.length ? privacy.categories_in_force : privacy.categories;
}

/** The whole stored choice as if it were in force: what starts to count with an agreement, also
 * the part that waits for a newer notice. */
export function asChosen(privacy: Privacy): Privacy {
  return { ...privacy, in_force: privacy.preset, categories_in_force: privacy.categories };
}

/** What `updateAiPrivacy` saves. `label_names` left out: the server decides (as stored for the
 * same preset, the default of another one). */
export type PrivacyChange = { preset: Preset; categories: string[]; label_names?: boolean };

/** What `updateAiChoices` saves: only the switches in it change. */
export type Switches = {
  summary?: boolean;
  actions?: boolean;
  payment?: boolean;
  labels?: boolean;
  persons?: boolean;
};

/** One save. The two kinds are two endpoints, so one yes is never for both. */
export type AiChange =
  | { privacy: PrivacyChange; switches?: undefined }
  | { switches: Switches; privacy?: undefined };

/** A whole choice as it will be stored. */
export type WholeChoice = {
  preset: string;
  categories: string[];
  labels: boolean;
  persons: boolean;
};

/** Everything that is stored once `change` is saved, also what it does not name. */
export function choiceAfter(privacy: Privacy, choices: Choices, change: AiChange): WholeChoice {
  if (change.privacy) {
    const { preset, categories, label_names } = change.privacy;
    const standard = preset === privacy.preset ? privacy.label_names : preset !== "strict";
    return {
      preset,
      categories,
      labels: label_names ?? standard,
      persons: choices.persons,
    };
  }
  return {
    preset: privacy.preset,
    categories: privacy.categories,
    // As stored, also when it waits: `choices.labels` is only what is in force.
    labels: change.switches.labels ?? privacy.label_names,
    persons: change.switches.persons ?? choices.persons,
  };
}

const ORDER = [
  "names",
  "sender",
  "addresses",
  "contact",
  "numbers",
  "label_names",
  "persons",
] as const;
type Kind = (typeof ORDER)[number];

/** What a choice lets go along, by the codes of the server (`shared_items`). */
function shared({ preset, categories, labels, persons }: WholeChoice): Set<Kind> {
  const kinds = new Set<Kind>();
  if (preset === "full") {
    for (const kind of ["names", "sender", "addresses", "contact", "numbers"] as const) {
      kinds.add(kind);
    }
  } else {
    for (const kind of ["addresses", "contact", "numbers"] as const) {
      if (!categories.includes(kind)) kinds.add(kind);
    }
    if (preset !== "strict") kinds.add("sender");
  }
  if (labels) kinds.add("label_names");
  if (persons) kinds.add("persons");
  return kinds;
}

/** What goes along now: a part that waits for an agreement does not. */
function sharedNow(privacy: Privacy, choices: Choices): Set<Kind> {
  return shared({
    preset: privacy.in_force,
    categories: categoriesInForce(privacy),
    labels: choices.labels,
    persons: choices.persons,
  });
}

function kindText(kind: Kind, preset: string): string {
  switch (kind) {
    case "names":
      return t`Namen van personen`;
    case "sender":
      return t`Bekende afzenders, en namen na meneer, mevrouw of Geachte`;
    case "addresses":
      return t`Adressen en postcodes`;
    case "contact":
      return t`Telefoonnummers en e-mailadressen`;
    case "numbers":
      return t`Nummers, zoals een IBAN`;
    case "label_names":
      return t`Namen van labels`;
    case "persons":
      return preset === "full"
        ? t`De lijst van personen die Brievie in de brief herkent, met hun namen`
        : t`De lijst van personen die Brievie in de brief herkent, als code`;
  }
}

/**
 * In words, everything that goes along once `after` is agreed to and does not go along now:
 * what is chosen, and also what was stored before and still waits. The server decides that an
 * agreement is needed, and the agreement covers all of this.
 */
export function addedKinds(privacy: Privacy, choices: Choices, after: WholeChoice): string[] {
  const now = sharedNow(privacy, choices);
  const then = shared(after);
  // The list of persons goes from codes to names together with the names in the text.
  if (then.has("names") && !now.has("names")) now.delete("persons");
  return ORDER.filter((kind) => then.has(kind) && !now.has(kind)).map((kind) =>
    kindText(kind, after.preset),
  );
}

/** In words, what is stored but waits until an administrator agrees to the newer notice. */
export function waitingKinds(privacy: Privacy, choices: Choices): string[] {
  return addedKinds(privacy, choices, choiceAfter(privacy, choices, { switches: {} }));
}
