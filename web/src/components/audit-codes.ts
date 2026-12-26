import { t } from "@lingui/core/macro";
import { subjectName } from "./ai-exception-words";
import { presetName } from "./ai-outgoing";

/**
 * The closed list of what the log records, in the order of the server's list, with a Dutch
 * label each. A code the web does not know yet (a newer server) shows the label the server
 * sent with the row.
 */
/** What the server log holds: accounts, sessions, devices and server settings. */
export const SERVER_CODES = [
  "sign_in_succeeded",
  "sign_in_failed",
  "sign_in_locked_out",
  "second_factor_added",
  "second_factor_removed",
  "second_factor_cleared",
  "second_factor_recovery_used",
  "second_factor_recovery_renewed",
  "password_changed",
  "password_reset_created",
  "session_ended",
  "device_paired",
  "device_revoked",
  "device_expired",
  "server_admin_granted",
  "server_admin_revoked",
  "recovery_sheet_viewed",
  "backup_requested",
  "sso_settings_changed",
  "workspace_created",
] as const;

/** What a workspace log holds: members, settings, rules, labels, people, exports and the trash. */
export const WORKSPACE_CODES = [
  "invitation_created",
  "invitation_revoked",
  "invitation_accepted",
  "member_role_changed",
  "member_removed",
  "member_left",
  "workspace_setting_changed",
  "workspace_preset_applied",
  "post_sorter_changed",
  "rule_created",
  "rule_changed",
  "rule_deleted",
  "rule_run",
  "label_deleted",
  "person_deleted",
  "person_created",
  "person_manager_set",
  "person_manager_cleared",
  "visibility_changed",
  "person_linked",
  "person_unlinked",
  "department_member_added",
  "department_member_removed",
  "department_lead_changed",
  "emergency_access_switched_on",
  "emergency_access_switched_off",
  "emergency_access_used",
  "export_created",
  "export_downloaded",
  "document_trashed",
  "document_restored",
  "document_purged",
  "retention_changed",
  "retention_default_changed",
  "label_retention_changed",
  "retention_backfill_run",
  "post_grant_created",
  "post_grant_changed",
  "post_grant_ended",
  "post_grant_suspended",
  "integration_created",
  "integration_changed",
  "integration_deleted",
  "integration_consent_given",
  "document_sent",
  "label_ai_exclusion_changed",
  "ai_privacy_changed",
  "ai_exclusion_changed",
  "ai_exclusion_names_changed",
] as const;

export const AUDIT_CODES = [...SERVER_CODES, ...WORKSPACE_CODES] as const;

export type AuditCodeName = (typeof AUDIT_CODES)[number];

function isKnown(code: string): code is AuditCodeName {
  return (AUDIT_CODES as readonly string[]).includes(code);
}

function knownLabel(code: AuditCodeName): string {
  switch (code) {
    case "sign_in_succeeded":
      return t`Ingelogd`;
    case "sign_in_failed":
      return t`Inloggen mislukt`;
    case "sign_in_locked_out":
      return t`Inloggen tijdelijk geblokkeerd`;
    case "second_factor_added":
      return t`Tweestapsverificatie aangezet`;
    case "second_factor_removed":
      return t`Tweestapsverificatie uitgezet`;
    case "second_factor_cleared":
      return t`Tweestapsverificatie gewist door beheerder`;
    case "second_factor_recovery_used":
      return t`Herstelcode gebruikt`;
    case "second_factor_recovery_renewed":
      return t`Nieuwe herstelcodes`;
    case "password_changed":
      return t`Wachtwoord gewijzigd`;
    case "password_reset_created":
      return t`Herstellink gemaakt`;
    case "session_ended":
      return t`Uitgelogd`;
    case "device_paired":
      return t`Apparaat gekoppeld`;
    case "device_revoked":
      return t`Apparaat ontkoppeld`;
    case "device_expired":
      return t`Apparaat verlopen`;
    case "server_admin_granted":
      return t`Serverbeheerder gemaakt`;
    case "server_admin_revoked":
      return t`Geen serverbeheerder meer`;
    case "recovery_sheet_viewed":
      return t`Herstelblad bekeken`;
    case "backup_requested":
      return t`Back-up gevraagd`;
    case "sso_settings_changed":
      return t`Instellingen voor inloggen via organisatie gewijzigd`;
    case "workspace_created":
      return t`Werkruimte gemaakt`;
    case "invitation_created":
      return t`Uitnodiging gemaakt`;
    case "invitation_revoked":
      return t`Uitnodiging ingetrokken`;
    case "invitation_accepted":
      return t`Uitnodiging aangenomen`;
    case "member_role_changed":
      return t`Rol gewijzigd`;
    case "member_removed":
      return t`Lid verwijderd`;
    case "member_left":
      return t`Lid vertrokken`;
    case "workspace_setting_changed":
      return t`Instelling gewijzigd`;
    case "workspace_preset_applied":
      return t`Standaard Thuis of Organisatie overgenomen`;
    case "post_sorter_changed":
      return t`Verdeelt post gewijzigd`;
    case "rule_created":
      return t`Regel gemaakt`;
    case "rule_changed":
      return t`Regel gewijzigd`;
    case "rule_deleted":
      return t`Regel verwijderd`;
    case "rule_run":
      return t`Regel met de hand uitgevoerd`;
    case "label_deleted":
      return t`Label verwijderd`;
    case "person_deleted":
      return t`Persoon verwijderd`;
    case "person_created":
      return t`Persoon toegevoegd`;
    case "person_manager_set":
      return t`Beheerd door ingesteld`;
    case "person_manager_cleared":
      return t`Beheerd door beëindigd`;
    case "visibility_changed":
      return t`Zichtbaarheid gewijzigd`;
    case "person_linked":
      return t`Persoon gekoppeld aan een account`;
    case "person_unlinked":
      return t`Persoon losgekoppeld van een account`;
    case "department_member_added":
      return t`Lid aan afdeling toegevoegd`;
    case "department_member_removed":
      return t`Lid uit afdeling gehaald`;
    case "department_lead_changed":
      return t`Leidinggevende van afdeling gewijzigd`;
    case "emergency_access_switched_on":
      return t`Noodtoegang aangezet`;
    case "emergency_access_switched_off":
      return t`Noodtoegang uitgezet`;
    case "emergency_access_used":
      return t`Noodtoegang gebruikt`;
    case "export_created":
      return t`Export gemaakt`;
    case "export_downloaded":
      return t`Export gedownload`;
    case "document_trashed":
      return t`Brief naar de prullenbak`;
    case "document_restored":
      return t`Brief teruggezet`;
    case "document_purged":
      return t`Brief definitief verwijderd`;
    case "retention_changed":
      return t`Bewaren tot gewijzigd`;
    case "retention_default_changed":
      return t`Standaard bewaartermijn gewijzigd`;
    case "label_retention_changed":
      return t`Bewaartermijn van een label gewijzigd`;
    case "retention_backfill_run":
      return t`Bewaartermijn toegepast op bestaande brieven`;
    case "post_grant_created":
      return t`Toegang tot post gegeven`;
    case "post_grant_changed":
      return t`Toegang tot post gewijzigd`;
    case "post_grant_ended":
      return t`Toegang tot post beëindigd`;
    case "post_grant_suspended":
      return t`Toegang tot post gepauzeerd`;
    case "integration_created":
      return t`Koppeling toegevoegd`;
    case "integration_changed":
      return t`Koppeling gewijzigd`;
    case "integration_deleted":
      return t`Koppeling verwijderd`;
    case "integration_consent_given":
      return t`Toestemming voor koppeling gegeven`;
    case "document_sent":
      return t`Brief verstuurd naar een koppeling`;
    case "label_ai_exclusion_changed":
      return t`Nooit naar AI van een label gewijzigd`;
    case "ai_privacy_changed":
      return t`Privacy van AI gewijzigd`;
    case "ai_exclusion_changed":
      return t`Nooit naar AI gewijzigd`;
    case "ai_exclusion_names_changed":
      return t`Namen bij Nooit naar AI gewijzigd`;
  }
}

/** A privacy category of the AI (`ai_privacy_changed`), as the AI page names its switch. */
function privacyCategoryLabel(category: string): string {
  switch (category) {
    case "names":
      return t`Namen`;
    case "addresses":
      return t`Adressen en postcodes`;
    case "contact":
      return t`Telefoonnummers en e-mailadressen`;
    case "numbers":
      return t`Nummers`;
    case "label_names":
      return t`Namen van labels meesturen`;
    default:
      return category;
  }
}

/** A switch of the AI in `workspace_setting_changed`; "" for any other setting. */
function aiSettingLabel(setting: string | undefined): string {
  switch (setting) {
    case "ai_task_summary":
      return t`Samenvatting door AI`;
    case "ai_task_actions":
      return t`Taken en termijnen door AI`;
    case "ai_task_payment":
      return t`Betaalgegevens door AI`;
    case "ai_task_persons":
      return t`Personen herkennen door AI`;
    case "ai_paused":
      return t`AI op pauze`;
    default:
      return "";
  }
}

/** What a choice "Nooit naar AI" is about: the log never says which person or sender. */
function exclusionLabel(kind: string | undefined, code: string | undefined): string {
  switch (kind) {
    case "person":
      return t`Een persoon`;
    case "sender":
      return t`Een afzender`;
    case "subject": {
      const subject = subjectName(code ?? "");
      return t`Onderwerp ${subject}`;
    }
    case "source":
      return t`Scanmap`;
    default:
      return "";
  }
}

/**
 * What a row changed to, from its values, where the code has words for them; "" otherwise.
 * `ai_privacy_changed`: the preset chosen (and the notice agreed to), or one category
 * switched on or off. `workspace_setting_changed`: a task of the AI or its pause, on or off.
 * `ai_exclusion_changed`: the kind of choice (and which subject), on or off.
 * `ai_exclusion_names_changed`: why the names of a person on the list count differently now.
 */
export function auditDetail(code: string, values: Record<string, string>): string {
  if (code === "workspace_setting_changed") {
    const name = aiSettingLabel(values.setting);
    if (!name) return "";
    return values.value === "true" ? t`${name}: aan` : t`${name}: uit`;
  }
  if (code === "ai_exclusion_changed") {
    const name = exclusionLabel(values.kind, values.code);
    if (!name) return "";
    return values.on === "true" ? t`${name}: nooit naar AI aan` : t`${name}: nooit naar AI uit`;
  }
  if (code === "ai_exclusion_names_changed") {
    if (values.reason === "renamed")
      return t`Een persoon op de lijst heeft een andere naam of andere naamvarianten`;
    if (values.reason === "namesake")
      return t`Nieuwe of gewijzigde naam: iemand anders heeft een voornaam of achternaam van een persoon op de lijst`;
    return "";
  }
  if (code !== "ai_privacy_changed") return "";
  const preset = values.preset;
  if (preset) {
    const name = presetName(preset);
    const version = values.notice_version;
    return version ? t`Naar ${name} (akkoord op uitleg ${version})` : t`Naar ${name}`;
  }
  const category = values.category;
  if (category) {
    const name = privacyCategoryLabel(category);
    return values.on === "true" ? t`${name}: aan` : t`${name}: uit`;
  }
  return "";
}

/** The Dutch label of an event code; `fallback` (the server's label) for an unknown one. */
export function auditLabel(code: string, fallback: string): string {
  return isKnown(code) ? knownLabel(code) : fallback || code;
}

/** Who did it, for a row without a name: the kind of actor. */
export function actorKindLabel(kind: string): string {
  if (kind === "user") return t`Gebruiker`;
  if (kind === "device") return t`Apparaat`;
  if (kind === "system") return t`Systeem`;
  if (kind === "sso") return t`Inloggen via organisatie`;
  return kind;
}

/** What it was about, for a row without a name (a label, a rule, a document keeps only its id). */
export function targetKindLabel(kind: string): string {
  switch (kind) {
    case "user":
      return t`Gebruiker`;
    case "invitation":
      return t`Uitnodiging`;
    case "device":
      return t`Apparaat`;
    case "session":
      return t`Sessie`;
    case "rule":
      return t`Regel`;
    case "label":
      return t`Label`;
    case "person":
      return t`Persoon`;
    case "document":
      return t`Document`;
    case "workspace":
      return t`Werkruimte`;
    case "export":
      return t`Export`;
    case "integration":
      return t`Koppeling`;
    default:
      return kind;
  }
}
