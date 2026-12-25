import { t } from "@lingui/core/macro";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";
import {
  Button,
  FieldError,
  Form,
  Input,
  Label,
  Radio,
  RadioGroup,
  Text,
  TextField,
} from "react-aria-components";
import { readAiPrivacy, refreshAi } from "../api/ai";
import { ApiFailure, api } from "../api/client";
import { aiPrivacyQuery, aiStatusQuery, aiSuppliersQuery } from "../api/queries";
import type { components } from "../api/schema";
import { dateFormat } from "../format";
import { useAgreedSave, useAgreement } from "./ai-agreement";
import { withNames } from "./ai-choice";
import { presetName } from "./ai-outgoing";
import { AiSection } from "./ai-section";
import { serviceLabel, serviceName, whereOf } from "./ai-status-line";
import { ErrorAlert } from "./page";
import { Loading, MessageBar } from "./ui";

type AiStatus = components["schemas"]["AiStatusOut"];
type Supplier = components["schemas"]["AiSupplierOut"];
type SettingsIn = components["schemas"]["AiSettingsIn"];
/** What is saved, without the yes, and without the key: that stays in its field. */
type Change = Omit<SettingsIn, "api_key" | "consent_address" | "consent_fingerprint">;

const MODES = ["local", "external"] as const;
type Mode = (typeof MODES)[number];

/** "Welke dienst?" while the workspace uses an own address: that address, kept. */
const OWN = "custom";

function isMode(value: string): value is Mode {
  return (MODES as readonly string[]).includes(value);
}

const day = dateFormat({ dateStyle: "long" });

/** The line of "Waar" while it is closed: who reads the letters. */
function whereSummary(status: AiStatus, admin: boolean): string {
  const service = serviceLabel(status.supplier, status.host ?? "");
  switch (whereOf(status)) {
    case "off":
      return t`Nog niet gekozen`;
    case "external":
      return service;
    case "asleep":
      return t`${service}, nog zonder akkoord`;
    case "local":
      return t`AI op je eigen netwerk`;
    case "cloud":
      return admin ? t`Een model op internet: kies een ander` : t`Een model op internet`;
  }
}

/**
 * "Waar" on the page "AI en privacy": who reads the letters, and for an administrator the form
 * to choose it. Open at first while there is something to do here.
 */
export function AiWhere({
  workspaceId,
  admin,
  status,
}: {
  workspaceId: string;
  admin: boolean;
  status: AiStatus;
}) {
  const suppliers = useQuery({ ...aiSuppliersQuery(workspaceId), enabled: admin });
  const where = whereOf(status);
  const service = serviceName(status.supplier, status.host ?? "");
  const since = status.since ? day.format(new Date(status.since)) : "";
  return (
    <AiSection
      title={t`Waar`}
      summary={whereSummary(status, admin)}
      defaultOpen={!status.paused && where !== "external" && where !== "local"}
    >
      {where === "external" ? <p>{t`Dienst: ${service}, ingesteld op ${since}.`}</p> : null}
      {admin ? (
        <>
          <ErrorAlert error={suppliers.error} />
          {suppliers.data ? (
            <AiServiceForm workspaceId={workspaceId} status={status} suppliers={suppliers.data} />
          ) : suppliers.error ? null : (
            <Loading />
          )}
        </>
      ) : (
        <p className="muted">{t`Alleen de beheerder van deze werkruimte kan dit veranderen.`}</p>
      )}
    </AiSection>
  );
}

/** The service that is set. Without an agreement the server does not name it, so its host tells;
 * another path or port at the host of a preset cannot be told apart from that preset. */
function serviceNow(status: AiStatus, suppliers: Supplier[]): string | null {
  if (status.mode !== "external") return null;
  if (status.supplier) return status.supplier;
  if (!status.host) return null;
  return suppliers.find((option) => option.host === status.host)?.key ?? OWN;
}

function hostOf(address: string): string {
  return URL.canParse(address) ? new URL(address).hostname : "";
}

/** Which stand starts to apply with a service that is switched on. */
function standNow(preset: string): string {
  const name = presetName(preset);
  return t`De stand is nu ${name}.`;
}

/**
 * Volledig that is still stored while the chosen service has no agreement: it can be lowered
 * here, before anybody agrees to it. That sends less, so the server asks nothing. `inUse`:
 * another service reads letters now, and the stand is of the workspace, so it changes too.
 */
function FullStand({ workspaceId, inUse }: { workspaceId: string; inUse: boolean }) {
  const queryClient = useQueryClient();
  const privacy = useQuery(aiPrivacyQuery(workspaceId));
  const place = useRef<HTMLDivElement>(null);
  const [lowered, setLowered] = useState(false);
  function showResult() {
    setLowered(true);
    // The button goes with its warning.
    place.current?.focus();
  }
  const lower = useAgreedSave(workspaceId, { onSaved: showResult, onNothing: showResult });
  const full = privacy.data?.preset === "full";
  // Pending too: the place must stay while the warning makes way for the result.
  if (!full && !lowered && !lower.isPending && !lower.error) return null;
  return (
    <div ref={place} tabIndex={-1}>
      {full ? (
        <MessageBar intent="warning">
          <p>{t`Volledig staat nog ingesteld: namen en gegevens gaan gewoon mee.`}</p>
          {inUse ? <p>{t`Dit geldt meteen, ook voor de dienst die je nu gebruikt.`}</p> : null}
          <Button
            className="button secondary"
            isPending={lower.isPending}
            onPress={() => {
              lower.reset();
              lower.start(async () => {
                const { preset, categories } = await readAiPrivacy(queryClient, workspaceId);
                // Somebody else lowered it already, perhaps further.
                if (preset !== "full") return null;
                return { privacy: { preset: "masked", categories: withNames(categories) } };
              }, "save");
            }}
          >
            {t`Zet op Gemaskeerd`}
          </Button>
        </MessageBar>
      ) : lowered && privacy.data ? (
        <MessageBar intent="success" role="status">
          {standNow(privacy.data.preset)}
        </MessageBar>
      ) : null}
      <ErrorAlert error={lower.error} />
      {lower.dialog}
    </div>
  );
}

/**
 * Who reads the letters: an AI on the own network or a service on the internet, with its key,
 * model and address. Switching off is the stand Uit (`AiStand`). A service that has no consent
 * yet asks for one with the server's own notice (`useAgreement`).
 *
 * The form takes the status as it was when it was opened, so its own save leaves what is typed;
 * after Uit the page opens a new one.
 */
export function AiServiceForm({
  workspaceId,
  status,
  suppliers,
}: {
  workspaceId: string;
  status: AiStatus;
  suppliers: Supplier[];
}) {
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<Mode | null>(isMode(status.mode) ? status.mode : null);
  const current = serviceNow(status, suppliers);
  const known = suppliers.some((option) => option.key === current);
  const ownNow = current === OWN;
  const fallback = suppliers[0]?.key ?? "mistral";
  // The service in use stays chosen until the admin picks another, an own address too:
  // saving never moves the workspace to a preset on its own.
  const [supplier, setSupplier] = useState(ownNow ? OWN : known && current ? current : fallback);
  const [apiKey, setApiKey] = useState("");
  // The key as it was when "Opslaan" was pressed: one typed later is not for that service. Not
  // in the change, which stays in the cache of the queries.
  const submittedKey = useRef("");
  // The server gives the model back but never the address: an own address is typed again.
  const [model, setModel] = useState(status.mode === "external" ? (status.model ?? "") : "");
  const [address, setAddress] = useState("");
  const [localAddress, setLocalAddress] = useState("");
  const [localModel, setLocalModel] = useState(status.mode === "local" ? (status.model ?? "") : "");
  const [saved, setSaved] = useState(false);

  const path = { workspace_id: workspaceId };
  const chosen = suppliers.find((option) => option.key === supplier);

  function settings(chosenMode: Mode): Change {
    if (chosenMode === "external") {
      // An own address speaks the OpenAI protocol, whatever service is ticked above.
      const typed = address.trim();
      const viaOwn = supplier === OWN || typed !== "";
      return {
        mode: chosenMode,
        supplier: viaOwn ? "openai" : supplier,
        base_url: typed,
        model: model.trim(),
      };
    }
    // Without an external service the supplier means nothing; "custom" is no preset.
    return {
      mode: chosenMode,
      supplier: supplier === OWN ? fallback : supplier,
      base_url: localAddress.trim(),
      model: localModel.trim(),
    };
  }

  const agreement = useAgreement<Change>({
    workspaceId,
    save: async (change, agreed) => {
      const { error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai", {
        params: { path },
        body: {
          ...change,
          // An empty field means: keep the key that is stored.
          ...(change.mode === "external" && submittedKey.current !== ""
            ? { api_key: submittedKey.current }
            : {}),
          consent_address: agreed?.address ?? null,
          // So a yes never counts for something that changed after the notice was read.
          consent_fingerprint: agreed?.fingerprint ?? "",
        },
      });
      if (error !== undefined) throw new ApiFailure(error);
    },
    // Lets the server check the settings and say whether it wants a yes first.
    ask: async (change) => {
      const { data, error } = await api.POST("/api/v1/workspaces/{workspace_id}/ai/preview", {
        params: { path },
        body: change,
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      // The page behind the question shows what the server has now.
      await refreshAi(queryClient, workspaceId);
      const now = queryClient.getQueryData(aiStatusQuery(workspaceId).queryKey) ?? status;
      return {
        preview: data,
        // During a pause nothing goes on: the yes is for the day the pause ends.
        title: now.paused ? t`Akkoord voor deze AI-dienst?` : t`AI aanzetten?`,
        confirmLabel: now.paused ? t`Akkoord` : t`AI aanzetten`,
        stand: data.needs_consent
          ? standNow((await readAiPrivacy(queryClient, workspaceId)).preset)
          : undefined,
      };
    },
    onSaved: (change) => {
      const stored = submittedKey.current;
      submittedKey.current = "";
      // What was typed after "Opslaan" is not saved, so it stays.
      setApiKey((typed) => (typed === stored ? "" : typed));
      setSaved(true);
      // Saved with an own address: that is the service in use now, not the preset ticked.
      if (change.mode === "external" && change.base_url !== "") setSupplier(OWN);
    },
    onCancel: () => {
      submittedKey.current = "";
    },
  });

  const keepOwn = supplier === OWN;
  const own = keepOwn || address.trim() !== "";
  const host = status.host ?? "";
  // The server keeps a key only at the address it is already used for.
  const keepsKey =
    status.mode === "external" && status.has_api_key && (own ? ownNow : current === supplier);
  // The chosen service is the one somebody agreed to.
  const agreedTo =
    whereOf(status) === "external" &&
    (own
      ? ownNow && (address.trim() === "" || hostOf(address.trim()) === host)
      : current === supplier);
  const modelRequired = own || chosen?.default_model === "";
  const modelField = (
    <TextField
      className="field"
      value={model}
      onChange={setModel}
      maxLength={100}
      isRequired={modelRequired}
    >
      <Label>{t`Model`}</Label>
      <Text slot="description">
        {modelRequired
          ? t`Vul de naam van het model in, zoals de dienst die noemt.`
          : t`Leeg laten kiest ${chosen?.default_model ?? ""}.`}
      </Text>
      <Input autoCapitalize="none" autoCorrect="off" spellCheck={false} />
      <FieldError />
    </TextField>
  );

  return (
    <>
      <Form
        className="form ai-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (mode === null || agreement.isPending) return;
          setSaved(false);
          submittedKey.current = apiKey;
          const change = settings(mode);
          agreement.start(async () => change, "check");
        }}
      >
        {status.paused ? (
          <MessageBar intent="info">
            {t`De AI staat op pauze. Wat je hier opslaat, geldt na de pauze.`}
          </MessageBar>
        ) : null}
        <RadioGroup
          className="choice"
          value={mode}
          onChange={(value) => {
            if (isMode(value)) setMode(value);
            setSaved(false);
          }}
        >
          <Label className="choice-label">
            {status.paused ? t`Wie leest je brieven na de pauze?` : t`Wie leest je brieven?`}
          </Label>
          <div className="cards">
            <Radio value="local" className="card">
              <span className="card-top" aria-hidden="true">
                <span className="radio-indicator" />
              </span>
              <strong>{t`AI op je eigen netwerk`}</strong>
              <span>{t`Een AI die je zelf thuis of op kantoor draait, zoals Ollama. Brievie stuurt de tekst alleen naar een adres op je eigen netwerk.`}</span>
            </Radio>
            <Radio value="external" className="card">
              <span className="card-top" aria-hidden="true">
                <span className="radio-indicator" />
              </span>
              <strong>{t`Een AI-dienst op internet`}</strong>
              <span>{t`De tekst van brieven gaat naar een bedrijf dat de AI levert. Privébrieven, brieven op Niet naar AI en brieven met een label op Nooit naar AI gaan er niet heen. Je leest eerst wat er weggaat en geeft daar akkoord op.`}</span>
            </Radio>
          </div>
        </RadioGroup>

        {mode === "external" ? (
          <>
            {ownNow && address.trim() === "" ? (
              <MessageBar intent="info">
                {t`Deze werkruimte gebruikt nu een eigen adres (${host}). Brievie laat het volledige adres niet zien: vul het opnieuw in om het te houden, of kies een andere dienst.`}
              </MessageBar>
            ) : null}
            <RadioGroup
              className="choice"
              value={supplier}
              onChange={(value) => {
                // An own address typed for "Eigen adres" does not go along to a preset.
                if (supplier === OWN && value !== OWN) setAddress("");
                setSupplier(value);
                // A model of one service means nothing at another.
                setModel(value === current ? (status.model ?? "") : "");
              }}
            >
              <Label className="choice-label">{t`Welke dienst?`}</Label>
              <div className="cards">
                {suppliers.map((option) => (
                  <Radio key={option.key} value={option.key} className="card">
                    <span className="card-top" aria-hidden="true">
                      <span className="radio-indicator" />
                    </span>
                    <strong>{option.name}</strong>
                    <span>{option.country}</span>
                  </Radio>
                ))}
                {ownNow || supplier === OWN ? (
                  <Radio value={OWN} className="card">
                    <span className="card-top" aria-hidden="true">
                      <span className="radio-indicator" />
                    </span>
                    <strong>{t`Eigen adres`}</strong>
                    <span>{host}</span>
                  </Radio>
                ) : null}
              </div>
            </RadioGroup>
            <TextField
              className="field"
              type="password"
              autoComplete="off"
              value={apiKey}
              onChange={setApiKey}
              isRequired={!keepsKey}
              maxLength={500}
            >
              <Label>{t`Sleutel van de dienst (API-sleutel)`}</Label>
              <Text slot="description">
                {keepsKey
                  ? t`Er is al een sleutel opgeslagen. Laat dit leeg om die te houden.`
                  : t`Je maakt de sleutel aan in je account bij de dienst. Brievie bewaart hem versleuteld en laat hem nooit meer zien.`}
              </Text>
              <Input />
              <FieldError />
            </TextField>
            {keepOwn ? (
              <>
                <TextField
                  className="field"
                  value={address}
                  onChange={setAddress}
                  maxLength={300}
                  isRequired
                >
                  <Label>{t`Eigen adres`}</Label>
                  <Text slot="description">
                    {t`Het volledige adres van de dienst op ${host}, zoals https://${host}/v1. Brievie laat het opgeslagen adres niet zien.`}
                  </Text>
                  <Input type="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} />
                  <FieldError />
                </TextField>
                {modelField}
              </>
            ) : (
              <>
                {modelRequired && !own ? modelField : null}
                <details className="advanced">
                  <summary className="advanced-summary">{t`Geavanceerd`}</summary>
                  {modelRequired && !own ? null : modelField}
                  <TextField
                    className="field"
                    value={address}
                    onChange={setAddress}
                    maxLength={300}
                  >
                    <Label>{t`Eigen adres`}</Label>
                    <Text slot="description">
                      {t`Alleen voor een andere dienst die werkt zoals OpenAI. Begint met https://. Vul je dit in, dan geldt de dienst die je hierboven koos niet meer en is een model verplicht.`}
                    </Text>
                    <Input type="url" autoCapitalize="none" autoCorrect="off" spellCheck={false} />
                    <FieldError />
                  </TextField>
                </details>
              </>
            )}
          </>
        ) : null}

        {mode === "external" && !agreedTo ? (
          <FullStand workspaceId={workspaceId} inUse={whereOf(status) === "external"} />
        ) : null}

        {mode === "external" ? (
          <MessageBar intent="info">
            {t`Gebruik je een gratis sleutel? Dan mag een dienst je tekst soms gebruiken om zijn AI te trainen. Kijk in je account bij de dienst of je dat kunt uitzetten.`}
          </MessageBar>
        ) : null}

        {mode === "local" ? (
          <>
            <TextField
              className="field"
              value={localAddress}
              onChange={setLocalAddress}
              isRequired
              maxLength={300}
            >
              <Label>{t`Adres van de AI op je netwerk`}</Label>
              <Text slot="description">{t`Bijvoorbeeld http://ollama:11434/v1`}</Text>
              <Input autoCapitalize="none" autoCorrect="off" spellCheck={false} />
              <FieldError />
            </TextField>
            <TextField
              className="field"
              value={localModel}
              onChange={setLocalModel}
              isRequired
              maxLength={100}
            >
              <Label>{t`Model`}</Label>
              <Text slot="description">
                {t`Kies een model dat je zelf hebt gedownload. Een Ollama-model met :cloud of -cloud aan het eind draait op internet. Brievie weigert dat, maar herkent het alleen aan de naam.`}
              </Text>
              <Input autoCapitalize="none" autoCorrect="off" spellCheck={false} />
              <FieldError />
            </TextField>
          </>
        ) : null}

        <ErrorAlert error={agreement.error} />
        {saved ? (
          <MessageBar intent="success" role="status">
            {t`Opgeslagen.`}
          </MessageBar>
        ) : null}
        {mode === null ? null : (
          <div className="form-actions">
            <Button
              type="submit"
              className="button"
              isPending={agreement.isPending && !agreement.isAsking}
            >
              {t`Opslaan`}
            </Button>
          </div>
        )}
      </Form>
      {agreement.dialog}
    </>
  );
}
