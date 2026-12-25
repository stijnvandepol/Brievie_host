import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createRoute, Link } from "@tanstack/react-router";
import { type ReactNode, useId, useState } from "react";
import { Label, Radio, RadioGroup, Switch } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import {
  meQuery,
  scanFolderQuery,
  setupChecklistQuery,
  workspaceSettingsQuery,
} from "../api/queries";
import type { components } from "../api/schema";
import { ConfirmDialog } from "../components/confirm-dialog";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import { PrivacySettings } from "../components/privacy-settings";
import { Loading } from "../components/ui";
import { isLocale, LANGUAGE_NAMES, LOCALES } from "../i18n";
import { isAlone, openRequiredCount } from "../setup-checklist";
import { workspaceRoute } from "./workspace";

/** A link to a page that lives under Instellingen (spec S 4.2): what it is and the link. */
function Entry({
  id,
  title,
  text,
  children,
}: {
  id: string;
  title: string;
  text: string;
  children: ReactNode;
}) {
  return (
    <section className="panel panel-pad" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      <p className="muted">{text}</p>
      <div className="settings-links">{children}</div>
    </section>
  );
}

/**
 * "Instellingen", at the bottom of the menu, for everyone (spec S 4.2, decision B6): your
 * account, your devices, who can see your post and the AI; an admin also gets the
 * workspace's own settings and the log. The old addresses of those pages keep working.
 */
function SettingsPage() {
  usePageTitle(t`Instellingen`);
  const { data: me } = useQuery(meQuery);
  const { workspace } = settingsRoute.useRouteContext();
  const admin = workspace.role === "admin";
  const params = { workspaceId: workspace.id };
  return (
    <Shell workspace={workspace}>
      <PageHeader
        title={t`Instellingen`}
        description={
          admin
            ? t`Je account, je apparaten en wat leden in ${workspace.name} mogen doen.`
            : t`Je account, je apparaten en wie je post kan zien.`
        }
      />
      {me?.is_server_admin ? <SetupEntry workspaceId={workspace.id} admin={admin} /> : null}
      <Entry
        id="settings-account"
        title={t`Jouw account`}
        text={t`Waar je bent ingelogd, je wachtwoord, tweestapsverificatie en de taal van Brievie.`}
      >
        <Link to="/account/sessies" className="button secondary">
          {t`Waar je bent ingelogd`}
        </Link>
        <Link to="/account/wachtwoord" className="button secondary">
          {t`Wachtwoord wijzigen`}
        </Link>
        <Link to="/account/beveiliging" className="button secondary">
          {t`Beveiliging`}
        </Link>
        <Link to="/account/taal" className="button secondary">
          {t`Taal`}
        </Link>
        <Link to="/account/seintjes" className="button secondary">
          {t`Seintjes`}
        </Link>
      </Entry>
      <Entry
        id="settings-devices"
        title={t`Apparaten`}
        text={t`De telefoons waarmee je scant, en een nieuwe koppelen.`}
      >
        <Link to="/koppel-app" className="button secondary">
          {t`Apparaten`}
        </Link>
      </Entry>
      <Entry
        id="settings-post-access"
        title={t`Wie kan mijn post zien?`}
        text={t`Wie jouw brieven kan lezen in ${workspace.name}, en waarom.`}
      >
        <Link to="/w/$workspaceId/wie-ziet-mijn-post" params={params} className="button secondary">
          {t`Wie kan mijn post zien?`}
        </Link>
      </Entry>
      <Entry
        id="settings-ai"
        title={t`AI en privacy`}
        text={t`Of AI je brieven leest, en welke dienst dat doet.`}
      >
        <Link to="/w/$workspaceId/ai" params={params} className="button secondary">
          {t`AI en privacy`}
        </Link>
      </Entry>
      {admin ? <ScanFolderEntry workspaceId={workspace.id} /> : null}
      {admin ? (
        <Entry
          id="settings-integrations"
          title={t`Koppelingen`}
          text={t`Laat een regel brieven doorgeven aan een ander systeem, zoals een ticketsysteem.`}
        >
          <Link
            to="/w/$workspaceId/instellingen/koppelingen"
            params={params}
            className="button secondary"
          >
            {t`Koppelingen`}
          </Link>
        </Entry>
      ) : null}
      {admin ? <WorkspaceSettings workspace={workspace} /> : null}
    </Shell>
  );
}

/** The checklist of the installation, for a server admin, while a required line is open. */
function SetupEntry({ workspaceId, admin }: { workspaceId: string; admin: boolean }) {
  const checklist = useQuery(setupChecklistQuery);
  if (!checklist.data) return null;
  const open = openRequiredCount(checklist.data, isAlone(workspaceId), admin);
  if (open === 0) return null;
  return (
    <Entry
      id="settings-setup"
      title={t`Installatie afronden`}
      text={t`Er staat nog iets open na de installatie: een herstelblad, een back-up, een app, mensen of de eerste brief.`}
    >
      <Link to="/w/$workspaceId/ingesteld" params={{ workspaceId }} className="button secondary">
        {t`Bekijk wat nog open staat`}
      </Link>
    </Entry>
  );
}

/** "Scanmap": only when the server has a scan folder (an admin's page). */
function ScanFolderEntry({ workspaceId }: { workspaceId: string }) {
  const scan = useQuery(scanFolderQuery(workspaceId));
  if (!scan.data?.available) return null;
  return (
    <Entry
      id="settings-scan-folder"
      title={t`Scanmap`}
      text={t`Laat een scanner brieven in een map op je NAS zetten; Brievie haalt ze op.`}
    >
      <Link
        to="/w/$workspaceId/instellingen/scanmap"
        params={{ workspaceId }}
        className="button secondary"
      >
        {t`Scanmap`}
      </Link>
    </Entry>
  );
}

type Settings = components["schemas"]["WorkspaceSettingsOut"];

/** A number of days, saved when the field is left with a valid value (1 to `most`). */
function DaysField({
  label,
  value,
  most,
  busy,
  onSave,
}: {
  label: string;
  value: number;
  most: number;
  busy: boolean;
  onSave: (days: number) => void;
}) {
  const id = useId();
  const [text, setText] = useState(String(value));
  const days = Number(text);
  const valid = Number.isInteger(days) && days >= 1 && days <= most;
  return (
    <div className="field form-narrow">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="number"
        min={1}
        max={most}
        value={text}
        disabled={busy}
        aria-invalid={!valid}
        onChange={(event) => setText(event.target.value)}
        onBlur={() => {
          if (valid && days !== value) onSave(days);
        }}
      />
      {valid ? null : (
        <span className="field-error" role="alert">
          {t`Kies een aantal dagen van 1 tot ${most}.`}
        </span>
      )}
    </div>
  );
}

/** A number of years (1 to 30), saved when the field is left with a valid value. */
function YearsField({
  label,
  value,
  busy,
  onSave,
}: {
  label: string;
  value: number;
  busy: boolean;
  onSave: (years: number) => void;
}) {
  const id = useId();
  const [text, setText] = useState(String(value));
  const years = Number(text);
  const valid = Number.isInteger(years) && years >= 1 && years <= 30;
  return (
    <div className="field form-narrow">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        type="number"
        min={1}
        max={30}
        value={text}
        disabled={busy}
        aria-invalid={!valid}
        onChange={(event) => setText(event.target.value)}
        onBlur={() => {
          if (valid && years !== value) onSave(years);
        }}
      />
      {valid ? null : (
        <span className="field-error" role="alert">
          {t`Kies een bewaartermijn van 1 tot 30 jaar.`}
        </span>
      )}
    </div>
  );
}

/** "Bewaartermijn" (design A, spec S 9): the workspace's default years for "Bewaren tot", and
 * "Ook toepassen op bestaande brieven". Advice, not law: the sentence says so. */
function RetentionSettings({
  workspaceId,
  kind,
  settings,
  busy,
  onChange,
}: {
  workspaceId: string;
  /** "business" starts at 7 years, a home at 5 (the server's defaults). */
  kind?: string;
  settings: Settings;
  busy: boolean;
  onChange: (body: components["schemas"]["WorkspaceSettingsIn"]) => void;
}) {
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const [queued, setQueued] = useState(false);
  const years = settings.retention_years ?? null;
  const count = useQuery({
    queryKey: ["workspaces", workspaceId, "retention-backfill"],
    queryFn: async () => {
      const { data, error } = await api.GET(
        "/api/v1/workspaces/{workspace_id}/retention/backfill",
        { params: { path: { workspace_id: workspaceId } } },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    enabled: years !== null,
  });
  const apply = async () => {
    const { error } = await api.POST("/api/v1/workspaces/{workspace_id}/retention/backfill", {
      params: { path: { workspace_id: workspaceId } },
    });
    if (error !== undefined) throw new ApiFailure(error);
    setQueued(true);
    await queryClient.invalidateQueries({
      queryKey: ["workspaces", workspaceId, "retention-backfill"],
    });
  };
  const letters = count.data?.count ?? 0;
  return (
    <section className="panel panel-pad" aria-labelledby="settings-retention">
      <h2 id="settings-retention">{t`Bewaartermijn`}</h2>
      <Switch
        className="switch"
        isSelected={years !== null}
        isDisabled={busy}
        onChange={(on) =>
          onChange(
            on ? { retention_years: kind === "business" ? 7 : 5 } : { clear_retention_years: true },
          )
        }
      >
        <span className="switch-track" aria-hidden="true" />
        {t`Geef elke bevestigde brief een standaard bewaartermijn`}
      </Switch>
      <p className="switch-hint">{t`Brievie zet "Bewaren tot" op 31 december van het jaar van de brief, plus dit aantal jaren. Een datum die iemand zelf koos, of een langere datum, blijft staan. Een label kan een langere termijn hebben. Brieven van het type informatie of overig krijgen geen termijn, ook niet van een label.`}</p>
      {years !== null ? (
        <>
          <YearsField
            key={years}
            label={t`Jaren bewaren`}
            value={years}
            busy={busy}
            onSave={(next) => onChange({ retention_years: next })}
          />
          <p className="switch-hint">{t`Advies, geen wet. Laat dit controleren door je boekhouder.`}</p>
          <div>
            <button
              type="button"
              className="button secondary"
              disabled={busy}
              onClick={() => setAsking(true)}
            >
              {t`Ook toepassen op bestaande brieven (${letters})`}
            </button>
          </div>
          {queued ? (
            <p className="switch-hint">{t`Brievie past de bewaartermijn toe op de bestaande brieven. Dat kan even duren.`}</p>
          ) : null}
          <ConfirmDialog
            isOpen={asking}
            onOpenChange={setAsking}
            title={t`Ook toepassen op bestaande brieven`}
            confirmLabel={t`Toepassen`}
            tone="primary"
            onConfirm={apply}
          >
            <p>{t`Brievie verlengt "Bewaren tot" van alle bestaande brieven van deze werkruimte, ook de brieven die jij niet kunt zien, naar de standaard van de werkruimte of van hun label. Een datum wordt nooit korter.`}</p>
          </ConfirmDialog>
        </>
      ) : null}
    </section>
  );
}

/** "Blijft liggen" (spec S 6, decision B3): an organisation's admin switches it and sets the
 * calendar days. Sorters and admins see the letters above the Inbox. */
function LingeringSettings({
  settings,
  busy,
  onChange,
}: {
  settings: Settings;
  busy: boolean;
  onChange: (body: components["schemas"]["WorkspaceSettingsIn"]) => void;
}) {
  return (
    <section className="panel panel-pad" aria-labelledby="settings-lingering">
      <h2 id="settings-lingering">{t`Blijft liggen`}</h2>
      <Switch
        className="switch"
        isSelected={settings.lingering_enabled ?? false}
        isDisabled={busy}
        onChange={(on) => onChange({ lingering_enabled: on })}
      >
        <span className="switch-track" aria-hidden="true" />
        {t`Laat zien welke post blijft liggen`}
      </Switch>
      <p className="switch-hint">{t`Wie post verdeelt en de beheerders zien boven de Inbox welke brieven te lang in de Inbox staan, en welke brieven niemand op wiens naam ze staan vóór vandaag heeft geopend. Zo zien zij op welke dag iemand een brief opende, nooit het uur.`}</p>
      {settings.lingering_enabled ? (
        <>
          <DaysField
            label={t`Dagen in de Inbox`}
            value={settings.lingering_inbox_days ?? 2}
            most={30}
            busy={busy}
            onSave={(days) => onChange({ lingering_inbox_days: days })}
          />
          <DaysField
            label={t`Dagen niet geopend`}
            value={settings.lingering_unopened_days ?? 5}
            most={60}
            busy={busy}
            onSave={(days) => onChange({ lingering_unopened_days: days })}
          />
        </>
      ) : null}
    </section>
  );
}

/** The workspace's own settings: admins only (the server refuses everyone else too). */
function WorkspaceSettings({
  workspace,
}: {
  workspace: { id: string; name: string; kind?: string };
}) {
  const queryClient = useQueryClient();
  const settings = useQuery(workspaceSettingsQuery(workspace.id));
  const [saved, setSaved] = useState(false);
  const save = useMutation({
    mutationFn: async (body: components["schemas"]["WorkspaceSettingsIn"]) => {
      const { data, error } = await api.PUT("/api/v1/workspaces/{workspace_id}/settings", {
        params: { path: { workspace_id: workspace.id } },
        body,
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: (data) => {
      queryClient.setQueryData(workspaceSettingsQuery(workspace.id).queryKey, data);
      setSaved(true);
    },
    onError: () => setSaved(false),
  });

  return (
    <>
      <h2 className="settings-heading">{t`Werkruimte ${workspace.name}`}</h2>
      {settings.isPending ? <Loading /> : null}
      <ErrorAlert error={settings.error ?? save.error} />
      <section className="panel panel-pad" aria-labelledby="settings-visibility">
        <h2 id="settings-visibility">{t`Wie ziet wat`}</h2>
        <p className="muted">{t`Wie welke post ziet: iedereen alles, of ieder zijn eigen post en die van zijn afdelingen.`}</p>
        <div>
          <Link
            to="/w/$workspaceId/instellingen/wie-ziet-wat"
            params={{ workspaceId: workspace.id }}
            className="button secondary"
          >
            {t`Wie ziet wat`}
          </Link>
        </div>
      </section>
      <PrivacySettings workspaceId={workspace.id} />
      {settings.data ? (
        <section className="panel panel-pad" aria-labelledby="settings-members">
          <h2 id="settings-members">{t`Leden`}</h2>
          <Switch
            className="switch"
            isSelected={settings.data.allow_member_export}
            isDisabled={save.isPending}
            onChange={(on) => {
              setSaved(false);
              save.mutate({ allow_member_export: on });
            }}
          >
            <span className="switch-track" aria-hidden="true" />
            {t`Leden mogen hun eigen post exporteren`}
          </Switch>
          <p className="switch-hint">{t`Elk lid kan dan een ZIP-bestand met de eigen post downloaden.`}</p>
          <p role="status" aria-live="polite" className="status">
            {saved ? t`Opgeslagen` : ""}
          </p>
        </section>
      ) : null}
      {settings.data ? (
        <section className="panel panel-pad" aria-labelledby="settings-summary">
          <h2 id="settings-summary">{t`Samenvattingen`}</h2>
          <RadioGroup
            className="choice form-narrow"
            value={settings.data.summary_language ?? "nl"}
            isDisabled={save.isPending}
            onChange={(next) => {
              if (!isLocale(next)) return;
              setSaved(false);
              save.mutate({ summary_language: next });
            }}
          >
            <Label className="choice-label">{t`Taal van de samenvatting en de taken die AI maakt`}</Label>
            <div className="cards cards-stack">
              {LOCALES.map((locale) => (
                <Radio
                  key={locale}
                  value={locale}
                  className="card"
                  aria-label={LANGUAGE_NAMES[locale]}
                >
                  <span className="card-top" aria-hidden="true">
                    <strong lang={locale}>{LANGUAGE_NAMES[locale]}</strong>
                    <span className="radio-indicator" />
                  </span>
                </Radio>
              ))}
            </div>
          </RadioGroup>
          <p className="switch-hint">{t`Geldt voor brieven die AI vanaf nu leest. De brief zelf blijft zoals hij is.`}</p>
        </section>
      ) : null}
      {settings.data ? (
        <RetentionSettings
          workspaceId={workspace.id}
          kind={workspace.kind}
          settings={settings.data}
          busy={save.isPending}
          onChange={(body) => {
            setSaved(false);
            save.mutate(body);
          }}
        />
      ) : null}
      {settings.data && workspace.kind === "business" ? (
        <LingeringSettings
          settings={settings.data}
          busy={save.isPending}
          onChange={(body) => {
            setSaved(false);
            save.mutate(body);
          }}
        />
      ) : null}
      <section className="panel panel-pad" aria-labelledby="settings-log">
        <h2 id="settings-log">{t`Logboek`}</h2>
        <p className="muted">{t`Wie heeft wie uitgenodigd, welke rol veranderde en wat er verder is ingesteld.`}</p>
        <div>
          <Link
            to="/w/$workspaceId/instellingen/logboek"
            params={{ workspaceId: workspace.id }}
            className="button secondary"
          >
            {t`Logboek`}
          </Link>
        </div>
      </section>
    </>
  );
}

export const settingsRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "instellingen",
  component: SettingsPage,
});
