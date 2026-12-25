import { t } from "@lingui/core/macro";
import { Link } from "@tanstack/react-router";

/** The way to "AI en privacy" from a page that speaks of it; every member may open that page. */
export function AiPageLink({ workspaceId }: { workspaceId: string }) {
  return <Link to="/w/$workspaceId/ai" params={{ workspaceId }}>{t`Naar AI en privacy`}</Link>;
}
