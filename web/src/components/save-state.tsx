import { t } from "@lingui/core/macro";
import { MessageBar } from "./ui";

/** Under switches that save at once: that a save is under way, and which presses were not
 * saved because the one before them did not go through. */
export function SaveState({ isSaving, dropped }: { isSaving: boolean; dropped: string[] }) {
  const names = dropped.join(", ");
  return (
    <>
      {/* Always there: a status that appears with its text is not read out everywhere. */}
      <p role="status" className="muted small ai-saving">
        {isSaving ? t`Bezig met opslaan` : ""}
      </p>
      {names ? (
        <MessageBar intent="warning" role="status">
          {t`Niet opgeslagen: ${names}. Kies dit opnieuw.`}
        </MessageBar>
      ) : null}
    </>
  );
}
