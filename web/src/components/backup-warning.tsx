import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { Button } from "react-aria-components";
import { backupWatchQuery } from "../api/queries";
import {
  type BackupProblem,
  backupProblem,
  hideNoBackup,
  isNoBackupHidden,
} from "../backup-warning";
import { dateFormat } from "../format";
import { focusPageHeading } from "./page";
import { MessageBar } from "./ui";

const day = dateFormat({ dateStyle: "long" });

function sentence(problem: NonNullable<BackupProblem>, lastSuccess: string | null): string {
  switch (problem) {
    case "none":
      return t`Brievie maakt geen back-ups, omdat er nog geen plek voor is gekozen.`;
    case "invalid":
      return t`Brievie maakt geen back-ups, want de instellingen voor de back-up kloppen niet.`;
    case "not_ready":
      return t`De back-upmap is niet klaar: misschien is de schijf niet aangesloten.`;
    case "late": {
      const date = lastSuccess ? day.format(new Date(lastSuccess)) : "";
      return t`De back-up is te laat: de laatste gelukte is van ${date}.`;
    }
    case "failed":
      return t`De laatste back-up is mislukt.`;
    case "never":
      return t`Er is nog geen back-up gelukt.`;
  }
}

/**
 * For a server admin (the shell draws it for nobody else): the back-up is missing, not ready,
 * late or failed, on every page but the back-up page. Only "no back-up is set up" can be
 * hidden, for this browser session:
 * that can be a choice, the rest never is. A status that cannot be read says nothing.
 */
export function BackupWarning({ userId }: { userId: string }) {
  const { data, isError } = useQuery(backupWatchQuery);
  const [hidden, setHidden] = useState(() => isNoBackupHidden(userId));
  if (!data || isError) return null;
  const problem = backupProblem(data);
  if (problem === null || (problem === "none" && hidden)) return null;
  return (
    <div className="notice-bar">
      <MessageBar intent="warning" role="status">
        <span>
          {sentence(problem, data.last_success_at)}{" "}
          <Link to="/server/back-up">{t`Bekijk de back-up`}</Link>
        </span>
        {problem === "none" ? (
          <Button
            className="button secondary small"
            onPress={() => {
              hideNoBackup(userId);
              setHidden(true);
              // The pressed button is gone: focus goes to the page's title.
              focusPageHeading();
            }}
          >
            {t`Verberg voor nu`}
          </Button>
        ) : null}
      </MessageBar>
    </div>
  );
}
