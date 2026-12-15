from collections.abc import Iterable
from typing import ClassVar

from django.conf import settings
from django.db import models
from django.db.models.base import ModelBase
from django.db.models.functions import Lower
from django.utils.translation import gettext_lazy as _

from apps.common.models import WorkspaceModel
from apps.workspaces.models import Membership


class Person(WorkspaceModel):
    """Someone letters are addressed to; optionally a member of the workspace.

    A `department` (an "afdeling" or "groep") receives post like a person, never has an
    account of its own, and its members are `DepartmentMember` rows.
    """

    class Kind(models.TextChoices):
        PERSON = "person", _("Persoon")
        DEPARTMENT = "department", _("Afdeling")

    # Trimmed and BSN-masked (see people.services).
    display_name = models.CharField(max_length=150)
    # How the name is written on letters ("J. de Vries"): 0-20 strings of 2-100 characters.
    name_variants = models.JSONField(default=list, blank=True)
    # The linked member. Users are not workspace rows, so save() checks the membership.
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # An archived person stays on their documents but is not offered, matched or proposed.
    archived_at = models.DateTimeField(null=True, blank=True)
    kind = models.CharField(max_length=20, choices=Kind.choices, default=Kind.PERSON)
    # When the account of this person was switched off (the member removed or gone):
    # "Uitgeschakeld" on Mensen. Display only, like `former_user`.
    deactivated_at = models.DateTimeField(null=True, blank=True)
    # The account this person had before it was switched off: its address and last
    # sign-in are shown, and "Opnieuw uitnodigen" starts from that address. Display only
    # (spec M4): no visibility, lock or permission reads it.
    former_user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # The former account's address and last activity, frozen at the moment it was switched
    # off: never read live, so an admin does not follow the account elsewhere (security
    # review of PR #43, point 2). Display only, like `former_user`.
    former_email = models.EmailField(max_length=254, blank=True, default="")
    former_last_sign_in_at = models.DateTimeField(null=True, blank=True)
    former_last_app_use_at = models.DateTimeField(null=True, blank=True)
    # "Beheerd door" (Mensen slice C): the member who reads this person's post as their own
    # while the person has no active account. Set only by `people.services.set_manager`
    # (preview and confirmation); activating the person or removing the member ends it.
    managed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                models.F("workspace"), Lower("display_name"), name="people_person_name_unique"
            ),
            models.UniqueConstraint(
                fields=["workspace", "user"],
                condition=models.Q(user__isnull=False),
                name="people_person_user_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(former_user__isnull=True)
                | models.Q(deactivated_at__isnull=False),
                name="people_person_former_user_needs_deactivated",
            ),
            models.CheckConstraint(
                condition=models.Q(managed_by__isnull=True) | models.Q(user__isnull=True),
                name="people_person_managed_only_without_account",
            ),
        ]

    def __str__(self) -> str:
        return str(self.id)

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        if self.kind == self.Kind.DEPARTMENT and self.user_id is not None:
            raise ValueError("A department has no account of its own.")
        if self.kind == self.Kind.DEPARTMENT and (
            self.deactivated_at is not None or self.former_user_id is not None
        ):
            raise ValueError("A department has no account to switch off.")
        if self.former_user_id is not None and self.deactivated_at is None:
            raise ValueError("A former account needs the moment it was switched off.")
        if self.managed_by_id is not None and (
            self.kind == self.Kind.DEPARTMENT or self.user_id is not None
        ):
            raise ValueError("Only a person without an account is managed by a member.")
        if (
            self.managed_by_id is not None
            and not Membership.objects.filter(
                workspace_id=self.workspace_id, user_id=self.managed_by_id
            ).exists()
        ):
            raise ValueError("A person's manager must be a member of the workspace.")
        if (
            self.user_id is not None
            and not Membership.objects.filter(
                workspace_id=self.workspace_id, user_id=self.user_id
            ).exists()
        ):
            raise ValueError("A person's user must be a member of the workspace.")
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


class DepartmentMember(WorkspaceModel):
    """A member of the workspace in a department; a lead ("leidinggevende") manages it."""

    same_workspace_fields = ("department",)

    department = models.ForeignKey(
        Person, on_delete=models.CASCADE, related_name="department_members"
    )
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+")
    is_lead = models.BooleanField(default=False)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["department", "user"], name="people_departmentmember_unique"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.user_id} in {self.department_id}"

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        if self.department.kind != Person.Kind.DEPARTMENT:
            raise ValueError("Only a department has members.")
        if not Membership.objects.filter(
            workspace_id=self.workspace_id, user_id=self.user_id
        ).exists():
            raise ValueError("A department member must be a member of the workspace.")
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


class PostGrant(WorkspaceModel):
    """ "Toegang tot je post": person `person` gives member `grantee` sight of the post on
    their name, at a level, from now until `ends_at` (spec 2026-12-09 S 4.1, S 5).

    The grant is an arm of `brievie_my_post_ids` (`visibility_sql`), active while not
    ended, not suspended and `ends_at` is null or after `now()`: the end is a predicate, so
    it closes at the second it passes whatever job ran. Written only by
    `apps.people.post_grants`, as the system (the table's policy refuses every other
    writer); read by the system, the grantee, the person and the workspace's admins.
    """

    same_workspace_fields = ("person",)

    class Level(models.TextChoices):
        SEE = "see", _("Meekijken")
        HANDLE = "handle", _("Helpen")

    class Origin(models.TextChoices):
        PERSON = "person", _("De persoon zelf")
        ADMIN = "admin", _("Een beheerder")

    class EndReason(models.TextChoices):
        PERSON = "person", _("Gestopt door de persoon")
        GRANTEE = "grantee", _("Gestopt door wie toegang had")
        ADMIN = "admin", _("Gestopt door een beheerder")
        EXPIRED = "expired", _("Einddatum voorbij")
        MEMBER_REMOVED = "member_removed", _("Lid verwijderd")
        PERSON_DELETED = "person_deleted", _("Persoon verwijderd")
        PERSON_ACTIVATED = "person_activated", _("Persoon kreeg een eigen account")
        # The person was unlinked from the giver (unlinked, or the giver left): the grant
        # was theirs to give (security review of PR #124, I1).
        PERSON_UNLINKED = "person_unlinked", _("Persoon ontkoppeld")

    class SuspendedReason(models.TextChoices):
        RESTORE = "restore", _("Back-up teruggezet")

    class Preset(models.TextChoices):
        # A colleague during a holiday (B5): an end date is required, at most 90 days.
        SUBSTITUTE = "substitute", _("Vervanger")

    person = models.ForeignKey(Person, on_delete=models.CASCADE, related_name="post_grants")
    grantee = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="+"
    )
    level = models.CharField(max_length=20, choices=Level.choices, default=Level.SEE)
    includes_private = models.BooleanField(default=False)
    # Null: no end (allowed between full members only, B5).
    ends_at = models.DateTimeField(null=True, blank=True)
    granted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="+",
    )
    # The giver's name as it was then, for the list and the log.
    granted_by_name = models.CharField(max_length=150, blank=True, default="")
    origin = models.CharField(max_length=20, choices=Origin.choices, default=Origin.PERSON)
    ended_at = models.DateTimeField(null=True, blank=True)
    end_reason = models.CharField(max_length=30, choices=EndReason.choices, blank=True, default="")
    suspended_at = models.DateTimeField(null=True, blank=True)
    suspended_reason = models.CharField(
        max_length=20, choices=SuspendedReason.choices, blank=True, default=""
    )
    # False while a suspension waits for its audit row and notices (written by the job).
    suspension_recorded = models.BooleanField(default=True)
    # "Laatst geopend": the receiver's latest opening of a letter they saw only through this
    # grant (review of PR #126, I1). One moment, never which letter; written only by
    # `post_grants.note_opening`, never erased by "Markeer als ongelezen".
    last_opened_through_at = models.DateTimeField(null=True, blank=True)
    # The dialog's preset (plan Task 14): "" or `substitute` ("Vervanger"), whose end is
    # capped (`post_grants`). Set at giving, never changed. Also a database default ''
    # (migration 0010) for raw inserts.
    preset = models.CharField(max_length=20, choices=Preset.choices, blank=True, default="")
    # The end date the ending notice ("loopt af", three days before) was sent for (plan
    # Task 16): once per grant and end date, so a new end date sends a new one.
    ending_notice_for = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints: ClassVar[list[models.BaseConstraint]] = [
            models.UniqueConstraint(
                fields=["person", "grantee"],
                condition=models.Q(ended_at__isnull=True),
                name="people_postgrant_open_unique",
            ),
            models.CheckConstraint(
                condition=models.Q(level__in=["see", "handle"]),
                name="people_postgrant_level_valid",
            ),
            models.CheckConstraint(
                condition=models.Q(ended_at__isnull=True) | ~models.Q(end_reason=""),
                name="people_postgrant_end_has_reason",
            ),
        ]
        indexes: ClassVar[list[models.Index]] = [
            models.Index(
                fields=["grantee"],
                condition=models.Q(ended_at__isnull=True, suspended_at__isnull=True),
                name="people_postgrant_active",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.grantee_id} on {self.person_id}"

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        # The rules of a new grant, checked when it is made. Never on a later save: ending
        # or suspending a grant must work whatever changed since (the receiver left, the
        # person got another account; security review of PR #124, I2). `change` checks
        # its own rules in the service.
        if self._state.adding:
            self._check_new()
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    def _check_new(self) -> None:
        if self.person.kind != Person.Kind.PERSON:
            raise ValueError("A grant is on a person, never on a department.")
        if self.person.user_id is not None and self.person.user_id == self.grantee_id:
            raise ValueError("Nobody grants their own post to themselves.")
        if not Membership.objects.filter(
            workspace_id=self.workspace_id, user_id=self.grantee_id
        ).exists():
            raise ValueError("A grant's receiver must be a member of the workspace.")
