import { t } from "@lingui/core/macro";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createRoute } from "@tanstack/react-router";
import { useId, useState } from "react";
import { Button, Dialog, Form, Heading, Modal, ModalOverlay } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { meQuery, personsQuery } from "../api/queries";
import type { components } from "../api/schema";
import { ConfirmAction } from "../components/confirm-dialog";
import { GrantDialog, previewSentence, refreshGrants } from "../components/grant-dialog";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import { Badge, Loading } from "../components/ui";
import { amsterdamDay, dayText, lastMomentOf } from "../grant-days";
import { workspaceRoute } from "./workspace";

type Grant = components["schemas"]["PostGrantOut"];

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
      <GrantBlocks workspaceId={workspace.id} kind={workspace.kind} />
    </Shell>
  );
}

/** The grants the caller gave (on their own person) and got. An admin's list holds every
 * grant: only the caller's own are shown here. "Iemand toegang geven" is there for anyone
 * with a person of their own, also before they gave any. */
function GrantBlocks({ workspaceId, kind }: { workspaceId: string; kind: string }) {
  const [giving, setGiving] = useState(false);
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
  const persons = useQuery(personsQuery(workspaceId));
  const userId = me.data?.id;
  if (grants.error) return <ErrorAlert error={grants.error} />;
  // Without the persons the grants given cannot be told apart: say so, never hide them.
  if (persons.error) return <ErrorAlert error={persons.error} />;
  if (!grants.data || !userId) return null;
  const mine = (persons.data ?? []).filter((p) => p.user_id === userId);
  const own = new Set(mine.map((p) => p.id));
  const given = grants.data.filter((g) => own.has(g.person_id) && g.grantee_id !== userId);
  const received = grants.data.filter((g) => g.grantee_id === userId);
  const ownPerson = mine[0];
  return (
    <>
      {ownPerson || given.length > 0 ? (
        <section className="panel panel-pad" aria-labelledby="grants-given">
          <h2 id="grants-given">{t`Toegang die jij gaf`}</h2>
          {given.length > 0 ? (
            <ul className="sentence-list">
              {given.map((grant) => (
                <GivenGrant key={grant.id} workspaceId={workspaceId} grant={grant} />
              ))}
            </ul>
          ) : (
            <p className="muted">{t`Je hebt nog niemand toegang tot je post gegeven.`}</p>
          )}
          {ownPerson ? (
            <>
              <Button className="button secondary" onPress={() => setGiving(true)}>
                {t`Iemand toegang geven`}
              </Button>
              <GrantDialog
                workspaceId={workspaceId}
                kind={kind}
                personId={ownPerson.id}
                isOpen={giving}
                onOpenChange={setGiving}
              />
            </>
          ) : null}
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
  const [renewing, setRenewing] = useState(false);
  const name = grant.grantee_name;
  const opened = grant.last_opened_at ? dayText.format(new Date(grant.last_opened_at)) : "";
  return (
    <li>
      <span>{givenSentence(grant)}</span>
      {grant.preset === "substitute" ? <Badge>{t`Vervanger`}</Badge> : null}
      {opened ? <span> {t`Laatst geopend: ${opened}.`}</span> : null}
      {grant.suspended ? <Badge intent="warning">{t`Gepauzeerd na herstel`}</Badge> : null}
      <span className="row-actions">
        {/* After a restore the access is paused until the person confirms it again (B13). */}
        {grant.suspended ? (
          <Button className="button-text" onPress={() => setRenewing(true)}>
            {t`Opnieuw bevestigen`}
          </Button>
        ) : null}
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
      {grant.suspended ? (
        <ChangeEndDialog
          workspaceId={workspaceId}
          grant={grant}
          renew
          isOpen={renewing}
          onOpenChange={setRenewing}
        />
      ) : null}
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
 * gives more, so the server asks for the preview first and the person confirms it.
 * "Opnieuw bevestigen" (`renew`) brings back access paused after a restore. On a paused grant
 * both ways bring it back: always a gain, so both show the preview first, say it comes back
 * ("weer", never "langer") and ask whether the person had stopped it after the back-up (B13). */
function ChangeEndDialog({
  workspaceId,
  grant,
  renew = false,
  isOpen,
  onOpenChange,
}: {
  workspaceId: string;
  grant: Grant;
  renew?: boolean;
  isOpen: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const queryClient = useQueryClient();
  const fieldId = useId();
  const name = grant.grantee_name;
  const substitute = grant.preset === "substitute";
  const paused = renew || grant.suspended;
  const [day, setDay] = useState(grant.ends_at ? amsterdamDay(grant.ends_at) : "");
  const [token, setToken] = useState<string | null>(null);
  const [count, setCount] = useState(0);
  const [pending, setPending] = useState(false);
  const [failure, setFailure] = useState<Error | null>(null);

  const close = (open: boolean) => {
    setToken(null);
    setFailure(null);
    onOpenChange(open);
  };

  const askPreview = async (endsAt: string | null) => {
    const preview = await api.POST("/api/v1/workspaces/{workspace_id}/post-grants/preview", {
      params: { path: { workspace_id: workspaceId } },
      body: {
        grant_id: grant.id,
        level: "",
        ends_at: endsAt,
        includes_private: false,
        preset: "",
      },
    });
    if (preview.error !== undefined || !preview.data) throw new ApiFailure(preview.error);
    setToken(preview.data.preview_token);
    setCount(preview.data.letter_count);
  };

  const save = async () => {
    const endsAt = day ? lastMomentOf(day) : null;
    setPending(true);
    setFailure(null);
    try {
      if (paused && token === null) {
        await askPreview(endsAt);
        return;
      }
      // An empty level keeps the level; an empty day is "no end" (`no_end`: null keeps it).
      const body = {
        level: "",
        ends_at: endsAt,
        no_end: endsAt === null,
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
      await askPreview(endsAt);
    } catch (error) {
      // A refused confirmation (`preview_outdated`) starts over: the field opens again and
      // the next save asks for a fresh preview.
      setToken(null);
      setFailure(error instanceof Error ? error : new Error(String(error)));
    } finally {
      setPending(false);
    }
  };

  let submitLabel = paused ? t`Verder` : t`Opslaan`;
  if (token) submitLabel = t`Bevestigen`;

  return (
    <ModalOverlay isOpen={isOpen} onOpenChange={close} isDismissable className="overlay">
      <Modal className="modal">
        <Dialog className="dialog">
          <Heading slot="title" className="dialog-title">
            {renew ? t`Toegang van ${name} opnieuw bevestigen` : t`Toegang van ${name} wijzigen`}
          </Heading>
          {paused ? (
            <>
              <p>{t`Er is een back-up teruggezet. Daarom ziet ${name} je post nu niet.`}</p>
              <p>
                {t`Had je deze toegang gestopt nadat de back-up gemaakt was? Kies dan Annuleren en daarna Stoppen.`}
              </p>
            </>
          ) : null}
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
                required={substitute}
                disabled={token !== null}
                onChange={(event) => setDay(event.target.value)}
              />
              {/* A vervanger always stops (B5): no "no end" for it. */}
              {substitute ? null : <p className="muted">{t`Laat leeg voor geen einddatum.`}</p>}
            </div>
            {token ? (
              <>
                <p>{previewSentence(name, count)}</p>
                <p>
                  {paused
                    ? t`${name} kan je post dan weer bekijken. Klopt dat?`
                    : t`${name} kan je post dan langer bekijken. Klopt dat?`}
                </p>
              </>
            ) : null}
            <ErrorAlert error={failure} />
            <div className="dialog-actions">
              <Button className="button secondary" onPress={() => close(false)}>
                {t`Annuleren`}
              </Button>
              <Button type="submit" className="button" isPending={pending}>
                {submitLabel}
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
