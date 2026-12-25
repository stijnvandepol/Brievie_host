import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import { Button, Label, Radio, RadioGroup } from "react-aria-components";
import { refreshAi } from "../api/ai";
import { ApiFailure, api } from "../api/client";
import { aiChoicesQuery, aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { useAgreedSave } from "./ai-agreement";
import { isPreset, type Preset, waitingKinds, withNames } from "./ai-choice";
import { presetName } from "./ai-outgoing";
import { cloudModelWarning, serviceLabel } from "./ai-status-line";
import { ConfirmDialog } from "./confirm-dialog";
import { Icon } from "./icons";
import { ErrorAlert } from "./page";
import { Badge, MessageBar } from "./ui";

type Status = components["schemas"]["AiStatusOut"];
type Privacy = components["schemas"]["AiPrivacyOut"];
type Choices = components["schemas"]["AiChoicesOut"];

/** Where the AI stands, apart from a pause: `asleep` is a service nobody agreed to. */
type Where = "off" | "external" | "asleep" | "local" | "cloud";

export function whereOf(status: Status): Where {
  if (status.mode === "external") return status.since ? "external" : "asleep";
  if (status.mode === "local") return status.cloud_model ? "cloud" : "local";
  return "off";
}

/** Whether something goes to an AI now that a pause would stop. */
function canBePaused(status: Status): boolean {
  const where = whereOf(status);
  return where === "external" || where === "local";
}

/** The one sentence on top. `privacy` undefined: not known, so nothing is said about it. */
function standSentence(status: Status, privacy: Privacy | undefined, customised: boolean): string {
  // Before anything else: during a pause nothing goes out, whatever is set or missing.
  if (status.paused) {
    return t`Gepauzeerd: er gaat niets naar de AI. Je dienst, akkoord en keuzes blijven bewaard.`;
  }
  switch (whereOf(status)) {
    case "off":
      return t`AI staat uit. Er gaat niets naar een AI.`;
    case "asleep":
      return t`AI is ingesteld, maar niemand gaf akkoord.`;
    case "cloud":
      return cloudModelWarning();
    case "local":
      return t`AI op je eigen netwerk leest de hele tekst.`;
    case "external": {
      const service = serviceLabel(status.supplier, status.host ?? "");
      if (!privacy) return t`Tekst van brieven gaat naar ${service}.`;
      const preset = presetName(privacy.in_force);
      return customised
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
  isDisabled,
  onRead,
}: {
  privacy: Privacy;
  choices: Choices | undefined;
  isDisabled: boolean;
  onRead: () => void;
}) {
  const kinds = choices && privacy.preset !== "full" ? waitingKinds(privacy, choices) : [];
  return (
    <MessageBar intent="warning">
      {privacy.preset === "full" ? (
        <p className="outdated-text">{t`Volledig is gekozen, maar de uitleg daarover is veranderd. Tot een beheerder de nieuwe uitleg leest en akkoord geeft, gaat elke brief Gemaskeerd naar de AI-dienst.`}</p>
      ) : (
        <>
          <p className="outdated-text">{t`De uitleg over een deel van je keuze is veranderd. Tot een beheerder de nieuwe uitleg leest en akkoord geeft, gaat dat deel niet mee.`}</p>
          {kinds.length > 0 ? (
            <ul>
              {kinds.map((kind) => (
                <li key={kind}>{kind}</li>
              ))}
            </ul>
          ) : null}
        </>
      )}
      <Button className="button secondary" isDisabled={isDisabled} onPress={onRead}>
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
  const section = useRef<HTMLElement>(null);
  const pauseHintId = useId();
  // The stand that is being saved or asked about; without either, the stored one shows.
  const [picked, setPicked] = useState<Preset | null>(null);
  // The status when the question was put: its words must not change while it closes.
  const [switchingOff, setSwitchingOff] = useState<Status | null>(null);
  const [resuming, setResuming] = useState<Status | null>(null);
  // What had the focus is gone after this save (the radios, "Nieuwe uitleg lezen").
  const refocus = useRef(false);

  const agreed = useAgreedSave(workspaceId, {
    onSaved: (_change, yes) => {
      if (picked === null && yes) refocus.current = true;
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

  const settled = !busy && switchingOff === null;
  useEffect(() => {
    if (!settled || !refocus.current) return;
    refocus.current = false;
    // After the closed question handed the focus back to what is no longer there.
    window.setTimeout(() => section.current?.focus(), 0);
  }, [settled]);

  // The page itself shows an error of the status.
  if (!status.data) return null;
  const { data } = status;
  const where = whereOf(data);
  const paused = data.paused === true;
  const differs = where === "off" ? [] : (choices.data?.differs ?? []);
  // First everything the sentence is about, so it does not change right after it is read.
  if (where !== "off" && (privacy.isPending || choices.isPending)) return null;
  const sentence = standSentence(data, privacy.data, differs.length > 0);
  const words = differs.map(difference).join(", ");
  const warns = !paused && (where === "asleep" || where === "cloud");
  const canPause = paused || canBePaused(data);
  const internet = where === "external" || where === "asleep";
  const stored = privacy.data && isPreset(privacy.data.preset) ? privacy.data.preset : null;
  const shown = busy && picked !== null ? picked : stored;

  function choose(value: string) {
    if (busy || pause.isPending) return;
    agreed.reset();
    if (value === "off") {
      setSwitchingOff(data);
      return;
    }
    if (!isPreset(value) || !privacy.data) return;
    setPicked(value);
    const { categories } = privacy.data;
    agreed.start(
      {
        privacy: {
          preset: value,
          // As stored, so a switch set before stays; under Volledig they mean nothing.
          categories: value === "full" ? categories : withNames(categories),
        },
      },
      "save",
    );
  }

  function readNotice() {
    if (!stored || !privacy.data) return;
    const { categories } = privacy.data;
    setPicked(null);
    agreed.reset();
    agreed.start(
      {
        privacy: {
          preset: stored,
          categories: stored === "full" ? categories : withNames(categories),
        },
      },
      "reread",
    );
  }

  return (
    <section ref={section} tabIndex={-1} className="panel panel-pad ai-stand" aria-label={t`Stand`}>
      <div className="ai-stand-top">
        <div className="ai-stand-now" aria-live="polite">
          <p className="ai-stand-sentence">
            {warns ? <Icon name="warning" className="ai-status-icon" /> : null}
            <strong>{sentence}</strong>
          </p>
          {words ? <p className="muted">{t`Anders dan standaard: ${words}.`}</p> : null}
        </div>
        {admin && canPause ? (
          // One button for both, so the focus stays on it.
          <Button
            className={paused ? "button" : "button secondary"}
            aria-describedby={paused ? undefined : pauseHintId}
            isPending={pause.isPending}
            onPress={() => {
              if (paused) setResuming(data);
              else pause.mutate(true);
            }}
          >
            {paused ? t`Hervatten` : t`Pauze`}
          </Button>
        ) : null}
      </div>
      {admin && canPause && !paused ? (
        <p id={pauseHintId} className="muted small ai-stand-note">
          {t`Brieven die nu binnenkomen, leest Brievie zonder AI. De AI leest ze later niet vanzelf alsnog. Een brief die op dit moment gelezen wordt, kan nog weggaan.`}
        </p>
      ) : null}
      {/* A refusal to go on stands in its own question. */}
      <ErrorAlert error={resuming === null ? pause.error : null} />

      {admin && where === "off" ? (
        <p className="ai-stand-note">{t`Kies eerst bij Waar wie je brieven leest.`}</p>
      ) : null}
      {admin && where === "asleep" ? (
        <p className="ai-stand-note">{t`Geef akkoord bij Waar. Tot dan gaat er niets naar de AI-dienst.`}</p>
      ) : null}
      {admin && where === "external" && privacy.data?.notice_outdated ? (
        <OutdatedBar
          privacy={privacy.data}
          choices={choices.data}
          isDisabled={busy}
          onRead={readNotice}
        />
      ) : null}

      {admin && where !== "off" ? (
        <>
          <RadioGroup
            className="choice"
            value={switchingOff ? "off" : internet ? shown : null}
            onChange={choose}
          >
            <Label className="choice-label">
              {internet ? t`Hoeveel van een brief gaat naar de AI-dienst?` : t`AI uitzetten`}
            </Label>
            <div className="cards ai-stand-cards">
              <StandCard value="off" title={t`Uit`}>
                {t`Er gaat niets naar een AI.`}
              </StandCard>
              {internet && stored ? (
                <>
                  <StandCard value="strict" title={t`Streng`}>
                    {t`Ook afzenders en onbekende aanhefnamen worden een code.`}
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
          <ErrorAlert error={agreed.error ?? (internet ? privacy.error : null)} />
          {internet ? (
            <MessageBar intent="info">
              {t`Bij elke keuze, ook bij Streng, leest de AI-dienst waar de brief over gaat. Gegevens over gezondheid, geld of schulden gaan dus gewoon mee. Wil je dat niet? Zet de brief op Niet naar AI, of het label op Nooit naar AI.`}
            </MessageBar>
          ) : null}
        </>
      ) : null}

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
          setResuming(null);
          pause.reset();
        }}
        title={t`AI hervatten?`}
        confirmLabel={t`Hervatten`}
        tone="primary"
        onConfirm={() => pause.mutateAsync(false)}
      >
        <p>{resuming ? resumeSentence(resuming) : null}</p>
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
    default:
      return t`De pauze stopt, maar er gaat nog niets naar de AI. Pas daarvoor eerst aan wat er bij Waar staat.`;
  }
}
