"""The checks of the page "Van buiten bereikbaar" (S 8); what was seen and devices injected."""

import json
import secrets
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path

import pytest
from django.http import HttpRequest
from django.test import RequestFactory
from pytest_django import Settings

from apps.access import observed, status
from apps.access.status import CHECK_CODES, external_access_status, needs_app_update

# Made at run time: no token-like literal in the repository.
TOKEN_LIKE = secrets.token_urlsafe(32)

CADDY_PEERS = {"127.0.0.1"}


@pytest.fixture(autouse=True)
def _caddy_at(monkeypatch: pytest.MonkeyPatch) -> None:
    """Caddy is the peer of these requests (apps.common.net.from_caddy)."""
    from apps.common import net

    monkeypatch.setattr(net, "caddy_addresses", lambda **_kwargs: frozenset(CADDY_PEERS))


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: devices and what was seen are injected."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


@pytest.fixture(autouse=True)
def home(settings: Settings) -> Settings:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_HOSTNAME = "192.168.1.20"
    settings.BRIEVIE_VPN_HOSTNAME = ""
    settings.BRIEVIE_PUBLIC_HOSTNAME = ""
    settings.BRIEVIE_PUBLIC_URLS = ["https://192.168.1.20:443"]
    settings.BRIEVIE_PUBLIC_CERTIFICATE_URLS = []
    settings.ALLOWED_HOSTS = ["192.168.1.20", "brievie.example.nl", "nas.ts.net", "brievie.local"]
    settings.BRIEVIE_TRUSTED_PROXIES = []
    settings.BRIEVIE_PUBLIC_WEB = False
    settings.BRIEVIE_SECOND_FACTOR_AVAILABLE = False
    settings.BRIEVIE_MAX_UPLOAD_BYTES = 33554432
    return settings


SEEN: dict[str, datetime] = {}
PEERS: dict[str, str] = {}


@pytest.fixture(autouse=True)
def _nothing_seen(monkeypatch: pytest.MonkeyPatch) -> None:
    SEEN.clear()
    PEERS.clear()
    monkeypatch.setattr(observed, "last_seen", SEEN.get)
    monkeypatch.setattr(observed, "last_peer", lambda kind: PEERS.get(kind, ""))


def with_public(settings: Settings) -> None:
    settings.BRIEVIE_PUBLIC_HOSTNAME = "brievie.example.nl"
    settings.BRIEVIE_PUBLIC_URLS = ["https://192.168.1.20:443", "https://brievie.example.nl"]
    settings.BRIEVIE_PUBLIC_CERTIFICATE_URLS = ["https://brievie.example.nl"]


def request(
    *,
    route: str = "private",
    host: str = "192.168.1.20",
    secure: bool = True,
    client: str = "192.168.1.30",
    peer: str = "192.168.1.30",
) -> HttpRequest:
    made = RequestFactory().get("/", secure=secure, HTTP_HOST=host)
    made.META.update(
        {
            "HTTP_X_BRIEVIE_ROUTE": route,
            "HTTP_X_BRIEVIE_CLIENT_IP": client,
            "HTTP_X_BRIEVIE_PEER_IP": peer,
        }
    )
    return made


def codes(
    made: HttpRequest | None = None,
    *,
    versions: list[str] | None = None,
    admin_without_factor: bool = False,
) -> list[str]:
    found = external_access_status(
        made or request(),
        app_versions=lambda: versions or [],
        admin_without_factor=lambda: admin_without_factor,
    )
    return [check.code for check in found.checks]


def test_the_home_installation_has_no_problem() -> None:
    assert codes() == []


def test_check_hostname_loopback(home: Settings) -> None:
    home.BRIEVIE_HOSTNAME = "localhost"
    assert "hostname_loopback" in codes()
    home.BRIEVIE_HOSTNAME = "127.0.0.1"
    assert "hostname_loopback" in codes()


def test_check_hostname_mdns_over_vpn(home: Settings) -> None:
    home.BRIEVIE_HOSTNAME = "brievie.local"
    assert "hostname_mdns_over_vpn" in codes(request(host="brievie.local"))


def test_check_public_hostname_missing_with_trusted_proxies(home: Settings) -> None:
    home.BRIEVIE_TRUSTED_PROXIES = ["192.168.1.5/32"]
    assert "public_hostname_missing" in codes()
    with_public(home)
    assert "public_hostname_missing" not in codes()


def test_check_public_url_overridden_without_public_host(home: Settings) -> None:
    home.BRIEVIE_PUBLIC_HOSTNAME = "brievie.example.nl"
    home.BRIEVIE_PUBLIC_CERTIFICATE_URLS = []
    assert "public_url_overridden_without_public_host" in codes()


def test_the_api_makes_no_outgoing_call() -> None:
    source = (Path(__file__).resolve().parents[1] / "apps" / "access" / "status.py").read_text()
    for needle in ("urllib.request", "http.client", "socket", "requests", "cloudflared"):
        assert needle not in source, needle


def test_a_public_name_alone_is_a_public_way(home: Settings) -> None:
    # Your own tunnel needs no trusted proxy: the second-step lines show with the name only.
    with_public(home)
    home.BRIEVIE_PUBLIC_WEB = True
    home.BRIEVIE_SECOND_FACTOR_AVAILABLE = True
    found = codes(admin_without_factor=True)
    assert "public_web_second_factor_required" in found
    assert "public_web_admin_without_second_factor" in found
    home.BRIEVIE_PUBLIC_WEB = False
    assert "public_web_off" in codes()


def test_check_public_web_without_second_factor_and_public_web_off(home: Settings) -> None:
    with_public(home)
    home.BRIEVIE_TRUSTED_PROXIES = ["192.168.1.5/32"]
    assert "public_web_off" in codes()
    assert "public_web_without_second_factor" not in codes()
    home.BRIEVIE_PUBLIC_WEB = True
    assert "public_web_without_second_factor" in codes()
    assert "public_web_off" not in codes()
    home.BRIEVIE_SECOND_FACTOR_AVAILABLE = True
    assert "public_web_without_second_factor" not in codes()


def test_with_the_second_step_required_outside_the_page_says_so(home: Settings) -> None:
    # Task 13 of the two-step plan: the flag is true, so the red line is gone.
    with_public(home)
    home.BRIEVIE_TRUSTED_PROXIES = ["192.168.1.5/32"]
    home.BRIEVIE_PUBLIC_WEB = True
    home.BRIEVIE_SECOND_FACTOR_AVAILABLE = True

    found = codes()
    assert "public_web_without_second_factor" not in found
    assert "public_web_second_factor_required" in found
    assert "public_web_admin_without_second_factor" not in found
    assert "public_web_admin_without_second_factor" in codes(admin_without_factor=True)
    assert status.CHECK_LEVELS["public_web_second_factor_required"] == "ok"
    assert status.CHECK_LEVELS["public_web_admin_without_second_factor"] == "warning"

    home.BRIEVIE_PUBLIC_WEB = False
    assert "public_web_second_factor_required" not in codes(admin_without_factor=True)
    assert "public_web_admin_without_second_factor" not in codes(admin_without_factor=True)


def test_without_caddy_the_page_does_not_claim_the_second_step_outside(home: Settings) -> None:
    # Without Caddy no request is on the public route, so nothing asks the second step there.
    with_public(home)
    home.BRIEVIE_TRUSTED_PROXIES = ["192.168.1.5/32"]
    home.BRIEVIE_PUBLIC_WEB = True
    home.BRIEVIE_SECOND_FACTOR_AVAILABLE = True
    home.BRIEVIE_BEHIND_CADDY = False

    found = codes()
    assert "public_web_second_factor_required" not in found
    assert "public_web_without_second_factor" in found


def test_check_request_not_secure() -> None:
    assert "request_not_secure" in codes(request(secure=False))
    assert "request_not_secure" not in codes(request(secure=True))


def test_check_public_host_not_forwarded(home: Settings) -> None:
    with_public(home)
    home.BRIEVIE_TRUSTED_PROXIES = ["192.168.1.5/32"]
    wrong = request(route="public", host="192.168.1.20", peer="192.168.1.5", client="203.0.113.9")
    right = request(
        route="public", host="brievie.example.nl", peer="192.168.1.5", client="203.0.113.9"
    )
    assert "public_host_not_forwarded" in codes(wrong)
    assert "public_host_not_forwarded" not in codes(right)


def test_check_trusted_proxy_without_forwarding(home: Settings) -> None:
    # Docker's gateway trusted: the peer is the trusted address and no forwarded client.
    with_public(home)
    home.BRIEVIE_TRUSTED_PROXIES = ["172.18.0.1/32"]
    direct = request(peer="172.18.0.1", client="172.18.0.1")
    assert "trusted_proxy_without_forwarding" in codes(direct)
    forwarded = request(peer="172.18.0.1", client="203.0.113.9")
    assert "trusted_proxy_without_forwarding" not in codes(forwarded)


def at_the_gateway(home: Settings) -> None:
    """Docker hides the visitor: the gateway is known and not trusted."""
    from apps.access.gateways import parse_ranges

    home.BRIEVIE_TRUST_DOCKER_GATEWAY = False
    home.BRIEVIE_DOCKER_GATEWAYS = parse_ranges("172.18.0.1/32")


def test_check_docker_gateway_only_from_this_request(home: Settings) -> None:
    at_the_gateway(home)
    from_gateway = request(route="public", peer="172.18.0.1", client="172.18.0.1")
    assert "docker_gateway_only" in codes(from_gateway)
    # Another home address is a real visitor: nothing is hidden.
    assert "docker_gateway_only" not in codes(request(peer="192.168.1.30"))


def test_check_docker_gateway_only_from_what_was_seen(home: Settings) -> None:
    at_the_gateway(home)
    assert "docker_gateway_only" not in codes()
    SEEN["docker_gateway_peer"] = datetime.now(UTC)
    assert "docker_gateway_only" in codes()
    # Once any other address was seen, the visitors' own addresses reach Brievie.
    SEEN["other_peer"] = datetime.now(UTC)
    assert "docker_gateway_only" not in codes()


def test_no_docker_gateway_check_when_the_owner_trusts_it(home: Settings) -> None:
    at_the_gateway(home)
    SEEN["docker_gateway_peer"] = datetime.now(UTC)
    assert "docker_gateway_only" in codes()
    home.BRIEVIE_TRUST_DOCKER_GATEWAY = True
    assert "docker_gateway_only" not in codes()


def test_the_fail_closed_list_is_not_called_the_docker_gateway(home: Settings) -> None:
    """When the gateways could not be read every address is excluded; that says nothing about
    what Docker shows, so the gateway sentence stays away."""
    from apps.access.gateways import parse_ranges

    home.BRIEVIE_DOCKER_GATEWAYS = parse_ranges("0.0.0.0/0 ::/0")
    assert "docker_gateway_only" not in codes(request(peer="172.18.0.1"))


def test_the_docker_gateway_check_is_a_warning() -> None:
    assert status.CHECK_LEVELS["docker_gateway_only"] == "warning"


def test_check_app_update_needed_lists_no_device_names(home: Settings) -> None:
    with_public(home)
    home.BRIEVIE_TRUSTED_PROXIES = ["192.168.1.5/32"]
    found = external_access_status(request(), app_versions=lambda: ["1.0.0"])
    assert "app_update_needed" in [c.code for c in found.checks]
    assert "iPhone" not in json.dumps(asdict(found))
    assert "app_update_needed" not in codes(versions=[])


def test_needs_app_update_compares_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(status, "FIRST_APP_WITH_PUBLIC_ADDRESSES", (1, 4, 0))
    assert needs_app_update(["1.3.9"])
    assert needs_app_update([""])
    assert not needs_app_update(["1.4.0", "2.0"])
    monkeypatch.setattr(status, "FIRST_APP_WITH_PUBLIC_ADDRESSES", None)
    assert needs_app_update(["9.9.9"])


def test_every_check_code_is_in_the_closed_list() -> None:
    assert len(CHECK_CODES) == len(set(CHECK_CODES))


def test_status_never_contains_a_token_and_knows_no_tunnel(
    home: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIEVIE_TUNNEL_TOKEN", TOKEN_LIKE)
    monkeypatch.setenv("TUNNEL_TOKEN", TOKEN_LIKE)
    with_public(home)
    home.BRIEVIE_TRUSTED_PROXIES = ["192.168.1.5/32"]
    found = external_access_status(request(), app_versions=list)
    assert TOKEN_LIKE not in json.dumps(asdict(found))
    assert not hasattr(found, "tunnel_token_set")


def test_seen_as_reports_route_client_and_peer() -> None:
    found = external_access_status(
        request(route="public", client="203.0.113.9", peer="192.168.1.5"),
        app_versions=list,
    )
    assert found.seen_as.route == "public"
    assert found.seen_as.secure is True
    assert found.seen_as.client_ip == "203.0.113.9"
    assert found.seen_as.peer_ip == "192.168.1.5"


def test_addresses_carry_their_kind_and_certificate(home: Settings) -> None:
    home.BRIEVIE_VPN_HOSTNAME = "nas.ts.net"
    home.BRIEVIE_PUBLIC_HOSTNAME = "brievie.example.nl"
    home.BRIEVIE_PUBLIC_URLS = [
        "https://192.168.1.20:443",
        "https://nas.ts.net:443",
        "https://brievie.example.nl",
    ]
    home.BRIEVIE_PUBLIC_CERTIFICATE_URLS = ["https://brievie.example.nl"]
    found = external_access_status(request(), app_versions=list)
    assert [(a.kind, a.certificate) for a in found.addresses] == [
        ("home", "private_ca"),
        ("vpn", "private_ca"),
        ("public", "public"),
    ]
    assert found.docs_url == "https://brievie.com/nl/install/#publieke-toegang"


def test_check_public_name_from_untrusted_source_names_the_local_peer(home: Settings) -> None:
    with_public(home)
    assert "public_name_from_untrusted_source" not in codes()
    SEEN["public_name_untrusted"] = datetime.now(UTC)
    PEERS["public_name_untrusted"] = "192.168.1.5"
    found = external_access_status(request(), app_versions=list)
    assert "public_name_from_untrusted_source" in [c.code for c in found.checks]
    assert found.untrusted_public_name_peer == "192.168.1.5"


def test_the_proxy_checks_come_from_what_was_seen_with_the_page_opened_at_home(
    home: Settings,
) -> None:
    # Security review of PR #53, point 3: the page is opened at home, so these two checks
    # read what the server saw on the public route.
    with_public(home)
    home.BRIEVIE_TRUSTED_PROXIES = ["192.168.1.5/32"]
    assert "public_host_not_forwarded" not in codes()
    assert "trusted_proxy_without_forwarding" not in codes()
    SEEN["host_not_forwarded"] = datetime.now(UTC)
    SEEN["proxy_without_forwarding"] = datetime.now(UTC)
    found = codes()
    assert "public_host_not_forwarded" in found
    assert "trusted_proxy_without_forwarding" in found


def test_check_unknown_proxy_names_its_local_peer(home: Settings) -> None:
    assert "unknown_proxy" not in codes()
    SEEN["unknown_proxy"] = datetime.now(UTC)
    PEERS["unknown_proxy"] = "192.168.1.5"
    found = external_access_status(request(), app_versions=list)
    assert "unknown_proxy" in [c.code for c in found.checks]
    assert found.untrusted_public_name_peer == "192.168.1.5"


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("unavailable", ["parser_unavailable"]),
        ("unfiltered", ["parser_unfiltered"]),
        ("ready", []),
        ("", []),
    ],
)
def test_the_parser_state_is_a_check_in_the_two_container_form(
    monkeypatch: pytest.MonkeyPatch, state: str, expected: list[str]
) -> None:
    # Spec S 5.1: when the kernel refuses the filter nothing is read; the admin is told.
    monkeypatch.setenv("BRIEVIE_LAYOUT", "two")
    found = external_access_status(
        request(),
        app_versions=list,
        admin_without_factor=lambda: False,
        parser_state=lambda: state,
        update_history=list,
    )
    assert [check.code for check in found.checks] == expected


def test_the_parser_checks_have_their_levels() -> None:
    assert status.CHECK_LEVELS["parser_unavailable"] == "problem"
    assert status.CHECK_LEVELS["parser_unfiltered"] == "warning"


def test_the_nine_service_form_has_no_parser_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BRIEVIE_LAYOUT", raising=False)
    found = external_access_status(
        request(),
        app_versions=list,
        admin_without_factor=lambda: False,
        parser_state=lambda: "unavailable",
    )
    assert found.checks == []


# --- old key copies after a move to two containers (spec S 7.2, plan T9) ----------------------


def legacy_codes(*, wiped: bool, history: list[str]) -> list[str]:
    found = external_access_status(
        request(),
        app_versions=list,
        admin_without_factor=lambda: False,
        parser_state=lambda: "ready",
        legacy_wiped=lambda: wiped,
        update_history=lambda: history,
    )
    return [check.code for check in found.checks]


def test_old_key_copies_are_shown_until_the_flag_is_there(monkeypatch: pytest.MonkeyPatch) -> None:
    # A move from the nine-service form is an update from a version before 0.6.0, and the
    # role volumes are not mounted in the plain file: Brievie cannot see them.
    monkeypatch.setenv("BRIEVIE_LAYOUT", "two")
    assert legacy_codes(wiped=False, history=["0.5.0"]) == ["old_key_copies"]
    assert legacy_codes(wiped=False, history=["0.6.0", "0.5.2"]) == ["old_key_copies"]
    assert legacy_codes(wiped=True, history=["0.5.0"]) == []


def test_an_install_that_began_with_two_containers_is_not_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "two")
    assert legacy_codes(wiped=False, history=[]) == []
    assert legacy_codes(wiped=False, history=["0.6.0", "0.6.1", "1.0.0"]) == []
    # A value that is no version is no evidence either way.
    assert legacy_codes(wiped=False, history=["", "x.y.z"]) == []


def test_the_nine_service_form_has_no_old_key_check(monkeypatch: pytest.MonkeyPatch) -> None:
    # There the role volumes are in use: their copies are not old.
    monkeypatch.delenv("BRIEVIE_LAYOUT", raising=False)
    assert legacy_codes(wiped=False, history=["0.5.0"]) == []


def test_the_old_key_check_is_a_warning() -> None:
    assert status.CHECK_LEVELS["old_key_copies"] == "warning"
    assert status.FIRST_TWO_CONTAINER_VERSION == "0.6.0"


def test_the_flag_is_read_where_entry_publishes_it() -> None:
    from apps.installer import legacy_keys

    assert Path("/run/brievie/flags/legacy-wiped") == legacy_keys.FLAG


# --- own addresses that could not be read (re-review of PR #88, N9) -------------------------


def addresses_codes(*, unknown: bool) -> list[str]:
    found = external_access_status(
        request(),
        app_versions=list,
        admin_without_factor=lambda: False,
        parser_state=lambda: "ready",
        update_history=list,
        addresses_unknown=lambda: unknown,
    )
    return [check.code for check in found.checks]


def test_unreadable_own_addresses_are_a_check_in_the_two_container_form(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Where /proc/net cannot be read every source is public at every start: home devices
    cannot pair, and with the web off outside the home has no web either. The admin is told
    while entry's flag is there."""
    monkeypatch.setenv("BRIEVIE_LAYOUT", "two")
    assert addresses_codes(unknown=True) == ["own_addresses_unknown"]
    assert addresses_codes(unknown=False) == []


def test_the_nine_service_form_has_no_address_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BRIEVIE_LAYOUT", raising=False)
    assert addresses_codes(unknown=True) == []


def test_the_address_check_is_a_problem() -> None:
    assert status.CHECK_LEVELS["own_addresses_unknown"] == "problem"


def test_the_address_flag_is_read_where_entry_publishes_it(tmp_path: Path) -> None:
    from apps.installer import legacy_keys

    assert Path("/run/brievie/flags/addresses-unknown") == legacy_keys.ADDRESSES_UNKNOWN_FLAG
    flag = tmp_path / "addresses-unknown"
    assert not legacy_keys.flag_is_set(flag)
    flag.write_bytes(b"")
    assert legacy_keys.flag_is_set(flag)
