import { plural, t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createRoute } from "@tanstack/react-router";
import { useId, useState } from "react";
import {
  Button,
  Dialog,
  Heading,
  Input,
  Label,
  Modal,
  ModalOverlay,
  Text,
  TextField,
} from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { integrationsQuery } from "../api/queries";
import type { components } from "../api/schema";
import { failureText } from "../components/delivery-failure";
import { OneTimeLink } from "../components/one-time-link";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import { Loading, MessageBar } from "../components/ui";
import { dateFormat } from "../format";
import { workspaceRoute } from "./workspace";

type Integration = components["schemas"]["IntegrationOut"];
type Preview = components["schemas"]["IntegrationPreviewOut"];

const when = dateFormat({ dateStyle: "medium", timeStyle: "short" });

function stateText(row: Integration): string {
  if (row.state === "paused") return t`Gestopt`;
  if (row.state === "broken") return t`Werkt niet`;
  if (!row.consent_in_force) return t`Geen toestemming`;
  return t`Werkt`;
}

function moment(value: string | null | undefined): string {
  return value ? when.format(new Date(value)) : "";
}

function Lines({ row }: { row: Integration }) {
  const waiting = row.waiting_count;
  const sent = moment(row.last_success_at);
  const failed = moment(row.last_failure_at);
  const tested = moment(row.last_test_at);
  return (
    <ul className="plain-list">
      {sent ? <li>{t`Laatst verstuurd: ${sent}`}</li> : null}
      {row.last_failure_code && failed ? (
        <li>
          {t`Laatste fout (${failed}):`} {failureText(row.last_failure_code)}
        </li>
      ) : null}
      {tested ? (
        <li>
          {row.last_test_code
            ? `${t`Test mislukt:`} ${failureText(row.last_test_code)}`
            : t`Test gelukt: ${tested}`}
        </li>
      ) : null}
      {waiting > 0 ? (
        <li>{plural(waiting, { one: "# brief wacht", other: "# brieven wachten" })}</li>
      ) : null}
    </ul>
  );
}

/** A native checkbox with its label, styled as `.check` like the rest of Brievie. */
function Tick({
  checked,
  onChange,
  children,
}: {
  checked: boolean;
  onChange: (checked: boolean) => void;
  children: string;
}) {
  const id = useId();
  return (
    <div className="check">
      <input
        id={id}
        type="checkbox"
        checked={checked}
        onChange={(event) => onChange(event.target.checked)}
      />
      <label htmlFor={id}>{children}</label>
    </div>
  );
}

/** The server's notice and the explicit yes for one address (export-integration S 5.3). */
function ConsentDialog({
  preview,
  isPending,
  error,
  onAgree,
  onClose,
}: {
  preview: Preview;
  isPending: boolean;
  error: unknown;
  onAgree: () => void;
  onClose: () => void;
}) {
  const [agreed, setAgreed] = useState(false);
  const host = preview.host;
  return (
    <Dialog role="alertdialog" className="dialog">
      <Heading slot="title" className="dialog-title">
        {t`Versturen naar ${host}?`}
      </Heading>
      <p className="consent-notice">{preview.notice}</p>
      <Tick checked={agreed} onChange={setAgreed}>
        {t`Ik ga akkoord`}
      </Tick>
      <ErrorAlert error={error} />
      <div className="dialog-actions">
        <Button className="button secondary" onPress={onClose}>
          {t`Annuleren`}
        </Button>
        <Button className="button" isDisabled={!agreed} isPending={isPending} onPress={onAgree}>
          {t`Opslaan`}
        </Button>
      </div>
    </Dialog>
  );
}

/** A webhook's secret, shown once: after this page it is never shown again. */
function SecretOnce({ secret, onDone }: { secret: string; onDone: () => void }) {
  return (
    <section className="panel panel-pad" aria-labelledby="integration-secret">
      <h2 id="integration-secret">{t`Geheim van de webhook`}</h2>
      <MessageBar intent="warning">{t`Je ziet dit geheim maar één keer. Zet het nu in je ontvanger.`}</MessageBar>
      <OneTimeLink
        link={secret}
        label={t`Geheim`}
        copyLabel={t`Kopieer`}
        failedText={t`Kopiëren lukt niet. Kopieer het geheim hierboven zelf.`}
      />
      <Button className="button secondary" onPress={onDone}>
        {t`Klaar`}
      </Button>
    </section>
  );
}

type Kind = "webhook" | "paperless";

/**
 * Add a webhook or a Paperless-ngx. Paperless takes its API key here: sent once, sealed by
 * the server and never shown again (export-integration spec S 7.2).
 */
function AddIntegration({
  workspaceId,
  kind,
  onSaved,
}: {
  workspaceId: string;
  kind: Kind;
  onSaved: (secret: string) => void;
}) {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [address, setAddress] = useState("");
  const [token, setToken] = useState("");
  const [plainHttp, setPlainHttp] = useState(false);
  const paperless = kind === "paperless";
  const [preview, setPreview] = useState<Preview | null>(null);
  const ask = useMutation({
    mutationFn: async () => {
      const { data, error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/integrations/preview",
        {
          params: { path: { workspace_id: workspaceId } },
          body: { kind, address: address.trim(), plain_http: plainHttp },
        },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: setPreview,
  });
  const create = useMutation({
    mutationFn: async (agreed: Preview) => {
      const { data, error } = await api.POST("/api/v1/workspaces/{workspace_id}/integrations", {
        params: { path: { workspace_id: workspaceId } },
        body: {
          kind,
          name: name.trim(),
          address: agreed.address,
          plain_http: plainHttp,
          ca_pem: "",
          consent_address: agreed.address,
          // Only Paperless takes a key; a webhook's secret is made by the server.
          token: paperless ? token.trim() : "",
        },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      // Handed on, not kept in the mutation's result (review of PR #129, N10).
      if (data.webhook_secret) onSaved(data.webhook_secret);
    },
    onSuccess: async () => {
      setPreview(null);
      setName("");
      setAddress("");
      setToken("");
      setPlainHttp(false);
      await queryClient.invalidateQueries({ queryKey: integrationsQuery(workspaceId).queryKey });
    },
  });
  return (
    <section className="panel panel-pad" aria-labelledby={`integration-add-${kind}`}>
      <h2 id={`integration-add-${kind}`}>
        {paperless ? t`Paperless toevoegen` : t`Webhook toevoegen`}
      </h2>
      <p className="muted">
        {paperless
          ? t`Paperless-ngx bewaart je brieven als archief. Een lid stuurt een brief met "Naar Paperless", of een regel doet dat. Het bestand, de afzender, de datum, het soort en de labels gaan mee.`
          : t`Een webhook krijgt een bericht als een regel dat zegt, bijvoorbeeld om een ticket te maken. In het bericht staan alleen nummers en een link naar de brief.`}
      </p>
      <TextField className="field form-narrow" value={name} onChange={setName} maxLength={100}>
        <Label>{t`Naam`}</Label>
        <Input />
      </TextField>
      <TextField className="field form-narrow" value={address} onChange={setAddress} type="url">
        <Label>{t`Adres`}</Label>
        <Input placeholder="https://" />
      </TextField>
      {paperless ? (
        <TextField
          className="field form-narrow"
          value={token}
          onChange={setToken}
          type="password"
          maxLength={500}
          autoComplete="off"
        >
          <Label>{t`API-sleutel van Paperless`}</Label>
          <Input />
          <Text slot="description">{t`In Paperless onder Mijn profiel. Brievie laat de sleutel nooit meer zien.`}</Text>
        </TextField>
      ) : null}
      <Tick checked={plainHttp} onChange={setPlainHttp}>
        {t`Zonder https, alleen in mijn eigen netwerk`}
      </Tick>
      <ErrorAlert error={ask.error} />
      <div className="form-actions">
        <Button
          className="button"
          isDisabled={
            name.trim() === "" || address.trim() === "" || (paperless && token.trim() === "")
          }
          isPending={ask.isPending}
          onPress={() => ask.mutate()}
        >
          {t`Verder`}
        </Button>
      </div>
      <ModalOverlay
        isOpen={preview !== null}
        onOpenChange={(open) => (open ? null : setPreview(null))}
        isDismissable
        className="overlay"
      >
        <Modal className="modal">
          {preview ? (
            <ConsentDialog
              preview={preview}
              isPending={create.isPending}
              error={create.error}
              onAgree={() => create.mutate(preview)}
              onClose={() => setPreview(null)}
            />
          ) : null}
        </Modal>
      </ModalOverlay>
    </section>
  );
}

function DeleteButton({ row, onConfirm }: { row: Integration; onConfirm: () => void }) {
  const [open, setOpen] = useState(false);
  const name = row.name;
  return (
    <>
      <Button
        className="button-text danger"
        aria-label={t`Verwijderen: ${name}`}
        onPress={() => setOpen(true)}
      >
        {t`Verwijderen`}
      </Button>
      <ModalOverlay isOpen={open} onOpenChange={setOpen} isDismissable className="overlay">
        <Modal className="modal">
          <Dialog role="alertdialog" className="dialog">
            <Heading slot="title" className="dialog-title">
              {t`Koppeling ${name} verwijderen?`}
            </Heading>
            <p>{t`Brievie stuurt niets meer naar dit adres, ook niet wat nog wacht. Regels die naar deze koppeling sturen, doen dat niet meer.`}</p>
            <div className="dialog-actions">
              <Button className="button secondary" onPress={() => setOpen(false)}>
                {t`Annuleren`}
              </Button>
              <Button
                className="button danger"
                onPress={() => {
                  onConfirm();
                  setOpen(false);
                }}
              >
                {t`Verwijderen`}
              </Button>
            </div>
          </Dialog>
        </Modal>
      </ModalOverlay>
    </>
  );
}

/** "Nieuw geheim", after a yes: the old secret stops at once (review of PR #129, N10). */
function RenewButton({
  row,
  isPending,
  onConfirm,
}: {
  row: Integration;
  isPending: boolean;
  onConfirm: () => void;
}) {
  const [open, setOpen] = useState(false);
  const name = row.name;
  return (
    <>
      <Button
        className="button secondary"
        aria-label={t`Nieuw geheim: ${name}`}
        isPending={isPending}
        onPress={() => setOpen(true)}
      >
        {t`Nieuw geheim`}
      </Button>
      <ModalOverlay isOpen={open} onOpenChange={setOpen} isDismissable className="overlay">
        <Modal className="modal">
          <Dialog role="alertdialog" className="dialog">
            <Heading slot="title" className="dialog-title">
              {t`Nieuw geheim voor ${name}?`}
            </Heading>
            <p>{t`Het oude geheim werkt meteen niet meer. Zet het nieuwe geheim daarna in je ontvanger.`}</p>
            <div className="dialog-actions">
              <Button className="button secondary" onPress={() => setOpen(false)}>
                {t`Annuleren`}
              </Button>
              <Button
                className="button"
                onPress={() => {
                  onConfirm();
                  setOpen(false);
                }}
              >
                {t`Nieuw geheim`}
              </Button>
            </div>
          </Dialog>
        </Modal>
      </ModalOverlay>
    </>
  );
}

function Row({
  workspaceId,
  row,
  onSecret,
}: {
  workspaceId: string;
  row: Integration;
  onSecret: (secret: string) => void;
}) {
  const queryClient = useQueryClient();
  const headingId = useId();
  const [tested, setTested] = useState(false);
  const refresh = () =>
    queryClient.invalidateQueries({ queryKey: integrationsQuery(workspaceId).queryKey });
  const path = { workspace_id: workspaceId, integration_id: row.id };
  const renew = useMutation({
    mutationFn: async () => {
      const { data, error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/integrations/{integration_id}/renew-secret",
        { params: { path } },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      onSecret(data.webhook_secret);
    },
    onSuccess: refresh,
  });
  // A paused integration (or one without consent) starts again only with the consent
  // given again for its address (review of PR #129, I1), as the first time.
  const [consent, setConsent] = useState<Preview | null>(null);
  const ask = useMutation({
    mutationFn: async () => {
      const { data, error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/integrations/preview",
        {
          params: { path: { workspace_id: workspaceId } },
          body: {
            kind: row.kind,
            address: row.address,
            plain_http: row.plain_http,
            integration_id: row.id,
          },
        },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: setConsent,
  });
  const agree = useMutation({
    mutationFn: async (agreed: Preview) => {
      const { data, error } = await api.PATCH(
        "/api/v1/workspaces/{workspace_id}/integrations/{integration_id}",
        { params: { path }, body: { consent_address: agreed.address } },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      if (data.webhook_secret) onSecret(data.webhook_secret);
    },
    onSuccess: async () => {
      setConsent(null);
      await refresh();
    },
  });
  const test = useMutation({
    mutationFn: async () => {
      const { error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/integrations/{integration_id}/test",
        { params: { path } },
      );
      if (error !== undefined) throw new ApiFailure(error);
    },
    onSuccess: () => setTested(true),
  });
  const remove = useMutation({
    mutationFn: async () => {
      const { error } = await api.DELETE(
        "/api/v1/workspaces/{workspace_id}/integrations/{integration_id}",
        { params: { path } },
      );
      if (error !== undefined) throw new ApiFailure(error);
    },
    onSuccess: refresh,
  });
  const name = row.name;
  const working = row.state === "active" && row.consent_in_force;
  const needsConsent = row.state === "paused" || !row.consent_in_force;
  return (
    <li className="panel panel-pad" aria-labelledby={headingId}>
      <h3 id={headingId}>{name}</h3>
      <p>
        {row.address} · {stateText(row)}
      </p>
      {row.state === "broken" && row.failure_code ? (
        <MessageBar intent="error">{failureText(row.failure_code)}</MessageBar>
      ) : null}
      {row.state === "paused" ? (
        <MessageBar intent="warning">{t`Deze koppeling is gestopt omdat wie hem maakte geen beheerder meer is. Geef opnieuw akkoord om hem weer te laten werken.`}</MessageBar>
      ) : null}
      <Lines row={row} />
      <ErrorAlert error={renew.error ?? test.error ?? remove.error ?? ask.error} />
      <div className="form-actions">
        {needsConsent ? (
          <Button
            className="button"
            aria-label={t`Opnieuw akkoord geven: ${name}`}
            isPending={ask.isPending}
            onPress={() => ask.mutate()}
          >
            {t`Opnieuw akkoord geven`}
          </Button>
        ) : null}
        <Button
          className="button secondary"
          aria-label={t`Test: ${name}`}
          isDisabled={!working}
          isPending={test.isPending}
          onPress={() => test.mutate()}
        >
          {t`Test`}
        </Button>
        {row.kind === "webhook" ? (
          <RenewButton row={row} isPending={renew.isPending} onConfirm={() => renew.mutate()} />
        ) : null}
        <DeleteButton row={row} onConfirm={() => remove.mutate()} />
      </div>
      <p role="status" aria-live="polite" className="status">
        {tested ? t`Brievie stuurt een test. Kijk zo meteen hier of hij lukte.` : ""}
      </p>
      <ModalOverlay
        isOpen={consent !== null}
        onOpenChange={(open) => (open ? null : setConsent(null))}
        isDismissable
        className="overlay"
      >
        <Modal className="modal">
          {consent ? (
            <ConsentDialog
              preview={consent}
              isPending={agree.isPending}
              error={agree.error}
              onAgree={() => agree.mutate(consent)}
              onClose={() => setConsent(null)}
            />
          ) : null}
        </Modal>
      </ModalOverlay>
    </li>
  );
}

/**
 * "Koppelingen" (export-integration spec S 7.3, S 12): where Brievie may send letters on a
 * rule's word. Administrators only, in a web session. A webhook's secret is shown once.
 */
function IntegrationsPage() {
  usePageTitle(t`Koppelingen`);
  const { workspace } = integrationsRoute.useRouteContext();
  const admin = workspace.role === "admin";
  const list = useQuery({ ...integrationsQuery(workspace.id), enabled: admin });
  const [secret, setSecret] = useState("");
  return (
    <Shell workspace={workspace}>
      <PageHeader
        title={t`Koppelingen`}
        description={t`Stuur brieven naar Paperless-ngx, of laat een regel ze doorgeven aan een ander systeem, zoals een ticketsysteem.`}
      />
      {!admin ? (
        <p className="muted">{t`Alleen de beheerder van deze werkruimte kan dit veranderen.`}</p>
      ) : list.isPending ? (
        <Loading />
      ) : (
        <>
          {secret ? <SecretOnce secret={secret} onDone={() => setSecret("")} /> : null}
          {(list.data ?? []).length > 0 ? (
            <ul className="plain-list" aria-label={t`Koppelingen`}>
              {(list.data ?? []).map((row) => (
                <Row key={row.id} workspaceId={workspace.id} row={row} onSecret={setSecret} />
              ))}
            </ul>
          ) : (
            <p className="muted">{t`Er zijn nog geen koppelingen.`}</p>
          )}
          <AddIntegration workspaceId={workspace.id} kind="paperless" onSaved={setSecret} />
          <AddIntegration workspaceId={workspace.id} kind="webhook" onSaved={setSecret} />
        </>
      )}
      <ErrorAlert error={list.error} />
    </Shell>
  );
}

export const integrationsRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "instellingen/koppelingen",
  component: IntegrationsPage,
});
