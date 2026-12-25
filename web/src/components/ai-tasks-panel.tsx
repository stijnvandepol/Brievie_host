import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { aiAutopilotQuery, aiChoicesQuery, aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { useAgreedSave } from "./ai-agreement";
import { tasksSummary, unreadable, whenText } from "./ai-now";
import { AiSection } from "./ai-section";
import { whereOf } from "./ai-status-line";
import { AiFact, AiFacts, AiToggle } from "./ai-toggle";
import { AutopilotPanel, confirmNeeds, taskWord } from "./autopilot-panel";
import { ErrorAlert } from "./page";
import { Loading, MessageBar } from "./ui";

type Status = components["schemas"]["AiStatusOut"];
type Privacy = components["schemas"]["AiPrivacyOut"];
type Choices = components["schemas"]["AiChoicesOut"];
type Autopilot = components["schemas"]["AiAutopilotOut"];

const TASKS = ["summary", "actions", "payment", "labels", "persons"] as const;
type Task = (typeof TASKS)[number];

function taskLabel(task: Task): string {
  switch (task) {
    case "summary":
      return t`Samenvatting`;
    case "actions":
      return t`Taken en termijnen`;
    case "payment":
      return t`Betaalgegevens`;
    case "labels":
      return t`Labels voorstellen`;
    case "persons":
      return t`Personen herkennen`;
  }
}

/** What goes along with the label names on. Off and with a model in the cloud nothing goes. */
function labelsHint(status: Status, privacy: Privacy | undefined): string[] {
  const where = whereOf(status);
  const lines = [
    t`Uit? Dan gaan de namen van je labels niet mee. Je regels blijven werken.`,
    t`Aan? Dan gaan de namen van je labels mee, ook als ze niets met de brief te maken hebben. Labels op Nooit naar AI gaan niet mee.`,
  ];
  const internet = where === "external" || where === "asleep";
  if (!internet || !privacy || privacy.in_force === "full") return lines;
  lines.push(
    t`Herkent Brievie in de naam van een label iets dat een code moet worden? Dan gaat dat label ook niet mee.`,
  );
  if (privacy.in_force === "strict") lines.push(t`Bij Streng staat dit standaard uit.`);
  return lines;
}

function personsHint(status: Status, privacy: Privacy | undefined): string[] {
  const lines = [
    t`Uit? Dan gaat er geen personenlijst mee. Brievie herkent bekende namen zelf. Brievie bevestigt dan geen brieven zelf.`,
  ];
  const where = whereOf(status);
  if (where === "local") {
    lines.push(
      t`Aan? Dan krijgt de AI op je eigen netwerk de namen van de personen in deze werkruimte.`,
    );
  } else if (privacy && (where === "external" || where === "asleep")) {
    lines.push(
      privacy.in_force === "full"
        ? t`Aan? Dan gaan de namen mee van de personen die Brievie in de brief herkent, en van naamgenoten.`
        : t`Aan? Dan gaat er een lijst mee van de personen die Brievie in de brief herkent, met codes in plaats van namen.`,
    );
  }
  return lines;
}

function taskHint(task: Task, status: Status, privacy: Privacy | undefined): string {
  switch (task) {
    case "summary":
      return t`Uit? De AI maakt geen samenvatting. Er gaat evenveel tekst mee.`;
    case "actions":
      return t`Uit? Dan maakt de AI geen taken en bevestigt Brievie geen brieven zelf.`;
    case "payment":
      return t`Uit? Dan komt er geen betaalblok. Een samenvatting of taak kan een bedrag nog noemen. Brievie bevestigt dan geen brieven zelf.`;
    case "labels":
      return labelsHint(status, privacy).join(" ");
    case "persons":
      return personsHint(status, privacy).join(" ");
  }
}

/** The five switches of an administrator. Each saves only itself, at once; labels and persons
 * send more when they go on, so the server asks for a yes first (`useAgreedSave`). */
function TaskSwitches({
  workspaceId,
  status,
  choices,
  privacy,
}: {
  workspaceId: string;
  status: Status;
  choices: Choices;
  privacy: Privacy | undefined;
}) {
  const [picked, setPicked] = useState<{ task: Task; on: boolean } | null>(null);
  const agreed = useAgreedSave(workspaceId);
  const busy = agreed.isPending || agreed.isAsking;
  // The label names as stored: what waits for an agreement can then be switched off here.
  const stored = { ...choices, labels: privacy?.label_names ?? choices.labels };
  const waits = stored.labels && !choices.labels;

  function change(task: Task, on: boolean) {
    if (busy) return;
    agreed.reset();
    setPicked({ task, on });
    agreed.start(async () => ({ switches: { [task]: on } }), "save");
  }

  return (
    <div className="ai-toggles">
      {TASKS.map((task) => (
        <AiToggle
          key={task}
          label={taskLabel(task)}
          hint={taskHint(task, status, privacy)}
          isSelected={busy && picked?.task === task ? picked.on : stored[task]}
          onChange={(on) => change(task, on)}
        />
      ))}
      {waits && !busy ? (
        <MessageBar intent="warning" role="status">
          {t`Labels voorstellen wacht op akkoord voor de nieuwe uitleg. Tot dan gaan de namen van je labels niet mee.`}
        </MessageBar>
      ) : null}
      <ErrorAlert error={agreed.error} />
      {agreed.dialog}
    </div>
  );
}

/** What is on, in the order of the block; the autopilot only where it is known to work. */
function wordsOn(choices: Choices, autopilot: Autopilot | undefined): string[] {
  const words = TASKS.filter((task) => choices[task]).map(taskWord);
  if (autopilot?.allowed && autopilot.auto_organise) {
    words.push(t`brieven zelf onder personen en labels zetten`);
  }
  if (
    autopilot?.allowed &&
    autopilot.auto_confirm &&
    confirmNeeds(autopilot, choices).length === 0
  ) {
    words.push(t`brieven zelf bevestigen`);
  }
  return words;
}

/**
 * "1. Wat doet de AI?": what the AI makes of a letter, and what Brievie then does by itself. An
 * administrator switches; a member reads the same without anything to press.
 */
export function AiTasksPanel({ workspaceId, admin }: { workspaceId: string; admin: boolean }) {
  const status = useQuery(aiStatusQuery(workspaceId));
  const choices = useQuery(aiChoicesQuery(workspaceId));
  const privacy = useQuery(aiPrivacyQuery(workspaceId));
  const autopilot = useQuery(aiAutopilotQuery(workspaceId));
  const failed = status.isError || choices.isError;
  let summary = t`Even laden...`;
  if (failed) summary = unreadable();
  else if (status.data && choices.data) {
    summary = tasksSummary(
      status.data,
      wordsOn(choices.data, autopilot.isError ? undefined : autopilot.data),
    );
  }
  const when = status.data ? whenText(status.data) : "";
  return (
    <AiSection title={t`1. Wat doet de AI?`} summary={summary} defaultOpen>
      {when ? <MessageBar intent="info">{when}</MessageBar> : null}
      <ErrorAlert error={choices.error} />
      {status.data && choices.data ? (
        <>
          {admin ? (
            <TaskSwitches
              workspaceId={workspaceId}
              status={status.data}
              choices={choices.data}
              privacy={privacy.data}
            />
          ) : null}
          <AiFacts>
            {admin
              ? null
              : TASKS.map((task) => (
                  <AiFact
                    key={task}
                    name={taskLabel(task)}
                    value={choices.data[task] ? t`Aan` : t`Uit`}
                  />
                ))}
            <AiFact name={t`Afzender, soort en datum`} value={t`Hoort bij het lezen`} icon="lock" />
          </AiFacts>
        </>
      ) : failed ? null : (
        <Loading />
      )}
      <AutopilotPanel workspaceId={workspaceId} admin={admin} />
    </AiSection>
  );
}
