import { t } from "@lingui/core/macro";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { createRoute, redirect, useNavigate } from "@tanstack/react-router";
import { type FormEvent, useState } from "react";
import { Button, Form, Label, Radio, RadioGroup } from "react-aria-components";
import { ApiFailure, api } from "../api/client";
import { workspacesQuery } from "../api/queries";
import type { components } from "../api/schema";
import { Icon } from "../components/icons";
import { ErrorAlert, Field, PageHeader, Shell, usePageTitle } from "../components/page";
import { MessageBar } from "../components/ui";
import { requireUser } from "../guards";
import { rootRoute } from "./root";

type WorkspaceBody = components["schemas"]["WorkspaceIn"];

/** "Nieuwe werkruimte" (spec 2026-12-09 S 14 item 1, B12): a server admin makes a
 * workspace with the values of its kind and becomes its admin. The page steers an
 * organisation that wants to separate post to departments first (R40). */
function NewWorkspacePage() {
  usePageTitle(t`Nieuwe werkruimte`);
  const [kind, setKind] = useState("");
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const create = useMutation({
    mutationFn: async (body: WorkspaceBody) => {
      const { data, error } = await api.POST("/api/v1/workspaces", { body });
      if (error !== undefined || !data) throw new ApiFailure(error);
      return data;
    },
    onSuccess: async (created) => {
      // The switcher reads the list: it shows the new workspace before its page opens.
      await queryClient.invalidateQueries({ queryKey: workspacesQuery.queryKey });
      await navigate({
        to: "/w/$workspaceId/mijn-post",
        params: { workspaceId: created.id },
      });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    create.mutate({
      name: String(form.get("name")),
      kind: form.get("kind") === "business" ? "business" : "home",
    });
  }

  return (
    <Shell>
      <PageHeader
        title={t`Nieuwe werkruimte`}
        description={t`Een werkruimte heeft eigen post, eigen leden en eigen instellingen, bijvoorbeeld Thuis naast je bedrijf. Jij wordt de beheerder.`}
      />
      <MessageBar intent="info">
        {t`Wil je post scheiden binnen je organisatie? Maak afdelingen.`}
      </MessageBar>
      <Form onSubmit={submit} className="form">
        <RadioGroup name="kind" isRequired className="choice" value={kind} onChange={setKind}>
          <Label className="choice-label">{t`Waar gebruik je deze werkruimte voor?`}</Label>
          <div className="cards">
            <Radio value="home" className="card">
              <span className="card-top" aria-hidden="true">
                <Icon name="home" className="card-icon" />
                <span className="radio-indicator" />
              </span>
              <strong>{t`Thuis`}</strong>
              <span>{t`Voor jezelf en je gezin. Iedereen ziet alle post, behalve wat privé is.`}</span>
            </Radio>
            <Radio value="business" className="card">
              <span className="card-top" aria-hidden="true">
                <Icon name="building" className="card-icon" />
                <span className="radio-indicator" />
              </span>
              <strong>{t`Organisatie`}</strong>
              <span>{t`Voor een bedrijf, praktijk of vereniging. Ieder ziet zijn eigen post en die van zijn afdeling.`}</span>
            </Radio>
          </div>
        </RadioGroup>
        <Field
          label={t`Naam, bijvoorbeeld 'Familie de Vries' of 'Bakkerij Jansen'`}
          name="name"
          maxLength={150}
        />
        <ErrorAlert error={create.error} />
        <div>
          <Button type="submit" className="button" isPending={create.isPending}>
            {t`Werkruimte maken`}
          </Button>
        </div>
      </Form>
    </Shell>
  );
}

export const newWorkspaceRoute = createRoute({
  getParentRoute: () => rootRoute,
  path: "/server/nieuwe-werkruimte",
  beforeLoad: async ({ context }) => {
    const user = await requireUser(context.queryClient);
    // Only a server admin makes a workspace; the server refuses everyone else too.
    if (!user.is_server_admin) throw redirect({ to: "/" });
  },
  component: NewWorkspacePage,
});
