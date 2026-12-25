import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { aiPrivacyQuery, aiStatusQuery } from "../api/queries";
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
      : t`Je gebruikt een AI-dienst op internet. De namen op deze pagina gaan mee met elke brief die de AI leest.`;
  }
  if (page === "persons") {
    return t`Je gebruikt een AI-dienst op internet. Namen van personen gaan als code mee, zoals [PERSOON_1], als Brievie ze herkent.`;
  }
  if (preset === "strict" && !labelNames) {
    return t`Je gebruikt een AI-dienst op internet. Bij de privacy-instelling Streng gaan de namen van labels niet mee.`;
  }
  return t`Je gebruikt een AI-dienst op internet. De namen van labels gaan mee met elke brief die de AI leest, behalve labels op Nooit naar AI.`;
}

/**
 * Says what of the names on the page goes to the AI service, when that service is on the
 * internet: everything under Volledig (also when the setting cannot be read), persons as a
 * code and labels by the preset otherwise. During a pause: that nothing goes now.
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
  const privacy = useQuery({ ...aiPrivacyQuery(workspaceId), enabled: external && !paused });
  if (!external) return null;
  if (paused) {
    return (
      <MessageBar intent="info">
        {t`De AI staat op pauze. Er gaan nu geen namen naar de AI-dienst. Wat er na de pauze meegaat, staat bij AI.`}
      </MessageBar>
    );
  }
  // Unknown setting (the answer failed): say what Volledig sends, the careful side. While it
  // loads, nothing.
  if (privacy.isError) return <MessageBar intent="info">{noticeText(page, "full")}</MessageBar>;
  if (!privacy.data) return null;
  const { in_force, label_names, notice_outdated } = privacy.data;
  // Under Streng the label names wait until an administrator agrees to the newest notice.
  const labelNames = label_names && !(in_force === "strict" && notice_outdated);
  return <MessageBar intent="info">{noticeText(page, in_force, labelNames)}</MessageBar>;
}
