import { t } from "@lingui/core/macro";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { type ReactNode, useState } from "react";
import { Button, Dialog, Heading, Modal, ModalOverlay } from "react-aria-components";
import { readAiChoices, readAiPrivacy, readAiStatus, refreshAi } from "../api/ai";
import { ApiFailure, api } from "../api/client";
import { aiChoicesQuery, aiPrivacyQuery } from "../api/queries";
import type { components } from "../api/schema";
import { type AiChange, addedKinds, choiceAfter, type WholeChoice } from "./ai-choice";
import { AiSample } from "./ai-sample";
import { whereOf } from "./ai-status-line";
import { ChangedNote } from "./changed-note";
import { NoDeadAnnouncements } from "./dead-announcements";
import { NoticeText } from "./notice-text";
import { ErrorAlert } from "./page";
import { CheckRow, MessageBar } from "./ui";
import { useSaveQueue } from "./use-save-queue";

type Preview = components["schemas"]["AiSettingsPreviewOut"];

/** What the question shows beside the server's notice. */
export type Question = {
  preview: Preview;
  title: string;
  confirmLabel: string;
  /** Said first: the stand that starts to apply with this yes. */
  stand?: string;
  /** What goes along after the yes and does not now, in words. */
  added?: string[];
  /** `added` waits for one more thing: the agreement of the service itself. */
  later?: boolean;
  /** The choice the made-up letter is shown with. */
  sample?: WholeChoice;
  /** Whether letters go to an AI service on the internet now (else the sample says "would"). */
  live?: boolean;
};

/** The refusals that mean: this needs a yes to what `ask` shows. */
const NEEDS_YES = new Set(["ai_privacy_ack_required", "ai_consent_required"]);

/** Makes the change just before it is used, from what the server has then: at the start, at
 * the yes and after a refusal. A yes sends exactly the change that was asked about; when it
 * would be another one by then, that one is asked first. Null: what the administrator chose
 * has no meaning any more, so nothing is saved. */
type Make<Change> = () => Promise<Change | null>;

type Asked<Change> = {
  make: Make<Change>;
  change: Change;
  question: Question;
  start: Start;
  /** Something changed after the notice was read (or the form was checked). */
  changed: boolean;
};

/**
 * How a change starts. `save`: at once, the server says whether it wants a yes. `check`: the
 * notice first, then the save. `reread`: the notice first, and nothing to save when there is
 * nothing to agree to (any more), also after a yes that came too late.
 */
type Start = "save" | "check" | "reread";

/** How it ended; `asked`: with a question that is open now. */
type Outcome = "saved" | "nothing" | "asked" | "failed";

type Attempt<Change> = { make: Make<Change>; yes: Asked<Change> | null; start: Start };

/**
 * Saves a change, and asks for an agreement when the server wants one: `ask` gives the notice
 * of exactly this change, and the yes goes back with that notice's fingerprint, so it never
 * counts for anything else. When something changed meanwhile the server refuses the yes; then
 * the new notice is shown and asked again.
 *
 * `save` stores one change with `yes`, the preview that was agreed to (null: nothing was
 * asked). `onSaved` runs before the question closes, `onCancel` when it is closed without a
 * yes, `onNothing` when there turned out to be nothing to save. The caller renders `dialog`
 * and shows `error`.
 */
export function useAgreement<Change>({
  workspaceId,
  save,
  ask,
  onSaved,
  onCancel,
  onNothing,
}: {
  workspaceId: string;
  save: (change: Change, yes: Preview | null) => Promise<void>;
  ask: (change: Change) => Promise<Question>;
  onSaved?: (change: Change, agreed: boolean) => void | Promise<void>;
  onCancel?: () => void;
  onNothing?: () => void;
}) {
  const queryClient = useQueryClient();
  const [asked, setAsked] = useState<Asked<Change> | null>(null);
  // A new question is a new dialog: its box is not ticked and it is read out again.
  const [round, setRound] = useState(0);
  const run = useMutation({
    mutationFn: async ({
      make,
      yes,
      start,
    }: Attempt<Change>): Promise<Asked<Change> | "saved" | "nothing"> => {
      const nothing = async () => {
        await refreshAi(queryClient, workspaceId);
        onNothing?.();
        return "nothing" as const;
      };
      let change = await make();
      if (change === null) return nothing();
      let agreed = yes ? yes.question.preview : null;
      // A yes is for exactly the change that was asked about, and somebody else may have
      // changed what it was made from while the question was open.
      if (yes && JSON.stringify(change) !== JSON.stringify(yes.change)) {
        await refreshAi(queryClient, workspaceId);
        const question = await ask(change);
        if (question.preview.needs_consent) return { make, change, question, start, changed: true };
        if (start === "reread") return nothing();
        agreed = null;
      }
      if (yes === null && start !== "save") {
        const question = await ask(change);
        if (question.preview.needs_consent) {
          return { make, change, question, start, changed: false };
        }
        // Another administrator agreed or chose something else meanwhile: only show that.
        if (start === "reread") return nothing();
      }
      let refused: unknown;
      // Twice at most: a refusal whose notice asks nothing any more is saved without a yes.
      for (let attempt = 0; attempt < 2; attempt += 1) {
        try {
          await save(change, agreed);
          await refreshAi(queryClient, workspaceId);
          await onSaved?.(change, agreed !== null);
          return "saved";
        } catch (error) {
          if (!(error instanceof ApiFailure) || !NEEDS_YES.has(error.code ?? "")) throw error;
          refused = error;
          // Something is not as this page shows it; the question may be cancelled too.
          await refreshAi(queryClient, workspaceId);
          // Made again from what is stored by now, or it could undo somebody else's choice.
          change = await make();
          if (change === null) return nothing();
          const question = await ask(change);
          if (question.preview.needs_consent) {
            // A refused yes: what was agreed to is not what would be stored now.
            return { make, change, question, start, changed: agreed !== null };
          }
          if (start === "reread") return nothing();
          agreed = null;
        }
      }
      throw refused;
    },
    onSuccess: (next) => {
      const question = typeof next === "string" ? null : next;
      setAsked(question);
      if (question) setRound((count) => count + 1);
    },
    // A failed save may still have met a change by someone else.
    onError: () => refreshAi(queryClient, workspaceId),
  });

  function close() {
    if (run.isPending) return;
    setAsked(null);
    run.reset();
    onCancel?.();
    // The question may have stood open for long.
    void refreshAi(queryClient, workspaceId);
  }

  const dialog: ReactNode = (
    <ModalOverlay
      isOpen={asked !== null}
      onOpenChange={(open) => {
        if (!open) close();
      }}
      isKeyboardDismissDisabled={run.isPending}
      className="overlay"
    >
      <Modal className="modal modal-wide">
        {asked ? (
          <AgreementDialog
            key={round}
            workspaceId={workspaceId}
            question={asked.question}
            changed={asked.changed}
            isPending={run.isPending}
            error={run.error}
            onAgree={() => run.mutate({ make: asked.make, yes: asked, start: asked.start })}
            onClose={close}
          />
        ) : null}
      </Modal>
    </ModalOverlay>
  );

  return {
    /** `done` hears once how this start ended; what a yes led to is for `onSaved`. */
    start: (make: Make<Change>, start: Start, done?: (outcome: Outcome) => void) =>
      run.mutate(
        { make, yes: null, start },
        {
          onSettled: (next, error) => {
            if (error || next === undefined) done?.("failed");
            else done?.(typeof next === "string" ? next : "asked");
          },
        },
      ),
    isPending: run.isPending,
    isAsking: asked !== null,
    /** For beside the choice; while a question is open the error stands in it. */
    error: asked === null ? run.error : null,
    reset: run.reset,
    dialog,
  };
}

/** The question: what is added, the server's whole notice, a sample letter, and the yes. */
function AgreementDialog({
  workspaceId,
  question,
  changed,
  isPending,
  error,
  onAgree,
  onClose,
}: {
  workspaceId: string;
  question: Question;
  changed: boolean;
  isPending: boolean;
  error: unknown;
  onAgree: () => void;
  onClose: () => void;
}) {
  const [agreed, setAgreed] = useState(false);
  const { preview, title, confirmLabel, stand, added = [], later = false, sample, live } = question;
  return (
    <Dialog role="alertdialog" className="dialog">
      <NoDeadAnnouncements />
      <Heading slot="title" level={2} className="dialog-title">
        {title}
      </Heading>
      {changed ? (
        <ChangedNote>
          {t`Er is intussen iets veranderd. Lees de uitleg opnieuw voordat je akkoord geeft.`}
        </ChangedNote>
      ) : null}
      {stand ? <p>{stand}</p> : null}
      {added.length > 0 ? (
        <MessageBar intent="warning">
          <p>
            {later
              ? t`Dit gaat ook mee zodra er akkoord is voor de AI-dienst zelf:`
              : t`Na je akkoord gaat dit ook mee met een brief die de AI leest:`}
          </p>
          <ul>
            {added.map((kind) => (
              <li key={kind}>{kind}</li>
            ))}
          </ul>
          {sample?.preset === "full" ? (
            <p>{t`Volledig: alleen een BSN dat Brievie herkent, wordt een code.`}</p>
          ) : null}
        </MessageBar>
      ) : null}
      <NoticeText text={preview.notice} level={3} />
      {sample ? (
        <AiSample
          workspaceId={workspaceId}
          preset={sample.preset}
          categories={sample.categories}
          labelNames={sample.labels}
          persons={sample.persons}
          live={live}
        />
      ) : null}
      <CheckRow checked={agreed} onChange={setAgreed}>
        {t`Ik heb dit gelezen en ga akkoord, ook voor iedereen van wie post in deze werkruimte staat.`}
      </CheckRow>
      <ErrorAlert error={error} />
      <div className="dialog-actions">
        <Button className="button secondary" isDisabled={isPending} onPress={onClose}>
          {t`Annuleren`}
        </Button>
        <Button className="button" isDisabled={!agreed} isPending={isPending} onPress={onAgree}>
          {confirmLabel}
        </Button>
      </div>
    </Dialog>
  );
}

/**
 * Saves a change of what goes along (the stand, a kind of data, label names) or of what the AI
 * does, for the whole page: one change, one endpoint, one yes. `start(make, "save")` for a
 * choice; `start(stored, "reread")` for "Nieuwe uitleg lezen", which agrees to it again.
 */
export function useAgreedSave(
  workspaceId: string,
  handlers: {
    onSaved?: (change: AiChange, agreed: boolean) => void | Promise<void>;
    onCancel?: () => void;
    onNothing?: () => void;
  } = {},
) {
  const queryClient = useQueryClient();
  const path = { workspace_id: workspaceId };
  return useAgreement<AiChange>({
    workspaceId,
    ...handlers,
    save: async (change, yes) => {
      const agreement = {
        acknowledged: yes !== null,
        consent_fingerprint: yes?.fingerprint ?? "",
      };
      // The server's own answer first: when reading again fails, a good save still shows.
      if (change.privacy) {
        const { data, error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai/privacy", {
          params: { path },
          body: { ...change.privacy, ...agreement },
        });
        if (error !== undefined || !data) throw new ApiFailure(error);
        queryClient.setQueryData(aiPrivacyQuery(workspaceId).queryKey, data);
        return;
      }
      const { data, error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai/choices", {
        params: { path },
        body: { ...change.switches, ...agreement },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      queryClient.setQueryData(aiChoicesQuery(workspaceId).queryKey, data);
      const { labels } = change.switches;
      if (labels !== undefined) {
        // The same switch, as the privacy setting stores it.
        queryClient.setQueryData(aiPrivacyQuery(workspaceId).queryKey, (known) =>
          known ? { ...known, label_names: labels } : known,
        );
      }
    },
    ask: async (change) => {
      const { data, error } = await api.POST(
        "/api/v1/workspaces/{workspace_id}/ai/privacy/preview",
        { params: { path }, body: previewBody(change) },
      );
      if (error !== undefined || !data) throw new ApiFailure(error);
      // What is added is named against the server's state after the notice was made, never
      // against an older one: a change in between makes the server refuse the yes.
      const [status, privacy, choices] = await Promise.all([
        readAiStatus(queryClient, workspaceId),
        readAiPrivacy(queryClient, workspaceId),
        readAiChoices(queryClient, workspaceId),
      ]);
      const after = choiceAfter(privacy, choices, change);
      const again = privacy.notice_outdated && after.preset === privacy.preset;
      const toFull = after.preset === "full" && privacy.in_force !== "full" && !again;
      return {
        preview: data,
        title: toFull
          ? t`Volledig kiezen?`
          : again
            ? t`Nieuwe uitleg over wat er meegaat`
            : t`Meer laten meesturen?`,
        confirmLabel: toFull ? t`Volledig kiezen` : t`Akkoord`,
        added: addedKinds(privacy, choices, after),
        later: whereOf(status) === "asleep",
        sample: after,
        live: whereOf(status) === "external" && !status.paused,
      };
    },
  });
}

/** The body of `previewAiPrivacyChange` for exactly what `save` stores. */
function previewBody(change: AiChange): components["schemas"]["AiPrivacyChangePreviewIn"] {
  if (change.privacy) return change.privacy;
  const { labels, ...tasks } = change.switches;
  // Without a preset, `label_names` is the switch `labels`.
  return { preset: "", ...tasks, label_names: labels };
}

type SwitchPress<Name extends string> = {
  name: Name;
  on: boolean;
  /** Made when it is this press's turn, from what the server has then. */
  make: Make<AiChange>;
};

/**
 * Switches that each save at once and only themselves, one save at a time (`useSaveQueue`).
 * `isOn` is what a switch shows: as pressed while that waits, is saved or is asked about, else
 * `stored`. The caller renders `dialog`, `error` and `SaveState`.
 */
export function useSwitchSaves<Name extends string>(workspaceId: string) {
  const agreed = useAgreedSave(workspaceId);
  const [picked, setPicked] = useState<SwitchPress<Name> | null>(null);
  const queue = useSaveQueue<Name, SwitchPress<Name>>((press, done) => {
    agreed.reset();
    setPicked(press);
    agreed.start(press.make, "save", (outcome) => done(outcome === "saved"));
  });
  const isSaving = queue.isSaving || agreed.isPending;
  const busy = isSaving || agreed.isAsking;
  return {
    press: queue.press,
    isOn: (name: Name, stored: boolean) =>
      queue.waitingFor(name) ?? (busy && picked?.name === name ? picked.on : stored),
    isSaving,
    busy,
    dropped: queue.dropped,
    error: agreed.error,
    dialog: agreed.dialog,
  };
}
