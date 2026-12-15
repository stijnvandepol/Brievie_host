import { t } from "@lingui/core/macro";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { createRoute } from "@tanstack/react-router";
import { Switch } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { meQuery } from "../api/queries";
import { ErrorAlert, PageHeader, Shell, usePageTitle } from "../components/page";
import { requireUser } from "../guards";
import { rootRoute } from "./root";

/** What an account without a stored setting gets (the server's default, S 5.1). */
const DEFAULT_DAYS: readonly number[] = [7, 2, 0];
/** At most this many moments at once; the server refuses more (`alert_days_invalid`). */
const MOST = 4;

/** The days a person may choose, longest first, with their words. */
function choices(): { days: number; label: string }[] {
  return [
    { days: 14, label: t`2 weken` },
    { days: 7, label: t`1 week` },
    { days: 3, label: t`3 dagen` },
    { days: 2, label: t`2 dagen` },
    { days: 1, label: t`1 dag` },
    { days: 0, label: t`Op de dag` },
  ];
}

/**
 * "Seintjes" (spec "From letter to done" S 5.1, 6.2): when a deadline gets a heads-up, one
 * setting per person that the phone follows too. Nothing is sent: the list "Binnenkort" in
 * Mijn taken shows it, calculated when it is opened.
 */
function AlertsPage() {
  usePageTitle(t`Seintjes`);
  const queryClient = useQueryClient();
  const { data: me } = useQuery(meQuery);
  const save = useMutation({
    mutationFn: async (alertDays: number[]) => {
      const { data, error } = await api.PUT("/api/v1/me/alerts", {
        body: { alert_days: alertDays },
      });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: (user) => {
      queryClient.setQueryData(meQuery.queryKey, user);
    },
  });
  // An older server does not send the setting (no `has_alert_setting`): show its default.
  const current: readonly number[] = me?.has_alert_setting ? (me.alert_days ?? []) : DEFAULT_DAYS;
  const full = current.length >= MOST;
  const question = t`Wanneer wil je een seintje voor een deadline?`;

  function toggle(days: number, on: boolean) {
    const next = on ? [...current, days] : current.filter((day) => day !== days);
    save.mutate([...new Set(next)].sort((a, b) => b - a));
  }

  return (
    <Shell>
      <PageHeader title={t`Seintjes`} description={question} />
      <fieldset className="check-group form-narrow">
        <legend className="visually-hidden">{question}</legend>
        {choices().map(({ days, label }) => {
          const selected = current.includes(days);
          return (
            <Switch
              key={days}
              className="switch"
              isSelected={selected}
              isDisabled={!me || save.isPending || (full && !selected)}
              onChange={(on) => toggle(days, on)}
            >
              <span className="switch-track" aria-hidden="true" />
              {label}
            </Switch>
          );
        })}
      </fieldset>
      <p className="switch-hint">{t`Je kunt hoogstens vier momenten kiezen.`}</p>
      <p className="muted">{t`Je ziet het seintje in Mijn taken. Op je iPhone krijg je een melding. Brievie stuurt geen e-mail.`}</p>
      <ErrorAlert error={save.error} />
    </Shell>
  );
}

export const alertsRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/account/seintjes",
  beforeLoad: ({ context }) => requireUser(context.queryClient),
  component: AlertsPage,
});
