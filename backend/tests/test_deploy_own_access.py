"""Remote access is the user's own tool: no tunnel in the compose file, and the hooks stay.

Text rules (no YAML parser is a dependency).
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FILE = (ROOT / "deploy" / "brievie" / "docker-compose.yml").read_text()
API_LIST = (ROOT / "deploy" / "brievie" / "env" / "api").read_text()
CADDYFILE = (ROOT / "deploy" / "Caddyfile").read_text()
ENV_EXAMPLE = (ROOT / "deploy" / ".env.example").read_text()
DECISIONS = (ROOT / "docs" / "DECISIONS.md").read_text()


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def code(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def test_no_service_image_or_network_of_a_tunnel_is_left() -> None:
    for needle in ("cloudflared", "cloudflare/", "TUNNEL", "tunnel"):
        assert needle not in code(FILE), needle
    assert 'profiles: ["tunnel"]' not in FILE
    assert not re.search(r"^networks:\n(?:  .*\n)*  tunnel: ", FILE, re.M)
    # The hooks stay: the trusted proxies and the public web switch reach the api, by its
    # list of names (the file itself has no secret and sets none of them).
    api_names = API_LIST.splitlines()
    assert "BRIEVIE_PUBLIC_WEB" in api_names
    assert "BRIEVIE_TRUSTED_PROXIES" in api_names


def test_env_example_documents_every_new_variable() -> None:
    for variable in (
        "BRIEVIE_VPN_HOSTNAME",
        "BRIEVIE_PUBLIC_HOSTNAME",
        "BRIEVIE_TRUSTED_PROXIES",
        "BRIEVIE_PUBLIC_WEB",
    ):
        assert re.search(rf"^# {variable}=", ENV_EXAMPLE, re.M), variable
    # Nothing of it is switched on by the template.
    assert not re.search(r"^BRIEVIE_PUBLIC_WEB=", ENV_EXAMPLE, re.M)
    # No tunnel setting is offered any more.
    for gone in ("BRIEVIE_TUNNEL_TOKEN", "COMPOSE_PROFILES"):
        assert gone not in ENV_EXAMPLE, gone


def test_dropping_the_tunnel_has_a_decision() -> None:
    assert "remote access is the user's own tool" in DECISIONS.lower().replace("\u2019", "'")


def test_selfhost_documents_every_env_variable() -> None:
    selfhost = (ROOT / "docs" / "SELFHOST.md").read_text()
    section = selfhost.split("## 25. Van buiten bereikbaar", 1)[1]
    table = section.split("### Every variable of", 1)[1]
    names: set[str] = set()
    names |= set(re.findall(r"^#? ?([A-Z][A-Z0-9_]+)=", ENV_EXAMPLE, re.M))
    missing = sorted(name for name in names if f"`{name}`" not in table)
    assert missing == []


def test_the_docs_say_plainly_what_cloudflare_can_read() -> None:
    # Only when the user sets up a Cloudflare Tunnel of their own: the docs still say so.
    privacy = " ".join((ROOT / "docs" / "PRIVACY.md").read_text().split())
    selfhost = " ".join((ROOT / "docs" / "SELFHOST.md").read_text().split())
    for text in (privacy, selfhost):
        assert "Cloudflare ends the encryption on its own servers" in text
    assert "nobody in between can read it" in privacy
    assert "https://brievie.com/nl/install/#publieke-toegang" in ENV_EXAMPLE
    assert "https://brievie.com/docs/installeren#van-buiten" not in ENV_EXAMPLE


CI_TEXT = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
ROUTES = (ROOT / ".github" / "scripts" / "routes-check.sh").read_text()


def ci_job(name: str) -> str:
    match = re.search(
        rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|^  # |\Z)", CI_TEXT, re.M | re.S
    )
    assert match, name
    return match.group(0)


def test_ci_checks_the_public_route_without_a_tunnel() -> None:
    block = ci_job("one-stack")
    for mode in ("caddy", "listeners", "session", "isolation"):
        assert f"routes-check.sh {mode}" in block, mode
    assert "routes-check.sh token" not in block
    assert "--profile tunnel" not in block
    assert "BRIEVIE_TUNNEL_TOKEN" not in block
    assert 'BRIEVIE_PUBLIC_WEB: "true"' in block
    assert "BRIEVIE_PUBLIC_HOSTNAME: brievie.example.test" in block


def test_ci_validates_the_caddyfile_and_scans_no_cloudflared_image() -> None:
    image = ci_job("image")
    assert "cloudflared" not in image
    assert image.count("brievie/brievie:scan validate --config /etc/caddy/Caddyfile") == 3
    assert "BRIEVIE_TUNNEL_HOST" not in image
    assert not (ROOT / ".trivyignore.cloudflared.yaml").exists()


def test_the_routes_script_checks_what_the_review_asks() -> None:
    for needle in (
        'assert len(servers) == 1, "one server"',
        '"X-Brievie-Route", "X-Brievie-Client-IP", "X-Brievie-Peer-IP", "Host"',
        "max-age=0",
        "= 413",
        "public_web_off",
        "pair_at_home",
        "Bearer junk",
        "--resolve",
        'seen["client_ip"] == seen["peer_ip"]',
        "X-Forwarded-For: 198.51.100.1",
    ):
        assert needle in ROUTES, needle
    assert "caddy:8080" not in ROUTES
