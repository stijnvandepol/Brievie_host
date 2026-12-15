"""Integrations, the consent per address and the outbox (export-integration spec S 5.3-5.5,
S 7.1, S 11)."""

from typing import ClassVar

from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy as _

from apps.common.models import WorkspaceModel


class Integration(WorkspaceModel):
    """Where a workspace's letters may be sent: a Paperless-ngx instance or a webhook.

    Admin only. Letters go out only while `consented_address` equals `address`; only
    `apps.integrations.settings_service.configure` writes it. The secret (a Paperless token,
    a webhook secret) is sealed with the workspace key and bound to this workspace, this
    integration and this address (`settings_service.secret_aad`): it never leaves in a
    response, a log line or an audit row."""

    class Kind(models.TextChoices):
        PAPERLESS = "paperless", _("Paperless")
        WEBHOOK = "webhook", _("Webhook")

    class State(models.TextChoices):
        ACTIVE = "active", _("Werkt")
        # Stopped by Brievie: its owner is no longer an administrator (S 5.6).
        PAUSED = "paused", _("Gestopt")
        # The receiver refuses for good (a wrong token); `failure_code` says why.
        BROKEN = "broken", _("Werkt niet")

    kind = models.CharField(max_length=20, choices=Kind.choices)
    # The administrator's own word ("Paperless thuis"), BSN-masked; never in the audit log.
    name = models.CharField(max_length=100)
    address = models.CharField(max_length=2048)
    # The address somebody agreed to send letters to; "" = no consent in force.
    consented_address = models.CharField(max_length=2048, blank=True, default="")
    sealed_secret = models.BinaryField(null=True, blank=True)
    # "Zonder https (alleen op je eigen netwerk)": http only to private addresses.
    plain_http = models.BooleanField(default=False)
    # A certificate of the receiver's own CA (PEM), not secret; "" = the system bundle.
    ca_pem = models.TextField(blank=True, default="")
    # The administrator who gave the consent: a rule's delivery runs as them (S 5.6).
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    state = models.CharField(max_length=10, choices=State.choices, default=State.ACTIVE)
    failure_code = models.CharField(max_length=40, blank=True, default="")
    last_success_at = models.DateTimeField(null=True, blank=True)
    # The last delivery's failure since the last success (a code, never a body), shown on
    # the Koppelingen page; "" after a success. Written by the delivery job.
    last_failure_code = models.CharField(max_length=40, blank=True, default="")
    last_failure_at = models.DateTimeField(null=True, blank=True)
    # "Verbinding testen" (a courier job): its code ("" = it answered 2xx) and when; null
    # before the first test.
    last_test_code = models.CharField(max_length=40, blank=True, default="")
    last_test_at = models.DateTimeField(null=True, blank=True)
    # The consent in force (`OutboundConsentEvent.id`); null without one. Written only by
    # `settings_service`, with `consented_address`. A delivery keeps the one it was queued
    # under and is skipped when another is in force by its turn (review of PR #127, M10).
    consent_id = models.UUIDField(null=True, blank=True)
    # Per kind, closed keys (the kinds' own slices add them).
    options = models.JSONField(default=dict, blank=True)

    def __str__(self) -> str:
        return f"{self.kind} integration {self.id}"


class OutboundConsentEvent(WorkspaceModel):
    """One consent decision about an address: given, or taken back.

    The history: the application only adds rows (a migration revokes UPDATE and DELETE from
    `brievie_app`), so it has no foreign key that a delete elsewhere would have to change.
    The state in force is `Integration.consented_address`. The full address is not kept
    here (a webhook's path can hold a token): its host, port and SHA-256."""

    class Kind(models.TextChoices):
        PAPERLESS = "paperless", _("Paperless")
        WEBHOOK = "webhook", _("Webhook")
        MAIL = "mail", _("Mail")

    # The integration (or mail account) the consent was for; no key, see above.
    integration_id = models.UUIDField()
    kind = models.CharField(max_length=20, choices=Kind.choices)
    host = models.CharField(max_length=253)
    port = models.PositiveIntegerField()
    address_sha256 = models.CharField(max_length=64)
    granted = models.BooleanField()
    # The version of the notice the actor read (`settings_service.NOTICE_VERSION`).
    notice_version = models.PositiveSmallIntegerField()
    # Null for the command line; no key, see above.
    actor_id = models.UUIDField(null=True, blank=True)
    actor_label = models.CharField(max_length=50)

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["workspace", "integration_id", "-created_at"],
                name="integrations_consent_latest",
            ),
        ]

    def __str__(self) -> str:
        return f"consent {'given' if self.granted else 'taken back'} for {self.integration_id}"


class OutboundDelivery(WorkspaceModel):
    """One letter to send somewhere: the outbox row, retried by the `deliver` job.

    No payload is stored: the job builds it at send time from the letter as it is then, so
    a letter made private or put in the trash meanwhile is `skipped`, never sent. The row
    follows its letter (the visibility policies; a purge removes it) and is removed 30 days
    after it is done (`finished_at`)."""

    class Kind(models.TextChoices):
        PAPERLESS = "paperless", _("Paperless")
        WEBHOOK = "webhook", _("Webhook")
        MAIL = "mail", _("Mail")

    class Origin(models.TextChoices):
        # A member's own button (`sendDocument`, slice 5): runs as that member.
        MEMBER = "member", _("Lid")
        # A rule on the `confirmed` trigger: runs as the integration's owner.
        RULE = "rule", _("Regel")
        # A member ran a rule by hand ("Toepassen op ..."): runs as that member.
        RULE_RUN = "rule_run", _("Regel met de hand")

    class State(models.TextChoices):
        WAITING = "waiting", _("Wacht")
        SENT = "sent", _("Verstuurd")
        # The receiver took it but could not use it (a failed Paperless consumption).
        FAILED = "failed", _("Mislukt")
        GAVE_UP = "gave_up", _("Opgegeven")
        SKIPPED = "skipped", _("Overgeslagen")

    # Null for a mail (slice 6) and after the integration was removed.
    integration = models.ForeignKey(
        Integration, null=True, blank=True, on_delete=models.SET_NULL, related_name="deliveries"
    )
    document = models.ForeignKey(
        "documents.Document", on_delete=models.CASCADE, related_name="deliveries"
    )
    kind = models.CharField(max_length=20, choices=Kind.choices)
    state = models.CharField(max_length=10, choices=State.choices, default=State.WAITING)
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    failure_code = models.CharField(max_length=40, blank=True, default="")
    # Paperless's task or document id; "" for a webhook or a mail.
    remote_id = models.CharField(max_length=100, blank=True, default="")
    # Who caused it, and so whom the call runs as and which walls apply (S 5.6). Stored, not
    # read from an empty `started_by` (review of PR #127, M7): a member's delivery whose
    # account went stays a member's delivery, and is skipped.
    origin = models.CharField(max_length=10, choices=Origin.choices, default=Origin.MEMBER)
    # The member who asked or ran the rule; null for a rule on confirm (it runs as the
    # integration's owner).
    started_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    # The rule that queued it, and its name as it was (for the letter's history line
    # `sent_to`); null and "" for a member's own button.
    rule = models.ForeignKey(
        "rules.Rule", null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    rule_name = models.TextField(blank=True, default="")
    # The consent in force when it was queued (`Integration.consent_id`).
    consent_id = models.UUIDField(null=True, blank=True)
    # The member read "Deze brief is privé" and still sent it (only their own button).
    private_confirmed = models.BooleanField(default=False)
    # Set when an attempt is counted and about to call; cleared when its outcome is written.
    # Still set when a job finds the row again: that attempt was interrupted.
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    same_workspace_fields = ("integration", "document", "rule")

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            # At most one waiting delivery per letter and way out (S 5.5); `queue_delivery`
            # serialises the check for a sent one with an advisory lock.
            models.UniqueConstraint(
                fields=["integration", "document", "kind"],
                condition=models.Q(state="waiting"),
                name="integrations_delivery_one_waiting",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["integration", "state"],
                name="integrations_delivery_waiting",
                condition=models.Q(state="waiting"),
            ),
            models.Index(
                fields=["finished_at"],
                name="integrations_delivery_done",
                condition=models.Q(finished_at__isnull=False),
            ),
            models.Index(fields=["document", "-created_at"], name="integrations_delivery_letter"),
        ]

    def __str__(self) -> str:
        return f"{self.kind} delivery {self.id} ({self.state})"
