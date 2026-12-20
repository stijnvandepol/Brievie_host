import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { meQuery } from "../api/queries";

/**
 * The one-day rule for a server admin, said before it bites (browser test of 0.9.8, B5): the
 * recovery sheet and pairing a phone work right after the server's own setup, in that same
 * session, and otherwise only a day after two-step verification was turned on. Nothing for
 * anybody else: the rule is the server admin's.
 */
export function FactorDayNote() {
  const { data: me } = useQuery(meQuery);
  if (!me?.is_server_admin) return null;
  return (
    <p className="muted">
      {t`Als serverbeheerder kan dit meteen na de installatie, in dezelfde sessie. Anders kan het pas een dag nadat je tweestapsverificatie hebt aangezet of naar een nieuwe telefoon hebt gezet. Dat is een veiligheidsregel: zo is er tijd om het te merken als iemand anders je tweestapsverificatie heeft ingesteld.`}
    </p>
  );
}
