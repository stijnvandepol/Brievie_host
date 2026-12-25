import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import { AiPageLink } from "./ai-page-link";
import { whereOf } from "./ai-status-line";
import { MessageBar } from "./ui";

/**
 * What goes along of the names on Personen or Labels, under the privacy setting in force.
 * `labelNames`: whether the label names go along now.
 */
function noticeText(page: "persons" | "labels", preset: string, labelNames = true): string {
  if (page === "labels" && preset !== "strict" && !labelNames) {
    return t`Je gebruikt een AI-dienst op internet. De namen van labels gaan niet mee: een beheerder heeft dat uitgezet.`;
  }
  if (preset === "full") {
    return page === "labels"
      ? t`Je gebruikt een AI-dienst op internet. De namen op deze pagina gaan mee met elke brief die de AI leest, behalve labels op Nooit naar AI.`
      : t`Je gebruikt een AI-dienst op internet. Herkent Brievie een persoon van deze pagina in een brief die de AI leest, dan gaat die naam mee, en ook die van naamgenoten.`;
  }
  if (page === "persons") {
    return t`Je gebruikt een AI-dienst op internet. Namen van personen gaan als code mee, zoals [PERSOON_1], als Brievie ze herkent.`;
  }
  if (preset === "strict" && !labelNames) {
    return t`Je gebruikt een AI-dienst op internet. Bij de privacy-instelling Streng gaan de namen van labels niet mee.`;
  }
  return t`Je gebruikt een AI-dienst op internet. De namen van labels gaan mee met elke brief die de AI leest, behalve labels op Nooit naar AI en labels met in de naam iets dat een code moet worden, of een gegeven dat in die brief een code is.`;
}

/**
 * Says what of the names on the page goes to the AI service, when that service is on the
 * internet, with the way to "AI en privacy". Under Volledig (also when the setting cannot be
 * read) the persons Brievie recognises in a letter go by name, otherwise as a code; labels go by
 * the preset. During a pause, and while nobody agreed to the service: that nothing goes now.
 */
export function ExternalAiNotice({
  workspaceId,
  page,
}: {
  workspaceId: string;
  page: "persons" | "labels";
}) {
  const status = useQuery(aiStatusQuery(workspaceId));
  const external = status.data?.mode === "external";
  const paused = status.data?.paused === true;
  const agreed = status.data !== undefined && whereOf(status.data) === "external";
  const privacy = useQuery({ ...aiPrivacyQuery(workspaceId), enabled: agreed && !paused });
  if (!external) return null;
  let text: string;
  if (paused) {
    text = t`De AI staat op pauze. Er gaan nu geen namen naar de AI-dienst. Wat er na de pauze meegaat, staat bij AI en privacy.`;
  } else if (!agreed) {
    text = t`Er is nog geen akkoord voor de AI-dienst. Er gaat niets naar een AI, ook geen namen, tot een beheerder akkoord geeft.`;
  } else if (privacy.isError) {
    // Unknown setting (the answer failed): say what Volledig sends, the careful side.
    text = noticeText(page, "full");
  } else if (privacy.data) {
    const { in_force, label_names, notice_outdated } = privacy.data;
    // Under Streng the label names wait until an administrator agrees to the newest notice.
    const labelNames = label_names && !(in_force === "strict" && notice_outdated);
    text = noticeText(page, in_force, labelNames);
  } else return null;
  return (
    <MessageBar intent="info">
      {text} <AiPageLink workspaceId={workspaceId} />
    </MessageBar>
  );
}
