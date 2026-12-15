from django.http import HttpRequest
from django.utils.translation import gettext as _
from ninja.errors import HttpError
from ninja.security import SessionAuth as NinjaSessionAuth

from apps.access.middleware import operation_for, session_allowed
from apps.accounts.models import User
from apps.accounts.second_factor_policy import session_setup_only
from apps.common.errors import ApiError

# What a server admin's session without a second factor may still do during the grace
# period (`second_factor_policy.session_setup_only`): set the factor up, and what the
# pages need around that (who am I, the notice with the date, the language, sign out).
SETUP_ONLY_OPERATIONS: frozenset[str] = frozenset(
    {
        "getMe",
        "logout",
        "reauthenticate",
        "getMySecondFactor",
        "beginSecondFactorSetup",
        "confirmSecondFactorSetup",
        "listMyNotices",
        "markNoticesSeen",
        "updateMyLanguage",
    }
)


def setup_only_error() -> ApiError:
    """403, not 401: the session is valid, it may only do less."""
    return ApiError(
        403,
        "second_factor_setup_required",
        _("Zet eerst tweestapsverificatie aan. Als serverbeheerder heb je dat nodig."),
    )


class SessionAuth(NinjaSessionAuth):
    """The web session, with CSRF checked only for a caller who has a session.

    Ninja's version checks CSRF before it looks at the session, so a request with no
    credentials at all answers 403. Here that answers 401 `not_authenticated`; a
    logged-in session without a valid CSRF token is still 403, with its own code
    `csrf_failed` (the client refreshes the page; a role that may not do something
    answers `forbidden`). (The class keeps Ninja's name, so the OpenAPI security scheme
    does not change.)
    """

    def _get_key(self, request: HttpRequest) -> str | None:
        if not request.user.is_authenticated:
            return None
        try:
            return super()._get_key(request)
        except HttpError as exc:
            # Ninja's CSRF check is the only 403 this raises.
            if exc.status_code != 403:
                raise
            raise ApiError(
                403,
                "csrf_failed",
                _(
                    "Je sessie is niet meer geldig voor deze pagina. Ververs de pagina en "
                    "probeer het opnieuw."
                ),
            ) from exc

    def authenticate(self, request: HttpRequest, key: str | None) -> object | None:
        # On the public route a web session counts only while the web is on there (S 7.6)
        # and only when it passed the second step (two-step plan Task 13).
        if not session_allowed(request):
            return None
        user = super().authenticate(request, key)
        # A server admin without a second factor (grace period): only the set-up.
        if isinstance(user, User) and session_setup_only(
            user, session_key=request.session.session_key
        ):
            operation = operation_for(request)
            if operation is None or operation.operation_id not in SETUP_ONLY_OPERATIONS:
                raise setup_only_error()
        return user


session_auth = SessionAuth()
