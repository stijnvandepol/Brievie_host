"""What the settings page "Van buiten bereikbaar" shows (S 8).

Read from the settings (compose decides, the page only shows), from the admin's own
request and from what the server saw on the way in (apps.access.observed).
Never a token or secret. Brievie runs no tunnel (remote access is the user's own tool): the
page only shows the hooks (names, trusted proxies, public web) and what the server saw on
the way in. The api makes no outgoing call.
"""

import ipaddress
import os
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from django.conf import settings
from django.db.models import Exists, OuterRef
from django.http import HttpRequest

from apps.access import observed
from apps.access.route import is_docker_gateway, is_public_route, peer_ip
from apps.accounts.models import SecondFactor, User
from apps.common.layout import ONE
from apps.common.net import client_ip
from apps.devices.models import Device
from apps.installer import admin_flags, legacy_keys
from apps.intake import sandbox
from apps.updates import gate
from apps.updates.models import ServerUpdate
from apps.updates.release import ReleaseError, Version

EXTERNAL_ACCESS_DOCS_URL = "https://brievie.com/nl/install/#publieke-toegang"
# The first app version that trusts each address the way it is served (iOS I1-I3). None
# until that release is cut: until then every paired app needs the update.
FIRST_APP_WITH_PUBLIC_ADDRESSES: tuple[int, ...] | None = None
# The first release of the two-container form: an install whose update history holds an
# older version may come from the nine-service form, whose role volumes held key copies.
FIRST_TWO_CONTAINER_VERSION = gate.FIRST_TWO_CONTAINER_VERSION
# The first release of the one-container form: an update from a version of the two-container
# form (0.6.x) may leave the volume `secrets-postgres`, which Brievie no longer mounts.
FIRST_ONE_CONTAINER_VERSION = "0.7.0"
# Where `entry` publishes its flags (`apps.installer.admin_flags`); a test points it elsewhere.
FLAGS_DIR = legacy_keys.FLAGS

Level = Literal["ok", "info", "warning", "problem"]
Kind = Literal["home", "vpn", "public"]
Certificate = Literal["private_ca", "public"]

# The closed list of check codes and their level; the web holds the sentences.
CHECK_LEVELS: dict[str, Level] = {
    "hostname_loopback": "problem",
    "hostname_mdns_over_vpn": "warning",
    "public_hostname_missing": "problem",
    "public_url_overridden_without_public_host": "problem",
    # Red only when the web is on outside and its second step is somehow not required.
    "public_web_without_second_factor": "problem",
    "public_web_second_factor_required": "ok",
    "public_web_admin_without_second_factor": "warning",
    "public_web_off": "ok",
    "request_not_secure": "problem",
    "public_host_not_forwarded": "problem",
    "trusted_proxy_without_forwarding": "problem",
    "app_update_needed": "warning",
    "public_name_from_untrusted_source": "problem",
    "unknown_proxy": "problem",
    # Every request reaches Brievie from Docker's own gateway address while
    # BRIEVIE_TRUST_DOCKER_GATEWAY is off (Docker Desktop, rootless Docker, a hairpin): the
    # visitor's own address is hidden, so a device at home counts as outside.
    "docker_gateway_only": "warning",
    # The parser process (two-container form, spec S 5.1): it refused to run without its
    # network filter, so no post is read; or it reads without one (owner ruling O3).
    "parser_unavailable": "problem",
    "parser_unfiltered": "warning",
    # Two-container form after a move (spec S 7.2): the old role volumes (secrets-api, ...)
    # may still hold copies of the keys, until entry wiped them through the moving variant.
    "old_key_copies": "warning",
    # Two-container form: the start could not read the container's own addresses, so every
    # source is public (re-review of PR #74, N6; of PR #88, N9): home devices cannot pair.
    "own_addresses_unknown": "problem",
    # One-container form (spec S 8.2, S 9.3; owner decisions E1, E6). The port or the back-up
    # folder is not the last start's (a warning, never a refusal); a database sorts by
    # another collation version than the image's; the PostgreSQL version that runs (shown,
    # nothing wrong); the volume `secrets-postgres` of 0.6.x may still exist; and the parser
    # refuses to run where the kernel has no filter (Synology): no letter is read.
    "https_port_changed": "warning",
    "backup_folder_gone": "warning",
    "collation_differs": "warning",
    "postgres_version": "ok",
    "secrets_postgres_may_exist": "info",
    "reading_unavailable": "problem",
    # The built-in parser cannot run here, and the optional parser container (no network,
    # design 2026-12-15) reads instead.
    "reading_external": "ok",
}
CHECK_CODES: tuple[str, ...] = tuple(CHECK_LEVELS)


@dataclass(frozen=True)
class Address:
    url: str
    kind: Kind
    certificate: Certificate


@dataclass(frozen=True)
class Check:
    code: str
    level: Level
    # A word the sentence shows (the PostgreSQL version of `postgres_version`); else "".
    value: str = ""


@dataclass(frozen=True)
class SeenAs:
    route: Literal["private", "public"]
    secure: bool
    client_ip: str
    peer_ip: str


@dataclass(frozen=True)
class ExternalAccess:
    hostname: str
    vpn_hostname: str
    public_hostname: str
    addresses: list[Address]
    public_web: bool
    trusted_proxies: list[str]
    second_factor_available: bool
    seen_as: SeenAs
    checks: list[Check]
    docs_url: str
    # The local address that last sent a proxy's headers or asked for the public name
    # without being a trusted proxy: likely your proxy's. Empty when none.
    untrusted_public_name_peer: str = ""


def _version(value: str) -> tuple[int, ...] | None:
    parts = value.strip().split(".")
    if not value.strip() or not all(part.isdigit() for part in parts):
        return None
    return tuple(int(part) for part in parts)


def needs_app_update(versions: Iterable[str]) -> bool:
    """Whether any paired app predates per-address trust (no device is named)."""
    first = FIRST_APP_WITH_PUBLIC_ADDRESSES
    for value in versions:
        found = _version(value)
        if first is None or found is None or found < first:
            return True
    return False


def _active_app_versions() -> list[str]:
    return list(
        Device.objects.filter(revoked_at__isnull=True).values_list("app_version", flat=True)
    )


def _admin_without_factor() -> bool:
    """Whether an active server admin has no confirmed second factor (and so cannot sign in
    to the web from outside)."""
    confirmed = SecondFactor.objects.filter(user_id=OuterRef("id"), confirmed_at__isnull=False)
    return (
        User.objects.filter(is_server_admin=True, is_active=True)
        .exclude(Exists(confirmed))
        .exists()
    )


def _is_loopback(host: str) -> bool:
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _in_networks(address: str, networks: list[str]) -> bool:
    try:
        parsed = ipaddress.ip_address(address)
    except ValueError:
        return False
    for network in networks:
        try:
            if parsed in ipaddress.ip_network(network, strict=False):
                return True
        except ValueError:
            continue
    return False


def _addresses() -> list[Address]:
    public: list[str] = settings.BRIEVIE_PUBLIC_CERTIFICATE_URLS
    vpn = settings.BRIEVIE_VPN_HOSTNAME.lower().rstrip(".")
    found: list[Address] = []
    for index, url in enumerate(settings.BRIEVIE_PUBLIC_URLS):
        if url in public:
            found.append(Address(url=url, kind="public", certificate="public"))
        elif index > 0 and vpn and f"//{vpn}" in url.lower():
            found.append(Address(url=url, kind="vpn", certificate="private_ca"))
        else:
            found.append(Address(url=url, kind="home", certificate="private_ca"))
    return found


def _is_one_container() -> bool:
    return os.environ.get("BRIEVIE_LAYOUT", "") == ONE


def _flag(name: str) -> bool:
    return legacy_keys.flag_is_set(Path(FLAGS_DIR) / name)


def _one_container_codes(
    update_history: Callable[[], list[str]] | None, *, paired_devices: bool
) -> list[Check]:
    """Facts of the one-container form that `entry` published (`admin_flags`) or that the
    update history says; the port only counts while a device is paired (its pairing holds the
    old port)."""
    if not _is_one_container():
        return []
    found: list[Check] = []
    if paired_devices and _flag(admin_flags.HTTPS_PORT_CHANGED):
        found.append(Check("https_port_changed", CHECK_LEVELS["https_port_changed"]))
    if _flag(admin_flags.BACKUP_FOLDER_GONE):
        found.append(Check("backup_folder_gone", CHECK_LEVELS["backup_folder_gone"]))
    if _flag(admin_flags.COLLATION_DIFFERS):
        found.append(Check("collation_differs", CHECK_LEVELS["collation_differs"]))
    version = admin_flags.read_text_flag(Path(FLAGS_DIR) / admin_flags.POSTGRES_VERSION)
    if version:
        found.append(Check("postgres_version", CHECK_LEVELS["postgres_version"], version))
    if came_from_two_containers((update_history or _update_history)()):
        found.append(
            Check("secrets_postgres_may_exist", CHECK_LEVELS["secrets_postgres_may_exist"])
        )
    return found


def came_from_two_containers(versions: Iterable[str]) -> bool:
    """Whether the update history holds a version of the two-container form (0.6.x): its
    volume `secrets-postgres` may still be there. An install that began with this form says
    nothing; neither does a value that is no version."""
    first = Version.parse(FIRST_TWO_CONTAINER_VERSION)
    last = Version.parse(FIRST_ONE_CONTAINER_VERSION)
    for value in versions:
        try:
            if first <= Version.parse(value) < last:
                return True
        except ReleaseError:
            continue
    return False


def _parser_codes(
    parser_state: Callable[[], str] | None, external_state: Callable[[], str] | None = None
) -> list[str]:
    """What the parser process wrote about itself (`apps.parser.STATE`), and the parser
    container where the built-in one does not serve (`client.choose`); nothing in the
    nine-service form, which has no parser process."""
    if not sandbox.in_two_layout():
        return []
    from apps import parser
    from apps.parser import client

    state = (parser_state or client.state)()
    if state not in (parser.READY, parser.UNFILTERED):
        external = (external_state or client.external_state)()
        if client.choose(state, external) == "external":
            return ["reading_external"]
    if state == parser.UNAVAILABLE:
        # Owner decision E1: where the kernel has no filter (a Synology) the one-container
        # form still starts, and says plainly that no letter is read.
        return ["reading_unavailable" if _is_one_container() else "parser_unavailable"]
    if state == parser.UNFILTERED:
        return ["parser_unfiltered"]
    return []


def came_before_two_containers(versions: Iterable[str]) -> bool:
    """Whether a version of the update history is older than the two-container form; a
    value that is no version says nothing."""
    first = Version.parse(FIRST_TWO_CONTAINER_VERSION)
    for value in versions:
        try:
            if Version.parse(value) < first:
                return True
        except ReleaseError:
            continue
    return False


def _update_history() -> list[str]:
    return list(ServerUpdate.objects.values_list("from_version", flat=True))


def _legacy_codes(
    legacy_wiped: Callable[[], bool] | None, update_history: Callable[[], list[str]] | None
) -> list[str]:
    """`old_key_copies` while entry has not published that the old role volumes hold no key
    (`legacy_keys.FLAG`) and the server was updated from before the two-container form.
    Brievie cannot look into a volume that is not mounted, so it says "may"."""
    if not sandbox.in_two_layout():
        return []
    if (legacy_wiped or legacy_keys.flag_is_set)():
        return []
    if came_before_two_containers((update_history or _update_history)()):
        return ["old_key_copies"]
    return []


def _address_codes(addresses_unknown: Callable[[], bool] | None) -> list[str]:
    """`own_addresses_unknown` while entry's flag (`legacy_keys.ADDRESSES_UNKNOWN_FLAG`) says
    that this start could not read the container's own addresses."""
    if not sandbox.in_two_layout():
        return []
    unknown = addresses_unknown or (
        lambda: legacy_keys.flag_is_set(legacy_keys.ADDRESSES_UNKNOWN_FLAG)
    )
    return ["own_addresses_unknown"] if unknown() else []


def _only_the_gateway(peer: str, seen: Callable[[str], datetime | None]) -> bool:
    """`docker_gateway_only`: the owner has not said to trust Docker's gateway, this request or
    an earlier one came from it, and no request came from any other address. A server that
    sees one other address sees the visitors' own addresses, and nothing is hidden."""
    if settings.BRIEVIE_TRUST_DOCKER_GATEWAY:
        return False
    from_gateway = is_docker_gateway(peer) or seen("docker_gateway_peer") is not None
    return from_gateway and seen("other_peer") is None


def external_access_status(
    request: HttpRequest,
    *,
    app_versions: Callable[[], list[str]] | None = None,
    seen: Callable[[str], datetime | None] | None = None,
    admin_without_factor: Callable[[], bool] | None = None,
    parser_state: Callable[[], str] | None = None,
    external_parser_state: Callable[[], str] | None = None,
    legacy_wiped: Callable[[], bool] | None = None,
    update_history: Callable[[], list[str]] | None = None,
    addresses_unknown: Callable[[], bool] | None = None,
) -> ExternalAccess:
    app_versions = app_versions or _active_app_versions
    admin_without_factor = admin_without_factor or _admin_without_factor
    seen = seen or observed.last_seen
    hostname: str = settings.BRIEVIE_HOSTNAME
    public_hostname: str = settings.BRIEVIE_PUBLIC_HOSTNAME
    proxies: list[str] = list(settings.BRIEVIE_TRUSTED_PROXIES)
    public_web: bool = settings.BRIEVIE_PUBLIC_WEB
    second_factor: bool = settings.BRIEVIE_SECOND_FACTOR_AVAILABLE
    # A public name alone is a way: your own tunnel needs no trusted proxy to be public.
    public_way = bool(proxies) or bool(public_hostname)

    public = is_public_route(request)
    seen_as = SeenAs(
        route="public" if public else "private",
        secure=request.is_secure(),
        client_ip=client_ip(request) or "",
        peer_ip=peer_ip(request),
    )

    codes: list[str] = []
    if _is_loopback(hostname or "localhost"):
        codes.append("hostname_loopback")
    if hostname.lower().rstrip(".").endswith(".local"):
        codes.append("hostname_mdns_over_vpn")
    if public_way and not public_hostname:
        codes.append("public_hostname_missing")
    if public_hostname and not settings.BRIEVIE_PUBLIC_CERTIFICATE_URLS:
        codes.append("public_url_overridden_without_public_host")
    # Without Caddy no request counts as public (apps.access.route), so the second step is
    # not asked outside either: say so rather than claim it always is (security review of
    # PR #56, point 6).
    second_step_outside = second_factor and bool(settings.BRIEVIE_BEHIND_CADDY)
    if public_way and public_web and not second_step_outside:
        codes.append("public_web_without_second_factor")
    if public_way and public_web and second_step_outside:
        # A password sign-in on the public route needs the second step (apps.accounts.signin).
        codes.append("public_web_second_factor_required")
        if admin_without_factor():
            codes.append("public_web_admin_without_second_factor")
    if public_way and not public_web:
        codes.append("public_web_off")
    if not seen_as.secure:
        codes.append("request_not_secure")
    # Both from what the server saw on the public route (apps.access.observed), since the page
    # is mostly opened at home (on the public route a web session counts only with the web on
    # there and after the second step); and from the admin's own request when it did come
    # that way (BRIEVIE_PUBLIC_WEB).
    host_wrong = seen("host_not_forwarded") is not None
    if public and public_hostname:
        host = urlsplit(f"//{request.get_host()}").hostname or ""
        host_wrong = host_wrong or host.rstrip(".") != public_hostname.lower().rstrip(".")
    if host_wrong:
        codes.append("public_host_not_forwarded")
    # A trusted proxy that sent no X-Forwarded-For: most likely Docker's own gateway (every
    # device in the network then looks like that address and may pick its own).
    own_request = (
        bool(proxies)
        and _in_networks(seen_as.peer_ip, proxies)
        and seen_as.client_ip == seen_as.peer_ip
    )
    if own_request or seen("proxy_without_forwarding") is not None:
        codes.append("trusted_proxy_without_forwarding")
    # Seen on the way in (apps.access.observed): the public name from a source that is not
    # your proxy (it was served as public, app-only, the direct peer counted).
    if seen("public_name_untrusted") is not None:
        codes.append("public_name_from_untrusted_source")
    # A proxy's headers from a source that is not trusted: served as public, but a proxy that
    # rewrites Host and sends none of them would not be seen (SELFHOST: trust it first).
    if seen("unknown_proxy") is not None:
        codes.append("unknown_proxy")
    # Only Docker's gateway is ever the visitor, here and in what the server saw before: the
    # visitor's address is hidden, so home cannot be told from outside (SELFHOST).
    if _only_the_gateway(seen_as.peer_ip, seen):
        codes.append("docker_gateway_only")
    if public_way and needs_app_update(app_versions()):
        codes.append("app_update_needed")
    codes.extend(_parser_codes(parser_state, external_parser_state))
    codes.extend(_legacy_codes(legacy_wiped, update_history))
    codes.extend(_address_codes(addresses_unknown))
    one_container = _one_container_codes(update_history, paired_devices=bool(app_versions()))

    return ExternalAccess(
        hostname=hostname,
        vpn_hostname=settings.BRIEVIE_VPN_HOSTNAME,
        public_hostname=public_hostname,
        addresses=_addresses(),
        public_web=public_web,
        trusted_proxies=proxies,
        second_factor_available=second_factor,
        seen_as=seen_as,
        checks=[Check(code=code, level=CHECK_LEVELS[code]) for code in codes] + one_container,
        docs_url=EXTERNAL_ACCESS_DOCS_URL,
        untrusted_public_name_peer=(
            (observed.last_peer("unknown_proxy") if "unknown_proxy" in codes else "")
            or (
                observed.last_peer("public_name_untrusted")
                if "public_name_from_untrusted_source" in codes
                else ""
            )
        ),
    )
