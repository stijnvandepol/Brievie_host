import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { createRoute, Link } from "@tanstack/react-router";
import { useState } from "react";
import { meQuery, setupChecklistQuery, visibilityQuery } from "../api/queries";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import { CheckRow, Loading } from "../components/ui";
import { isAlone, requiredLines, type SetupChecklist, setAlone } from "../setup-checklist";
import { workspaceRoute } from "./workspace";

/** What to do next, in the words of S 4.2, after "Back-up instellen" (done on the server). */
function BackupStep() {
  return (
    <li>
      {t`Back-up instellen: typ op de server`}{" "}
      <code>docker compose exec brievie brievie-manage backup_init</code>
    </li>
  );
}

/** The recovery sheet: a server admin prints it from the web interface (no terminal). */
function RecoverySheetStep() {
  const { data: me } = useQuery(meQuery);
  if (!me?.is_server_admin) return null;
  return (
    <li>
      <Link to="/server/herstelblad">{t`Herstelblad downloaden en bewaren`}</Link>
    </li>
  );
}

function Status({ done }: { done: boolean }) {
  return <span className={done ? "muted" : undefined}>{done ? t`Klaar` : t`Nog te doen`}</span>;
}

function aiModeText(mode: string, paused: boolean): string {
  if (paused) return t`Op pauze`;
  if (mode === "external") return t`Aan, met een AI-dienst op internet`;
  if (mode === "local") return t`Aan, op het eigen netwerk`;
  return t`Uit`;
}

/**
 * What the server's state says is still to do (spec S 11), for a server admin: five
 * required lines, then the optional ones, which are a choice and never "nog te doen".
 */
function Checklist({
  checklist,
  workspaceId,
  isAdmin,
}: {
  checklist: SetupChecklist;
  workspaceId: string;
  isAdmin: boolean;
}) {
  const [alone, setAloneState] = useState(() => isAlone(workspaceId));
  const params = { workspaceId };
  const done = requiredLines(checklist, alone, isAdmin);
  const showScan = isAdmin && checklist.scan_folder_mounted;
  return (
    <>
      <section className="panel panel-pad" aria-labelledby="summary-checklist">
        <h2 id="summary-checklist">{t`Dit moet nog`}</h2>
        <ul className="sentence-list">
          <li>
            <Link to="/server/herstelblad">{t`Herstelblad bewaard`}</Link>{" "}
            <Status done={done.recoverySheet} />
          </li>
          <li>
            <Link to="/server/back-up">{t`Back-up gemaakt`}</Link> <Status done={done.backup} />
          </li>
          <li>
            <Link to="/koppel-app">{t`App gekoppeld`}</Link> <Status done={done.device} />
          </li>
          {isAdmin ? (
            <li>
              <Link to="/w/$workspaceId/mensen" params={params}>
                {t`Mensen toegevoegd`}
              </Link>{" "}
              <Status done={done.people} />
              {checklist.people === 0 ? (
                <CheckRow
                  checked={alone}
                  onChange={(checked) => {
                    setAlone(workspaceId, checked);
                    setAloneState(checked);
                  }}
                >
                  {t`Alleen ik`}
                </CheckRow>
              ) : null}
            </li>
          ) : null}
          <li>
            <Link to="/w/$workspaceId/inbox" params={params}>
              {t`Eerste brief binnen`}
            </Link>{" "}
            <Status done={done.firstLetter} />
          </li>
        </ul>
        {/* The checklist is a server admin's only: the one-day rule is theirs (B5). */}
        {done.recoverySheet && done.device ? null : (
          <p className="muted">
            {t`Herstelblad en app koppelen: als serverbeheerder kan dat meteen na de installatie, in dezelfde sessie. Anders pas een dag nadat je tweestapsverificatie hebt aangezet. Dat is een veiligheidsregel.`}
          </p>
        )}
      </section>
      {isAdmin ? (
        <section className="panel panel-pad" aria-labelledby="summary-optional">
          <h2 id="summary-optional">{t`Als je wilt`}</h2>
          <ul className="sentence-list">
            {showScan ? (
              <li>
                <Link to="/w/$workspaceId/instellingen/scanmap" params={params}>
                  {t`Scanmap`}
                </Link>{" "}
                <span className="muted">{checklist.scan_folder_on ? t`Aan` : t`Uit`}</span>
              </li>
            ) : null}
            <li>
              <Link to="/w/$workspaceId/ai" params={params}>
                {t`AI en privacy`}
              </Link>{" "}
              <span className="muted">{aiModeText(checklist.ai_mode, checklist.ai_paused)}</span>
            </li>
          </ul>
        </section>
      ) : null}
    </>
  );
}

/**
 * "Zo is Brievie nu ingesteld": right after the installation (and whenever an admin comes
 * back), the sentences of who sees what, then the next steps for Thuis or Organisatie.
 */
function SetupSummaryPage() {
  usePageTitle(t`Zo is Brievie nu ingesteld`);
  const { workspace } = setupSummaryRoute.useRouteContext();
  const { data: me } = useQuery(meQuery);
  const serverAdmin = me?.is_server_admin === true;
  const checklist = useQuery({ ...setupChecklistQuery, enabled: serverAdmin });
  const visibility = useQuery(visibilityQuery(workspace.id));
  const params = { workspaceId: workspace.id };
  const data = visibility.data;
  const sentences = data
    ? data.summary && data.summary.length > 0
      ? data.summary
      : data.sentences
    : [];
  const business = (data?.kind ?? workspace.kind) === "business";
  const isAdmin = workspace.role === "admin";
  return (
    <Shell workspace={workspace}>
      <PageHeader title={t`Zo is Brievie nu ingesteld`} />
      {visibility.isPending ? <Loading /> : null}
      <ErrorAlert error={visibility.error} />
      {data ? (
        <section className="panel panel-pad" aria-labelledby="summary-now">
          <h2 id="summary-now">{workspace.name}</h2>
          <ul className="sentence-list">
            {sentences.map((sentence) => (
              <li key={sentence}>{sentence}</li>
            ))}
          </ul>
        </section>
      ) : null}
      {serverAdmin ? <ErrorAlert error={checklist.error} /> : null}
      {serverAdmin && checklist.data ? (
        <Checklist checklist={checklist.data} workspaceId={workspace.id} isAdmin={isAdmin} />
      ) : null}
      {data && isAdmin ? (
        <nav className="panel panel-pad" aria-labelledby="summary-next">
          <h2 id="summary-next">{t`Wat nu?`}</h2>
          <ul className="sentence-list">
            {business ? (
              <>
                <li>
                  <Link to="/w/$workspaceId/afdelingen" params={params}>
                    {t`Afdelingen maken`}
                  </Link>
                </li>
                <li>
                  <Link to="/w/$workspaceId/mensen" params={params}>
                    {t`Mensen uitnodigen`}
                  </Link>
                </li>
                <li>
                  <Link to="/w/$workspaceId/instellingen/wie-ziet-wat" params={params}>
                    {t`Iemand post laten verdelen`}
                  </Link>
                </li>
                {serverAdmin ? null : <BackupStep />}
                {serverAdmin ? null : <RecoverySheetStep />}
              </>
            ) : (
              <>
                <li>
                  <Link to="/w/$workspaceId/mensen" params={params}>
                    {t`Iemand uitnodigen`}
                  </Link>
                </li>
                <li>
                  <Link to="/w/$workspaceId/mensen" params={params}>
                    {t`Mensen toevoegen`}
                  </Link>
                </li>
                {serverAdmin ? null : <BackupStep />}
                {serverAdmin ? null : <RecoverySheetStep />}
                <li>
                  <Link to="/w/$workspaceId/instellingen/wie-ziet-wat" params={params}>
                    {t`Wie ziet wat wijzigen`}
                  </Link>
                </li>
              </>
            )}
          </ul>
        </nav>
      ) : null}
    </Shell>
  );
}

export const setupSummaryRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "ingesteld",
  component: SetupSummaryPage,
});
