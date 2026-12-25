import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { aiAutopilotQuery, aiChoicesQuery, aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import type { components } from "../api/schema";
import { useSwitchSaves } from "./ai-agreement";
import { stillText, tasksSummary, unreadable, whenText } from "./ai-now";
import { AiSection } from "./ai-section";
import { whereOf } from "./ai-status-line";
import { AiFact, AiFacts, AiToggle } from "./ai-toggle";
import { AutopilotPanel, confirmNeeds, taskWord } from "./autopilot-panel";
import { ErrorAlert } from "./page";
import { SaveState } from "./save-state";
import { Loading, MessageBar } from "./ui";
import { useStandGuard } from "./use-stand-guard";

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
    t`Staat in de naam van een label iets dat een code moet worden, of een gegeven dat in die brief een code is? Dan gaat dat label ook niet mee.`,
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
        ? t`Aan? Dan gaan de namen mee van de personen die Brievie in de brief herkent, met elke schrijfwijze die is opgeslagen. Ook die van naamgenoten gaan mee.`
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
      return t`Uit? Dan maakt de AI geen taken en bevestigt Brievie geen brieven zelf. Er gaat evenveel tekst mee.`;
    case "payment":
      return t`Uit? Dan komt er geen betaalblok. Een samenvatting of taak kan een bedrag nog noemen. Brievie bevestigt dan geen brieven zelf. Er gaat evenveel tekst mee.`;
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
  const saves = useSwitchSaves<Task>(workspaceId);
  const guard = useStandGuard(workspaceId, privacy?.preset, saves.isSaving);
  // The label names as stored: what waits for an agreement can then be switched off here.
  const stored = { ...choices, labels: privacy?.label_names ?? choices.labels };
  // Without an agreement for the service itself the whole choice waits (`whenText`).
  const waits = stored.labels && !choices.labels && whereOf(status) === "external";

  function change(task: Task, on: boolean) {
    const read = guard.hold();
    // How much goes along with these two depends on the stand, so the one that is shown counts.
    const more = on && (task === "labels" || task === "persons");
    const make = async () =>
      more && (await read()) === null ? null : { switches: { [task]: on } };
    saves.press({ name: task, on, make });
  }

  return (
    <div className="ai-toggles">
      {TASKS.map((task) => (
        <AiToggle
          key={task}
          label={taskLabel(task)}
          hint={taskHint(task, status, privacy)}
          isSelected={saves.isOn(task, stored[task])}
          onChange={(on) => change(task, on)}
        />
      ))}
      {waits && !saves.busy ? (
        <MessageBar intent="warning" role="status">
          {t`Labels voorstellen wacht op akkoord voor de nieuwe uitleg. Tot dan gaan de namen van je labels niet mee.`}
        </MessageBar>
      ) : null}
      <SaveState isSaving={saves.isSaving} dropped={saves.dropped.map(taskLabel)} />
      <ErrorAlert error={saves.error} />
      {guard.message}
      {saves.dialog}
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
  // An answer that could not be read again still stands, for the switches and the summary
  // alike; the error stands beside it.
  const failed = (status.isError && !status.data) || (choices.isError && !choices.data);
  let summary = t`Even laden...`;
  if (failed) summary = unreadable();
  else if (status.data && choices.data && !autopilot.isPending) {
    // "Gekozen" is what is stored, also label names that wait for a newer notice.
    const labels = stillText(status.data)
      ? (privacy.data?.label_names ?? choices.data.labels)
      : choices.data.labels;
    summary = tasksSummary(status.data, wordsOn({ ...choices.data, labels }, autopilot.data));
    if (!autopilot.data) {
      summary = t`${summary}. Automatisch verwerken kan nu niet worden gelezen.`;
    }
  }
  const when = status.data ? whenText(status.data) : "";
  return (
    <AiSection title={t`1. Wat doet de AI?`} summary={summary} defaultOpen>
      {when ? <MessageBar intent="info">{when}</MessageBar> : null}
      <ErrorAlert error={choices.error ?? (admin ? privacy.error : null)} />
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
