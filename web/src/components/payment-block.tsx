import { t } from "@lingui/core/macro";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Button } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import type { components } from "../api/schema";
import { amountText } from "../task-time";
import { formatLetterDate } from "./document-table";
import { Icon } from "./icons";
import { ErrorAlert } from "./page";
import { MessageBar } from "./ui";

type Document = components["schemas"]["DocumentOut"];
type Task = components["schemas"]["TaskOut"];
type PaymentIn = components["schemas"]["PaymentIn"];

/** An IBAN in groups of four, as a bank prints it. */
export function groupIban(iban: string): string {
  const compact = iban.replace(/\s/g, "").toUpperCase();
  return compact.match(/.{1,4}/g)?.join(" ") ?? "";
}

function hasDetails(task: Task): boolean {
  return Boolean(task.payee_name || task.iban || task.payment_reference);
}

/** A 16-digit betalingskenmerk, or else the words to put in the description. */
function referenceLabel(reference: string): string {
  return /^[0-9]{16}$/.test(reference) ? t`Betalingskenmerk` : t`Omschrijving`;
}

/** What the IBAN check against the sender's earlier letters says (spec S 8.3). It is no
 * fraud check, and the words do not pretend so. */
function IbanCheck({ check }: { check: string }) {
  if (check === "seen") {
    return (
      <p className="muted small">
        {t`Hetzelfde rekeningnummer als bij eerdere brieven van deze afzender.`}
      </p>
    );
  }
  if (check === "first") {
    return (
      <p className="muted small">
        {t`Eerste keer dat we dit rekeningnummer zien bij deze afzender.`}
      </p>
    );
  }
  if (check === "differs") {
    return (
      <MessageBar intent="warning">
        {t`Let op: dit rekeningnummer is anders dan bij eerdere brieven van deze afzender. Klopt het? Bel de afzender via een nummer dat je zelf opzoekt, niet het nummer in deze brief.`}
      </MessageBar>
    );
  }
  return null;
}

type Row = { label: string; shown: string; copied: string };

/**
 * The rows to pay by hand (spec S 8.4), each with its own copy button: they work with every
 * bank. Copying is the member's own action and is confirmed in a polite live region.
 */
function CopyRows({ rows }: { rows: Row[] }) {
  const [status, setStatus] = useState("");

  async function copy(row: Row) {
    try {
      await navigator.clipboard.writeText(row.copied);
      setStatus(t`Gekopieerd`);
    } catch {
      // No Clipboard API, or the browser said no: the value is on screen to copy by hand.
      setStatus(t`Kopiëren lukt niet. Neem het over van het scherm.`);
    }
  }

  return (
    <>
      <dl className="detail-list payment-rows">
        {rows.map((row) => {
          const { label } = row;
          return (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                <span className="payment-value">{row.shown}</span>
                <Button
                  className="button secondary small"
                  aria-label={t`Kopieer ${label}`}
                  onPress={() => copy(row)}
                >
                  <Icon name="copy" />
                  {t`Kopieer`}
                </Button>
              </dd>
            </div>
          );
        })}
      </dl>
      <p role="status" aria-live="polite" className="status">
        {status}
      </p>
    </>
  );
}

function rowsOf(task: Task): Row[] {
  const rows: Row[] = [];
  if (task.payee_name) {
    rows.push({ label: t`Naar`, shown: task.payee_name, copied: task.payee_name });
  }
  if (task.iban) {
    rows.push({
      label: t`IBAN`,
      shown: groupIban(task.iban),
      copied: task.iban.replace(/\s/g, ""),
    });
  }
  const amount = amountText(task.amount);
  if (amount) {
    rows.push({ label: t`Bedrag`, shown: amount, copied: task.amount.replace(".", ",") });
  }
  if (task.payment_reference) {
    rows.push({
      label: referenceLabel(task.payment_reference),
      shown: task.payment_reference,
      copied: task.payment_reference,
    });
  }
  if (task.deadline) {
    const until = formatLetterDate(task.deadline);
    rows.push({ label: t`Uiterlijk`, shown: until, copied: until });
  }
  return rows;
}

/** "Klopt": a person confirms the AI's payment details (`confirmTaskPayment`). */
function useConfirmPayment(workspaceId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async ({ taskId, body }: { taskId: string; body: PaymentIn }) => {
      const { data, error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/tasks/{task_id}/payment",
        { params: { path: { workspace_id: workspaceId, task_id: taskId } }, body },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSettled: () =>
      queryClient.invalidateQueries({ queryKey: ["workspaces", workspaceId, "documents"] }),
  });
}

function proposed(document: Document, field: string): string {
  return document.proposals.find((proposal) => proposal.field === field)?.value ?? "";
}

/** The payment details the AI read, as `confirmTaskPayment` takes them; null when none. */
function proposedDetails(document: Document): PaymentIn | null {
  const body = {
    payee_name: proposed(document, "invoice_payee"),
    iban: proposed(document, "invoice_iban"),
    payment_reference: proposed(document, "invoice_payment_reference"),
  };
  return body.payee_name || body.iban || body.payment_reference ? body : null;
}

/**
 * The AI's payment details on a letter it confirmed itself, as a proposal ("Controleer de
 * betaalgegevens", spec S 8.2): no copy buttons until a person says "Klopt".
 */
function CheckDetails({
  workspaceId,
  body,
  task,
  canEdit,
}: {
  workspaceId: string;
  body: PaymentIn;
  task: Task;
  canEdit: boolean;
}) {
  const confirm = useConfirmPayment(workspaceId);
  return (
    <>
      <p>{t`Controleer de betaalgegevens. De AI las ze uit de brief.`}</p>
      <dl className="detail-list payment-rows">
        {body.payee_name ? (
          <div>
            <dt>{t`Naar`}</dt>
            <dd>{body.payee_name}</dd>
          </div>
        ) : null}
        {body.iban ? (
          <div>
            <dt>{t`IBAN`}</dt>
            <dd>{groupIban(body.iban)}</dd>
          </div>
        ) : null}
        {body.payment_reference ? (
          <div>
            <dt>{referenceLabel(body.payment_reference)}</dt>
            <dd>{body.payment_reference}</dd>
          </div>
        ) : null}
      </dl>
      {canEdit ? (
        <Button
          className="button secondary"
          isDisabled={confirm.isPending}
          onPress={() => confirm.mutate({ taskId: task.id, body })}
        >
          <Icon name="checkmark" />
          {t`Klopt`}
        </Button>
      ) : null}
      <ErrorAlert error={confirm.error} />
    </>
  );
}

/**
 * The block "Betalen" on the card (spec S 8.3, S 8.4): the rows to copy for each open `pay`
 * task with confirmed details, the IBAN check, and the letter's own warnings. A letter whose
 * amount is collected says only that. No QR code yet.
 */
export function PaymentBlock({
  workspaceId,
  document,
  canEdit,
}: {
  workspaceId: string;
  document: Document;
  canEdit: boolean;
}) {
  const open = document.tasks.filter((task) => task.type === "pay" && task.status !== "done");
  if (document.payment_notice === "direct_debit") {
    return (
      <section className="action-card-block" aria-label={t`Betalen`}>
        <p>{t`Dit bedrag wordt automatisch afgeschreven.`}</p>
      </section>
    );
  }
  const confirmed = open.filter(hasDetails);
  // Only a letter the AI confirmed has details a person has not checked yet.
  const unchecked = document.confirmed_by_ai ? open.find((task) => !hasDetails(task)) : undefined;
  const details = unchecked ? proposedDetails(document) : null;
  if (confirmed.length === 0 && details === null) return null;
  const several = document.payment_notice === "several_ibans";
  return (
    <section className="action-card-block" aria-labelledby="payment-heading">
      <h3 id="payment-heading">{t`Betalen`}</h3>
      {several ? (
        <MessageBar intent="warning">
          {t`Deze brief noemt meer rekeningnummers. Kijk goed welk je gebruikt.`}
        </MessageBar>
      ) : null}
      {confirmed.map((task) => (
        <div key={task.id} className="payment-task">
          {confirmed.length > 1 ? <p>{task.description}</p> : null}
          <CopyRows rows={rowsOf(task)} />
          {task.iban ? <IbanCheck check={task.iban_check} /> : null}
        </div>
      ))}
      {unchecked && details ? (
        <CheckDetails workspaceId={workspaceId} body={details} task={unchecked} canEdit={canEdit} />
      ) : null}
    </section>
  );
}
