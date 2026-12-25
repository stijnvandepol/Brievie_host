import { t } from "@lingui/core/macro";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { readAiPrivacy } from "../api/ai";
import { aiChoicesQuery, aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { formatList } from "../format";
import { useSwitchSaves } from "./ai-agreement";
import { asChosen, categoriesInForce, isPreset, waitingKinds, withNames } from "./ai-choice";
import { codedKinds, sharesSummary, unreadable, whenText } from "./ai-now";
import { presetName } from "./ai-outgoing";
import { AiSample } from "./ai-sample";
import { AiSection } from "./ai-section";
import { whereOf } from "./ai-status-line";
import { AiFact, AiFacts, AiToggle } from "./ai-toggle";
import { NoticeText } from "./notice-text";
import { ErrorAlert } from "./page";
import { SaveState } from "./save-state";
import { Loading, MessageBar } from "./ui";

type Status = components["schemas"]["AiStatusOut"];
type Privacy = components["schemas"]["AiPrivacyOut"];
type Choices = components["schemas"]["AiChoicesOut"];

const KINDS = ["addresses", "contact", "numbers"] as const;
type Kind = (typeof KINDS)[number];

function kindLabel(kind: Kind): string {
  switch (kind) {
    case "addresses":
      return t`Adressen en postcodes`;
    case "contact":
      return t`Telefoonnummers en e-mailadressen`;
    case "numbers":
      return t`Nummers`;
  }
}

function numbersHint(): string {
  return t`Zoals een IBAN, klantnummer, polisnummer, kenteken, KvK- of btw-nummer.`;
}

/** What Streng masks besides the kinds that can be switched. */
function strictKinds(): string {
  return t`Bekende afzenders, en namen na meneer, mevrouw of Geachte`;
}

/** Said with Volledig. */
function FullText() {
  return (
    <MessageBar intent="warning">
      {t`Brievie maakt niets tot een code, behalve een BSN dat Brievie herkent.`}
    </MessageBar>
  );
}

/** From when this block counts. On the own network its choices never do. */
function When({ status, admin }: { status: Status; admin: boolean }) {
  const where = whereOf(status);
  if (where === "local") {
    return (
      <MessageBar intent="info">
        {admin
          ? t`Je AI draait op je eigen netwerk. Er gaat niets naar internet: die AI leest de tekst zonder codes, behalve een BSN dat Brievie herkent. Wat je hier kiest, geldt pas als je overstapt op een AI-dienst op internet.`
          : t`De AI draait op het eigen netwerk. Er gaat niets naar internet: die AI leest de tekst zonder codes, behalve een BSN dat Brievie herkent.`}
        {status.paused ? <> {t`Tijdens de pauze gaat er ook niets naar die AI.`}</> : null}
      </MessageBar>
    );
  }
  if (where === "cloud") {
    return (
      <MessageBar intent="info">
        {admin
          ? t`Er gaat niets naar de AI: het gekozen model draait op internet. Wat je hier kiest, geldt pas als je overstapt op een AI-dienst op internet.`
          : t`Er gaat niets naar de AI: het gekozen model draait op internet.`}
      </MessageBar>
    );
  }
  // Not the general words: on the own network these choices would not count either.
  const when =
    where === "off"
      ? t`AI staat uit. Wat hier staat, geldt pas met een AI-dienst op internet.`
      : whenText(status);
  return when ? <MessageBar intent="info">{when}</MessageBar> : null;
}

/** `categories` with one kind switched, names always on. */
function switched(categories: readonly string[], kind: Kind, on: boolean): string[] {
  const others = categories.filter((name) => name !== kind);
  return withNames(on ? [...others, kind] : others);
}

/**
 * Which kinds become a code, under the stored stand. A switch saves at once and changes only
 * its own kind: the rest is as the server has it at that moment. One that sends more asks
 * first (`useAgreedSave`).
 */
function KindSwitches({
  workspaceId,
  privacy,
  internet,
}: {
  workspaceId: string;
  privacy: Privacy;
  /** Volledig can be chosen above, so a hint may send there. */
  internet: boolean;
}) {
  const queryClient = useQueryClient();
  // Somebody else chose another stand before this was saved.
  const [movedTo, setMovedTo] = useState<string | null>(null);
  const saves = useSwitchSaves<Kind>(workspaceId);
  // The stand changed once more: what was said about the last change is over.
  if (movedTo !== null && movedTo !== privacy.preset && !saves.isSaving) setMovedTo(null);

  function change(kind: Kind, on: boolean) {
    setMovedTo(null);
    const make = async () => {
      const now = await readAiPrivacy(queryClient, workspaceId);
      // The switch belonged to the stand that was shown.
      if (now.preset !== privacy.preset || !isPreset(now.preset)) {
        setMovedTo(now.preset);
        return null;
      }
      return {
        privacy: { preset: now.preset, categories: switched(now.categories, kind, on) },
      };
    };
    saves.press({ name: kind, on, make });
  }

  return (
    <>
      {privacy.preset === "full" ? null : (
        <fieldset className="privacy-categories">
          <legend className="choice-label">{t`Wat wordt een code?`}</legend>
          <AiFacts>
            <AiFact name={t`Namen`} value={t`Altijd aan`} icon="lock">
              {internet
                ? t`Altijd aan bij Gemaskeerd en Streng. Wil je namen meesturen? Kies dan Volledig.`
                : t`Altijd aan bij Gemaskeerd en Streng.`}
            </AiFact>
            {privacy.preset === "strict" ? (
              <AiFact name={strictKinds()} value={t`Altijd aan`} icon="lock">
                {t`Dit hoort bij Streng.`}
              </AiFact>
            ) : null}
          </AiFacts>
          {KINDS.map((kind) => (
            <AiToggle
              key={kind}
              label={kindLabel(kind)}
              hint={kind === "numbers" ? numbersHint() : undefined}
              isSelected={saves.isOn(kind, privacy.categories.includes(kind))}
              onChange={(on) => change(kind, on)}
            />
          ))}
          <AiFacts>
            <AiFact name={t`BSN`} value={t`Altijd aan`} icon="lock">
              {t`Een BSN dat Brievie herkent, wordt altijd een code. Dat kun je niet uitzetten.`}
            </AiFact>
          </AiFacts>
        </fieldset>
      )}
      <SaveState isSaving={saves.isSaving} dropped={saves.dropped.map(kindLabel)} />
      <ErrorAlert error={saves.error} />
      {movedTo !== null && movedTo === privacy.preset ? (
        <MessageBar intent="warning" role="status">
          {t`Iemand anders koos intussen een andere stand. Er is niets opgeslagen. Kijk de keuzes na en kies opnieuw.`}
        </MessageBar>
      ) : null}
      {saves.dialog}
    </>
  );
}

/** What is stored but does not go along yet, because the notice about it is newer. */
function Waiting({ privacy, choices }: { privacy: Privacy; choices: Choices | undefined }) {
  if (!privacy.notice_outdated) return null;
  if (privacy.preset === "full") {
    const kinds = formatList(codedKinds(privacy));
    return (
      <MessageBar intent="warning">
        {t`Volledig wacht op akkoord voor de nieuwe uitleg. Tot dan wordt wat Brievie herkent aan ${kinds} een code.`}
      </MessageBar>
    );
  }
  const waits = choices ? waitingKinds(privacy, choices).join("; ") : "";
  if (waits === "") return null;
  return (
    <MessageBar intent="warning" role="status">
      {t`Dit gaat pas mee na akkoord voor de nieuwe uitleg: ${waits}.`}
    </MessageBar>
  );
}

function AdminView({
  workspaceId,
  status,
  privacy,
  choices,
  choicesFetched,
}: {
  workspaceId: string;
  status: Status;
  privacy: Privacy;
  choices: Choices | undefined;
  choicesFetched: boolean;
}) {
  const where = whereOf(status);
  // Leaving the own network switches the label names off under Streng (`moved_to`).
  const own = where === "local" || where === "cloud";
  // A service that is used follows what is in force; for any other the whole choice counts,
  // since its agreement covers all of it.
  const inUse = where === "external";
  const shown = inUse ? privacy : asChosen(privacy);
  const chosenLabels = inUse ? (choices?.labels ?? privacy.label_names) : privacy.label_names;
  const labels = own && shown.in_force === "strict" ? false : chosenLabels;
  return (
    <div className="privacy-layout">
      <div className="privacy-choice">
        {shown.in_force === "full" ? (
          <FullText />
        ) : (
          <p className="muted ai-block-note">
            {t`Wat Brievie herkent van wat hieronder aan staat, wordt een code, zoals [PERSOON_1]. Brievie herkent niet alles: een naam die het niet kent, kan blijven staan.`}
          </p>
        )}
        {inUse ? <Waiting privacy={privacy} choices={choices} /> : null}
        <KindSwitches
          workspaceId={workspaceId}
          privacy={privacy}
          internet={where === "external" || where === "asleep"}
        />
        <p className="muted small ai-block-note">
          {t`Of de namen van labels en de lijst van personen meegaan, kies je bij "Wat doet de AI?".`}
        </p>
      </div>
      {/* After the choices, so the sample is asked once, with the switches as they are. */}
      {choicesFetched ? (
        <AiSample
          workspaceId={workspaceId}
          preset={shown.in_force}
          categories={categoriesInForce(shown)}
          labelNames={labels}
          persons={choices?.persons}
          waits={inUse && privacy.notice_outdated}
          live={inUse && !status.paused}
        />
      ) : (
        <Loading />
      )}
    </div>
  );
}

/** What applies, for a member: each kind in words, and what each stand sends. */
function MemberView({ privacy }: { privacy: Privacy }) {
  const inForce = withNames(categoriesInForce(privacy));
  const coded = t`Wordt een code als Brievie het herkent`;
  const preset = presetName(privacy.in_force);
  return (
    <>
      <p>{t`Privacy-instelling: ${preset}.`}</p>
      {privacy.in_force === "full" ? (
        <FullText />
      ) : (
        <AiFacts>
          <AiFact name={t`Namen`} value={coded} />
          {privacy.in_force === "strict" ? <AiFact name={strictKinds()} value={coded} /> : null}
          {KINDS.map((kind) => (
            <AiFact
              key={kind}
              name={kindLabel(kind)}
              value={inForce.includes(kind) ? coded : t`Gaat leesbaar mee`}
            >
              {kind === "numbers" ? numbersHint() : null}
            </AiFact>
          ))}
          <AiFact name={t`BSN`} value={t`Altijd een code als Brievie het herkent`} icon="lock" />
        </AiFacts>
      )}
      {privacy.notice ? <NoticeText text={privacy.notice} level={3} /> : null}
    </>
  );
}

/**
 * "2. Wat gaat mee?": how much of a letter goes to an AI service on the internet. An
 * administrator chooses which kinds become a code, for the stand of `AiStand`, and sees a
 * made-up letter; a member reads what applies. With AI on the own network nothing goes to the
 * internet, and the choice waits for the day the workspace moves to such a service.
 */
export function AiSharesPanel({ workspaceId, admin }: { workspaceId: string; admin: boolean }) {
  const status = useQuery(aiStatusQuery(workspaceId));
  const privacy = useQuery(aiPrivacyQuery(workspaceId));
  const choices = useQuery(aiChoicesQuery(workspaceId));
  // An answer that could not be read again still stands; the error stands beside it.
  const failed = (status.isError && !status.data) || (privacy.isError && !privacy.data);
  let summary = t`Even laden...`;
  if (failed) summary = unreadable();
  else if (status.data && privacy.data) summary = sharesSummary(status.data, privacy.data);
  const where = status.data ? whereOf(status.data) : null;
  return (
    <AiSection title={t`2. Wat gaat mee?`} summary={summary}>
      {status.data ? <When status={status.data} admin={admin} /> : null}
      <ErrorAlert error={privacy.error} />
      {status.data && privacy.data ? (
        admin ? (
          <AdminView
            workspaceId={workspaceId}
            status={status.data}
            privacy={privacy.data}
            choices={choices.data}
            choicesFetched={choices.isFetched}
          />
        ) : where === "local" || where === "cloud" ? null : (
          <MemberView privacy={where === "external" ? privacy.data : asChosen(privacy.data)} />
        )
      ) : failed ? null : (
        <Loading />
      )}
    </AiSection>
  );
}
