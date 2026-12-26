"""The closed list of what the audit log records (spec 1d, D 11).

A code is added here, with its allowed values, before any service may write it. A
row never holds a letter's sender, summary, text or a label name: rows about labels
and rules carry ids only, because a rule's name can hold a label name.
"""

from django.db import models
from django.utils.translation import gettext_lazy as _


class AuditCode(models.TextChoices):
    # Server: accounts, sessions, devices, server settings.
    SIGN_IN_SUCCEEDED = "sign_in_succeeded", _("Ingelogd")
    SIGN_IN_FAILED = "sign_in_failed", _("Inloggen mislukt")
    SIGN_IN_LOCKED_OUT = "sign_in_locked_out", _("Inloggen tijdelijk geblokkeerd")
    SECOND_FACTOR_ADDED = "second_factor_added", _("Tweestapsverificatie aangezet")
    SECOND_FACTOR_REMOVED = "second_factor_removed", _("Tweestapsverificatie uitgezet")
    SECOND_FACTOR_CLEARED = "second_factor_cleared", _("Tweestapsverificatie gewist door beheerder")
    SECOND_FACTOR_RECOVERY_USED = "second_factor_recovery_used", _("Herstelcode gebruikt")
    SECOND_FACTOR_RECOVERY_RENEWED = "second_factor_recovery_renewed", _("Nieuwe herstelcodes")
    PASSWORD_CHANGED = "password_changed", _("Wachtwoord gewijzigd")
    PASSWORD_RESET_CREATED = "password_reset_created", _("Herstellink gemaakt")
    SESSION_ENDED = "session_ended", _("Uitgelogd")
    DEVICE_PAIRED = "device_paired", _("Apparaat gekoppeld")
    DEVICE_REVOKED = "device_revoked", _("Apparaat ontkoppeld")
    DEVICE_EXPIRED = "device_expired", _("Apparaat verlopen")
    SERVER_ADMIN_GRANTED = "server_admin_granted", _("Serverbeheerder gemaakt")
    SERVER_ADMIN_REVOKED = "server_admin_revoked", _("Geen serverbeheerder meer")
    # The recovery sheet (with the master key) was shown to a server admin; no values.
    RECOVERY_SHEET_VIEWED = "recovery_sheet_viewed", _("Herstelblad bekeken")
    # "Nu back-uppen" in the web interface; no values (the run's id is in the back-up status).
    BACKUP_REQUESTED = "backup_requested", _("Back-up gevraagd")
    SSO_SETTINGS_CHANGED = (
        "sso_settings_changed",
        _("Instellingen voor inloggen via organisatie gewijzigd"),
    )
    # A workspace made on the server (`manage.py create_workspace`, S 5.2).
    WORKSPACE_CREATED = "workspace_created", _("Werkruimte gemaakt")
    # Workspace: members, settings, rules, labels, people, private post, exports.
    INVITATION_CREATED = "invitation_created", _("Uitnodiging gemaakt")
    INVITATION_REVOKED = "invitation_revoked", _("Uitnodiging ingetrokken")
    INVITATION_ACCEPTED = "invitation_accepted", _("Uitnodiging aangenomen")
    MEMBER_ROLE_CHANGED = "member_role_changed", _("Rol gewijzigd")
    MEMBER_REMOVED = "member_removed", _("Lid verwijderd")
    MEMBER_LEFT = "member_left", _("Lid vertrokken")
    WORKSPACE_SETTING_CHANGED = "workspace_setting_changed", _("Instelling gewijzigd")
    WORKSPACE_PRESET_APPLIED = (
        "workspace_preset_applied",
        _("Standaard Thuis of Organisatie overgenomen"),
    )
    POST_SORTER_CHANGED = "post_sorter_changed", _("Verdeelt post gewijzigd")
    RULE_CREATED = "rule_created", _("Regel gemaakt")
    RULE_CHANGED = "rule_changed", _("Regel gewijzigd")
    RULE_DELETED = "rule_deleted", _("Regel verwijderd")
    RULE_RUN = "rule_run", _("Regel met de hand uitgevoerd")
    LABEL_DELETED = "label_deleted", _("Label verwijderd")
    PERSON_DELETED = "person_deleted", _("Persoon verwijderd")
    # Mensen: a person (or department) added by hand; every person has an account slot.
    PERSON_CREATED = "person_created", _("Persoon toegevoegd")
    # "Beheerd door": a member reads the post of a person without an account (slice C).
    PERSON_MANAGER_SET = "person_manager_set", _("Beheerd door ingesteld")
    PERSON_MANAGER_CLEARED = "person_manager_cleared", _("Beheerd door beëindigd")
    VISIBILITY_CHANGED = "visibility_changed", _("Zichtbaarheid gewijzigd")
    PERSON_LINKED = "person_linked", _("Persoon gekoppeld aan een account")
    PERSON_UNLINKED = "person_unlinked", _("Persoon losgekoppeld van een account")
    DEPARTMENT_MEMBER_ADDED = "department_member_added", _("Lid aan afdeling toegevoegd")
    DEPARTMENT_MEMBER_REMOVED = "department_member_removed", _("Lid uit afdeling gehaald")
    DEPARTMENT_LEAD_CHANGED = "department_lead_changed", _("Leidinggevende van afdeling gewijzigd")
    EMERGENCY_ACCESS_SWITCHED_ON = "emergency_access_switched_on", _("Noodtoegang aangezet")
    EMERGENCY_ACCESS_SWITCHED_OFF = "emergency_access_switched_off", _("Noodtoegang uitgezet")
    EMERGENCY_ACCESS_USED = "emergency_access_used", _("Noodtoegang gebruikt")
    EXPORT_CREATED = "export_created", _("Export gemaakt")
    EXPORT_DOWNLOADED = "export_downloaded", _("Export gedownload")
    # The trash: a letter's id only, never its sender, summary or text.
    DOCUMENT_TRASHED = "document_trashed", _("Brief naar de prullenbak")
    DOCUMENT_RESTORED = "document_restored", _("Brief teruggezet")
    DOCUMENT_PURGED = "document_purged", _("Brief definitief verwijderd")
    # "Bewaren tot" set, moved or taken away: the date only, the document by its id.
    RETENTION_CHANGED = "retention_changed", _("Bewaren tot gewijzigd")
    # The default retention (spec S 9.1): the workspace's years, a label's years, and the one
    # run that gives the existing letters their date. Counts and years only, never a letter.
    RETENTION_DEFAULT_CHANGED = "retention_default_changed", _("Standaard bewaartermijn gewijzigd")
    LABEL_RETENTION_CHANGED = "label_retention_changed", _("Bewaartermijn van een label gewijzigd")
    RETENTION_BACKFILL_RUN = (
        "retention_backfill_run",
        _("Bewaartermijn toegepast op bestaande brieven"),
    )
    # "Toegang tot je post" (spec 2026-12-09 S 7): the person by name, the receiver as the
    # value `member`; never a letter, sender, subject or label.
    POST_GRANT_CREATED = "post_grant_created", _("Toegang tot post gegeven")
    POST_GRANT_CHANGED = "post_grant_changed", _("Toegang tot post gewijzigd")
    POST_GRANT_ENDED = "post_grant_ended", _("Toegang tot post beëindigd")
    # Every open grant pauses when a back-up is restored (B13); written afterwards by the
    # bookkeeping job, as the system (the restore step itself runs before any service).
    POST_GRANT_SUSPENDED = "post_grant_suspended", _("Toegang tot post gepauzeerd")
    # Koppelingen (export-integration spec S 7, S 14): the integration by its id only (its
    # name is the administrator's word), never its address, secret or certificate.
    INTEGRATION_CREATED = "integration_created", _("Koppeling toegevoegd")
    INTEGRATION_CHANGED = "integration_changed", _("Koppeling gewijzigd")
    INTEGRATION_DELETED = "integration_deleted", _("Koppeling verwijderd")
    INTEGRATION_CONSENT_GIVEN = "integration_consent_given", _("Toestemming voor koppeling gegeven")
    # A member's own "Naar Paperless": the letter by its id, the kind of the integration
    # only (a rule's sends are in the letter's history, not one row each).
    DOCUMENT_SENT = "document_sent", _("Brief verstuurd naar een koppeling")
    # A label's "nooit naar AI" switched on or off (AI privacy): the label by its id only.
    LABEL_AI_EXCLUSION_CHANGED = (
        "label_ai_exclusion_changed",
        _("Nooit naar AI van een label gewijzigd"),
    )
    # The AI privacy preset or one of its categories changed (AI privacy, PR B2).
    AI_PRIVACY_CHANGED = "ai_privacy_changed", _("Privacy van AI gewijzigd")
    # A person, sender, subject or the scan folder put on "Nooit naar AI" or taken off it (AI
    # and privacy, part B): never which person or sender, neither by name nor by id.
    AI_EXCLUSION_CHANGED = "ai_exclusion_changed", _("Nooit naar AI gewijzigd")
    # The names changed by which a person on "Nooit naar AI" is found, not the choice itself:
    # never whose, neither by name nor by id.
    AI_EXCLUSION_NAMES_CHANGED = (
        "ai_exclusion_names_changed",
        _("Namen bij Nooit naar AI gewijzigd"),
    )


class ActorKind(models.TextChoices):
    USER = "user", _("Gebruiker")
    DEVICE = "device", _("Apparaat")
    SYSTEM = "system", _("Systeem")
    SSO = "sso", _("Inloggen via organisatie")


class TargetKind(models.TextChoices):
    USER = "user", _("Gebruiker")
    INVITATION = "invitation", _("Uitnodiging")
    DEVICE = "device", _("Apparaat")
    SESSION = "session", _("Sessie")
    RULE = "rule", _("Regel")
    LABEL = "label", _("Label")
    PERSON = "person", _("Persoon")
    DOCUMENT = "document", _("Document")
    WORKSPACE = "workspace", _("Werkruimte")
    EXPORT = "export", _("Export")
    INTEGRATION = "integration", _("Koppeling")


# Targets whose row keeps a name: people and accounts (the name as it was then), a
# phone's name, an invitation's invitee and the workspace. Every other kind (a label,
# a rule, a document, an export, a session) is an id only: their names can hold a label
# name or a letter's subject.
NAMED_TARGETS: frozenset[str] = frozenset(
    {
        TargetKind.USER,
        TargetKind.PERSON,
        TargetKind.INVITATION,
        TargetKind.DEVICE,
        TargetKind.WORKSPACE,
    }
)

_NONE: frozenset[str] = frozenset()

# The only value keys a row of each code may carry. Values are plain text, numbers or
# flags (a role, a reason, a count), never content.
ALLOWED_VALUES: dict[AuditCode, frozenset[str]] = {
    # via: password, setup, invitation, reset; second_factor: totp, recovery_code, none,
    # sso (how the second step was passed).
    AuditCode.SIGN_IN_SUCCEEDED: frozenset({"via", "second_factor"}),
    # step: password, second_factor, recovery_code (a row without it is a password).
    AuditCode.SIGN_IN_FAILED: frozenset({"step"}),
    # via: password (signing in), password_change (wrong current passwords), invitation
    # (accepting with an existing account), reauthenticate (typing the password again),
    # second_factor (wrong codes), second_factor_remove and second_factor_clear (the
    # password typed to remove or clear a second factor).
    AuditCode.SIGN_IN_LOCKED_OUT: frozenset({"via"}),
    # replaced: the new factor replaces an older one (a new phone).
    AuditCode.SECOND_FACTOR_ADDED: frozenset({"replaced"}),
    AuditCode.SECOND_FACTOR_REMOVED: _NONE,
    # via: admin, command; devices_revoked: how many paired devices were unpaired.
    AuditCode.SECOND_FACTOR_CLEARED: frozenset({"via", "devices_revoked"}),
    # left: the recovery codes still unused. Never a code itself.
    AuditCode.SECOND_FACTOR_RECOVERY_USED: frozenset({"left"}),
    AuditCode.SECOND_FACTOR_RECOVERY_RENEWED: _NONE,
    # via: self, reset, command; reset_by: the id of the reset link's maker (via reset).
    AuditCode.PASSWORD_CHANGED: frozenset({"via", "reset_by"}),
    AuditCode.PASSWORD_RESET_CREATED: _NONE,
    # reason: self, admin, password_changed, reset, deactivated, second_factor_required
    # (the grace period ended), second_factor_cleared, second_factor_added (set up or a new
    # phone: the other sessions end), second_factor_removed.
    AuditCode.SESSION_ENDED: frozenset({"count", "reason"}),
    # via: code, proof.
    AuditCode.DEVICE_PAIRED: frozenset({"via"}),
    AuditCode.DEVICE_REVOKED: _NONE,
    AuditCode.DEVICE_EXPIRED: _NONE,
    AuditCode.SERVER_ADMIN_GRANTED: _NONE,
    AuditCode.SERVER_ADMIN_REVOKED: _NONE,
    AuditCode.RECOVERY_SHEET_VIEWED: _NONE,
    AuditCode.BACKUP_REQUESTED: _NONE,
    AuditCode.SSO_SETTINGS_CHANGED: _NONE,
    # kind: home or business.
    AuditCode.WORKSPACE_CREATED: frozenset({"kind"}),
    AuditCode.INVITATION_CREATED: frozenset({"role", "expires_in_days"}),
    # reason: admin, renewed, creator_lost_role, member_removed, superseded,
    # person_archived, replaced (a newer link for the same person), person_unlinked,
    # person_deleted, second_factor_cleared (the maker's factor was cleared).
    AuditCode.INVITATION_REVOKED: frozenset({"reason"}),
    AuditCode.INVITATION_ACCEPTED: frozenset({"role", "new_account", "account_reactivated"}),
    AuditCode.MEMBER_ROLE_CHANGED: frozenset({"from", "to"}),
    AuditCode.MEMBER_REMOVED: frozenset({"account_deactivated"}),
    AuditCode.MEMBER_LEFT: frozenset({"account_deactivated"}),
    AuditCode.WORKSPACE_SETTING_CHANGED: frozenset({"setting", "value"}),
    # preset: home or business, the kind whose values were taken.
    AuditCode.WORKSPACE_PRESET_APPLIED: frozenset({"preset"}),
    # value: whether the member now sorts post.
    AuditCode.POST_SORTER_CHANGED: frozenset({"member", "value"}),
    AuditCode.RULE_CREATED: _NONE,
    AuditCode.RULE_CHANGED: _NONE,
    AuditCode.RULE_DELETED: _NONE,
    # count: how many letters a run on chosen letters was asked for.
    AuditCode.RULE_RUN: frozenset({"count"}),
    AuditCode.LABEL_DELETED: _NONE,
    AuditCode.PERSON_DELETED: _NONE,
    AuditCode.PERSON_CREATED: _NONE,
    # member: the name of the member who manages (or managed) the post.
    AuditCode.PERSON_MANAGER_SET: frozenset({"member"}),
    AuditCode.PERSON_MANAGER_CLEARED: frozenset({"member"}),
    # A share added or removed is a visibility change with `share` and `member`.
    AuditCode.VISIBILITY_CHANGED: frozenset({"visibility", "origin", "share", "member"}),
    AuditCode.PERSON_LINKED: _NONE,
    AuditCode.PERSON_UNLINKED: _NONE,
    AuditCode.DEPARTMENT_MEMBER_ADDED: frozenset({"member"}),
    AuditCode.DEPARTMENT_MEMBER_REMOVED: frozenset({"member"}),
    # value: whether the member is now a lead.
    AuditCode.DEPARTMENT_LEAD_CHANGED: frozenset({"member", "value"}),
    AuditCode.EMERGENCY_ACCESS_SWITCHED_ON: _NONE,
    AuditCode.EMERGENCY_ACCESS_SWITCHED_OFF: _NONE,
    AuditCode.EMERGENCY_ACCESS_USED: frozenset({"reason", "document_count"}),
    # scope: mine (a member's own post) or all (an admin's everything they may read).
    AuditCode.EXPORT_CREATED: frozenset({"document_count", "scope"}),
    AuditCode.EXPORT_DOWNLOADED: _NONE,
    # reason: user, duplicate.
    AuditCode.DOCUMENT_TRASHED: frozenset({"reason"}),
    AuditCode.DOCUMENT_RESTORED: _NONE,
    # reason: admin, emptied, expired.
    AuditCode.DOCUMENT_PURGED: frozenset({"reason"}),
    # until: the new date (ISO), empty when it was taken away.
    AuditCode.RETENTION_CHANGED: frozenset({"until"}),
    # years: the new term, 0 when the default was switched off.
    AuditCode.RETENTION_DEFAULT_CHANGED: frozenset({"years"}),
    # years: the label's new term, 0 when it was taken away.
    AuditCode.LABEL_RETENTION_CHANGED: frozenset({"years"}),
    # count: the letters that got or kept a longer date in this run.
    AuditCode.RETENTION_BACKFILL_RUN: frozenset({"count"}),
    # member: the receiver's name; level: see or handle; until: the end (ISO date), empty
    # for none; private: whether private post is in it; by: person or admin (who gave it).
    AuditCode.POST_GRANT_CREATED: frozenset({"member", "level", "until", "private", "by"}),
    AuditCode.POST_GRANT_CHANGED: frozenset({"member", "level", "until"}),
    # reason: person, grantee, admin, expired, member_removed, person_deleted,
    # person_activated, person_unlinked.
    AuditCode.POST_GRANT_ENDED: frozenset({"member", "reason"}),
    # reason: restore.
    AuditCode.POST_GRANT_SUSPENDED: frozenset({"member", "reason"}),
    # kind: paperless or webhook.
    AuditCode.INTEGRATION_CREATED: frozenset({"kind"}),
    # setting: which one changed (name, address, plain_http, ca_pem, secret), one row each;
    # never its value.
    AuditCode.INTEGRATION_CHANGED: frozenset({"setting"}),
    AuditCode.INTEGRATION_DELETED: frozenset({"kind"}),
    AuditCode.INTEGRATION_CONSENT_GIVEN: frozenset({"kind"}),
    # integration_kind: paperless.
    AuditCode.DOCUMENT_SENT: frozenset({"integration_kind"}),
    # on: whether the label is now kept from the AI.
    AuditCode.LABEL_AI_EXCLUSION_CHANGED: frozenset({"on"}),
    # One row per change: `preset` (masked, strict or full) with `notice_version` when an
    # administrator agreed to the notice for `full`; or `category` (names, addresses,
    # contact, numbers) with `on`.
    AuditCode.AI_PRIVACY_CHANGED: frozenset({"preset", "notice_version", "category", "on"}),
    # kind: person, sender, subject or source; code: which subject, or watch_folder (never set
    # for a person or sender); on: whether it is now kept from the AI.
    AuditCode.AI_EXCLUSION_CHANGED: frozenset({"kind", "code", "on"}),
    # reason: renamed (the name or variants of a listed person changed) or namesake (somebody
    # else now has a name of a listed person, so that name counts less).
    AuditCode.AI_EXCLUSION_NAMES_CHANGED: frozenset({"reason"}),
}
