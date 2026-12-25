import { t } from "@lingui/core/macro";
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useState } from "react";
import {
  Button,
  Dialog,
  Heading,
  Label,
  Modal,
  ModalOverlay,
  Radio,
  RadioGroup,
  Switch,
} from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { OutgoingView, presetName } from "./ai-outgoing";
import { categoryLabel } from "./ai-send-log";
import { NoticeText } from "./notice-text";
import { ErrorAlert } from "./page";
import { Badge, CheckRow, Loading, MessageBar } from "./ui";

type Privacy = components["schemas"]["AiPrivacyOut"];

const PRESETS = ["masked", "strict", "full"] as const;
type Preset = (typeof PRESETS)[number];

/** The categories `masked` and `strict` can switch; names are always on there. */
const CATEGORIES = ["names", "addresses", "contact", "numbers"] as const;

/** How long the sample waits after the last change before it asks the server. */
export const SAMPLE_DELAY_MS = 400;

function isPreset(value: string): value is Preset {
  return (PRESETS as readonly string[]).includes(value);
}

/** `categories` with names, in the server's order: names are never sent under Gemaskeerd. */
function withNames(categories: readonly string[]): string[] {
  return CATEGORIES.filter((name) => name === "names" || categories.includes(name));
}

/**
 * What this choice lets go to the AI service that is held back now, in words: the server
 * decides that an agreement is needed (409), this names what it is about.
 */
function addedKinds(
  privacy: Privacy,
  preset: Preset,
  categories: readonly string[],
  labelNames: boolean,
): string[] {
  const masked = privacy.categories_in_force?.length
    ? privacy.categories_in_force
    : privacy.categories;
  const kinds = [
    { name: "addresses", text: t`Adressen en postcodes` },
    { name: "contact", text: t`Telefoonnummers en e-mailadressen` },
    { name: "numbers", text: t`Nummers, zoals een IBAN` },
  ];
  const added = kinds
    .filter(({ name }) => !categories.includes(name) && masked.includes(name))
    .map(({ text }) => text);
  const fromStrict = privacy.in_force === "strict" && preset === "masked";
  if (fromStrict) {
    added.push(t`Bekende afzenders, en namen na meneer, mevrouw of Geachte`);
  }
  if (preset !== "strict" && labelNames && (fromStrict || !privacy.label_names)) {
    added.push(t`Namen van labels`);
  }
  return added;
}

/** `value`, once it has not changed for `delay` ms. The timer stops when the view goes. */
function useSettled(value: string, delay: number): string {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setSettled(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return settled;
}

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

/**
 * "Wat ziet de AI?" beside the choice: a made-up letter as the AI service would get it under
 * the preset and categories chosen now, before they are saved. Asked again a moment after
 * the last change; the previous answer stays in view meanwhile. Nothing is kept once the
 * page is left (`gcTime: 0`), nothing is stored on the server.
 */
function SamplePreview({
  workspaceId,
  preset,
  categories,
  labelNames,
}: {
  workspaceId: string;
  preset: Preset;
  categories: string[];
  labelNames: boolean;
}) {
  const headingId = useId();
  const choice = useSettled(`${preset}:${categories.join(",")}:${labelNames}`, SAMPLE_DELAY_MS);
  const sample = useQuery({
    // Its own key, outside the workspace's: invalidating the workspace must not ask the
    // server again (the sample is throttled).
    queryKey: ["ai-privacy-sample", workspaceId, choice],
    queryFn: async () => {
      const [shownPreset = "masked", shownCategories = "", shownLabels] = choice.split(":");
      const { data, error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/ai/privacy/sample",
        {
          params: { path: { workspace_id: workspaceId } },
          body: {
            preset: shownPreset,
            categories: shownCategories === "" ? [] : shownCategories.split(","),
            label_names: shownLabels !== "false",
          },
        },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    gcTime: 0,
    staleTime: Number.POSITIVE_INFINITY,
    placeholderData: keepPreviousData,
    retry: false,
  });
  return (
    <section
      className="ai-sample"
      aria-labelledby={headingId}
      aria-busy={sample.isFetching || undefined}
    >
      <h3 id={headingId} className="ai-sample-title">{t`Wat ziet de AI?`}</h3>
      <p className="muted small ai-sample-note">
        {t`Een verzonnen brief aan de eerste persoon in deze werkruimte, zoals de AI-dienst hem krijgt met wat je nu kiest. Er wordt niets opgeslagen of verstuurd.`}
      </p>
      <ErrorAlert error={sample.error} />
      {sample.data ? <OutgoingView preview={sample.data} level={4} /> : null}
      {!sample.data && !sample.error ? <Loading /> : null}
    </section>
  );
}

/** The notice and an explicit yes before Volledig (or to agree again to a newer notice). */
function FullDialog({
  notice,
  again,
  isPending,
  error,
  onAgree,
  onClose,
}: {
  notice: string;
  again: boolean;
  isPending: boolean;
  error: unknown;
  onAgree: () => void;
  onClose: () => void;
}) {
  const [agreed, setAgreed] = useState(false);
  return (
    <Dialog role="alertdialog" className="dialog">
      <Heading slot="title" level={2} className="dialog-title">
        {again ? t`Nieuwe uitleg bij Volledig` : t`Volledig kiezen?`}
      </Heading>
      <MessageBar intent="warning">
        {t`Bij Volledig gaat de hele tekst van elke brief naar de AI-dienst, met namen, adressen en nummers. Alleen een BSN dat Brievie herkent, wordt vervangen door een code.`}
      </MessageBar>
      <NoticeText text={notice} level={3} />
      <CheckRow checked={agreed} onChange={setAgreed}>
        {t`Ik heb dit gelezen en ga akkoord dat de hele tekst van elke brief naar de AI-dienst gaat, ook voor iedereen van wie post in deze werkruimte staat.`}
      </CheckRow>
      <ErrorAlert error={error} />
      <div className="dialog-actions">
        <Button className="button secondary" onPress={onClose}>
          {t`Annuleren`}
        </Button>
        <Button className="button" isDisabled={!agreed} isPending={isPending} onPress={onAgree}>
          {again ? t`Akkoord` : t`Volledig kiezen`}
        </Button>
      </div>
    </Dialog>
  );
}

/** The notice and an explicit yes before any other choice that sends more than now. */
function MoreDialog({
  notice,
  added,
  isPending,
  error,
  onAgree,
  onClose,
}: {
  notice: string;
  added: string[];
  isPending: boolean;
  error: unknown;
  onAgree: () => void;
  onClose: () => void;
}) {
  const [agreed, setAgreed] = useState(false);
  return (
    <Dialog role="alertdialog" className="dialog">
      <Heading slot="title" level={2} className="dialog-title">
        {t`Meer laten meesturen?`}
      </Heading>
      <MessageBar intent="warning">
        <p>{t`Met deze keuze gaat er bij elke brief meer naar de AI-dienst. Dit gaat dan gewoon mee:`}</p>
        <ul>
          {added.map((kind) => (
            <li key={kind}>{kind}</li>
          ))}
        </ul>
      </MessageBar>
      <NoticeText text={notice} level={3} />
      <CheckRow checked={agreed} onChange={setAgreed}>
        {t`Ik heb dit gelezen en ga akkoord, ook voor iedereen van wie post in deze werkruimte staat.`}
      </CheckRow>
      <ErrorAlert error={error} />
      <div className="dialog-actions">
        <Button className="button secondary" onPress={onClose}>
          {t`Annuleren`}
        </Button>
        <Button className="button" isDisabled={!agreed} isPending={isPending} onPress={onAgree}>
          {t`Akkoord`}
        </Button>
      </div>
    </Dialog>
  );
}

/**
 * The administrator's choice: the three presets as cards, the categories under Gemaskeerd
 * and Streng, whether label names go along, and one save. Volledig, or keeping it under an
 * older notice, asks for the notice and a yes first. Any other choice is just saved: when it
 * sends more than now the server refuses it (409), and then the notice and a yes follow.
 */
function PrivacyForm({ workspaceId, privacy }: { workspaceId: string; privacy: Privacy }) {
  const queryClient = useQueryClient();
  const stored: Preset = isPreset(privacy.preset) ? privacy.preset : "masked";
  const storedCategories = withNames(privacy.categories);
  const [preset, setPreset] = useState<Preset>(stored);
  const [categories, setCategories] = useState<string[]>(storedCategories);
  const [labelNames, setLabelNames] = useState(privacy.label_names);
  // "choose": Volledig is chosen now; "again": agree to the newer notice, Volledig stays;
  // "more": another choice that sends more than now.
  const [asking, setAsking] = useState<"choose" | "again" | "more" | null>(null);
  // "done": saved and in force; "waiting": saved, but Volledig waits for an agreement.
  const [saved, setSaved] = useState<"done" | "waiting" | null>(null);
  // The admin changed something since the form last took the server's state.
  const [touched, setTouched] = useState(false);
  const titleIds = { masked: useId(), strict: useId(), full: useId() };
  const hintIds = { masked: useId(), strict: useId(), full: useId() };

  // Another admin, or a refetch, changed the setting: an untouched form follows it.
  const serverState = `${stored}|${privacy.categories.join(",")}|${privacy.label_names}`;
  // biome-ignore lint/correctness/useExhaustiveDependencies: runs only when the server's state changes
  useEffect(() => {
    if (touched) return;
    setPreset(stored);
    setCategories(withNames(privacy.categories));
    setLabelNames(privacy.label_names);
  }, [serverState]);

  const save = useMutation({
    mutationFn: async (change: { preset: Preset; acknowledged: boolean }) => {
      const { data, error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai/privacy", {
        params: { path: { workspace_id: workspaceId } },
        // Under Volledig the switches are hidden: the categories stay exactly as stored.
        body: {
          preset: change.preset,
          categories: change.preset === "full" ? privacy.categories : categories,
          label_names: labelNames,
          acknowledged: change.acknowledged,
          consent_fingerprint: "",
        },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(aiPrivacyQuery(workspaceId).queryKey, data);
      setAsking(null);
      setTouched(false);
      setSaved(data.notice_outdated || data.in_force !== data.preset ? "waiting" : "done");
    },
    onError: async (error, change) => {
      if (!(error instanceof ApiFailure) || error.code !== "ai_privacy_ack_required") return;
      // Another admin may have changed the setting: what is added is named against the
      // server's state of now, never against an old page.
      const { queryKey } = aiPrivacyQuery(workspaceId);
      await queryClient.refetchQueries({ queryKey });
      // Volledig already in force: only what is added now is asked about, not Volledig itself.
      const inForce = queryClient.getQueryData<Privacy>(queryKey)?.in_force;
      const choosesFull = change.preset === "full" && inForce !== "full";
      setAsking((current) => current ?? (choosesFull ? "choose" : "more"));
    },
  });

  const changed =
    preset !== stored ||
    labelNames !== privacy.label_names ||
    (preset !== "full" && categories.join(",") !== storedCategories.join(","));
  const needsYes = preset === "full" && (stored !== "full" || privacy.notice_outdated);

  /** Another preset sets the label names to its default, as the server does; back to the stored
   * one, they are as stored. */
  function selectPreset(value: Preset) {
    setPreset(value);
    setLabelNames(value === stored ? privacy.label_names : value !== "strict");
  }

  function choose(value: string) {
    if (!isPreset(value)) return;
    selectPreset(value);
    setTouched(true);
    setSaved(null);
    save.reset();
  }

  function toggle(name: string, on: boolean) {
    setCategories((current) =>
      withNames(on ? [...current, name] : current.filter((other) => other !== name)),
    );
    setTouched(true);
    setSaved(null);
    save.reset();
  }

  function toggleLabelNames(on: boolean) {
    setLabelNames(on);
    setTouched(true);
    setSaved(null);
    save.reset();
  }

  function submit() {
    if (!changed || save.isPending) return;
    if (needsYes) setAsking("choose");
    else save.mutate({ preset, acknowledged: false });
  }

  return (
    <div className="privacy-layout">
      <div className="privacy-choice">
        {privacy.notice_outdated && stored !== "full" ? (
          <MessageBar intent="warning">
            <p className="outdated-text">{t`Een soort gegevens staat uit, maar de uitleg daarover is veranderd. Tot een beheerder de nieuwe uitleg leest en akkoord geeft, maakt Brievie van alle soorten een code.`}</p>
            <Button
              className="button secondary"
              isDisabled={save.isPending}
              onPress={() => {
                save.reset();
                setSaved(null);
                setPreset(stored);
                setCategories(storedCategories);
                setLabelNames(privacy.label_names);
                setAsking("more");
              }}
            >
              {t`Nieuwe uitleg lezen`}
            </Button>
          </MessageBar>
        ) : null}
        {privacy.notice_outdated && stored === "full" ? (
          <MessageBar intent="warning">
            <p className="outdated-text">{t`Volledig is gekozen, maar de uitleg daarover is veranderd. Tot een beheerder de nieuwe uitleg leest en akkoord geeft, gaat elke brief Gemaskeerd naar de AI-dienst.`}</p>
            <Button
              className="button secondary"
              isDisabled={save.isPending}
              onPress={() => {
                save.reset();
                setSaved(null);
                setPreset("full");
                setLabelNames(privacy.label_names);
                setAsking("again");
              }}
            >
              {t`Nieuwe uitleg bij Volledig lezen`}
            </Button>
          </MessageBar>
        ) : null}
        <RadioGroup className="choice" value={preset} onChange={choose}>
          <Label className="choice-label">{t`Hoeveel van een brief gaat naar de AI-dienst?`}</Label>
          <div className="cards cards-stack">
            <Radio
              value="masked"
              className="card"
              aria-labelledby={titleIds.masked}
              aria-describedby={hintIds.masked}
            >
              <span className="card-top" aria-hidden="true">
                <span className="radio-indicator" />
              </span>
              <strong id={titleIds.masked} className="card-title">
                {t`Gemaskeerd`} <Badge intent="brand">{t`Aanbevolen`}</Badge>
              </strong>
              <span
                id={hintIds.masked}
              >{t`De tekst gaat mee. De namen van je personen, adressen, telefoonnummers, e-mailadressen en nummers die Brievie herkent, worden een code. Andere namen blijven staan, net als de afzender, bedragen en de meeste datums.`}</span>
            </Radio>
            <Radio
              value="strict"
              className="card"
              aria-labelledby={titleIds.strict}
              aria-describedby={hintIds.strict}
            >
              <span className="card-top" aria-hidden="true">
                <span className="radio-indicator" />
              </span>
              <strong id={titleIds.strict}>{t`Streng`}</strong>
              <span
                id={hintIds.strict}
              >{t`Zoals Gemaskeerd. Ook een naam na meneer, mevrouw of Geachte en een afzender die Brievie kent, worden een code. Labels gaan niet mee: de AI stelt dan geen labels voor.`}</span>
            </Radio>
            <Radio
              value="full"
              className="card"
              aria-labelledby={titleIds.full}
              aria-describedby={hintIds.full}
            >
              <span className="card-top" aria-hidden="true">
                <span className="radio-indicator" />
              </span>
              <strong id={titleIds.full}>{t`Volledig`}</strong>
              <span
                id={hintIds.full}
              >{t`De hele tekst gaat mee, ook namen en gegevens over geld en gezondheid. Alleen een BSN dat Brievie herkent, wordt een code.`}</span>
            </Radio>
          </div>
        </RadioGroup>

        <MessageBar intent="info">
          {t`Bij elke keuze, ook bij Streng, leest de AI-dienst waar de brief over gaat. Gegevens over gezondheid, geld of schulden gaan dus gewoon mee. Wil je dat niet? Zet de brief op Niet naar AI, of het label op Nooit naar AI.`}
        </MessageBar>
        {preset === "full" ? (
          <MessageBar intent="warning">
            {t`Bij Volledig leest de AI-dienst alles wat in de brief staat. Je geeft daar eerst apart akkoord voor.`}
          </MessageBar>
        ) : (
          <fieldset className="privacy-categories">
            <legend className="choice-label">{t`Wat wordt een code?`}</legend>
            <CategorySwitch
              label={t`Namen`}
              hint={t`Altijd aan bij Gemaskeerd en Streng. Wil je namen meesturen? Kies dan Volledig.`}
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
        {preset === "strict" ? null : (
          <CategorySwitch
            label={t`Namen van labels meesturen`}
            hint={t`Bij elke brief gaan de namen van je labels mee, ook als ze niets met de brief te maken hebben. Labels op Nooit naar AI gaan niet mee. Zet je dit uit, dan stelt de AI geen labels voor. Je regels blijven werken.`}
            isSelected={labelNames}
            onChange={toggleLabelNames}
          />
        )}
      </div>

      <SamplePreview
        workspaceId={workspaceId}
        preset={preset}
        categories={categories}
        labelNames={labelNames}
      />

      <div className="privacy-save">
        <ErrorAlert error={asking === null ? save.error : null} />
        {saved === "done" ? (
          <MessageBar intent="success" role="status">
            {t`Privacy-instelling opgeslagen.`}
          </MessageBar>
        ) : null}
        {saved === "waiting" ? (
          <MessageBar intent="warning" role="status">
            {preset !== "full"
              ? t`Opgeslagen, maar dit geldt pas na akkoord voor de AI-dienst. Tot dan maakt Brievie van alle soorten gegevens een code.`
              : t`Opgeslagen, maar Volledig geldt pas na akkoord voor de AI-dienst. Tot dan gaat elke brief Gemaskeerd naar de AI-dienst.`}
          </MessageBar>
        ) : null}
        <div className="form-actions">
          <Button
            className="button"
            isDisabled={!changed}
            isPending={save.isPending && asking === null}
            onPress={submit}
          >
            {t`Privacy opslaan`}
          </Button>
        </div>
      </div>

      <ModalOverlay
        isOpen={asking !== null}
        onOpenChange={(open) => {
          if (!open) {
            if (asking === "choose") selectPreset(stored);
            setAsking(null);
            save.reset();
          }
        }}
        className="overlay"
      >
        <Modal className="modal modal-wide">
          {asking === "more" ? (
            <MoreDialog
              notice={privacy.more_notice}
              added={addedKinds(privacy, preset, categories, labelNames)}
              isPending={save.isPending}
              error={save.variables?.acknowledged ? save.error : null}
              onAgree={() => save.mutate({ preset, acknowledged: true })}
              onClose={() => {
                setAsking(null);
                save.reset();
              }}
            />
          ) : asking !== null ? (
            <FullDialog
              notice={privacy.notice}
              again={asking === "again"}
              isPending={save.isPending}
              error={save.variables?.acknowledged ? save.error : null}
              onAgree={() => save.mutate({ preset: "full", acknowledged: true })}
              onClose={() => {
                // Not chosen after all: the choice goes back to what is stored.
                if (asking === "choose") selectPreset(stored);
                setAsking(null);
                save.reset();
              }}
            />
          ) : null}
        </Modal>
      </ModalOverlay>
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
 * An administrator chooses (and sees a sample of what leaves); a member reads what applies.
 * With AI on the own network nothing goes to the internet, and the choice waits for the day
 * the workspace moves to a service on the internet.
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
            ? t`Je AI draait op je eigen netwerk. Er gaat niets naar internet: die AI leest de hele tekst, alleen een BSN dat Brievie herkent, wordt vervangen. Wat je hier kiest, geldt pas als je overstapt op een AI-dienst op internet.`
            : t`De AI draait op het eigen netwerk. Er gaat niets naar internet: die AI leest de hele tekst, alleen een BSN dat Brievie herkent, wordt vervangen.`}
        </MessageBar>
      ) : null}
      {mode === "off" ? (
        <MessageBar intent="info">
          {t`AI staat uit. Wat je hier kiest, geldt zodra je een AI-dienst op internet aanzet.`}
        </MessageBar>
      ) : null}
      {admin ? (
        <PrivacyForm workspaceId={workspaceId} privacy={privacy.data} />
      ) : mode === "local" ? null : (
        <MemberView privacy={privacy.data} />
      )}
    </section>
  );
}
