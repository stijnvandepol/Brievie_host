import { t } from "@lingui/core/macro";
import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { createRoute } from "@tanstack/react-router";
import { useId, useState } from "react";
import { Button, Dialog, Form, Heading, Modal, ModalOverlay } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { meQuery, personsQuery } from "../api/queries";
import type { components } from "../api/schema";
import { ConfirmAction } from "../components/confirm-dialog";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import { Badge, Loading } from "../components/ui";
import { dateFormat } from "../format";
import { workspaceRoute } from "./workspace";

type Grant = components["schemas"]["PostGrantOut"];

const ZONE = "Europe/Amsterdam";
// "12 januari": an end and an opening are shown as their day in the Netherlands (M10).
const dayText = dateFormat({ day: "numeric", month: "long", timeZone: ZONE });

/** The day of `moment` in the Netherlands, as a date field wants it ("2027-01-12"). */
function amsterdamDay(moment: string): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: ZONE }).format(new Date(moment));
}

// The wall clock in the Netherlands, to find the offset of a moment there.
const WALL_CLOCK = new Intl.DateTimeFormat("en-GB", {
  timeZone: ZONE,
  hourCycle: "h23",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
});

/** The last moment of `day` ("2027-01-12") in the Netherlands, as the server takes an end:
 * access ends after that whole day (review M10). */
function lastMomentOf(day: string): string {
  const [year = 0, month = 1, date = 1] = day.split("-").map(Number);
  const guess = Date.UTC(year, month - 1, date, 23, 59, 59);
  const parts = WALL_CLOCK.formatToParts(new Date(guess));
  function part(type: Intl.DateTimeFormatPartTypes): number {
    return Number(parts.find((p) => p.type === type)?.value ?? 0);
  }
  const wall = Date.UTC(
    part("year"),
    part("month") - 1,
    part("day"),
    part("hour"),
    part("minute"),
    part("second"),
  );
  return new Date(guess - (wall - guess)).toISOString();
}

async function refreshGrants(queryClient: QueryClient, workspaceId: string) {
  await Promise.all(
    ["post-grants", "post-access", "documents"].map((key) =>
      queryClient.invalidateQueries({ queryKey: ["workspaces", workspaceId, key] }),
    ),
  );
}

async function endGrant(workspaceId: string, grantId: string) {
  const { error } = await api.POST("/api/v1/workspaces/{workspace_id}/post-grants/{grant_id}/end", {
    params: { path: { workspace_id: workspaceId, grant_id: grantId } },
  });
  if (error !== undefined) throw new ApiFailure(error);
}

/** "Wie kan mijn post zien?": the server's sentences for the caller, read-only, for every
 * member (S 4.15), and the access to post the caller gave and got ("toegang tot je post"). */
function PostAccessPage() {
  usePageTitle(t`Wie kan mijn post zien?`);
  const { workspace } = postAccessRoute.useRouteContext();
  const access = useQuery({
    queryKey: ["workspaces", workspace.id, "post-access"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/workspaces/{workspace_id}/post-access", {
        params: { path: { workspace_id: workspace.id } },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
  });
  return (
    <Shell workspace={workspace}>
      <PageHeader
        title={t`Wie kan mijn post zien?`}
        description={t`Zo is het nu in ${workspace.name}. De instellingen verandert alleen een beheerder. Toegang tot je eigen post regel je hier zelf.`}
      />
      {access.isPending ? <Loading /> : null}
      <ErrorAlert error={access.error} />
      {access.data ? (
        <section className="panel panel-pad" aria-label={t`Wie kan mijn post zien?`}>
          <ul className="sentence-list">
            {access.data.sentences.map((sentence) => (
              <li key={sentence}>{sentence}</li>
            ))}
          </ul>
        </section>
      ) : null}
      <GrantBlocks workspaceId={workspace.id} />
    </Shell>
  );
}

/** The grants the caller gave (on their own person) and got. An admin's list holds every
 * grant: only the caller's own are shown here. */
function GrantBlocks({ workspaceId }: { workspaceId: string }) {
  const me = useQuery(meQuery);
  const grants = useQuery({
    queryKey: ["workspaces", workspaceId, "post-grants"],
    queryFn: async () => {
      const { data, error } = await api.GET("/api/v1/workspaces/{workspace_id}/post-grants", {
        params: { path: { workspace_id: workspaceId } },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
  });
  const persons = useQuery({
    ...personsQuery(workspaceId),
    enabled: (grants.data?.length ?? 0) > 0,
  });
  const userId = me.data?.id;
  if (grants.error) return <ErrorAlert error={grants.error} />;
  // Without the persons the grants given cannot be told apart: say so, never hide them.
  if (persons.error) return <ErrorAlert error={persons.error} />;
  if (!grants.data || !userId) return null;
  const mine = (persons.data ?? []).filter((p) => p.user_id === userId);
  const own = new Set(mine.map((p) => p.id));
  const given = grants.data.filter((g) => own.has(g.person_id) && g.grantee_id !== userId);
  const received = grants.data.filter((g) => g.grantee_id === userId);
  return (
    <>
      {given.length > 0 ? (
        <section className="panel panel-pad" aria-labelledby="grants-given">
          <h2 id="grants-given">{t`Toegang die jij gaf`}</h2>
          <ul className="sentence-list">
            {given.map((grant) => (
              <GivenGrant key={grant.id} workspaceId={workspaceId} grant={grant} />
            ))}
          </ul>
        </section>
      ) : null}
      {received.length > 0 ? (
        <section className="panel panel-pad" aria-labelledby="grants-received">
          <h2 id="grants-received">{t`Toegang die jij kreeg`}</h2>
          <ul className="sentence-list">
            {received.map((grant) => (
              <ReceivedGrant key={grant.id} workspaceId={workspaceId} grant={grant} />
            ))}
          </ul>
        </section>
      ) : null}
    </>
  );
}

function givenSentence(grant: Grant): string {
  const name = grant.grantee_name;
  if (grant.ends_at) {
    const until = dayText.format(new Date(grant.ends_at));
    return t`${name} kan je post bekijken tot ${until}.`;
  }
  return t`${name} kan je post bekijken.`;
}

function GivenGrant({ workspaceId, grant }: { workspaceId: string; grant: Grant }) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const name = grant.grantee_name;
  const opened = grant.last_opened_at ? dayText.format(new Date(grant.last_opened_at)) : "";
  return (
    <li>
      <span>{givenSentence(grant)}</span>
      {opened ? <span> {t`Laatst geopend: ${opened}.`}</span> : null}
      {grant.suspended ? <Badge intent="warning">{t`Gepauzeerd na herstel`}</Badge> : null}
      <span className="row-actions">
        <Button className="button-text" onPress={() => setEditing(true)}>
          {t`Wijzigen`}
        </Button>
        <ConfirmAction
          label={t`Stoppen`}
          icon="dismiss"
          title={t`Toegang van ${name} stoppen?`}
          confirmLabel={t`Stoppen`}
          onConfirm={async () => {
            await endGrant(workspaceId, grant.id);
            await refreshGrants(queryClient, workspaceId);
          }}
        >
          <p>{t`${name} ziet je post dan niet meer.`}</p>
        </ConfirmAction>
      </span>
      <ChangeEndDialog
        workspaceId={workspaceId}
        grant={grant}
        isOpen={editing}
        onOpenChange={setEditing}
      />
    </li>
  );
}

function ReceivedGrant({ workspaceId, grant }: { workspaceId: string; grant: Grant }) {
  const queryClient = useQueryClient();
  const person = grant.person_name;
  const until = grant.ends_at ? dayText.format(new Date(grant.ends_at)) : "";
  return (
    <li>
      <span>
        {until
          ? t`Je kunt de post van ${person} bekijken tot ${until}.`
          : t`Je kunt de post van ${person} bekijken.`}
      </span>
      {grant.suspended ? <Badge intent="warning">{t`Gepauzeerd na herstel`}</Badge> : null}
      <span className="row-actions">
        <ConfirmAction
          label={t`Ik stop met helpen`}
          icon="dismiss"
          title={t`Stoppen met helpen bij ${person}?`}
          confirmLabel={t`Ik stop met helpen`}
          onConfirm={async () => {
            await endGrant(workspaceId, grant.id);
            await refreshGrants(queryClient, workspaceId);
          }}
        >
          <p>{t`Je ziet de post van ${person} dan niet meer.`}</p>
        </ConfirmAction>
      </span>
    </li>
  );
}

/** "Wijzigen": another end, or none. A shorter end is saved at once; a later end or none
 * gives more, so the server asks for the preview first and the person confirms it. */
function ChangeEndDialog({
  workspaceId,
  grant,
  isOpen,
  onOpenChange,
}: {
  workspaceId: string;
  grant: Grant;
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const fieldId = useId();
  const name = grant.grantee_name;
  const [day, setDay] = useState(grant.ends_at ? amsterdamDay(grant.ends_at) : "");
  const [token, setToken] = useState<string | null>(null);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<Error | null>(null);

  const close = (open: boolean) => {
    setToken(null);
    setFailure(null);
    onOpenChange(open);
  };

  const save = async () => {
    const endsAt = day ? lastMomentOf(day) : null;
    setPending(true);
    setFailure(null);
    try {
      // An empty level keeps the level; the end is always sent (left out keeps it).
      const body = {
        level: "",
        ends_at: endsAt,
        confirmed: token !== null,
        preview_token: token ?? "",
      };
      const { error } = await api.PATCH(
        "/api/v1/workspaces/{workspace_id}/post-grants/{grant_id}",
        {
          params: { path: { workspace_id: workspaceId, grant_id: grant.id } },
          body,
        },
      );
      if (error === undefined) {
        await refreshGrants(queryClient, workspaceId);
        close(false);
        return;
      }
      const failed = new ApiFailure(error);
      if (failed.code !== "confirmation_required" || token) throw failed;
      const preview = await api.POST("/api/v1/workspaces/{workspace_id}/post-grants/preview", {
        params: { path: { workspace_id: workspaceId } },
        body: { grant_id: grant.id, level: "", ends_at: endsAt, includes_private: false },
      });
      if (preview.error !== undefined || !preview.data) throw new ApiFailure(preview.error);
      setToken(preview.data.preview_token);
    } catch (error) {
      // A refused confirmation (`preview_outdated`) starts over: the field opens again and
      // the next save asks for a fresh preview.
      setToken(null);
      setFailure(error instanceof Error ? error : new Error(String(error)));
    } finally {
      setPending(false);
    }
  };

  return (
    <ModalOverlay isOpen={isOpen} onOpenChange={close} isDismissable className="overlay">
      <Modal className="modal">
        <Dialog className="dialog">
          <Heading slot="title" className="dialog-title">
            {t`Toegang van ${name} wijzigen`}
          </Heading>
          <Form
            className="form"
            onSubmit={(event) => {
              event.preventDefault();
              void save();
            }}
          >
            <div className="field">
              <label htmlFor={fieldId}>{t`Tot en met`}</label>
              <input
                id={fieldId}
                type="date"
                value={day}
                disabled={token !== null}
                onChange={(event) => setDay(event.target.value)}
              />
              <p className="muted">{t`Laat leeg voor geen einddatum.`}</p>
            </div>
            {token ? <p>{t`${name} kan je post dan langer bekijken. Klopt dat?`}</p> : null}
            <ErrorAlert error={failure} />
            <div className="dialog-actions">
              <Button className="button secondary" onPress={() => close(false)}>
                {t`Annuleren`}
              </Button>
              <Button type="submit" className="button" isPending={pending}>
                {token ? t`Bevestigen` : t`Opslaan`}
              </Button>
            </div>
          </Form>
        </Dialog>
      </Modal>
    </ModalOverlay>
  );
}

export const postAccessRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "wie-ziet-mijn-post",
  component: PostAccessPage,
});
