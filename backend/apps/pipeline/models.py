from collections.abc import Iterable
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models.base import ModelBase
from django.utils.translation import gettext_lazy as _

from apps.common.models import WorkspaceModel
from apps.pipeline.masking.lists import without_legal_form
from apps.pipeline.subjects import SUBJECTS

# The categories of the `masked` and `strict` presets (`apps.pipeline.masking.Category`),
# sorted. The BSN is no category: it is always masked.
PRIVACY_CATEGORIES: tuple[str, ...] = ("addresses", "contact", "names", "numbers")


def all_privacy_categories() -> list[str]:
    """The default of `AISettings.privacy_categories`: every category on."""
    return list(PRIVACY_CATEGORIES)


def default_ai_tasks() -> list[str]:
    """The default of `AISettings.tasks`: what the AI did for every workspace before the tasks
    could be switched off. Written out: a task a later version adds to `choices.AI_TASKS` is
    off until an administrator switches it on, so it never joins this list."""
    return ["summary", "actions", "payment", "persons"]


class AISettings(WorkspaceModel):
    """How a workspace has its documents read: not at all, or by an AI service."""

    class Mode(models.TextChoices):
        OFF = "off", _("Uit")
        EXTERNAL = "external", _("Externe dienst")
        LOCAL = "local", _("Op het eigen netwerk")

    class Privacy(models.TextChoices):
        """How much of a letter goes to an external AI service (AI privacy, PR B2)."""

        # Recognised names, addresses, contact details and numbers become tags.
        MASKED = "masked", _("Gemaskeerd")
        # Masked, a known sender becomes [AFZENDER], persons get roles; label names stay back
        # unless an administrator lets them go along.
        STRICT = "strict", _("Streng")
        # The whole text with only the BSN masked: what was sent before presets existed.
        FULL = "full", _("Volledig")

    class Api(models.TextChoices):
        OPENAI = "openai", _("OpenAI-compatibel")
        ANTHROPIC = "anthropic", _("Claude (Anthropic)")

    mode = models.CharField(max_length=10, choices=Mode.choices, default=Mode.OFF)
    # The kind of API at `base_url`: OpenAI-compatible chat completions or Claude's Messages API.
    api = models.CharField(max_length=20, choices=Api.choices, default=Api.OPENAI)
    # Base URL of the service, e.g. https://api.mistral.ai/v1 or https://api.anthropic.com
    base_url = models.CharField(max_length=300, blank=True, default="")
    model = models.CharField(max_length=100, blank=True, default="")
    # The API key, sealed with the workspace key.
    api_key_sealed = models.BinaryField(null=True, blank=True)
    # The external address somebody agreed to send letters to; "" = no consent in force.
    # Text only goes out while this equals `base_url`. The history is `AIConsentEvent`.
    consented_base_url = models.CharField(max_length=300, blank=True, default="")
    # The AI autopilot, both opt-in: put a letter under persons and labels itself, and
    # confirm it itself. Only in force while the mode is not `off` and the server allows it.
    auto_organise = models.BooleanField(default=False)
    auto_confirm = models.BooleanField(default=False)
    # The version of the autopilot notice an administrator last agreed to (0: never).
    # Rows from before version 2 hold 1: a rule's label is applied only from version 2.
    autopilot_notice_version = models.PositiveSmallIntegerField(default=0)
    # The version of the external service's notice the consent in force was given under
    # (`settings_service.EXTERNAL_NOTICE_VERSION` at that moment); 0 without one. Written
    # only by `settings_service`: `configure` when consent is granted, and
    # `configure_privacy` or `configure_tasks` when an administrator agrees to it again.
    # The send log records it.
    external_notice_version = models.PositiveSmallIntegerField(default=0)
    # The privacy preset for an external service, and the categories `masked` and `strict`
    # mask. A service on the own network reads the whole (BSN-masked) text whatever is
    # stored here. Written only by `settings_service.configure_privacy`, audited.
    privacy_preset = models.CharField(
        max_length=10, choices=Privacy.choices, default=Privacy.MASKED
    )
    privacy_categories = models.JSONField(default=all_privacy_categories)
    # Whether the names of the workspace's labels go along, to an external service and on the
    # own network. Another preset sets it to its default (off under `strict`); on under
    # `strict` it waits for notice 4 (`settings_service.STRICT_LABELS_FROM_NOTICE`). Written
    # with the preset, or as one of the choices (`settings_service.configure_tasks`).
    privacy_label_names = models.BooleanField(default=True)
    # What the AI is asked to do (codes of `choices.AI_TASKS`), for every kind of service.
    # Anything else than a list of codes asks for nothing. Written only by
    # `settings_service.configure_tasks`, audited.
    tasks = models.JSONField(default=default_ai_tasks)
    # Whether the AI is paused: nothing goes to it, and every choice stays.
    paused = models.BooleanField(default=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(fields=["workspace"], name="pipeline_aisettings_unique"),
        ]

    def __str__(self) -> str:
        return f"AI {self.mode} for {self.workspace_id}"


# The longest name of a sender, as typed and as folded.
SENDER_MAX_LENGTH = 200


class AIExclusion(WorkspaceModel):
    """One choice "Nooit naar AI": the post of a person, a sender, a subject or the scan folder
    goes to no AI service, also not on the own network (`apps.pipeline.exclusions`).

    A row means "Nooit", no row means "Naar AI". Only administrators see who and what stands
    here: nothing of a row belongs in a log line, an audit row or the send log.
    """

    class Kind(models.TextChoices):
        PERSON = "person"
        SENDER = "sender"
        SUBJECT = "subject"
        SOURCE = "source"

    class Rule(models.TextChoices):
        NEVER = "never"

    # The one code of the kind `source` (as `Document.Source`).
    WATCH_FOLDER: ClassVar[str] = "watch_folder"

    kind = models.CharField(max_length=10, choices=Kind.choices)
    # Exactly the field of its kind is filled. The choice goes when the person is deleted.
    person = models.ForeignKey(
        "people.Person", null=True, blank=True, on_delete=models.CASCADE, related_name="+"
    )
    # As it was typed: a short name counts only so (`choice_rules.names_sender`).
    sender = models.CharField(max_length=SENDER_MAX_LENGTH, blank=True, default="")
    # `sender` folded and without its legal form, set by `save`: "Vattenfall" and "Vattenfall
    # N.V." are one sender. For the constraint only.
    sender_key = models.CharField(max_length=SENDER_MAX_LENGTH, blank=True, default="")
    # A subject (`subjects.SUBJECTS`) or `watch_folder`.
    code = models.CharField(max_length=20, blank=True, default="")
    rule = models.CharField(max_length=10, choices=Rule.choices, default=Rule.NEVER)

    same_workspace_fields = ("person",)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["workspace", "kind", "person", "sender_key", "code"],
                nulls_distinct=False,
                name="pipeline_aiexclusion_unique",
            ),
            models.CheckConstraint(
                condition=(
                    models.Q(kind="person", person__isnull=False, sender="", sender_key="", code="")
                    | (
                        models.Q(kind="sender", person__isnull=True, code="")
                        & ~models.Q(sender="")
                        & ~models.Q(sender_key="")
                    )
                    | models.Q(
                        kind="subject",
                        person__isnull=True,
                        sender="",
                        sender_key="",
                        code__in=SUBJECTS,
                    )
                    | models.Q(
                        kind="source",
                        person__isnull=True,
                        sender="",
                        sender_key="",
                        code="watch_folder",
                    )
                ),
                name="pipeline_aiexclusion_one_target",
            ),
        ]

    def __str__(self) -> str:
        return f"AI exclusion by {self.kind} for {self.workspace_id}"

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        self.sender_key = without_legal_form(self.sender)
        # Folding can make a name longer ("ß" becomes "ss"). Never the name in the error.
        if len(self.sender_key) > SENDER_MAX_LENGTH:
            raise ValueError("A sender's name is too long.")
        if update_fields is not None:
            stored = set(update_fields)
            update_fields = stored | {"sender_key"} if "sender" in stored else stored
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


class AIConsentEvent(WorkspaceModel):
    """One decision about a workspace's AI: who switched it on, changed it or switched it off.

    The history: the application only ever adds rows. The state in force is
    `AISettings.consented_base_url`, so it does not depend on the server's clock.
    `created_at` is the moment of the decision. Never the API key, the full address or
    document text.
    """

    class Event(models.TextChoices):
        # Somebody read what leaves the server and agreed to this external service.
        GRANTED = "granted"
        # A change that needs no new question: another model or key at the same address,
        # or a service on the own network.
        CHANGED = "changed"
        SWITCHED_OFF = "switched_off"
        # The administrator read the external notice again and agreed that more goes to the
        # service in force: a wider privacy preset, a category no longer masked, label names,
        # the list of persons. It covers the whole choice stored then (`shared`).
        NOTICE_AGREED = "notice_agreed"

    event = models.CharField(max_length=20, choices=Event.choices)
    mode = models.CharField(max_length=10, choices=AISettings.Mode.choices)
    # A key of `settings_service.SUPPLIERS`, `custom` for another address, "" when not external.
    supplier = models.CharField(max_length=20, blank=True, default="")
    # Host of the service's address only: no path, query or port.
    host = models.CharField(max_length=253, blank=True, default="")
    model = models.CharField(max_length=100, blank=True, default="")
    # The external notice agreed to (`settings_service.EXTERNAL_NOTICE_VERSION` at that
    # moment) and the privacy preset chosen then, for `granted` and `notice_agreed`; 0 and
    # "" otherwise, and for every row from before presets existed.
    notice_version = models.PositiveSmallIntegerField(default=0)
    preset = models.CharField(max_length=10, blank=True, default="")
    # What the choice agreed to lets through that a narrower one holds back: codes of
    # `settings_service.shared_items`. Empty otherwise, and for rows from before 0.10.1.
    shared = models.JSONField(default=list, blank=True)
    # Null for the command line.
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+"
    )
    actor_label = models.CharField(max_length=50)

    class Meta:
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["workspace", "-created_at"], name="pipeline_aiconsent_latest"),
        ]

    def __str__(self) -> str:
        return f"AI {self.event} ({self.mode}) for {self.workspace_id}"


class AIRequestLog(WorkspaceModel):
    """One request to the AI service for a letter, or a letter kept from it and why. A letter
    asked about twice has two rows.

    The send log an administrator reads (`listAiRequestLog`); whoever may read a letter sees
    the requests about it that left (`listDocumentAiRequests`). Counts and codes only: never
    the letter's text, the prompt, the key, a name or the full address. Append-only for
    the application's role (migration 0006); rows older than `send_log.RETENTION_DAYS` go
    only through the purge function of that migration. Written only by
    `apps.pipeline.send_log.record`, never while a request to the service is open.
    `created_at` is the moment of the reading.
    """

    class Outcome(models.TextChoices):
        SENT = "sent"
        # Kept from the service: a private letter and an external service.
        EXCLUDED_PRIVATE = "excluded_private"
        # Kept from the service: the letter is marked "niet naar AI".
        EXCLUDED_FLAG = "excluded_flag"
        # Kept from the service: the letter has a label marked "nooit naar AI".
        EXCLUDED_LABEL = "excluded_label"
        # Kept from the service: a choice of the workspace (`AIExclusion`). Never which one: the
        # letter itself says that (`Document.ai_kept_reason`), to whoever may read it.
        EXCLUDED_CHOICE = "excluded_choice"
        # Kept from the service: the last check found something that may not leave.
        BLOCKED_BY_GUARD = "blocked_by_guard"
        # Not sent: the address of the AI on the own network leads off it.
        ADDRESS_REFUSED = "address_refused"
        # The request was made but gave no usable answer: text may have left.
        FAILED = "failed"

    # No foreign key (as the audit log): a deleted workspace must not need DELETE here.
    workspace = models.ForeignKey(
        "workspaces.Workspace",
        on_delete=models.DO_NOTHING,
        db_constraint=False,
        related_name="+",
    )
    # The letter's id, no foreign key: a letter purged from the trash keeps its log rows.
    document_id = models.UUIDField()
    # The service's host, or `local` for a service on the own network (as
    # `Extraction.provider`): never the full address, whose path may hold a secret.
    host = models.CharField(max_length=253)
    model = models.CharField(max_length=100, blank=True, default="")
    # The privacy preset in force for this reading (`AISettings.Privacy`): `masked`,
    # `strict` or `full`; `full` for a service on the own network, which reads the whole
    # BSN-masked text. Rows of before presets existed hold `full`.
    preset = models.CharField(max_length=20, default="full")
    outcome = models.CharField(max_length=20, choices=Outcome.choices)
    # `sent` and `failed`: how many values of each category the preset masks were masked in
    # what was sent ({"names": 2, "bsn": 1}; `full` counts only the BSN). `blocked_by_guard`:
    # how many the last check found per category. Empty for a letter kept back.
    masked_counts = models.JSONField(default=dict, blank=True)
    # The version of the external AI notice in force (0 for a service on the own network,
    # which needs no consent).
    notice_version = models.PositiveSmallIntegerField(default=0)
    # `sent` and `failed`: what went along readable, codes of `settings_service.shared_items`.
    # Empty for the own network, a letter kept back and rows from before it was kept.
    shared = models.JSONField(default=list, blank=True)

    class Meta:
        ordering: ClassVar[list[str]] = ["-created_at", "-id"]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(fields=["workspace", "-created_at"], name="pipeline_airequest_latest"),
            models.Index(
                fields=["workspace", "document_id", "-created_at"],
                name="pipeline_airequest_letter",
            ),
        ]

    def __str__(self) -> str:
        return f"AI request {self.outcome} for {self.workspace_id}"
