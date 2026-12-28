import { t } from "@lingui/core/macro";
import { useQuery } from "@tanstack/react-query";
import { createRoute, redirect } from "@tanstack/react-router";
import { useState } from "react";
import { Input, Label, TextField } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { membersQuery } from "../api/queries";
import { ConfirmAction } from "../components/confirm-dialog";
import { DeviceTable } from "../components/device-table";
import { PageHeader, Shell, usePageTitle } from "../components/page";
import { CheckRow, MessageBar } from "../components/ui";
import { workspaceRoute } from "./workspace";

function MemberDevicesPage() {
  const { workspace } = memberDevicesRoute.useRouteContext();
  const { userId } = memberDevicesRoute.useParams();
  const members = useQuery(membersQuery(workspace.id));
  const name = members.data?.find((member) => member.user_id === userId)?.name;
  const title = name ? t`Apparaten en sessies van ${name}` : t`Apparaten en sessies`;
  usePageTitle(t`Apparaten en sessies`);
  const [ended, setEnded] = useState(false);
  const who = name ?? t`Dit lid`;
  const [password, setPassword] = useState("");
  const [revokeDevices, setRevokeDevices] = useState(true);
  const [cleared, setCleared] = useState<number | null>(null);
  const [newPassword, setNewPassword] = useState(false);

  async function clearSecondFactor() {
    const { data, error } = await api.POST("/api/v1/users/{user_id}/second-factor/clear", {
      params: { path: { user_id: userId } },
      body: { password, revoke_devices: revokeDevices },
    });
    if (error !== undefined || !data) throw new ApiFailure(error);
    setPassword("");
    setCleared(data.devices_revoked);
    setNewPassword(data.new_password_needed === true);
  }

  async function endSessions() {
    const { error, response } = await api.DELETE("/api/v1/users/{user_id}/sessions", {
      params: { path: { user_id: userId } },
    });
    if (!response.ok) throw new ApiFailure(error);
    setEnded(true);
  }

  const passwordNote = t`Het wachtwoord van ${who} werkt ook niet meer. Maak bij Mensen een herstellink, zodat ${who} een nieuw wachtwoord kiest.`;

  return (
    <Shell workspace={workspace}>
      <PageHeader
        title={title}
        breadcrumb={{
          to: "/w/$workspaceId/mensen",
          params: { workspaceId: workspace.id },
          label: t`Mensen`,
        }}
        description={t`De telefoons en browsers waarmee ${who} bij Brievie kan.`}
      />
      <DeviceTable userId={userId} ownerName={who} />
      <section className="panel panel-pad" aria-labelledby="member-sessions">
        <h2 id="member-sessions">{t`Browsers`}</h2>
        <p className="muted">{t`Meld ${who} overal af als een account misbruikt kan zijn. Gekoppelde telefoons blijven werken.`}</p>
        {ended ? (
          <MessageBar intent="success" role="status">
            {t`${who} is overal uitgelogd.`}
          </MessageBar>
        ) : null}
        <div>
          <ConfirmAction
            label={t`Alle sessies beëindigen`}
            icon="signOut"
            title={t`Alle sessies beëindigen?`}
            confirmLabel={t`Beëindigen`}
            onConfirm={endSessions}
          >
            <p>{t`${who} wordt overal uitgelogd en krijgt daar een melding van. Gekoppelde telefoons blijven werken.`}</p>
          </ConfirmAction>
        </div>
      </section>
      <section className="panel panel-pad" aria-labelledby="member-second-factor">
        <h2 id="member-second-factor">{t`Tweestapsverificatie`}</h2>
        <p className="muted">{t`Is ${who} de telefoon met de authenticator-app kwijt, en zijn de herstelcodes ook weg? Wis dan de tweestapsverificatie. ${who} zet het daarna opnieuw aan.`}</p>
        {cleared !== null ? (
          <MessageBar intent="success" role="status">
            {t`De tweestapsverificatie van ${who} is gewist. ${cleared} apparaten zijn ontkoppeld.`}
            {newPassword ? ` ${passwordNote}` : null}
          </MessageBar>
        ) : null}
        <div>
          <ConfirmAction
            label={t`Tweestapsverificatie wissen`}
            icon="shield"
            title={t`Tweestapsverificatie van ${who} wissen?`}
            confirmLabel={t`Wissen`}
            onConfirm={clearSecondFactor}
          >
            <p>{t`${who} wordt overal uitgelogd en krijgt daar een melding van. Dit komt in het logboek.`}</p>
            <TextField
              type="password"
              className="field"
              value={password}
              onChange={setPassword}
              isRequired
            >
              <Label>{t`Jouw wachtwoord`}</Label>
              <Input autoComplete="current-password" />
            </TextField>
            <CheckRow
              checked={revokeDevices}
              onChange={setRevokeDevices}
              hint={t`De verloren telefoon kan nog bij de post.`}
            >
              {t`Ontkoppel ook de apparaten van ${who}`}
            </CheckRow>
          </ConfirmAction>
        </div>
      </section>
    </Shell>
  );
}

export const memberDevicesRoute = createRoute({
  getParentRoute: () => workspaceRoute,
  path: "leden/$userId",
  // Only admins manage somebody else's account; the server enforces it too.
  beforeLoad: ({ context }) => {
    if (context.workspace.role !== "admin") {
      throw redirect({
        to: "/w/$workspaceId/mensen",
        params: { workspaceId: context.workspace.id },
      });
    }
  },
  component: MemberDevicesPage,
});
