import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { aiPrivacyQuery, aiStatusQuery } from "../api/queries";
import { MessageBar } from "./ui";

/** What goes along of the names on Personen or Labels, under the privacy setting in force. */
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
  if (preset === "strict") {
    return t`Je gebruikt een AI-dienst op internet. Bij de privacy-instelling Streng gaan de namen van labels niet mee.`;
  }
  return t`Je gebruikt een AI-dienst op internet. De namen van labels gaan mee met elke brief die de AI leest, behalve labels op Nooit naar AI.`;
}

/**
 * Says what of the names on the page goes to the AI service, when that service is on the
 * internet: everything under Volledig (also when the setting cannot be read), persons as a
 * code and labels by the preset otherwise.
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
  const privacy = useQuery({ ...aiPrivacyQuery(workspaceId), enabled: external });
  if (!external) return null;
  // Unknown setting (the answer failed): say what Volledig sends, the careful side. While it
  // loads, nothing.
  if (privacy.isError) return <MessageBar intent="info">{noticeText(page, "full")}</MessageBar>;
  if (!privacy.data) return null;
  return (
    <MessageBar intent="info">
      {noticeText(page, privacy.data.in_force, privacy.data.label_names)}
    </MessageBar>
  );
}
