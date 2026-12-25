import { t } from "@lingui/core/macro";
import { Icon } from "./icons";

/** What nobody can switch off, on the bottom of "AI en privacy". */
export function AiAlways() {
  const points = [
    t`Een BSN dat Brievie herkent, gaat nooit mee.`,
    t`Een privébrief gaat nooit naar een AI-dienst op internet.`,
    t`Vindt de laatste controle nog iets dat een code moest zijn? Dan gaat de brief niet weg.`,
    t`Er gaat pas meer van een brief naar een AI-dienst op internet als een beheerder de uitleg las en akkoord gaf. Minder kan altijd meteen.`,
    // Not "exactly": the member who looks may know fewer senders than Brievie does.
    t`Staat AI aan? Dan lees je op een brief, bij "Wat ziet de AI?", wat er met de instellingen van nu van die brief weggaat. Bij Streng kan Brievie bij het versturen nog meer afzenders tot een code maken.`,
    t`Een nieuwe AI-functie staat uit tot een beheerder hem aanzet.`,
  ];
  return (
    <section className="panel panel-pad" aria-labelledby="ai-always-heading">
      <h2 id="ai-always-heading">{t`Dit staat altijd aan`}</h2>
      <ul className="plain-list ai-always">
        {points.map((point) => (
          <li key={point} className="ai-always-point">
            <Icon name="lock" />
            <span>{point}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}
