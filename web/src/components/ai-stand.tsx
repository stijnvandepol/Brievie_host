import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { type KeyboardEvent, useEffect, useId, useRef, useState } from "react";
import { Button, Label, Radio, RadioGroup } from "react-aria-components";
import { readAiPrivacy, readAiStatus, refreshAi } from "../api/ai";
import { ApiFailure, api } from "../api/client";
import { aiChoicesQuery, aiExclusionsQuery, aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { useAgreedSave } from "./ai-agreement";
import { type AiChange, isPreset, type Preset, waitingKinds, withNames } from "./ai-choice";
import { exceptionLine } from "./ai-exception-words";
import { presetName } from "./ai-outgoing";
import { cloudModelWarning, serviceLabel, whereOf } from "./ai-status-line";
import { ChangedNote } from "./changed-note";
import { ConfirmDialog } from "./confirm-dialog";
import { Icon } from "./icons";
import { ErrorAlert } from "./page";
import { Badge, Loading, MessageBar } from "./ui";

type Status = components["schemas"]["AiStatusOut"];
type Privacy = components["schemas"]["AiPrivacyOut"];
type Choices = components["schemas"]["AiChoicesOut"];

/** Whether a pause changes something: it stops what goes to an AI, and with a service nobody
 * agreed to it lets Brievie read new letters without AI, which fail otherwise. */
function canBePaused(status: Status): boolean {
  const where = whereOf(status);
  return where === "external" || where === "local" || where === "asleep";
}

/** Whether the stands mean something: they are about an AI service on the internet. */
function hasStands(status: Status): boolean {
  const where = whereOf(status);
  return where === "external" || where === "asleep";
}

/** Whether two answers are about the same AI. The server names only the host of an address;
 * `since` tells a new agreement, so also another address at that host. */
function sameAi(one: Status, other: Status): boolean {
  return (["mode", "supplier", "host", "since", "cloud_model"] as const).every(
    (key) => (one[key] ?? null) === (other[key] ?? null),
  );
}

/** What the pause does to letters, beside its button. */
function pauseHint(status: Status): string {
  if (whereOf(status) === "asleep") {
    // Nothing is on its way to a service nobody agreed to.
    return status.paused
      ? t`Brieven die nu binnenkomen, leest Brievie zonder AI. Die brieven kan de AI ook later niet meer lezen.`
      : t`Zet je de AI op pauze? Dan leest Brievie nieuwe brieven zonder AI. Die brieven kan de AI ook later niet meer lezen.`;
  }
  return status.paused
    ? t`Brieven die nu binnenkomen, leest Brievie zonder AI. Die brieven kan de AI ook later niet meer lezen. Een brief die op dit moment gelezen wordt, kan nog weggaan.`
    : t`Zet je de AI op pauze? Dan leest Brievie nieuwe brieven zonder AI. Die brieven kan de AI ook later niet meer lezen. Een brief die op dat moment gelezen wordt, kan nog weggaan.`;
}

/** What no stand holds back, and from when that counts. */
function contentText(status: Status): string {
  const asleep = whereOf(status) === "asleep";
  if (status.paused) {
    return asleep
      ? t`Na de pauze en na akkoord leest de AI-dienst bij Streng, Gemaskeerd en Volledig waar een brief over gaat. Gegevens over gezondheid, geld of schulden gaan dan gewoon mee. Wil je dat niet? Zet de brief op Niet naar AI, of het label op Nooit naar AI.`
      : t`Na de pauze leest de AI-dienst bij Streng, Gemaskeerd en Volledig waar een brief over gaat. Gegevens over gezondheid, geld of schulden gaan dan gewoon mee. Wil je dat niet? Zet de brief op Niet naar AI, of het label op Nooit naar AI.`;
  }
  return asleep
    ? t`Na akkoord leest de AI-dienst bij Streng, Gemaskeerd en Volledig waar een brief over gaat. Gegevens over gezondheid, geld of schulden gaan dan gewoon mee. Wil je dat niet? Zet de brief op Niet naar AI, of het label op Nooit naar AI.`
    : t`Bij Streng, Gemaskeerd en Volledig leest de AI-dienst waar een brief over gaat. Gegevens over gezondheid, geld of schulden gaan dan gewoon mee. Wil je dat niet? Zet de brief op Niet naar AI, of het label op Nooit naar AI.`;
}

/** What happens while nobody agreed to the service, and what to do about it. */
function asleepText(status: Status, admin: boolean): string {
  if (status.paused) {
    return admin
      ? t`Geef akkoord bij Waar. Tot dan gaat er niets naar de AI-dienst.`
      : t`Tot een beheerder akkoord geeft, gaat er niets naar de AI-dienst.`;
  }
  return admin
    ? t`Geef akkoord bij Waar. Tot dan gaat er niets naar de AI-dienst en krijgt een nieuwe brief de status Verwerken mislukt. Nu nog geen akkoord geven? Kies dan Pauze of Uit: Brievie leest nieuwe brieven dan zonder AI.`
    : t`Tot een beheerder akkoord geeft, gaat er niets naar de AI-dienst en krijgt een nieuwe brief de status Verwerken mislukt.`;
}

/** What happens to a new letter while the model runs on the internet, and the way out. */
function cloudText(admin: boolean): string {
  return admin
    ? t`Tot dan krijgt een nieuwe brief de status Verwerken mislukt. Nu nog geen ander model kiezen? Kies dan Uit: Brievie leest nieuwe brieven dan zonder AI.`
    : t`Tot dan krijgt een nieuwe brief de status Verwerken mislukt.`;
}

/** The one sentence on top. Without `privacy` or `choices` (not known) it says nothing about
 * them: a page that cannot tell what is customised must not claim the standard. */
function standSentence(
  status: Status,
  privacy: Privacy | undefined,
  choices: Choices | undefined,
): string {
  // Before anything else: during a pause nothing goes out, whatever is set or missing.
  if (status.paused) {
    return whereOf(status) === "asleep"
      ? t`Gepauzeerd: er gaat niets naar de AI. Je dienst en keuzes blijven bewaard.`
      : t`Gepauzeerd: er gaat niets naar de AI. Je dienst, akkoord en keuzes blijven bewaard.`;
  }
  switch (whereOf(status)) {
    case "off":
      return t`AI staat uit. Er gaat niets naar een AI.`;
    case "asleep":
      return t`AI is ingesteld, maar niemand gaf akkoord.`;
    case "cloud":
      return cloudModelWarning({ onPage: true });
    case "local":
      return t`AI op je eigen netwerk leest de tekst zonder codes, behalve een BSN.`;
    case "external": {
      const service = serviceLabel(status.supplier, status.host ?? "");
      if (!privacy || !choices) return t`Tekst van brieven gaat naar ${service}.`;
      const preset = presetName(privacy.in_force);
      return (choices.differs ?? []).length > 0
        ? t`${preset}, aangepast, naar ${service}.`
        : t`${preset}, naar ${service}.`;
    }
  }
}

/** A code of `differs` in words; one this page does not know is shown as it is. */
function difference(code: string): string {
  switch (code) {
    case "addresses_shown":
      return t`adressen gaan mee`;
    case "contact_shown":
      return t`telefoonnummers en e-mailadressen gaan mee`;
    case "numbers_shown":
      return t`nummers gaan mee`;
    case "label_names_off":
      return t`namen van labels gaan niet mee`;
    case "label_names_on":
      return t`namen van labels gaan mee`;
    case "summary_off":
      return t`geen samenvatting`;
    case "actions_off":
      return t`geen taken`;
    case "payment_off":
      return t`geen betaalgegevens`;
    case "persons_off":
      return t`de AI kiest geen persoon`;
    default:
      return code;
  }
}

/** What differs from the standard, and from when that counts if nothing goes out now. */
function differsSentence(status: Status, words: string): string {
  const asleep = whereOf(status) === "asleep";
  if (status.paused) {
    return asleep
      ? t`Na de pauze en na akkoord anders dan standaard: ${words}.`
      : t`Na de pauze anders dan standaard: ${words}.`;
  }
  return asleep
    ? t`Na akkoord anders dan standaard: ${words}.`
    : t`Anders dan standaard: ${words}.`;
}

const STEPS: Partial<Record<string, 1 | -1>> = {
  ArrowRight: 1,
  ArrowDown: 1,
  ArrowLeft: -1,
  ArrowUp: -1,
};

/**
 * The arrows only move the focus here. In a radio group they normally choose as well, but a
 * choice of this one saves at once or opens a question. Space chooses.
 */
function walkStands(event: KeyboardEvent<HTMLElement>) {
  const step = STEPS[event.key];
  if (!step || event.altKey || event.ctrlKey || event.metaKey) return;
  event.preventDefault();
  event.stopPropagation();
  const radios = [...event.currentTarget.querySelectorAll<HTMLInputElement>("input[type=radio]")];
  const at = radios.indexOf(event.target as HTMLInputElement);
  radios[(at + step + radios.length) % radios.length]?.focus();
}

/** One stand as a card: its name is the radio's name, its sentence describes it. */
function StandCard({
  value,
  title,
  recommended = false,
  children,
}: {
  value: "off" | Preset;
  title: string;
  recommended?: boolean;
  children: string;
}) {
  const id = useId();
  return (
    <Radio
      value={value}
      className="card"
      aria-labelledby={`${id}-title`}
      aria-describedby={`${id}-hint`}
    >
      <span className="card-top" aria-hidden="true">
        <span className="radio-indicator" />
      </span>
      <strong id={`${id}-title`} className="card-title">
        {title} {recommended ? <Badge intent="brand">{t`Aanbevolen`}</Badge> : null}
      </strong>
      <span id={`${id}-hint`}>{children}</span>
    </Radio>
  );
}

/** What waits for an agreement to the newer notice, and the button that asks for it. */
function OutdatedBar({
  privacy,
  choices,
  paused,
  isPending,
  onRead,
}: {
  privacy: Privacy;
  choices: Choices | undefined;
  paused: boolean;
  isPending: boolean;
  onRead: () => void;
}) {
  const kinds = choices && privacy.preset !== "full" ? waitingKinds(privacy, choices) : [];
  return (
    <MessageBar intent="warning">
      {privacy.preset === "full" ? (
        <p className="outdated-text">
          {paused
            ? t`Volledig is gekozen, maar de uitleg daarover is veranderd. Na de pauze gaat elke brief Gemaskeerd naar de AI-dienst, tot een beheerder de nieuwe uitleg leest en akkoord geeft.`
            : t`Volledig is gekozen, maar de uitleg daarover is veranderd. Tot een beheerder de nieuwe uitleg leest en akkoord geeft, gaat elke brief Gemaskeerd naar de AI-dienst.`}
        </p>
      ) : (
        <>
          <p className="outdated-text">
            {paused
              ? t`De uitleg over een deel van je keuze is veranderd. Na de pauze gaat dat deel niet mee, tot een beheerder de nieuwe uitleg leest en akkoord geeft.`
              : t`De uitleg over een deel van je keuze is veranderd. Tot een beheerder de nieuwe uitleg leest en akkoord geeft, gaat dat deel niet mee.`}
          </p>
          {kinds.length > 0 ? (
            <ul>
              {kinds.map((kind) => (
                <li key={kind}>{kind}</li>
              ))}
            </ul>
          ) : null}
        </>
      )}
      {/* Pending, not disabled: a disabled button loses the focus the question gives back. */}
      <Button className="button secondary" isPending={isPending} onPress={onRead}>
        {t`Nieuwe uitleg lezen`}
      </Button>
    </MessageBar>
  );
}

/**
 * The top of "AI en privacy": in one sentence what goes to which AI now, the pause, and for an
 * administrator the stand (Uit, Streng, Gemaskeerd, Volledig). A choice saves at once; what
 * sends more asks first (`useAgreedSave`), and so do Uit and Hervatten. A member reads the
 * sentence. `onSwitchedOff` runs after Uit, so the page can open "Waar" again.
 */
export function AiStand({
  workspaceId,
  admin,
  onSwitchedOff,
}: {
  workspaceId: string;
  admin: boolean;
  onSwitchedOff?: () => void;
}) {
  const queryClient = useQueryClient();
  const status = useQuery(aiStatusQuery(workspaceId));
  const privacy = useQuery(aiPrivacyQuery(workspaceId));
  const choices = useQuery(aiChoicesQuery(workspaceId));
  const exclusions = useQuery({ ...aiExclusionsQuery(workspaceId), enabled: admin });
  const section = useRef<HTMLElement>(null);
  const pauseHintId = useId();
  const keysHintId = useId();
  // The stand that is being saved or asked about; without either, the stored one shows.
  const [picked, setPicked] = useState<Preset | null>(null);
  // The status when the question was put: its words must not change while it closes.
  const [switchingOff, setSwitchingOff] = useState<Status | null>(null);
  // `changed`: how often the AI turned out to be another one than the question named.
  const [resuming, setResuming] = useState<{ status: Status; changed: number } | null>(null);
  // Counts closed questions about Hervatten: a yes that still reads then must not go on.
  const closed = useRef(0);
  // What somebody else did to a choice of this page.
  const [told, setTold] = useState("");
  // The stand as the page showed it when a card was chosen, and as the server had it last.
  const shownStand = useRef<string | null>(null);
  const foundStand = useRef<string | null>(null);
  const chose = useRef(false);
  // What had the focus is gone after this save (the radios, "Nieuwe uitleg lezen").
  const refocus = useRef(false);

  const agreed = useAgreedSave(workspaceId, {
    onSaved: (change, yes) => {
      if (picked === null && yes) refocus.current = true;
      const mine = change.privacy?.preset;
      const theirs = foundStand.current;
      if (mine && theirs && shownStand.current && ![mine, shownStand.current].includes(theirs)) {
        const other = presetName(theirs);
        const own = presetName(mine);
        setTold(t`Iemand anders koos intussen ${other}. Jouw keuze ${own} is daarna opgeslagen.`);
      }
    },
    // Read again, and somebody else had agreed: the button is gone with its bar.
    onNothing: () => {
      refocus.current = true;
    },
  });
  const busy = agreed.isPending || agreed.isAsking;

  const pause = useMutation({
    mutationFn: async (paused: boolean) => {
      const { error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai/pause", {
        params: { path: { workspace_id: workspaceId } },
        body: { paused },
      });
      if (error !== undefined) throw new ApiFailure(error);
    },
    onSettled: () => refreshAi(queryClient, workspaceId),
  });
  // The question names the service, so it asks which one that is by now.
  const look = useMutation({
    mutationFn: () => readAiStatus(queryClient, workspaceId),
    onSuccess: (now) => {
      // Else somebody else went on already, and the page shows that.
      if (now.paused) setResuming({ status: now, changed: 0 });
    },
  });

  /** The yes to go on: only to the AI that the question named. */
  async function resume() {
    if (resuming === null) return;
    const round = closed.current;
    const now = await readAiStatus(queryClient, workspaceId);
    if (closed.current !== round) return;
    if (now.paused && !sameAi(now, resuming.status)) {
      setResuming({ status: now, changed: resuming.changed + 1 });
      return;
    }
    // Else somebody else went on already, or switched the AI off.
    if (now.paused) await pause.mutateAsync(false);
    // Nothing to pause any more, so the button is gone.
    if (!canBePaused(now)) refocus.current = true;
    pause.reset();
    setResuming(null);
  }

  async function switchOff() {
    const { error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai", {
      params: { path: { workspace_id: workspaceId } },
      body: {
        mode: "off",
        supplier: "mistral",
        base_url: "",
        model: "",
        consent_address: null,
        consent_fingerprint: "",
      },
    });
    await refreshAi(queryClient, workspaceId);
    if (error !== undefined) throw new ApiFailure(error);
    refocus.current = true;
    onSwitchedOff?.();
  }

  const settled = !busy && switchingOff === null && resuming === null;
  useEffect(() => {
    if (!settled || !refocus.current) return;
    refocus.current = false;
    // After the closed question handed the focus back to what is no longer there.
    window.setTimeout(() => section.current?.focus(), 0);
  }, [settled]);

  // Somebody else switched the AI off, or moved it to the own network, around a choice here: the
  // card that had the focus is gone, also when the question was cancelled.
  const stands = status.data !== undefined && hasStands(status.data);
  useEffect(() => {
    if (stands || !settled || !chose.current) return;
    chose.current = false;
    window.setTimeout(() => {
      if (document.activeElement === document.body) section.current?.focus();
    }, 0);
  }, [stands, settled]);

  // The page itself shows an error of the status.
  if (!status.data) return null;
  const { data } = status;
  const where = whereOf(data);
  const paused = data.paused === true;
  // Nothing differs in what goes to a cloud model: nothing ever goes there.
  const differs = where === "off" || where === "cloud" ? [] : (choices.data?.differs ?? []);
  // First everything the sentence is about, so it does not change right after it is read. Only
  // the first time: asked again after an error, the stand stays.
  if (where !== "off" && !(privacy.isFetched && choices.isFetched)) return <Loading />;
  const sentence = standSentence(data, privacy.data, choices.data);
  // While an administrator's list is still read, nothing: it says how many.
  const some = choices.data?.exceptions === true && !(admin && exclusions.isPending);
  const exceptions = exceptionLine(exclusions.data, some);
  const words = differs.map(difference).join(", ");
  const warns = !paused && (where === "asleep" || where === "cloud");
  const canPause = paused || canBePaused(data);
  const internet = hasStands(data);
  const stored = privacy.data && isPreset(privacy.data.preset) ? privacy.data.preset : null;
  const shown = busy && picked !== null ? picked : stored;

  function choose(value: string) {
    if (busy || pause.isPending || look.isPending) return;
    agreed.reset();
    setTold("");
    chose.current = true;
    if (value === "off") {
      setSwitchingOff(data);
      return;
    }
    if (!isPreset(value)) return;
    setPicked(value);
    shownStand.current = stored;
    agreed.start(() => changeTo(value), "save");
  }

  /** `preset`, or the stored one, with the switches as they are stored now. Null when there is
   * no AI service on the internet any more: a yes to that one is no yes for later. */
  async function changeTo(preset?: Preset): Promise<AiChange | null> {
    const ai = await readAiStatus(queryClient, workspaceId);
    if (!hasStands(ai)) {
      setTold(
        whereOf(ai) === "off"
          ? t`Iemand anders zette de AI intussen uit. Je keuze is niet opgeslagen.`
          : t`Iemand anders koos intussen een andere AI. Deze keuze geldt daar niet en is niet opgeslagen.`,
      );
      return null;
    }
    const now = await readAiPrivacy(queryClient, workspaceId);
    foundStand.current = now.preset;
    const next = preset ?? now.preset;
    if (!isPreset(next)) return null;
    // Under Volledig the switches mean nothing, so they stay exactly as they are.
    const categories = next === "full" ? now.categories : withNames(now.categories);
    return { privacy: { preset: next, categories } };
  }

  function readNotice() {
    if (busy) return;
    setPicked(null);
    setTold("");
    shownStand.current = null;
    agreed.reset();
    agreed.start(() => changeTo(), "reread");
  }

  return (
    <section ref={section} tabIndex={-1} className="panel panel-pad ai-stand" aria-label={t`Stand`}>
      <div className="ai-stand-top">
        <div className="ai-stand-now" aria-live="polite">
          <p className="ai-stand-sentence">
            {warns ? <Icon name="warning" className="ai-status-icon" /> : null}
            <strong>{sentence}</strong>
          </p>
          {words ? <p className="muted">{differsSentence(data, words)}</p> : null}
        </div>
        {admin && canPause ? (
          // One button for both, so the focus stays on it.
          <Button
            className={paused ? "button" : "button secondary"}
            aria-describedby={pauseHintId}
            isPending={pause.isPending || look.isPending}
            onPress={() => {
              look.reset();
              if (paused) look.mutate();
              else pause.mutate(true);
            }}
          >
            {paused ? t`Hervatten` : t`Pauze`}
          </Button>
        ) : null}
      </div>
      {/* Outside the live region: block 3 already says what was added there. */}
      {exceptions ? <p className="ai-stand-note">{exceptions}</p> : null}
      {admin && canPause ? (
        <p id={pauseHintId} className="muted small ai-stand-note">
          {pauseHint(data)}
        </p>
      ) : null}
      {/* A refusal to go on stands in its own question. */}
      <ErrorAlert error={resuming === null ? (look.error ?? pause.error) : null} />
      {told ? (
        <MessageBar intent="warning" role="status">
          {told}
        </MessageBar>
      ) : null}

      {admin && where === "off" ? (
        <p className="ai-stand-note">{t`Kies eerst bij Waar wie je brieven leest.`}</p>
      ) : null}
      {where === "asleep" ? <p className="ai-stand-note">{asleepText(data, admin)}</p> : null}
      {/* During a pause a new letter is read without AI, whatever the model. */}
      {where === "cloud" && !paused ? <p className="ai-stand-note">{cloudText(admin)}</p> : null}
      {admin && where === "external" && privacy.data?.notice_outdated ? (
        <OutdatedBar
          privacy={privacy.data}
          choices={choices.data}
          paused={paused}
          isPending={busy}
          onRead={readNotice}
        />
      ) : null}

      {admin && where !== "off" ? (
        <>
          <RadioGroup
            className="choice"
            value={switchingOff ? "off" : internet ? shown : null}
            onChange={choose}
            aria-describedby={internet && stored ? keysHintId : undefined}
          >
            <Label className="choice-label">
              {internet ? t`Hoeveel van een brief gaat naar de AI-dienst?` : t`AI uitzetten`}
            </Label>
            {internet && stored ? (
              <p id={keysHintId} className="muted small">
                {t`Met de pijltjes loop je langs de keuzes, met spatie kies je.`}
              </p>
            ) : null}
            <div className="cards ai-stand-cards" role="presentation" onKeyDownCapture={walkStands}>
              <StandCard value="off" title={t`Uit`}>
                {t`Er gaat niets naar een AI.`}
              </StandCard>
              {internet && stored ? (
                <>
                  <StandCard value="strict" title={t`Streng`}>
                    {t`Ook afzenders die Brievie al kent en namen na een aanhef worden een code. Namen van labels gaan standaard niet mee. Dan stelt de AI geen labels voor.`}
                  </StandCard>
                  <StandCard value="masked" title={t`Gemaskeerd`} recommended>
                    {t`Namen, adressen en nummers die Brievie herkent, worden een code.`}
                  </StandCard>
                  <StandCard value="full" title={t`Volledig`}>
                    {t`Namen en gegevens gaan gewoon mee. Alleen een BSN dat Brievie herkent, wordt een code.`}
                  </StandCard>
                </>
              ) : null}
            </div>
          </RadioGroup>
          <ErrorAlert error={agreed.error} />
          {internet ? <MessageBar intent="info">{contentText(data)}</MessageBar> : null}
        </>
      ) : null}

      {where === "off" ? null : (
        <ErrorAlert error={choices.error ?? (internet ? privacy.error : null)} />
      )}

      {agreed.dialog}
      <ConfirmDialog
        isOpen={switchingOff !== null}
        onOpenChange={(open) => {
          if (!open) setSwitchingOff(null);
        }}
        title={t`AI uitzetten?`}
        confirmLabel={t`AI uitzetten`}
        onConfirm={switchOff}
      >
        <p>
          {switchingOff?.mode === "local"
            ? t`Brievie wist het adres en het model van je AI. Automatisch verwerken gaat ook uit.`
            : switchingOff && whereOf(switchingOff) === "asleep"
              ? t`Brievie wist je sleutel. Automatisch verwerken gaat ook uit. Wil je later weer AI? Dan vul je de sleutel opnieuw in en geef je akkoord.`
              : t`Brievie wist je sleutel en je akkoord. Automatisch verwerken gaat ook uit. Wil je later weer AI? Dan vul je de sleutel opnieuw in en geef je opnieuw akkoord.`}
        </p>
        {switchingOff && canBePaused(switchingOff) && !switchingOff.paused ? (
          <p>{t`Wil je alleen even stoppen? Kies dan Pauze. Dan blijft alles bewaard.`}</p>
        ) : null}
      </ConfirmDialog>
      <ConfirmDialog
        isOpen={resuming !== null}
        onOpenChange={(open) => {
          if (open) return;
          closed.current += 1;
          setResuming(null);
          pause.reset();
        }}
        title={t`AI hervatten?`}
        confirmLabel={t`Hervatten`}
        tone="primary"
        closeOnSuccess={false}
        onConfirm={resume}
      >
        {resuming?.changed ? (
          <ChangedNote key={resuming.changed}>
            {t`De AI is intussen anders ingesteld. Lees opnieuw wat er gebeurt als je hervat.`}
          </ChangedNote>
        ) : null}
        <p>{resuming ? resumeSentence(resuming.status) : null}</p>
      </ConfirmDialog>
    </section>
  );
}

/** What going on means for the AI that is set: nothing goes to one that cannot be used. */
function resumeSentence(status: Status): string {
  switch (whereOf(status)) {
    case "external": {
      const service = serviceLabel(status.supplier, status.host ?? "");
      return t`Nieuwe brieven gaan weer naar ${service}.`;
    }
    case "local":
      return t`Nieuwe brieven gaan weer naar de AI op je eigen netwerk.`;
    case "asleep":
      return t`De pauze stopt, maar er gaat nog niets naar de AI. Zonder akkoord krijgt een nieuwe brief de status Verwerken mislukt. Geef daarom eerst akkoord bij Waar.`;
    default:
      return t`De pauze stopt, maar er gaat nog niets naar de AI. Pas daarvoor eerst aan wat er bij Waar staat.`;
  }
}
