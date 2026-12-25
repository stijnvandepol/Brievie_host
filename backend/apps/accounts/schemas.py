from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from django.http import HttpRequest
from django.utils import timezone
from ninja import Schema
from pydantic import Field

from apps.access import reading
from apps.accounts import notices
from apps.accounts.models import SecondFactor, User
from apps.accounts.second_factor_policy import admin_second_factor_due, session_setup_only
from apps.common.schemas import InputSchema
from apps.workspaces.schemas import WorkspaceOut


class UserOut(Schema):
    id: UUID
    email: str
    name: str
    # The chosen language of the interface and the server's messages: "nl", "en", or ""
    # when the account has not chosen (then the caller's Accept-Language decides).
    language: str
    explanation_language: str
    is_server_admin: bool = False
    # Whether the account has two-step verification on (a confirmed authenticator app).
    has_second_factor: bool = False
    # Whether this server reads letters (owner decision E1): False where the parser refuses
    # to run (a Synology without the kernel filter); then the reason, one sentence in the
    # caller's language. Letters are kept either way.
    reading_available: bool = True
    reading_unavailable_reason: str = ""
    # A server admin without two-step verification, while its grace period runs: the end
    # of it (ISO 8601), for the banner. None otherwise.
    second_factor_due: str | None = None
    # This web session may only set up two-step verification (a server admin without it,
    # during the grace period); every other operation answers 403
    # second_factor_setup_required.
    second_factor_setup_only: bool = False
    # For seven days after two-step verification was set up on this account (a server
    # admin's): the notice's sentence, also for the account's paired phones, which cannot
    # read notices. Null otherwise.
    security_alert: str | None = None

    # The heads-up before a deadline (spec "From letter to done" S 5.1): how many days ahead,
    # longest first. A new server always sends `has_alert_setting` true, so an empty list then
    # means "no heads-ups"; a client that sees it false or absent (an older server) keeps its
    # own setting.
    alert_days: list[int] = Field(default_factory=list)
    has_alert_setting: bool = False

    # A response schema that holds a `UserOut` (`PairOut`, `SetupOut`, ...) validates the
    # made `UserOut` again, resolvers included: then `obj` is that `UserOut`, not the
    # account, and the value it already has is kept (it lacks `is_active` and the rest;
    # re-review 2 R2-M3 of PR #145).
    @staticmethod
    def resolve_alert_days(obj: "User | UserOut") -> list[int]:
        if isinstance(obj, UserOut):
            return obj.alert_days
        return sorted(obj.alert_days, reverse=True)

    @staticmethod
    def resolve_has_alert_setting(obj: "User | UserOut") -> bool:
        return True

    @staticmethod
    def resolve_security_alert(obj: "User | UserOut") -> str | None:
        if isinstance(obj, UserOut):
            return obj.security_alert
        return notices.security_alert(obj.id)

    @staticmethod
    def resolve_has_second_factor(obj: "User | UserOut") -> bool:
        if isinstance(obj, UserOut):
            return obj.has_second_factor
        return SecondFactor.objects.filter(user_id=obj.id, confirmed_at__isnull=False).exists()

    @staticmethod
    def resolve_second_factor_due(obj: "User | UserOut") -> str | None:
        if isinstance(obj, UserOut):
            return obj.second_factor_due
        due = admin_second_factor_due(obj, now=timezone.now())
        return due.isoformat() if due is not None else None

    @staticmethod
    def resolve_second_factor_setup_only(
        obj: "User | UserOut", context: dict[str, object] | None
    ) -> bool:
        if isinstance(obj, UserOut):
            return obj.second_factor_setup_only
        request = (context or {}).get("request")
        if not isinstance(request, HttpRequest) or not request.user.is_authenticated:
            return False
        return session_setup_only(obj, session_key=request.session.session_key)

    @staticmethod
    def resolve_reading_available(obj: User) -> bool:
        return not reading.reading_unavailable()

    @staticmethod
    def resolve_reading_unavailable_reason(obj: User) -> str:
        return reading.reading_unavailable_reason()


class LanguageIn(InputSchema):
    # "" removes the choice: the caller's Accept-Language decides again.
    language: Literal["", "nl", "en"]


class AlertsIn(InputSchema):
    # How many days before a deadline to give a heads-up: each from 0, 1, 2, 3, 7 or 14
    # (0 is the day itself), at most four different ones; empty switches the heads-up off.
    # A plain list: the service answers 422 `alert_days_invalid` for a value it does not know.
    alert_days: list[int]


class SetupStatusOut(Schema):
    needs_setup: bool


class SetupChecklistOut(Schema):
    """What is still to do after the installation: booleans, one count, no name or path."""

    # The recovery sheet was made once.
    recovery_sheet: bool = False
    # A back-up has succeeded.
    backup: bool = False
    # The caller has an app paired.
    device_paired: bool = False
    # Other persons (not departments) and open invitations without a person, in the
    # caller's first workspace.
    people: int = 0
    # A letter the caller may see has arrived.
    first_letter: bool = False
    # The server has a scan folder (`/scan`), and the first workspace switched it on.
    scan_folder_mounted: bool = False
    scan_folder_on: bool = False
    # off, external or local: a choice, never "not done".
    ai_mode: str = "off"
    # The AI is on, but an administrator paused it.
    ai_paused: bool = False
    # Always false until sign-in through the organisation exists.
    sso_enabled: bool = False


class SetupIn(InputSchema):
    # The installation code from the server log or BRIEVIE_SETUP_TOKEN.
    setup_token: str = Field(min_length=1, max_length=200)
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)
    name: str = Field(min_length=1, max_length=150)
    workspace_name: str = Field(min_length=1, max_length=150)
    workspace_kind: Literal["home", "business"]
    # Own labels next to the start set (for a business: its departments). Trimmed;
    # names that exist already are skipped.
    extra_labels: list[Annotated[str, Field(min_length=1, max_length=50)]] = Field(
        default=[], max_length=20
    )


class SetupOut(Schema):
    user: UserOut
    workspace: WorkspaceOut


class AcceptedInvitationOut(Schema):
    """After accepting an invitation: the signed-in account and the workspace it joined.
    (Here, not in workspaces.schemas, which this module imports.)"""

    user: UserOut
    workspace: WorkspaceOut


class LoginIn(InputSchema):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


class SignInStepOut(Schema):
    """202: the password (or the invitation, the reset, the setup) was right, and a second
    step follows before the browser is signed in. `code`: send the code from the
    authenticator app or a recovery code to `verifySignInCode`. `setup`: two-step
    verification is required and must be set up first (`beginSecondFactorSetup`). The
    browser holds the pending step for `expires_in_seconds`; it is not signed in."""

    step: str
    expires_in_seconds: int = 300


class SignInCodeIn(InputSchema):
    """Exactly one of the two: the six digits from the authenticator app, or a recovery
    code (XXXXX-XXXXX; case, spaces and hyphens do not matter)."""

    code: str = Field(default="", max_length=20)
    recovery_code: str = Field(default="", max_length=30)


class SessionOut(Schema):
    """A web session of the caller ("Waar je bent ingelogd")."""

    id: UUID
    method: str
    started_at: datetime
    last_used_at: datetime
    client_ip: str = ""
    # A short description such as "Firefox op Windows".
    browser: str
    # The session this request came with.
    current: bool
    # The sign-in passed the second step (a code, a recovery code) or came through the
    # organisation's sign-in ("met tweestapsverificatie").
    second_factor: bool = False


class ReauthenticateIn(InputSchema):
    password: str = Field(max_length=128)
    # With two-step verification on: the six digits from the app as well.
    code: str = Field(default="", max_length=20)


class PasswordChangeIn(InputSchema):
    current_password: str = Field(max_length=128)
    new_password: str = Field(max_length=128)


class NoticeOut(Schema):
    id: UUID
    code: str
    # The notice as a Dutch sentence.
    message: str
    created_at: datetime
    # False for the "password was reset" notice in the session that the reset started.
    can_dismiss: bool = True
    # The workspace the notice is about (show it there only); null for one about the
    # account itself, shown everywhere.
    workspace_id: UUID | None = None


class NoticesSeenIn(InputSchema):
    notice_ids: list[UUID] = Field(max_length=50)


class PasswordResetOut(Schema):
    # The reset link, with its one-time token in the fragment. Shown once.
    link: str
    expires_at: datetime


class PasswordResetIn(InputSchema):
    # The fragment of the reset link.
    token: str = Field(max_length=100)
    password: str = Field(max_length=128)


class SecondFactorOut(Schema):
    """The caller's two-step verification ("Beveiliging")."""

    enabled: bool = False
    required: bool = False
    # What asks it: none, server (the server's rule) or workspace.
    required_by: str = "none"
    # The names of the caller's workspaces that ask it.
    required_by_workspaces: list[str] = Field(default=[])
    # While a grace period runs: its end (ISO 8601). After it, signing in leads straight
    # to setting it up.
    grace_until: str | None = None
    recovery_codes_left: int = 0


class SetupSecretOut(Schema):
    """Shown once: the secret for an authenticator app, as text in groups of four and as
    the otpauth link a QR code carries."""

    secret: str
    otpauth_uri: str


class SecondFactorCodeIn(InputSchema):
    # The six digits the authenticator app shows.
    code: str = Field(max_length=20)


class RecoveryCodesOut(Schema):
    """Shown once: ten recovery codes, each usable once instead of a code."""

    recovery_codes: list[str]


class RemoveSecondFactorIn(InputSchema):
    password: str = Field(max_length=128)
    code: str = Field(max_length=20)


class ClearSecondFactorIn(InputSchema):
    # The admin's own password.
    password: str = Field(max_length=128)
    # Also unpair the member's devices: a lost phone usually carries a paired app.
    revoke_devices: bool = True


class ClearSecondFactorOut(Schema):
    devices_revoked: int = 0
    # A server admin's password stops with the factor: make a reset link next.
    new_password_needed: bool = False


class ReplaceSecondFactorIn(InputSchema):
    """Exactly one: a code from the old app, or a recovery code when the old phone is
    gone."""

    code: str = Field(default="", max_length=20)
    recovery_code: str = Field(default="", max_length=30)
