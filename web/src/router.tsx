import type { QueryClient } from "@tanstack/react-query";
import { createRouter, type RouterHistory } from "@tanstack/react-router";
import { aiRoute } from "./routes/ai";
import { alertsRoute } from "./routes/alerts";
import { archiveRoute } from "./routes/archive";
import { auditLogRoute } from "./routes/audit-log";
import { automationsRoute } from "./routes/automations";
import { backupRoute } from "./routes/backup";
import { departmentsRoute } from "./routes/departments";
import { documentRoute } from "./routes/document";
import { duplicateRoute } from "./routes/duplicate";
import { homeRoute } from "./routes/home";
import { inboxRoute } from "./routes/inbox";
import { integrationsRoute } from "./routes/integrations";
import { invitationRoute } from "./routes/invitation";
import { labelsRoute } from "./routes/labels";
import { languageRoute } from "./routes/language";
import { loginRoute } from "./routes/login";
import { memberDevicesRoute } from "./routes/member-devices";
import { myPostRoute } from "./routes/my-post";
import { newWorkspaceRoute } from "./routes/new-workspace";
import { pairAppRoute } from "./routes/pair-app";
import { passwordRoute } from "./routes/password";
import { passwordResetRoute } from "./routes/password-reset";
import { membersRedirectRoute, peopleRoute, personsRedirectRoute } from "./routes/people";
import { personDetailRoute } from "./routes/people-detail";
import { postRoute } from "./routes/post";
import { postAccessRoute } from "./routes/post-access";
import { recoverySheetRoute } from "./routes/recovery-sheet";
import { rootRoute } from "./routes/root";
import { newRuleRoute, ruleRoute } from "./routes/rule-editor";
import { scanFolderRoute } from "./routes/scan-folder";
import { searchRoute } from "./routes/search";
import { securityRoute } from "./routes/security";
import { serverAuditLogRoute } from "./routes/server-audit-log";
import { serverExternalAccessRoute } from "./routes/server-external-access";
import { sessionsRoute } from "./routes/sessions";
import { settingsRoute } from "./routes/settings";
import { setupRoute } from "./routes/setup";
import { setupSummaryRoute } from "./routes/setup-summary";
import { tasksRoute } from "./routes/tasks";
import { trashRoute } from "./routes/trash";
import { visibilityRoute } from "./routes/visibility";
import { workspaceRoute } from "./routes/workspace";
import { workspacesRoute } from "./routes/workspaces";

const routeTree = rootRoute.addChildren([
  homeRoute,
  workspacesRoute,
  setupRoute,
  loginRoute,
  pairAppRoute,
  invitationRoute,
  passwordResetRoute,
  sessionsRoute,
  serverAuditLogRoute,
  serverExternalAccessRoute,
  recoverySheetRoute,
  backupRoute,
  newWorkspaceRoute,
  passwordRoute,
  securityRoute,
  languageRoute,
  alertsRoute,
  workspaceRoute.addChildren([
    myPostRoute,
    tasksRoute,
    inboxRoute,
    archiveRoute,
    postRoute,
    trashRoute,
    searchRoute,
    documentRoute,
    duplicateRoute,
    peopleRoute,
    personDetailRoute,
    personsRedirectRoute,
    membersRedirectRoute,
    departmentsRoute,
    memberDevicesRoute,
    settingsRoute,
    auditLogRoute,
    visibilityRoute,
    postAccessRoute,
    setupSummaryRoute,
    labelsRoute,
    automationsRoute,
    aiRoute,
    scanFolderRoute,
    integrationsRoute,
    newRuleRoute,
    ruleRoute,
  ]),
]);

export function createAppRouter(queryClient: QueryClient, history?: RouterHistory) {
  return createRouter({ routeTree, history, context: { queryClient } });
}

declare module "@tanstack/react-router" {
  interface Register {
    router: ReturnType<typeof createAppRouter>;
  }
}
