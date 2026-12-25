import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { Link } from "@tanstack/react-router";
import { aiChoicesQuery, aiExclusionsQuery, labelsQuery } from "../api/queries";
import type { components } from "../api/schema";
import { exceptionWords } from "./ai-exception-words";
import { AiExceptions } from "./ai-exceptions";
import { AiLabelSuggestion } from "./ai-label-suggestion";
import { AiSection } from "./ai-section";
import { AiFact, AiFacts } from "./ai-toggle";
import { LabelChip } from "./label-chip";
import { ErrorAlert } from "./page";
import { Loading } from "./ui";

type Label = components["schemas"]["LabelOut"];

/** The labels on "Nooit naar AI" that this member is shown. A member may not be shown the
 * labels of another department, so for them this never says that there are no others. */
function KeptLabels({ labels, admin }: { labels: Label[]; admin: boolean }) {
  if (labels.length === 0) {
    return (
      <p>
        {admin
          ? t`Er staat nog geen label op Nooit naar AI.`
          : t`Van de labels die jij ziet, staat er geen op Nooit naar AI.`}
      </p>
    );
  }
  return (
    <ul className="plain-list ai-kept-labels" aria-label={t`Labels op Nooit naar AI`}>
      {labels.map((label) => (
        <li key={label.id}>
          <LabelChip label={label} />
        </li>
      ))}
    </ul>
  );
}

/**
 * "3. Welke brieven niet?": the letters no AI reads. Never how many there are: a number would
 * tell of somebody else's private post. An administrator also gets the suggestion for labels
 * that look sensitive, and chooses who and what else no AI reads (`AiExceptions`); a member
 * reads only that there are such choices.
 */
export function AiKeptPanel({ workspaceId, admin }: { workspaceId: string; admin: boolean }) {
  const labels = useQuery(labelsQuery(workspaceId));
  const kept = labels.data?.filter((label) => label.never_to_ai);
  // Only an administrator may ask who and what stands on the list.
  const exclusions = useQuery({ ...aiExclusionsQuery(workspaceId), enabled: admin });
  const choices = useQuery(aiChoicesQuery(workspaceId));
  const never = [
    ...(exclusions.data ? exceptionWords(exclusions.data) : []),
    ...(kept ?? []).map(({ name }) => t`label ${name}`),
  ].join(", ");
  const unread = [
    exclusions.isError && !exclusions.data
      ? t`De uitzonderingen kunnen nu niet worden gelezen.`
      : "",
    labels.isError && !labels.data ? t`De labels kunnen nu niet worden gelezen.` : "",
  ];
  const summary = [
    t`Privébrieven gaan niet naar internet`,
    never ? t`Nooit naar AI: ${never}` : "",
    unread.filter(Boolean).join(" "),
  ]
    .filter(Boolean)
    .join(". ");
  return (
    <AiSection title={t`3. Welke brieven niet?`} summary={summary} defaultOpen>
      <AiFacts>
        <AiFact name={t`Privébrieven`} value={t`Nooit naar internet`} icon="lock">
          <p>{t`Een AI op je eigen netwerk mag een privébrief wel lezen.`}</p>
          <p>
            {t`Wordt een brief pas privé nadat een AI-dienst op internet hem las? Dan is hij al verstuurd. Maakt een regel de brief privé voordat de AI hem leest? Dan gaat hij niet weg.`}
          </p>
        </AiFact>
        <AiFact name={t`Brieven op Niet naar AI`} value={t`Naar geen enkele AI`} icon="shield">
          {t`Mag je een brief wijzigen? Dan zet je dit aan op de pagina van die brief. Wat al verstuurd is, haal je niet terug.`}
        </AiFact>
        <AiFact
          name={t`Brieven met een label op Nooit naar AI`}
          value={t`Naar geen enkele AI`}
          icon="shield"
        >
          <ErrorAlert error={labels.error} />
          {kept ? <KeptLabels labels={kept} admin={admin} /> : labels.isError ? null : <Loading />}
          <p>
            {t`Een nieuwe brief krijgt een label vaak pas nadat de AI hem las, behalve als een regel het label al geeft zonder de AI. Dan gaat de brief er niet heen.`}
          </p>
          <p>
            <Link to="/w/$workspaceId/labels" params={{ workspaceId }}>
              {t`Naar de labels`}
            </Link>
          </p>
        </AiFact>
      </AiFacts>
      <p>{t`Eigen documenten in het archief leest een AI nooit.`}</p>
      {admin ? (
        <>
          <AiLabelSuggestion workspaceId={workspaceId} />
          <AiExceptions workspaceId={workspaceId} />
        </>
      ) : choices.data?.exceptions ? (
        <p>
          {t`Een beheerder heeft uitzonderingen ingesteld. Op de brief zelf staat het als dat zo is.`}
        </p>
      ) : null}
    </AiSection>
  );
}
