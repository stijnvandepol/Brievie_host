import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { createRoute } from "@tanstack/react-router";
import { useState } from "react";
import { aiStatusQuery } from "../api/queries";
import { AiAlways } from "../components/ai-always";
import { AiKeptPanel } from "../components/ai-kept-panel";
import { AiSentPanel } from "../components/ai-send-log";
import { AiWhere } from "../components/ai-service-form";
import { AiSharesPanel } from "../components/ai-shares-panel";
import { AiStand } from "../components/ai-stand";
import { AiTasksPanel } from "../components/ai-tasks-panel";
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
      <AiTasksPanel workspaceId={workspace.id} admin={admin} />
      <AiSharesPanel workspaceId={workspace.id} admin={admin} />
      <AiKeptPanel workspaceId={workspace.id} admin={admin} />
      <AiSentPanel workspaceId={workspace.id} admin={admin} />
      <AiAlways />
    </Shell>
  );
}

export const aiRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "ai",
  component: AiPage,
});
