import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { useState } from "react";
import { Button } from "react-aria-components";
import { isForbidden } from "../api/client";
import { backupWatchQuery } from "../api/queries";
import type { components } from "../api/schema";
import {
  type BackupProblem,
  backupProblem,
  HIDEABLE,
  type Hideable,
  hideBackupProblem,
  isBackupProblemHidden,
  isHideable,
} from "../backup-warning";
import { dateFormat } from "../format";
import { focusPageHeading } from "./page";
import { MessageBar } from "./ui";

type BackupStatus = components["schemas"]["BackupStatusOut"];

const day = dateFormat({ dateStyle: "long" });
const moment = dateFormat({ dateStyle: "long", timeStyle: "short" });

/** For a new installation: calm, with the moment the server says. */
export function firstBackupSentence(at: string): string {
  const when = moment.format(new Date(at));
  return t`Er is nog geen back-up gemaakt: de eerste komt op ${when}.`;
}

function sentence(problem: NonNullable<BackupProblem>, status: BackupStatus): string {
  switch (problem) {
    case "none":
      return t`Brievie maakt geen back-ups, omdat er nog geen plek voor is gekozen.`;
    case "invalid":
      return t`Brievie maakt geen back-ups, want de instellingen voor de back-up kloppen niet.`;
    case "not_ready":
      return t`De back-upmap is niet klaar: misschien is de schijf niet aangesloten.`;
    case "late": {
      const date = status.last_success_at ? day.format(new Date(status.last_success_at)) : "";
      return t`De back-up is te laat: de laatste gelukte is van ${date}.`;
    }
    case "failed":
      return t`De laatste back-up is mislukt.`;
    case "first":
      return firstBackupSentence(status.first_backup_at ?? "");
    case "never":
      return t`Er is nog geen back-up gelukt.`;
  }
}

/**
 * For a server admin (the shell draws it for nobody else): what is wrong with the back-up, on
 * every page but the back-up page. A named region without a live role: every page draws it
 * anew, and a screen reader would read it out each time. When the server cannot be reached the
 * last answer stays; when it says this person may not ask, nothing does.
 */
export function BackupWarning({ userId }: { userId: string }) {
  const { data, error } = useQuery(backupWatchQuery);
  const [hidden, setHidden] = useState<Hideable[]>(() =>
    HIDEABLE.filter((problem) => isBackupProblemHidden(problem, userId)),
  );
  if (!data || isForbidden(error)) return null;
  const problem = backupProblem(data);
  if (problem === null) return null;
  const hideable = isHideable(problem) ? problem : null;
  if (hideable && hidden.includes(hideable)) return null;
  return (
    <section className="notice-bar" aria-label={t`Stand van de back-up`}>
      <MessageBar intent={problem === "first" ? "info" : "warning"}>
        <span>
          {sentence(problem, data)} <Link to="/server/back-up">{t`Bekijk de back-up`}</Link>
        </span>
        {hideable ? (
          <Button
            className="button secondary small"
            onPress={() => {
              hideBackupProblem(hideable, userId);
              setHidden((before) => [...before, hideable]);
              // The pressed button is gone: focus goes to the page's title.
              focusPageHeading();
            }}
          >
            {t`Verberg voor nu`}
          </Button>
        ) : null}
      </MessageBar>
    </section>
  );
}
