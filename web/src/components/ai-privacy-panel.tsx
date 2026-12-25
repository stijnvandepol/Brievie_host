import { t } from "@lingui/core/macro";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Button, Switch } from "react-aria-components";
import { readAiPrivacy } from "../api/ai";
import { aiChoicesQuery, aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { useAgreedSave } from "./ai-agreement";
import { isPreset, type Preset, waitingKinds, withNames } from "./ai-choice";
import { presetName } from "./ai-outgoing";
import { AiSample } from "./ai-sample";
import { categoryLabel } from "./ai-send-log";
import { NoticeText } from "./notice-text";
import { ErrorAlert } from "./page";
import { MessageBar } from "./ui";

type Privacy = components["schemas"]["AiPrivacyOut"];

/** One category with its switch and a hint under it. */
function CategorySwitch({
  label,
  hint,
  isSelected,
  isDisabled = false,
  onChange,
}: {
  label: string;
  hint?: string;
  isSelected: boolean;
  isDisabled?: boolean;
  onChange?: (on: boolean) => void;
}) {
  const hintId = useId();
  return (
    <div>
      <Switch
        className="switch"
        isSelected={isSelected}
        isDisabled={isDisabled}
        onChange={onChange}
        aria-describedby={hint ? hintId : undefined}
      >
        <span className="switch-track" aria-hidden="true" />
        {label}
      </Switch>
      {hint ? (
        <p id={hintId} className="switch-hint">
          {hint}
        </p>
      ) : null}
    </div>
  );
}

/** `categories` with the kinds that were switched here, names always on. */
function switched(categories: readonly string[], kinds: Record<string, boolean>): string[] {
  const on = Object.keys(kinds).filter((kind) => kinds[kind]);
  return withNames([...categories.filter((kind) => kinds[kind] !== false), ...on]);
}

/**
 * Which kinds become a code and whether label names go along, under the stored stand. Only
 * what the administrator changed here differs from the server; the rest follows it. One save
 * for both, which asks when it sends more (`useAgreedSave`). `internet`: the stand can be
 * chosen above, so a hint may send there.
 */
function PrivacyForm({
  workspaceId,
  privacy,
  internet,
}: {
  workspaceId: string;
  privacy: Privacy;
  internet: boolean;
}) {
  const queryClient = useQueryClient();
  const choices = useQuery(aiChoicesQuery(workspaceId));
  const preset: Preset = isPreset(privacy.preset) ? privacy.preset : "masked";
  const storedCategories = withNames(privacy.categories);
  const [edited, setEdited] = useState<{
    kinds?: Record<string, boolean>;
    labelNames?: boolean;
  }>({});
  const [saved, setSaved] = useState(false);
  // Somebody else chose another stand before this was saved.
  const [movedTo, setMovedTo] = useState<string | null>(null);
  const agreed = useAgreedSave(workspaceId, {
    onSaved: () => {
      setEdited({});
      setSaved(true);
    },
  });

  // Another stand: what was not saved belonged to the old one. Not while a question is open,
  // which reads the server's newest state itself.
  const [shownPreset, setShownPreset] = useState(preset);
  if (preset !== shownPreset && !agreed.isPending && !agreed.isAsking) {
    setShownPreset(preset);
    setEdited({});
    setSaved(false);
  }

  // The stand changed once more: what was said about the last change is over.
  if (movedTo !== null && movedTo !== privacy.preset && !agreed.isPending) setMovedTo(null);

  const categories = switched(privacy.categories, edited.kinds ?? {});
  const labelNames = edited.labelNames ?? privacy.label_names ?? true;
  const changed =
    labelNames !== (privacy.label_names ?? true) ||
    (preset !== "full" && categories.join(",") !== storedCategories.join(","));

  function edit(change: typeof edited) {
    if (agreed.isPending) return;
    setEdited((current) => ({ ...current, ...change }));
    setSaved(false);
    setMovedTo(null);
    agreed.reset();
  }

  function toggle(name: string, on: boolean) {
    edit({ kinds: { ...edited.kinds, [name]: on } });
  }

  function submit() {
    if (!changed || agreed.isPending) return;
    const { kinds = {}, labelNames: names } = edited;
    agreed.start(async () => {
      // Only what was switched here changes; the rest is as the server has it now.
      const now = await readAiPrivacy(queryClient, workspaceId);
      // These switches belonged to the stand that was shown.
      if (now.preset !== privacy.preset) {
        setMovedTo(now.preset);
        return null;
      }
      return {
        privacy: {
          preset,
          // Under Volledig the switches are hidden: the categories stay exactly as stored.
          categories: preset === "full" ? now.categories : switched(now.categories, kinds),
          ...(names === undefined ? {} : { label_names: names }),
        },
      };
    }, "save");
  }

  // Saved, but not in force: an older agreement does not cover it, or there is none.
  const waiting =
    saved && privacy.notice_outdated && choices.data ? waitingKinds(privacy, choices.data) : [];
  const waits = waiting.join("; ");
  return (
    <div className="privacy-layout">
      <div className="privacy-choice">
        {preset === "full" ? (
          <MessageBar intent="warning">
            {t`Volledig: alleen een BSN dat Brievie herkent, wordt een code.`}
          </MessageBar>
        ) : (
          <fieldset className="privacy-categories">
            <legend className="choice-label">{t`Wat wordt een code?`}</legend>
            <CategorySwitch
              label={t`Namen`}
              hint={
                internet
                  ? t`Altijd aan bij Gemaskeerd en Streng. Wil je namen meesturen? Kies dan Volledig.`
                  : t`Altijd aan bij Gemaskeerd en Streng.`
              }
              isSelected
              isDisabled
            />
            <CategorySwitch
              label={t`Adressen en postcodes`}
              isSelected={categories.includes("addresses")}
              onChange={(on) => toggle("addresses", on)}
            />
            <CategorySwitch
              label={t`Telefoonnummers en e-mailadressen`}
              isSelected={categories.includes("contact")}
              onChange={(on) => toggle("contact", on)}
            />
            <CategorySwitch
              label={t`Nummers`}
              hint={t`Zoals een IBAN, klantnummer, polisnummer, kenteken, KvK- of btw-nummer.`}
              isSelected={categories.includes("numbers")}
              onChange={(on) => toggle("numbers", on)}
            />
            <CategorySwitch
              label={t`BSN`}
              hint={t`Een BSN dat Brievie herkent, wordt altijd een code. Dat kun je niet uitzetten.`}
              isSelected
              isDisabled
            />
          </fieldset>
        )}
        <CategorySwitch
          label={t`Namen van labels meesturen`}
          hint={t`Bij elke brief gaan de namen van je labels mee, ook als ze niets met de brief te maken hebben. Labels op Nooit naar AI gaan niet mee. Zet je dit uit, dan stelt de AI geen labels voor. Je regels blijven werken.`}
          isSelected={labelNames}
          onChange={(on) => edit({ labelNames: on })}
        />
      </div>

      <AiSample
        workspaceId={workspaceId}
        preset={preset}
        categories={categories}
        labelNames={labelNames}
      />

      <div className="privacy-save">
        <ErrorAlert error={agreed.error} />
        {movedTo === privacy.preset ? (
          <MessageBar intent="warning" role="status">
            {t`Iemand anders koos intussen een andere stand. Er is niets opgeslagen. Kijk de keuzes na en sla ze opnieuw op.`}
          </MessageBar>
        ) : null}
        {saved && waits === "" ? (
          <MessageBar intent="success" role="status">
            {t`Privacy-instelling opgeslagen.`}
          </MessageBar>
        ) : null}
        {waits === "" ? null : (
          <MessageBar intent="warning" role="status">
            {t`Opgeslagen, maar dit geldt pas na akkoord voor de AI-dienst: ${waits}.`}
          </MessageBar>
        )}
        <div className="form-actions">
          <Button
            className="button"
            isDisabled={!changed}
            isPending={agreed.isPending && !agreed.isAsking}
            onPress={submit}
          >
            {t`Privacy opslaan`}
          </Button>
        </div>
      </div>
      {agreed.dialog}
    </div>
  );
}

/** What applies, for a member: the preset in force and what each preset sends. */
function MemberView({ privacy }: { privacy: Privacy }) {
  const preset = presetName(privacy.in_force);
  const inForce = privacy.categories_in_force?.length
    ? privacy.categories_in_force
    : privacy.categories;
  const masked = [...withNames(inForce).map(categoryLabel), categoryLabel("bsn")].join(", ");
  return (
    <>
      <p>{t`Privacy-instelling: ${preset}.`}</p>
      {privacy.in_force === "full" ? null : <p>{t`Wordt een code: ${masked}.`}</p>}
      {privacy.in_force !== "strict" && !privacy.label_names ? (
        <p>{t`Een beheerder heeft uitgezet dat de namen van labels meegaan.`}</p>
      ) : null}
      {privacy.notice ? <NoticeText text={privacy.notice} level={3} /> : null}
    </>
  );
}

/**
 * "Privacy" on the AI page: how much of a letter goes to an AI service on the internet.
 * An administrator chooses which kinds become a code, for the stand of `AiStand` (and sees a
 * sample of what leaves); a member reads what applies. With AI on the own network nothing goes
 * to the internet, and the choice waits for the day the workspace moves to such a service.
 */
export function AiPrivacyPanel({ workspaceId, admin }: { workspaceId: string; admin: boolean }) {
  const privacy = useQuery(aiPrivacyQuery(workspaceId));
  const status = useQuery(aiStatusQuery(workspaceId));
  // The page shows an error of the AI status itself.
  if (!privacy.data || !status.data) return <ErrorAlert error={privacy.error} />;
  const mode = status.data.mode;
  // The status line above says what is wrong with a cloud model; there is nothing to add.
  if (!admin && (mode === "off" || status.data.cloud_model)) return null;
  return (
    <section className="panel panel-pad ai-privacy" aria-labelledby="ai-privacy-heading">
      <h2 id="ai-privacy-heading">{t`Privacy`}</h2>
      <p className="muted ai-privacy-intro">
        {t`Hoeveel van een brief gaat naar een AI-dienst op internet? Wat Brievie herkent, vervangt het door een code, zoals [PERSOON_1]. Brievie herkent niet alles: een naam die het niet kent, kan blijven staan.`}
      </p>
      {mode === "local" && !status.data.cloud_model ? (
        <MessageBar intent="info">
          {admin
            ? t`Je AI draait op je eigen netwerk. Er gaat niets naar internet: die AI leest de tekst zonder codes, behalve een BSN dat Brievie herkent. Wat je hier kiest, geldt pas als je overstapt op een AI-dienst op internet.`
            : t`De AI draait op het eigen netwerk. Er gaat niets naar internet: die AI leest de tekst zonder codes, behalve een BSN dat Brievie herkent.`}
        </MessageBar>
      ) : null}
      {mode === "off" ? (
        <MessageBar intent="info">
          {t`AI staat uit. Wat je hier kiest, geldt zodra je een AI-dienst op internet aanzet.`}
        </MessageBar>
      ) : null}
      {admin ? (
        <PrivacyForm
          workspaceId={workspaceId}
          privacy={privacy.data}
          internet={mode === "external"}
        />
      ) : mode === "local" ? null : (
        <MemberView privacy={privacy.data} />
      )}
    </section>
  );
}
