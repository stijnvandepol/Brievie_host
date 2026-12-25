import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { createRoute } from "@tanstack/react-router";
import { useState } from "react";
import { aiStatusQuery } from "../api/queries";
import { AiLabelSuggestion } from "../components/ai-label-suggestion";
import { AiPrivacyPanel } from "../components/ai-privacy-panel";
import { AiSendLog } from "../components/ai-send-log";
import { AiWhere } from "../components/ai-service-form";
import { AiStand } from "../components/ai-stand";
import { AutopilotPanel } from "../components/autopilot-panel";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import { Loading } from "../components/ui";
import { workspaceRoute } from "./workspace";

function AiPage() {
  usePageTitle(t`AI en privacy`);
  const { workspace } = aiRoute.useRouteContext();
  const status = useQuery(aiStatusQuery(workspace.id));
  const admin = workspace.role === "admin";
  // Counts Uit: "Waar" starts again then, open and with an empty form.
  const [timesOff, setTimesOff] = useState(0);
  return (
    <Shell workspace={workspace}>
      <PageHeader
        title={t`AI en privacy`}
        description={t`Wat leest de AI, wat gaat er mee, en wat blijft thuis?`}
      />
      <ErrorAlert error={status.error} />
      {status.data ? (
        <>
          <AiStand
            workspaceId={workspace.id}
            admin={admin}
            onSwitchedOff={() => setTimesOff((count) => count + 1)}
          />
          <AiWhere key={timesOff} workspaceId={workspace.id} admin={admin} status={status.data} />
        </>
      ) : status.error ? null : (
        <Loading />
      )}
      <AiPrivacyPanel workspaceId={workspace.id} admin={admin} />
      <AutopilotPanel workspaceId={workspace.id} admin={admin} />
      {admin ? <AiLabelSuggestion workspaceId={workspace.id} /> : null}
      {admin ? <AiSendLog workspaceId={workspace.id} /> : null}
    </Shell>
  );
}

export const aiRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "ai",
  component: AiPage,
});
