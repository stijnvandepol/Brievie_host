import { t } from "@lingui/core/macro";
import { Link } from "@tanstack/react-router";
import { dateFormat } from "../format";
import { MessageBar } from "./ui";

const day = dateFormat({ day: "numeric", month: "long" });

/**
 * For a server admin without two-step verification: by which day it is needed, on every
 * page until it is on (`second_factor_due` comes from the server only while the grace
 * period runs).
 */
export function SecondFactorDueBanner({ due }: { due: string | null | undefined }) {
  if (!due) return null;
  const until = day.format(new Date(due));
  return (
    <MessageBar intent="warning" role="status">
      <p>{t`Als serverbeheerder heb je tweestapsverificatie nodig. Zet het aan vóór ${until}.`}</p>
      <Link to="/account/beveiliging" className="button secondary small">
        {t`Tweestapsverificatie aanzetten`}
      </Link>
    </MessageBar>
  );
}
