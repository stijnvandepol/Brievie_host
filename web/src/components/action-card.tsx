import { t } from "@lingui/core/macro";
import { Button } from "react-aria-components";
import type { components } from "../api/schema";
import { formatLetterDate } from "./document-table";
import { Icon } from "./icons";
import { TaskList } from "./task-list";
import { Badge } from "./ui";

type Document = components["schemas"]["DocumentOut"];

/** Where "Bewaren tot" comes from (spec S 9.1), in words; empty when the server does not say. */
function retentionSource(source: string): string {
  switch (source) {
    case "manual":
      return t`zelf ingevuld`;
    case "default":
      return t`bewaartermijn van deze werkruimte`;
    case "label":
      return t`bewaartermijn van een label`;
    default:
      return "";
  }
}

/**
 * The card "Wat moet je doen?" on a confirmed letter (spec S 6): the explanation (marked when
 * an AI wrote it), the tasks with where each date comes from, and "Bewaren tot" with its
 * source. Every block shows only when it has content; the card itself only when one does.
 * It adds no request: everything comes with the letter. The order of the page is the order of
 * the reading, and nothing is said by colour alone.
 */
export function ActionCard({
  workspaceId,
  document,
  canEdit,
  onHandle,
}: {
  workspaceId: string;
  document: Document;
  canEdit: boolean;
  /** Opens "Brief afhandelen". */
  onHandle: () => void;
}) {
  const hasTasks = document.tasks.length > 0;
  const retainUntil = document.retain_until ?? "";
  const source = retentionSource(document.retain_until_source);
  const kept = retainUntil ? t`Bewaren tot ${formatLetterDate(retainUntil)}` : "";
  const retained = source ? `${kept} (${source})` : kept;
  if (!document.summary && !hasTasks && !retainUntil) return null;
  return (
    <section className="panel action-card" aria-labelledby="action-card-heading">
      <div className="panel-head">
        <h2 id="action-card-heading">{t`Wat moet je doen?`}</h2>
      </div>
      {document.summary ? (
        <section className="action-card-block" aria-labelledby="explanation-heading">
          <h3 id="explanation-heading">{t`Uitleg`}</h3>
          <p>{document.summary}</p>
          {document.summary_by_ai ? (
            <p className="action-card-ai small">
              <Badge icon="info">{t`Uitleg door AI`}</Badge>
              <span className="muted">{t`Controleer of het klopt.`}</span>
            </p>
          ) : null}
        </section>
      ) : null}
      {hasTasks ? (
        <section className="action-card-block" aria-labelledby="tasks-heading">
          <div className="action-card-heading-row">
            <h3 id="tasks-heading">{t`Taken`}</h3>
            {canEdit &&
            (document.letter_status === "open" || document.letter_status === "waiting") ? (
              <Button className="button secondary" onPress={onHandle}>
                <Icon name="checkmark" />
                {t`Brief afhandelen`}
              </Button>
            ) : null}
          </div>
          <TaskList
            workspaceId={workspaceId}
            documentId={document.id}
            tasks={document.tasks}
            canEdit={canEdit}
          />
        </section>
      ) : null}
      {retainUntil ? (
        <section className="action-card-block" aria-label={t`Bewaren tot`}>
          <p>{retained}</p>
        </section>
      ) : null}
    </section>
  );
}
