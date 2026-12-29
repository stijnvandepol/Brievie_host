import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createRoute, redirect } from "@tanstack/react-router";
import { Button } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { backupStatusQuery } from "../api/queries";
import { firstBackupSentence } from "../components/backup-warning";
import { Icon } from "../components/icons";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import { Loading, MessageBar } from "../components/ui";
import { dateFormat } from "../format";
import { requireUser } from "../guards";
import { rootRoute } from "./root";

const moment = dateFormat({ dateStyle: "medium", timeStyle: "short" });

/** A size the way a person reads it: "12,4 MB". */
function size(bytes: number): string {
  const units = ["B", "kB", "MB", "GB", "TB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1000 && unit < units.length - 1) {
    value /= 1000;
    unit += 1;
  }
  return `${value.toLocaleString(undefined, { maximumFractionDigits: 1 })} ${units[unit]}`;
}

function NotSetUp({ invalid }: { invalid: boolean }) {
  return (
    <section className="panel panel-pad" aria-labelledby="backup-howto">
      <h2 id="backup-howto">{t`Zo stel je een back-up in`}</h2>
      {invalid ? (
        <p>{t`De instellingen voor de back-up kloppen niet. Kies een map of een adres, niet allebei. Een adres begint met rest: of s3: en er staat geen gebruikersnaam of wachtwoord in.`}</p>
      ) : (
        <p>{t`Er is nog geen back-up ingesteld. Zonder back-up zijn je documenten weg als de schijf van deze server kapotgaat.`}</p>
      )}
      <p>{t`In het compose-bestand (of de stack in Portainer of Synology) staat bij volumes al een regel voor de back-upmap, met een # ervoor. Haal het # weg, zet links de map op een andere schijf en start Brievie opnieuw. Brievie maakt de lege map dan zelf klaar:`}</p>
      <pre className="code-block">
        {"    volumes:\n      - /volumeUSB1/usbshare/brievie:/backup"}
      </pre>
      <p className="muted">{t`Alleen een instelling zoals BRIEVIE_BACKUP_DIR toevoegen is niet genoeg: zonder die regel bij volumes komt er geen back-up. De map moet op een andere schijf staan dan de gegevens. Een lege map maakt Brievie zelf van gebruiker 10001; staat er al iets in, dan moet de map van gebruiker 10001 zijn. Wil je een back-up op afstand? Zet dan BRIEVIE_BACKUP_REPOSITORY in plaats van de map.`}</p>
    </section>
  );
}

function BackupPage() {
  usePageTitle(t`Back-up`);
  const queryClient = useQueryClient();
  const status = useQuery(backupStatusQuery);
  const start = useMutation({
    gcTime: 0,
    mutationFn: async () => {
      const { data, error } = await api.POST("/api/v1/server/backup-runs");
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: () => queryClient.invalidateQueries({ queryKey: backupStatusQuery.queryKey }),
  });
  const found = status.data;
  const configured =
    found !== undefined && (found.destination === "folder" || found.destination === "remote");
  return (
    <Shell backupPage>
      <PageHeader
        title={t`Back-up`}
        description={t`Hoe het staat met de back-up van deze server. Elke nacht maakt Brievie vanzelf een back-up zodra er een bestemming is ingesteld.`}
        commands={
          configured ? (
            <Button
              className="button"
              onPress={() => start.mutate()}
              isPending={start.isPending}
              isDisabled={found.running}
            >
              <Icon name="save" />
              {t`Nu back-uppen`}
            </Button>
          ) : null
        }
      />
      {status.isPending ? <Loading /> : null}
      <ErrorAlert error={status.error ?? start.error} />
      {found && !configured ? <NotSetUp invalid={found.destination === "invalid"} /> : null}
      {found && configured ? (
        <>
          <p role="status" aria-live="polite" className="status">
            {found.running ? t`Er loopt een back-up. Dit scherm ververst zichzelf.` : ""}
          </p>
          {found.late && found.first_backup_at ? (
            <MessageBar intent="info">{firstBackupSentence(found.first_backup_at)}</MessageBar>
          ) : null}
          {found.late && !found.first_backup_at ? (
            <MessageBar intent="warning" role="alert">
              {found.last_success_at
                ? t`De laatste gelukte back-up is meer dan anderhalve dag oud. Kijk hieronder wat er misging.`
                : t`Er is nog geen enkele back-up gelukt.`}
            </MessageBar>
          ) : null}
          {found.destination_ready === false ? (
            <MessageBar intent="warning" role="alert">
              {t`De back-upmap is niet klaar. Misschien is de back-upschijf niet aangesloten: sluit die aan en herstart Brievie (docker compose restart brievie, of in Container Manager het project stoppen en starten). Een nieuwe, lege schijf, of een map die Brievie nooit klaarzette: typ docker compose exec brievie brievie-manage backup_init --new-disk.`}
            </MessageBar>
          ) : null}
          {found.last_failure_reason ? (
            <MessageBar intent="error" role="alert">
              {found.last_failure_reason}
            </MessageBar>
          ) : null}
          <section className="panel panel-pad" aria-labelledby="backup-facts">
            <h2 id="backup-facts">{t`Laatste back-up`}</h2>
            <dl className="facts">
              <dt>{t`Bestemming`}</dt>
              <dd>{found.destination === "folder" ? t`Een map` : t`Een plek op afstand`}</dd>
              <dt>{t`Laatste gelukte back-up`}</dt>
              <dd>
                {found.last_success_at ? (
                  <time dateTime={found.last_success_at}>
                    {moment.format(new Date(found.last_success_at))}
                  </time>
                ) : (
                  t`nog geen`
                )}
              </dd>
              {typeof found.last_success_size_bytes === "number" ? (
                <>
                  <dt>{t`Grootte`}</dt>
                  <dd>{size(found.last_success_size_bytes)}</dd>
                </>
              ) : null}
              <dt>{t`Laatste controle`}</dt>
              <dd>
                {found.last_check_at ? (
                  <time dateTime={found.last_check_at}>
                    {moment.format(new Date(found.last_check_at))}
                  </time>
                ) : (
                  t`nog geen`
                )}
              </dd>
            </dl>
          </section>
        </>
      ) : null}
    </Shell>
  );
}

export const backupRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/server/back-up",
  beforeLoad: async ({ context }) => {
    const user = await requireUser(context.queryClient);
    // Only a server admin sees the server's back-up; the server refuses everyone else too.
    if (!user.is_server_admin) throw redirect({ to: "/" });
  },
  component: BackupPage,
});
