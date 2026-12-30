import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Button } from "react-aria-components";
import { readAiAutopilot, refreshAi } from "../api/ai";
import { ApiFailure, api } from "../api/client";
import { aiAutopilotQuery, aiChoicesQuery, aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { formatList } from "../format";
import { stillText } from "./ai-now";
import { AiToggle } from "./ai-toggle";
import { ChangedNote } from "./changed-note";
import { ConfirmDialog } from "./confirm-dialog";
import { ErrorAlert } from "./page";
import { SaveState } from "./save-state";
import { useSaveQueue } from "./use-save-queue";

type Autopilot = components["schemas"]["AiAutopilotOut"];
type Choices = components["schemas"]["AiChoicesOut"];
type Status = components["schemas"]["AiStatusOut"];
type Which = "auto_organise" | "auto_confirm";

type Press = { name: Which; on: boolean };

function switchLabel(which: Which): string {
  return which === "auto_organise"
    ? t`Brieven zelf onder personen en labels zetten`
    : t`Brieven zelf bevestigen`;
}

/** What the AI does, as a word in a list. */
export function taskWord(task: string): string {
  switch (task) {
    case "summary":
      return t`samenvatting`;
    case "actions":
      return t`taken en termijnen`;
    case "payment":
      return t`betaalgegevens`;
    case "labels":
      return t`labels`;
    case "persons":
      return t`personen herkennen`;
    default:
      return task;
  }
}

/** The tasks that confirming needs and that are off, by either answer: one of the two may be
 * older, and confirming must not look possible then. */
export function confirmNeeds(autopilot: Autopilot, choices: Choices | undefined): string[] {
  const needs = autopilot.confirm_needs ?? [];
  const off = (["actions", "payment", "persons"] as const).filter(
    (task) => choices?.[task] === false,
  );
  return [...new Set([...needs, ...off])];
}

/** The server's notice as paragraphs: a blank line starts a new one, single breaks stay. */
function Notice({ text }: { text: string }) {
  return (
    <>
      {text
        .split(/\n\s*\n/)
        .filter((part) => part.trim() !== "")
        .map((part, index) => (
          // biome-ignore lint/suspicious/noArrayIndexKey: fixed text, two paragraphs may be equal
          <p key={index} className="consent-notice">
            {part.trim()}
          </p>
        ))}
    </>
  );
}

/**
 * The two switches. While the server forbids the autopilot only a switch still stored on is
 * shown, so it can be switched off; switching on is not offered then.
 */
function Switches({
  workspaceId,
  autopilot,
  needs,
}: {
  workspaceId: string;
  autopilot: Autopilot;
  needs: string[];
}) {
  const queryClient = useQueryClient();
  // The open question: for a switch to turn on, or "again" to agree to a newer notice with the
  // switches as they are. `notice` is what is read; `changed`: it is another one than at first.
  const [asking, setAsking] = useState<{
    what: Which | "again";
    notice: string;
    changed: boolean;
  } | null>(null);
  const [picked, setPicked] = useState<Press | null>(null);
  const again = useRef(false);
  // Counts questions that were closed: a yes that still reads the notice then must not save.
  const closed = useRef(0);
  const place = useRef<HTMLDivElement>(null);
  const save = useMutation({
    // Only the pressed switch goes along, so an older page never puts the other one back.
    // `press` null: the switches stay, only the agreement is new.
    mutationFn: async (change: { press: Press | null; acknowledged: boolean }) => {
      const { data, error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai/autopilot", {
        params: { path: { workspace_id: workspaceId } },
        body: {
          ...(change.press ? { [change.press.name]: change.press.on } : {}),
          acknowledged: change.acknowledged,
        },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      // First the server's own answer: when reading again fails, a good save still shows.
      queryClient.setQueryData(aiAutopilotQuery(workspaceId).queryKey, data);
    },
    // Also after an error: the switches shown may be old.
    onSettled: () => refreshAi(queryClient, workspaceId),
  });
  // The save under way: a yes waits for it, not for a press still queued behind it. That one can
  // be saved beside the yes; each sends only its own switch.
  const running = useRef<Promise<void>>(Promise.resolve());
  const queue = useSaveQueue<Which, Press>((press, done) => {
    setPicked(press);
    running.current = save.mutateAsync({ press, acknowledged: false }).then(
      () => done(true),
      () => done(false),
    );
  });

  useEffect(() => {
    if (asking !== null || !again.current) return;
    again.current = false;
    // The button that had the focus is gone with its notice.
    window.setTimeout(() => place.current?.focus(), 0);
  }, [asking]);

  /** Clears an old error, never a save that is under way. */
  function forget() {
    if (!save.isPending) save.reset();
  }

  function ask(what: Which | "again") {
    forget();
    setAsking({ what, notice: autopilot.notice, changed: false });
  }

  function change(which: Which, on: boolean) {
    // Switching on needs the notice and a yes; switching off saves at once.
    if (!on) queue.press({ name: which, on });
    else if (autopilot.allowed) ask(which);
  }

  /** The yes. It counts only for the notice the server has now. */
  async function agree() {
    if (asking === null) return;
    const round = closed.current;
    await running.current;
    const now = await readAiAutopilot(queryClient, workspaceId);
    if (closed.current !== round) return;
    if (now.notice !== asking.notice) {
      setAsking({ ...asking, notice: now.notice, changed: true });
      return;
    }
    if (asking.what !== "again") {
      const press = { name: asking.what, on: true };
      setPicked(press);
      await save.mutateAsync({ press, acknowledged: true });
    } else {
      // Else somebody else agreed, or switched everything off: there is nothing to agree to.
      if (now.notice_outdated) await save.mutateAsync({ press: null, acknowledged: true });
      again.current = true;
    }
    setAsking(null);
  }

  const shown = (on: boolean) => autopilot.allowed || on;
  // While it is asked or saved a switch shows what was picked; else what is stored.
  const isOn = (which: Which) => {
    if (asking?.what === which) return true;
    const busy = queue.isSaving || save.isPending;
    return (
      queue.waitingFor(which) ?? (busy && picked?.name === which ? picked.on : autopilot[which])
    );
  };
  const words = formatList(needs.map(taskWord));
  const confirmHint = t`Brievie bevestigt een brief zelf als alles duidelijk te lezen is en er een taak met een datum in staat. Anders blijft hij staan om te controleren.`;
  const outdated = autopilot.allowed && (autopilot.notice_outdated ?? false);
  return (
    <div ref={place} tabIndex={-1} className="ai-toggles">
      {outdated ? (
        <div className="notice-outdated">
          <p>{t`De uitleg over automatisch verwerken is veranderd. Lees hem en geef opnieuw akkoord. Tot dan zet Brievie geen label van een regel zelf op.`}</p>
          <Button className="button" isPending={save.isPending} onPress={() => ask("again")}>
            {t`Nieuwe uitleg lezen`}
          </Button>
        </div>
      ) : null}
      {shown(autopilot.auto_organise) ? (
        <AiToggle
          label={switchLabel("auto_organise")}
          hint={t`Brievie zet een brief zelf bij de juiste persoon en het juiste label als de AI of de naam duidelijk is. Een label dat een regel voorstelt, zet Brievie er ook op als de regel het woord in de afzender of bovenaan de brief vond, of als de AI zeker is van hetzelfde label. Staat het woord alleen verderop in de brief en is de AI niet zeker? Dan blijft het een voorstel. Een regel die op 'Automatisch toepassen' staat, doet dat altijd.`}
          isSelected={isOn("auto_organise")}
          onChange={(on) => change("auto_organise", on)}
        />
      ) : null}
      {shown(autopilot.auto_confirm) ? (
        <AiToggle
          label={switchLabel("auto_confirm")}
          hint={
            needs.length > 0
              ? `${t`Dit kan pas als dit ook aan staat: ${words}.`} ${confirmHint}`
              : confirmHint
          }
          isSelected={needs.length === 0 && isOn("auto_confirm")}
          isDisabled={needs.length > 0}
          onChange={(on) => change("auto_confirm", on)}
        />
      ) : null}
      <SaveState
        isSaving={queue.isSaving || save.isPending}
        dropped={queue.dropped.map(switchLabel)}
      />
      <ErrorAlert error={asking === null ? save.error : null} />
      <ConfirmDialog
        isOpen={asking !== null}
        onOpenChange={(open) => {
          if (!open) {
            closed.current += 1;
            setAsking(null);
            // A refusal belongs to the question; cancelled, it is not shown again.
            forget();
          }
        }}
        title={
          asking?.what === "again"
            ? t`Nieuwe uitleg over automatisch verwerken`
            : t`Automatisch verwerken aanzetten?`
        }
        confirmLabel={asking?.what === "again" ? t`Akkoord` : t`Aanzetten`}
        tone="primary"
        closeOnSuccess={false}
        onConfirm={agree}
      >
        {asking?.changed ? (
          <ChangedNote key={asking.notice}>
            {t`Er is intussen iets veranderd. Lees de uitleg opnieuw voordat je akkoord geeft.`}
          </ChangedNote>
        ) : null}
        <Notice text={asking?.notice ?? autopilot.notice} />
      </ConfirmDialog>
    </div>
  );
}

/**
 * A line for a member: what Brievie does with letters on its own, switch by switch. A switch
 * that is on does nothing while no letter goes to an AI.
 */
function MemberLine({
  autopilot,
  needs,
  status,
}: {
  autopilot: Autopilot;
  needs: string[];
  status: Status;
}) {
  const organise = autopilot.allowed && autopilot.auto_organise;
  const confirm = autopilot.allowed && autopilot.auto_confirm && needs.length === 0;
  const lines = [
    organise ? t`Brievie zet brieven zelf onder personen en labels.` : null,
    confirm ? t`Brievie bevestigt brieven zelf.` : null,
  ].filter((line): line is string => line !== null);
  if (lines.length === 0) {
    return <p className="muted">{t`Brieven worden niet automatisch verwerkt.`}</p>;
  }
  if (status.paused) {
    return (
      <p className="muted">{t`De AI staat op pauze. Daarom verwerkt Brievie nu geen brieven automatisch.`}</p>
    );
  }
  if (stillText(status)) {
    return (
      <p className="muted">{t`Er gaat nu niets naar de AI. Daarom verwerkt Brievie nu geen brieven automatisch.`}</p>
    );
  }
  return <p className="muted">{lines.join(" ")}</p>;
}

/**
 * "Automatisch verwerken" in the block "Wat doet de AI?". An administrator sees the two
 * switches while AI is on and the server allows them (while it forbids them, only a switch still
 * on, to switch it off); a member sees one line and nothing to switch. During a pause the
 * switches keep their place but do nothing, which both are told (`getAiAutopilot` does not know
 * the pause).
 */
export function AutopilotPanel({ workspaceId, admin }: { workspaceId: string; admin: boolean }) {
  const status = useQuery(aiStatusQuery(workspaceId));
  const choices = useQuery(aiChoicesQuery(workspaceId));
  const autopilot = useQuery(aiAutopilotQuery(workspaceId));
  const data = autopilot.data;
  if (!data) return <ErrorAlert error={autopilot.error} />;
  const needs = confirmNeeds(data, choices.data);
  // Without the status nobody can say whether a switch that is on does anything.
  if (!status.data || (admin && status.data.mode === "off")) return null;
  return (
    <section className="ai-part" aria-labelledby="autopilot-heading">
      <h3 id="autopilot-heading">{t`Automatisch verwerken`}</h3>
      <ErrorAlert error={autopilot.error} />
      {admin ? (
        <>
          {data.allowed ? null : (
            <p className="muted">{t`De beheerder van de server heeft automatisch verwerken uitgezet. Hier kun je het niet aanzetten.`}</p>
          )}
          {status.data.paused && (data.auto_organise || data.auto_confirm) ? (
            <p className="muted">{t`De AI staat op pauze. Zolang dat zo is, doen deze schakelaars niets.`}</p>
          ) : null}
          {data.allowed || data.auto_organise || data.auto_confirm ? (
            <Switches workspaceId={workspaceId} autopilot={data} needs={needs} />
          ) : null}
        </>
      ) : (
        <MemberLine autopilot={data} needs={needs} status={status.data} />
      )}
    </section>
  );
}
