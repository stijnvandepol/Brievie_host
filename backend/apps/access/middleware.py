"""The public route is app-only unless `BRIEVIE_PUBLIC_WEB` (S 7.6).

Through a tunnel or an own reverse proxy (Caddy marks the route, apps.access.route) the
web interface and its password sign-in stay closed by default. What passes is decided by
the endpoint, never by a header the request carries:

- the app's unauthenticated operations (`APP_OPERATIONS`: up check and the CA to pin;
  pairing happens over a CA-pinned connection only), and
- operations that accept the device token (their auth includes `DeviceTokenAuth`); their
  own auth then checks the token as everywhere. Such an operation may also accept a web
  session, but `SessionAuth` refuses every session on this route (`session_allowed`).

Everything else (sign-in, setup, password reset, invitations, every session-only
operation, every web page and file, any path no operation answers) gets 403
`public_web_off`. Lives in Django because only Django knows which operation is which;
Caddy only marks the route.

With `BRIEVIE_PUBLIC_WEB` everything passes the gate, but a web session counts there only
when it passed the second step, and a password sign-in there needs one
(`apps.accounts.signin`).
"""

import ipaddress
import logging
import time
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

from django.conf import settings
from django.http import HttpRequest, HttpResponse
from django.urls import Resolver404, resolve
from django.utils import translation
from django.utils.html import escape
from django.utils.translation import gettext as _
from ninja import NinjaAPI
from ninja.constants import NOT_SET
from ninja.operation import Operation, PathView

from apps.access import observed
from apps.access.route import (
    from_home_network,
    is_docker_gateway,
    is_public_route,
    peer_ip,
    via,
)
from apps.common.errors import error_response
from apps.common.net import client_ip
from apps.devices.auth import DeviceTokenAuth

logger = logging.getLogger(__name__)

# Pairing is not here (security review of PR #53, point 5): the first pairing happens over
# a CA-pinned connection, at home or through a VPN, never through a party that ends TLS.
APP_OPERATIONS: frozenset[str] = frozenset({"getHealth", "getCaCertificate"})
# Closed on the public route whatever BRIEVIE_PUBLIC_WEB says: the app pairs and learns its
# addresses only over a connection pinned to the server's own CA, never through the party
# that ends TLS for the public name (it could hand the app addresses of its choosing).
CLOSED_ON_PUBLIC_ROUTE: frozenset[str] = frozenset(
    {
        "getServerAddresses",
        "createPairingCode",
        "createPairingChallenge",
        "pairDevice",
        "pairDeviceWithProof",
    }
)
CODE = "public_web_off"
PAIR_AT_HOME = "pair_at_home"


def session_allowed(request: HttpRequest) -> bool:
    """Whether a web session may count for this request. On the public route only while
    the web interface is on there, and only a session that passed the second step (B2,
    two-step plan Task 13): a session started at home without a code does not count
    outside (it is not ended; at home it still works)."""
    if not is_public_route(request):
        return True
    if not settings.BRIEVIE_PUBLIC_WEB:
        return False
    # Imported here: the accounts modules import this one (apps.accounts.auth).
    from apps.accounts.sessions import session_passed_second_factor

    return session_passed_second_factor(request)


def _auth_list(auth: object) -> list[object]:
    if isinstance(auth, list | tuple):
        return list(auth)
    return [] if auth is None else [auth]


def accepts_device_token(operation: Operation, api: NinjaAPI) -> bool:
    """Whether the operation's auth (its own, else the API's default) includes the
    device token. `auth=None` and session-only operations do not."""
    auth: object = operation.auth_param
    if auth is NOT_SET:
        auth = api.auth
    return any(isinstance(callback, DeviceTokenAuth) for callback in _auth_list(auth))


def open_on_public_route(operation: Operation, api: NinjaAPI) -> bool:
    if operation.operation_id in CLOSED_ON_PUBLIC_ROUTE:
        return False
    return operation.operation_id in APP_OPERATIONS or accepts_device_token(operation, api)


def _api() -> NinjaAPI:
    # Imported late: brievie.api imports the auth classes, which import this module.
    from brievie.api import api

    return api


def operations(api: NinjaAPI) -> Iterable[Operation]:
    for _prefix, router in api._routers:
        for path_view in router.path_operations.values():
            yield from path_view.operations


def _path_view(view: Callable[..., object]) -> PathView | None:
    """The Ninja PathView behind a resolved view (the wrapper closes over it). None
    when it cannot be found: the request is then refused, never let through."""
    for cell in getattr(view, "__closure__", None) or ():
        try:
            content = cell.cell_contents
        except ValueError:
            continue
        if isinstance(content, PathView):
            return content
    return None


def operation_for(request: HttpRequest) -> Operation | None:
    try:
        match = resolve(request.path_info)
    except Resolver404:
        return None
    path_view = _path_view(match.func)
    if path_view is None:
        return None
    for operation in path_view.operations:
        if request.method in operation.methods:
            return operation
    return None


def _sentence() -> str:
    return _("Op dit adres werkt alleen de Brievie-app. Gebruik de webinterface thuis of via VPN.")


def _page_sentence() -> str:
    # The page of a browser (0.9.3): what works where, no address.
    return _(
        "Beheer en inloggen werken alleen via je lokale adres, thuis of via VPN. Dit adres is "
        "voor de Brievie-app."
    )


def _public_web_sentence() -> str:
    # How to open the web interface here too (0.9.5): the switch, and what stays at home
    # whatever it says (the first setup too: browser test of 0.9.8, B1).
    return _(
        "Wil je de webinterface ook op dit adres? Zet BRIEVIE_PUBLIC_WEB=true in het "
        "compose-bestand. Inloggen kan dan alleen met tweestapsverificatie. Brievie instellen, "
        "een uitnodiging aannemen en een nieuw wachtwoord kiezen kan ook dan alleen thuis of "
        "via VPN."
    )


def _gateway_sentences() -> list[str]:
    # Docker's own address (browser test of 0.9.8, B1): the visitor is very likely at home,
    # so the switch for the web interface outside is no help; the gateway switch is.
    return [
        _(
            "Brievie ziet alleen het adres van Docker zelf en kan dus niet zien of dit apparaat "
            "thuis is. Dat gebeurt bij Docker Desktop op een Mac of Windows-computer."
        ),
        _(
            'Zet dan in het compose-bestand, bij environment, BRIEVIE_TRUST_DOCKER_GATEWAY: "true" '
            "en start Brievie opnieuw. Doe dit alleen bij Docker Desktop, alleen als geen enkele "
            "poort van deze computer vanaf internet is doorgestuurd, en nooit samen met een "
            "publieke naam (BRIEVIE_PUBLIC_HOSTNAME)."
        ),
    ]


def _unclear_sentence() -> str:
    # An address that is neither home nor on the internet: perhaps Docker hides the visitor.
    return _(
        "Ben je thuis en gebruik je Docker Desktop op een Mac of Windows-computer? Dan ziet "
        'Brievie elk apparaat als van buiten. Zet dan BRIEVIE_TRUST_DOCKER_GATEWAY: "true" in '
        "het compose-bestand. Doe dat nooit als een poort van deze computer vanaf internet is "
        "doorgestuurd."
    )


GATEWAY = "gateway"
UNCLEAR = "unclear"


def _hidden_visitor(request: HttpRequest) -> str:
    """Whether Docker may hide the visitor of a request Caddy calls `outside`: `GATEWAY` for
    one of the gateways `entry` read, or any home address (Caddy calls a home address
    `outside` only when it is on its own gateway list, so its word counts even where the
    api's list would not say so); `UNCLEAR` for an address that is neither home nor on the
    internet; else empty (an internet address: nothing is hidden)."""
    if via(request) != "outside":
        return ""
    peer = peer_ip(request)
    if is_docker_gateway(peer) or from_home_network(peer):
        return GATEWAY
    try:
        address = ipaddress.ip_address(peer)
    except ValueError:
        return ""
    if address.is_global or address.is_loopback or address.is_unspecified:
        return ""
    return UNCLEAR


# The page's own style sheet: the CSP allows no inline style (browser test of 0.9.8, B1),
# and the gate closes every other path here, so the gate answers this one itself.
PAGE_STYLE_PATH = "/_brievie/closed.css"
PAGE_STYLE = (
    "body{font-family:system-ui,sans-serif;line-height:1.5;margin:3rem auto;max-width:34rem;"
    "padding:0 1rem;color:#1d2433;background:#fff}h1{font-size:1.5rem}"
    "code{font-family:ui-monospace,monospace;background:#eef1f5;padding:0 .2em;"
    "border-radius:3px;overflow-wrap:anywhere}"
)


def _style() -> HttpResponse:
    response = HttpResponse(PAGE_STYLE, content_type="text/css; charset=utf-8")
    response["Cache-Control"] = "no-store"
    return response


def _page(*, hidden: str = "") -> HttpResponse:
    language = translation.get_language()
    title = escape(_("Alleen de app"))
    sentences = [_page_sentence()]
    if hidden == GATEWAY:
        sentences += _gateway_sentences()
    else:
        sentences.append(_public_web_sentence())
        if hidden == UNCLEAR:
            sentences.append(_unclear_sentence())
    body = "</p><p>".join(escape(sentence) for sentence in sentences)
    html = (
        f'<!doctype html><html lang="{escape(language)}"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<link rel="stylesheet" href="{PAGE_STYLE_PATH}">'
        f"<title>Brievie · {title}</title></head>"
        f"<body><h1>Brievie</h1><p>{body}</p></body></html>"
    )
    return HttpResponse(html, status=403, content_type="text/html; charset=utf-8")


class PublicRouteGate:
    def __init__(self, get_response: Callable[[HttpRequest], HttpResponse]) -> None:
        self.get_response = get_response

    def __call__(self, request: HttpRequest) -> HttpResponse:
        observe(request)
        if not is_public_route(request):
            return self.get_response(request)
        path = request.path_info
        is_api = path == "/api" or path.startswith("/api/")
        operation = operation_for(request) if is_api else None
        always_closed = operation is not None and operation.operation_id in CLOSED_ON_PUBLIC_ROUTE
        if settings.BRIEVIE_PUBLIC_WEB and not always_closed:
            return self.get_response(request)
        if operation is not None and open_on_public_route(operation, _api()):
            return self.get_response(request)
        if path == PAGE_STYLE_PATH and request.method in ("GET", "HEAD"):
            return _style()
        language = translation.get_language_from_request(request)
        response: HttpResponse
        with translation.override(language):
            if always_closed:
                response = error_response(
                    403,
                    PAIR_AT_HOME,
                    _("Koppel de app thuis of via VPN. Daarna werkt hij ook via dit adres."),
                )
            elif is_api:
                response = error_response(403, CODE, _sentence())
            else:
                hidden = _hidden_visitor(request)
                if hidden and not settings.BRIEVIE_TRUST_DOCKER_GATEWAY:
                    warn_gateway_only()
                response = _page(hidden=hidden)
        response["Cache-Control"] = "no-store"
        return response


GATEWAY_WARNING_EVERY = 3600.0  # seconds
_gateway_warned_at: float | None = None


def warn_gateway_only() -> None:
    """One log line at WARNING, at most once an hour per process, while requests come from
    Docker's gateway and the owner has not trusted it. The web is closed in exactly that case,
    so the status page cannot be opened: the log is where the owner can still read it. No
    address and no user data."""
    global _gateway_warned_at
    now = time.monotonic()
    if _gateway_warned_at is not None and now - _gateway_warned_at < GATEWAY_WARNING_EVERY:
        return
    _gateway_warned_at = now
    logger.warning(
        "Brievie sees only Docker's own address for visitors (as on Docker Desktop for Mac or "
        "Windows), so it cannot tell home from outside: devices at home count as outside and "
        "the web interface stays closed to them. Set BRIEVIE_TRUST_DOCKER_GATEWAY=true only if "
        "no port on this machine is forwarded from the internet."
    )


def _is_real_peer(address: str) -> bool:
    """A peer address that is not empty, not malformed and not loopback."""
    try:
        return not ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def observe(request: HttpRequest) -> None:
    """Remember the ways in that the settings page should warn about (apps.access.observed)."""
    way = via(request)
    if way == "public_name":
        observed.note("public_name_untrusted", peer=peer_ip(request))
    elif way == "unknown_proxy":
        observed.note("unknown_proxy", peer=peer_ip(request))
    if way == "proxy" and client_ip(request) == peer_ip(request):
        # From a trusted proxy without a forwarded client: Docker's own gateway, likely.
        observed.note("proxy_without_forwarding")
    if way in ("home", "outside"):
        # What the visitor's address is: Docker's gateway (the visitor is hidden), or a real
        # address of its own. Never stored beyond a time per kind (apps.access.observed).
        source = peer_ip(request)
        if settings.BRIEVIE_TRUST_DOCKER_GATEWAY:
            pass  # nothing is hidden by decision: the warning has nothing to say
        elif is_docker_gateway(source) or (way == "outside" and from_home_network(source)):
            # A home address that Caddy calls outside is on Caddy's gateway list (browser
            # test of 0.9.8, B1: the warning did not come where the api's list missed it).
            observed.note("docker_gateway_peer")
            warn_gateway_only()
        elif _is_real_peer(source):
            observed.note("other_peer")
    public_name = settings.BRIEVIE_PUBLIC_HOSTNAME.lower().rstrip(".")
    if way in ("proxy", "cloudflare") and public_name:
        # The proxy did not pass the original Host on (CSRF then fails for the web).
        host = str(request.META.get("HTTP_HOST", "")).lower()
        try:
            named = urlsplit(f"//{host}").hostname
        except ValueError:
            named = None
        if named != public_name:
            observed.note("host_not_forwarded")
