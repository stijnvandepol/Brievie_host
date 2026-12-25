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
import { ConfirmDialog } from "./confirm-dialog";
import { ErrorAlert } from "./page";

type Autopilot = components["schemas"]["AiAutopilotOut"];
type Choices = components["schemas"]["AiChoicesOut"];
type Status = components["schemas"]["AiStatusOut"];
type Which = "auto_organise" | "auto_confirm";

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
  // A switch to turn on, or "again": agree to a newer notice with the switches as they are.
  const [asking, setAsking] = useState<Which | "again" | null>(null);
  const again = useRef(false);
  const place = useRef<HTMLDivElement>(null);
  const save = useMutation({
    // `which` null: the switches stay, only the agreement is new.
    mutationFn: async (change: { which: Which | null; on: boolean; acknowledged: boolean }) => {
      // Both switches go along, so the other one is as the server has it now: an older page
      // must never switch confirming on again.
      const now = await readAiAutopilot(queryClient, workspaceId);
      // Somebody else agreed, or switched everything off: there is nothing to agree to.
      if (change.which === null && !now.notice_outdated) return;
      const { error } = await api.PUT("/api/v1/workspaces/{workspace_id}/ai/autopilot", {
        params: { path: { workspace_id: workspaceId } },
        body: {
          auto_organise: change.which === "auto_organise" ? change.on : now.auto_organise,
          auto_confirm: change.which === "auto_confirm" ? change.on : now.auto_confirm,
          acknowledged: change.acknowledged,
        },
      });
      if (error !== undefined) throw new ApiFailure(error);
    },
    // Also after an error: the switches shown may be old.
    onSettled: () => refreshAi(queryClient, workspaceId),
  });

  useEffect(() => {
    if (asking !== null || !again.current) return;
    again.current = false;
    // The button that had the focus is gone with its notice.
    window.setTimeout(() => place.current?.focus(), 0);
  }, [asking]);

  function change(which: Which, on: boolean) {
    // Switching on needs the notice and a yes; switching off saves at once.
    if (save.isPending || (on && !autopilot.allowed)) return;
    save.reset();
    if (on) setAsking(which);
    else save.mutate({ which, on, acknowledged: false });
  }

  const shown = (on: boolean) => autopilot.allowed || on;
  // While it is asked or saved a switch shows what was picked; else what is stored.
  const isOn = (which: Which) => {
    if (asking === which) return true;
    if (save.isPending && save.variables.which === which) return save.variables.on;
    return autopilot[which];
  };
  const words = formatList(needs.map(taskWord));
  const confirmHint = t`Brievie bevestigt een brief zelf als alles in de brief duidelijk te lezen is. Anders blijft hij staan om te controleren.`;
  const outdated = autopilot.allowed && (autopilot.notice_outdated ?? false);
  return (
    <div ref={place} tabIndex={-1} className="ai-toggles">
      {outdated ? (
        <div className="notice-outdated">
          <p>{t`De uitleg over automatisch verwerken is veranderd. Lees hem en geef opnieuw akkoord. Tot dan zet Brievie geen label van een regel zelf op.`}</p>
          <Button className="button" isPending={save.isPending} onPress={() => setAsking("again")}>
            {t`Nieuwe uitleg lezen`}
          </Button>
        </div>
      ) : null}
      {shown(autopilot.auto_organise) ? (
        <AiToggle
          label={t`Brieven zelf onder personen en labels zetten`}
          hint={t`Brievie zet een brief zelf bij de juiste persoon en het juiste label als de AI of de naam duidelijk is. Een label dat een regel voorstelt, zet Brievie er ook op als de regel het woord in de afzender of bovenaan de brief vond, of als de AI zeker is van hetzelfde label. Staat het woord alleen verderop in de brief en is de AI niet zeker? Dan blijft het een voorstel. Een regel die op 'Automatisch toepassen' staat, doet dat altijd.`}
          isSelected={isOn("auto_organise")}
          onChange={(on) => change("auto_organise", on)}
        />
      ) : null}
      {shown(autopilot.auto_confirm) ? (
        <AiToggle
          label={t`Brieven zelf bevestigen`}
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
      <ErrorAlert error={asking === null ? save.error : null} />
      <ConfirmDialog
        isOpen={asking !== null}
        onOpenChange={(open) => {
          if (!open) {
            setAsking(null);
            // A refusal belongs to the question; cancelled, it is not shown again.
            save.reset();
          }
        }}
        title={
          asking === "again"
            ? t`Nieuwe uitleg over automatisch verwerken`
            : t`Automatisch verwerken aanzetten?`
        }
        confirmLabel={asking === "again" ? t`Akkoord` : t`Aanzetten`}
        tone="primary"
        onConfirm={async () => {
          if (asking === null) return;
          if (asking === "again") {
            await save.mutateAsync({ which: null, on: true, acknowledged: true });
            again.current = true;
            return;
          }
          await save.mutateAsync({ which: asking, on: true, acknowledged: true });
        }}
      >
        <Notice text={autopilot.notice} />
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
