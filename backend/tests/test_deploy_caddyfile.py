"""The Caddyfile enforces the body limit and answers proxy errors in the API shape."""

import json
import re
from pathlib import Path

import pytest

CADDYFILE = (Path(__file__).resolve().parents[2] / "deploy" / "Caddyfile").read_text()


def error_bodies() -> dict[str, dict[str, str]]:
    bodies = {}
    for body in re.findall(r"respond `(\{.*?\})`", CADDYFILE):
        parsed = json.loads(body)
        bodies[parsed["code"]] = parsed
    return bodies


ONE = Path(__file__).resolve().parents[2] / "deploy" / "brievie"
COMPOSE = (ONE / "docker-compose.yml").read_text()


def handle_block(opening: str) -> str:
    """The body of the `handle` block that starts with `opening` (brace matched)."""
    start = CADDYFILE.index(opening) + len(opening)
    depth = 1
    position = start
    while depth:
        depth += {"{": 1, "}": -1}.get(CADDYFILE[position], 0)
        position += 1
    return CADDYFILE[start : position - 1]


def test_document_upload_has_its_own_body_limit() -> None:
    # Two request_body directives on one request both apply and the smaller wins,
    # so each limit lives in its own handle block.
    matcher = handle_block("@documentUpload {").split()
    assert matcher == [
        "method",
        "POST",
        "path_regexp",
        "^/api/v1/workspaces/[^/]+/documents(/files)?$",
    ]
    upload = handle_block("handle @documentUpload {")
    general = handle_block("handle {")
    assert re.search(r"request_body\s*\{\s*max_size \{\$BRIEVIE_MAX_UPLOAD_BYTES\}", upload)
    assert "BRIEVIE_MAX_BODY_BYTES" not in upload
    assert re.search(r"request_body\s*\{\s*max_size 65536\s*\}", general)
    assert "BRIEVIE_MAX" not in code(general)
    assert len(re.findall(r"request_body\s*\{", CADDYFILE)) == 3
    assert "import to_api {args[0]}" in upload
    assert "import to_api {args[0]}" in general


def test_a_general_body_is_complete_before_the_api_hears_of_it() -> None:
    """Audit 28-12, B1: the api answers 8 requests at once (gthread, 2 x 4), and a body that
    came in a byte at a time held one each. Caddy takes a general body in first. The buffer is
    one byte more than the limit: a body that fills the buffer would be passed on unfinished.
    Not the api's 2.6 MB: 250 streams of one HTTP/2 connection would hold 650 MB."""
    assert "request_buffers {args[1]}" in block("(to_api) {")
    general = code(handle_block("handle {"))
    limit = re.search(r"max_size (\d+)", general)
    buffer = re.search(r"import to_api \{args\[0\]\} (\d+)", general)
    assert limit
    assert buffer
    assert (int(limit.group(1)), int(buffer.group(1))) == (65536, 65537)
    assert "unlimited" not in code(CADDYFILE)


def test_only_routes_that_refuse_a_stranger_unread_take_an_unfinished_body() -> None:
    """The uploads and `confirmDocument`: their auth runs before the body is read
    (`test_common_unread_body`)."""
    upload = code(handle_block("handle @documentUpload {"))
    assert "\t\timport to_api {args[0]} 0" in upload.splitlines()
    matcher = handle_block("@confirm {").split()
    pattern = "^/api/v1/workspaces/[^/]+/documents/[^/]+/confirm$"
    assert matcher == ["method", "POST", "path_regexp", pattern]
    confirm = code(handle_block("handle @confirm {"))
    assert re.search(r"max_size \{\$BRIEVIE_MAX_BODY_BYTES\}", confirm)
    assert "\t\timport to_api {args[0]} 65537" in confirm.splitlines()


CONTRACT = Path(__file__).resolve().parents[2] / "docs" / "api" / "openapi.json"
# Lists without a maximum in the contract, whose length the service checks: at most 500
# documents, 20 name variants of 100 characters, and a handful of days.
BOUND_IN_THE_SERVICE = {
    "RuleRunOnDocumentsIn.document_ids": 500,
    "PersonIn.name_variants": 20,
    "AlertsIn.alert_days": 30,
}


def longest(schemas: dict[str, dict[str, object]], schema: object, name: str = "") -> int:
    """About how many characters a value of `schema` may have as JSON. A text without a
    maximum is a code of a closed list, or checked by the service: counted as 100."""
    assert isinstance(schema, dict)
    if "$ref" in schema:
        target = str(schema["$ref"]).rsplit("/", 1)[-1]
        return longest(schemas, schemas[target], target)
    if schema.get("type") == "object":
        parts = schema.get("properties", {})
        assert isinstance(parts, dict)
        return sum(
            len(key) + 6 + longest(schemas, part, f"{name}.{key}") for key, part in parts.items()
        )
    if schema.get("type") == "array":
        most = schema.get("maxItems") or BOUND_IN_THE_SERVICE[name]
        assert isinstance(most, int)
        return most * (3 + longest(schemas, schema["items"], name))
    if schema.get("format") == "uuid":
        return 38
    size = schema.get("maxLength", 100)
    assert isinstance(size, int)
    return size


def test_every_other_request_fits_the_general_limit() -> None:
    """A new operation with a larger body needs a handle of its own, on the condition above."""
    contract = json.loads(CONTRACT.read_text())
    schemas = contract["components"]["schemas"]
    sizes = {}
    for path in contract["paths"].values():
        for operation in path.values():
            content = operation.get("requestBody", {}).get("content", {})
            if "application/json" in content:
                body = content["application/json"]["schema"]
                sizes[operation["operationId"]] = longest(schemas, body)
    # Its quotes have no maximum; with 500 characters each a full form is about 62 KB.
    del sizes["confirmDocument"]
    assert len(sizes) > 70
    # Twice: a character may be more than one byte.
    assert {name: size for name, size in sizes.items() if 2 * size > 65536} == {}


def test_caddy_serves_the_web_apps_files_itself() -> None:
    """Review of the B1 repair: Django served them, so eight clients that asked for a script
    and barely read it held every request of the api. Caddy reads the same files from the image;
    a file that is not there still goes to the api, whose 404 no browser keeps for a year."""
    matcher = [line.split() for line in code(block("\t@webFiles {")).splitlines() if line.strip()]
    assert matcher == [
        ["method", "GET", "HEAD"],
        ["path", "/assets/*"],
        # The folder itself is no file: its empty 404 would be kept for ten years.
        ["not", "path", "*/"],
        ["vars", "brievie_route", "{$BRIEVIE_WEB_ROUTES:private}"],
        ["file", "{"],
        ["root", "/app/webdist"],
        ["}"],
    ]
    files = code(handle_block("handle @webFiles {"))
    # The headers the api gave them: WhiteNoise's for a hashed name, Django's opener policy.
    assert 'header Cache-Control "max-age=315360000, public, immutable"' in files
    assert 'header Cross-Origin-Opener-Policy "same-origin"' in files
    assert re.search(r"file_server \{\s*root /app/webdist\s*\}", files)
    assert "browse" not in files
    assert "to_api" not in files
    # The image has the build there, and Django reads the same place.
    dockerfile = (ONE.parent / "Dockerfile").read_text()
    assert "WORKDIR /app\n" in dockerfile
    assert "COPY --from=web /web/dist ./webdist" in dockerfile
    # Django's own static files (the interactive docs of a developer) are used by nothing in
    # production, and are as large: closed, so they are no second way to hold the api.
    assert "respond 404" in handle_block("handle /static/* {")


def test_a_slow_connection_ends_and_a_slow_phone_does_not() -> None:
    server = block("servers :{$BRIEVIE_CADDY_HTTPS:443} {")
    limits = [line.split() for line in code(server.split("timeouts {")[1]).splitlines()]
    limits = [line for line in limits if line and line != ["}"]]
    # Never a hard limit on a whole body or answer (`read_body`, `write`): it would cut a
    # large scan on a slow phone and the download of an export.
    assert limits == [["read_header", "15s"], ["read_body_idle", "30s", "8192"]]
    upload = handle_block("handle @documentUpload {")
    match = re.search(r"timeouts \{\s*read_timeout (\d+)m (\d+)\s*\}", upload)
    assert match
    minutes, rate = int(match.group(1)), int(match.group(2))
    assert minutes >= 1
    # A weak uplink of 256 kbit/s is 32,000 bytes a second: well above the rate asked.
    assert 1024 <= rate <= 32_000 // 3
    assert "write_timeout" not in code(CADDYFILE)


def test_the_environment_lists_pass_the_upload_limit_to_caddy_api_and_intake() -> None:
    for process in ("caddy", "api", "intake"):
        names = (ONE / "env" / process).read_text().split()
        assert "BRIEVIE_MAX_UPLOAD_BYTES" in names, process


def test_proxy_errors_use_the_error_shape() -> None:
    bodies = error_bodies()
    assert set(bodies) == {"payload_too_large", "server_unavailable"}
    for body in bodies.values():
        assert set(body) == {"code", "message"}
    assert bodies["payload_too_large"]["message"] == "Dit verzoek is te groot."
    assert re.search(r"handle_errors 413\b", CADDYFILE)
    assert re.search(r"handle_errors 502 503 504\b", CADDYFILE)


def test_content_security_policy_allows_no_inline_script_or_eval() -> None:
    match = re.search(r'Content-Security-Policy "([^"]+)"', CADDYFILE)
    assert match
    policy = dict(
        (directive.split(" ", 1)[0], directive.split(" ", 1)[1:] or [""])
        for directive in match.group(1).split("; ")
    )
    assert policy["default-src"] == ["'self'"]
    assert policy["script-src"] == ["'self'"]
    assert policy["frame-ancestors"] == ["'none'"]
    assert "'unsafe-inline'" not in match.group(1)
    assert "'unsafe-eval'" not in match.group(1)


def block(opening: str) -> str:
    """The body of the block that starts with the line `opening` (brace matched)."""
    start = CADDYFILE.index(opening) + len(opening)
    depth = 1
    position = start
    while depth:
        depth += {"{": 1, "}": -1}.get(CADDYFILE[position], 0)
        position += 1
    return CADDYFILE[start : position - 1]


def code(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


# A compose-only install keeps its pasted compose file while BRIEVIE_VERSION moves on: the
# 0.5.0 file passes BRIEVIE_TUNNEL_HOST, this release's passes BRIEVIE_PUBLIC_HOST_MATCH.
# The Caddyfile must honour both, or the public name stops being public by name (H1 of the
# review of PR #65).
OLD_AND_NEW_MATCH = (
    "@public_name host {$BRIEVIE_PUBLIC_HOST_MATCH:public-hostname-not-set.invalid} "
    "{$BRIEVIE_TUNNEL_HOST:old-hostname-not-set.invalid}"
)


def site_home() -> str:
    return block("\n{$BRIEVIE_HOSTNAME} {$BRIEVIE_VPN_HOSTNAME} {$BRIEVIE_PUBLIC_HOSTNAME} {")


def test_every_proxy_to_the_api_sets_the_three_edge_headers() -> None:
    # One snippet holds the only reverse_proxy; header_up replaces a client's value.
    assert code(CADDYFILE).count("reverse_proxy") == 1
    to_api = block("(to_api) {")
    # api:8000 in the nine services, the api's socket in the two-container form (plan T6).
    assert "reverse_proxy {$BRIEVIE_API_UPSTREAM:api:8000} {" in to_api
    for line in (
        "header_up X-Brievie-Route {vars.brievie_route}",
        "header_up X-Brievie-Client-IP {client_ip}",
        "header_up X-Brievie-Peer-IP {remote_host}",
    ):
        assert line in to_api, line
    # Every limit goes through it, and the one site imports the routes.
    assert code(CADDYFILE).count("import to_api {args[0]} ") == 3
    assert "import brievie_routes" in site_home()


def test_there_is_no_tunnel_listener_and_no_cf_connecting_ip() -> None:
    # Owner decision of 26-11: remote access is the user's own tool, forwarding to :443.
    text = code(CADDYFILE)
    assert "8080" not in text
    assert "CF-Connecting-IP" not in text
    assert "client_ip_headers" not in text
    assert "tunnel" not in text.replace("BRIEVIE_TUNNEL_HOST", "").lower()
    # Only the old name of the public-name match stays, for an older compose file.
    assert text.count("BRIEVIE_TUNNEL") == 1
    assert "BRIEVIE_TUNNEL_TOKEN" not in CADDYFILE
    # One site only: every name Caddy answers is served by the block that decides the route.
    sites = [line for line in re.findall(r"^[^\s(#].*\{$", text, re.MULTILINE)]
    assert len(sites) == 1, sites


def test_trusted_proxies_only_from_the_variable_on_443() -> None:
    text = code(CADDYFILE)
    assert text.count("trusted_proxies static") == 1
    on_443 = block("servers :{$BRIEVIE_CADDY_HTTPS:443} {")
    assert "trusted_proxies static {$BRIEVIE_TRUSTED_PROXIES:127.0.0.1/32}" in on_443
    assert "trusted_proxies_strict" in on_443
    # No HTTP/3 (browser test of 0.9.8, K17): Alt-Svc leaked the inner port and no UDP port
    # is published.
    assert "protocols h1 h2" in on_443
    assert "/udp" not in COMPOSE
    # Nobody passes X-Forwarded-For on by hand: Caddy writes it from its trust rules.
    assert not re.search(r"header_up\s+[+-]?X-Forwarded-For", CADDYFILE, re.IGNORECASE)


def test_a_users_own_cloudflared_on_443_lands_on_the_public_route() -> None:
    """What the user's cloudflared sends: the https port, Host = public name and an
    X-Forwarded-For from an address that is not in BRIEVIE_TRUSTED_PROXIES.

    Text rules, since Caddy is not run here (CI's routes-check runs the real thing): the
    site answers the public name, `@public_name` and `@proxied_xff` both turn the route to
    public, and both come after the private default, so they win.
    """
    home = block("\n{$BRIEVIE_HOSTNAME} {$BRIEVIE_VPN_HOSTNAME} {$BRIEVIE_PUBLIC_HOSTNAME} {")
    assert (
        "{$BRIEVIE_PUBLIC_HOSTNAME}"
        in CADDYFILE.split("\n{$BRIEVIE_HOSTNAME}", 1)[1].split("\n", 1)[0]
    )
    assert OLD_AND_NEW_MATCH in home
    for name in ("public_name", "proxied_xff"):
        variables = block(f"vars @{name} {{")
        assert "brievie_route public" in variables, name
        assert home.index("vars @direct {") < home.index(f"vars @{name} {{"), name
    # The api gets the Host as sent (with its port): the origin check needs it.
    assert "import brievie_routes {http.request.hostport}" in home
    # A name that is not set resolves nowhere: unknown Hosts fail closed, never private.
    assert "public-hostname-not-set.invalid" in home


def test_the_route_on_443_is_decided_by_name_first_and_fails_closed() -> None:
    # Security review of PR #53, point 1: the public name is public whatever its source,
    # and Cloudflare's headers on :443 make a request public too.
    home = site_home()
    assert "@outside not remote_ip {$BRIEVIE_TRUSTED_PROXIES:127.0.0.1/32}" in home
    assert OLD_AND_NEW_MATCH in home
    assert "@via_proxy remote_ip {$BRIEVIE_TRUSTED_PROXIES:127.0.0.1/32}" in home
    assert "@cf_ray header Cf-Ray *" in home
    assert "@cf_client header Cf-Connecting-Ip *" in home
    direct = block("vars @direct {")
    assert "brievie_route private" in direct
    assert "brievie_hsts {$BRIEVIE_HSTS_SECONDS:0}" in direct
    for name in ("public_name", "via_proxy", "cf_ray", "cf_client"):
        assert "brievie_route public" in block(f"vars @{name} {{"), name
    # The public name from an untrusted source keeps the home HSTS (it is Caddy's own
    # certificate there); a proxied or Cloudflare request gets a year.
    assert "brievie_hsts" not in block("vars @public_name {")
    for name in ("via_proxy", "cf_ray", "cf_client"):
        assert "brievie_hsts 31536000" in block(f"vars @{name} {{"), name
    # Every vars has a matcher, and private comes first: a later public match wins.
    assert not re.search(r"^\tvars \{", home, re.MULTILINE)
    order = [
        home.index(f"vars @{name} {{")
        for name in ("outside", "direct", "public_name", "via_proxy", "cf_ray", "cf_client")
    ]
    assert order == sorted(order)
    assert "header_up X-Brievie-Via {vars.brievie_via}" in block("(to_api) {")


def test_a_local_source_address_is_never_home() -> None:
    """Review of PR #74, runtime L2: a process inside the two-container form may connect from
    any local address (127.0.0.2, ::1, the container's own); each is public, as 127.0.0.1
    is, whatever BRIEVIE_TRUSTED_PROXIES says. The start writes the list (entry); the
    default covers loopback for the nine-service Caddy."""
    home = site_home()
    assert "@local remote_ip {$BRIEVIE_LOCAL_ADDRESSES:127.0.0.0/8}" in home
    local = block("vars @local {")
    assert "brievie_route public" in local
    assert "brievie_via proxy" in local
    assert home.index("vars @direct {") < home.index("vars @local {")


def test_hsts_comes_from_the_route_var() -> None:
    headers = block("(security_headers) {")
    assert 'Strict-Transport-Security "max-age={vars.brievie_hsts}"' in headers
    assert "BRIEVIE_HSTS_SECONDS" not in code(headers)
    assert "brievie_hsts 31536000" in block("vars @via_proxy {")


def test_the_home_route_keeps_the_host_with_its_port() -> None:
    assert "header_up Host {args[0]}" in block("(to_api) {")
    assert "import brievie_routes {http.request.hostport}" in site_home()
    assert code(CADDYFILE).count("http.request.hostport") == 1


def test_default_sni_is_the_home_name() -> None:
    assert re.search(r"^\tdefault_sni \{\$BRIEVIE_HOSTNAME\}$", CADDYFILE, re.MULTILINE)


def test_only_the_https_port_is_published() -> None:
    # The one container publishes one port, the https listener (no http listener exists
    # and nothing else, such as the api or PostgreSQL, is published).
    lines = COMPOSE.splitlines()
    ports = [line.strip() for line in lines if line.strip().startswith("ports:")]
    assert ports == ["ports:"]
    published = [line.strip() for line in lines if line.startswith('      - "') and ":8443" in line]
    assert published == ['- "${BRIEVIE_PORT:-8443}:8443"']
    assert "expose:" not in COMPOSE


@pytest.mark.parametrize(
    "header",
    ["X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto", "X-Real-IP", "Forwarded", "Via"],
)
def test_a_proxys_header_from_an_untrusted_source_is_public(header: str) -> None:
    # Re-review of PR #53, point 1: a proxy that is not trusted yet and rewrites Host to the
    # home name would otherwise get the private route.
    home = site_home()
    match = re.search(
        r"@proxied_(\w+) \{\n\t\tnot remote_ip "
        r"\{\$BRIEVIE_TRUSTED_PROXIES:127\.0\.0\.1/32\}\n\t\theader "
        + re.escape(header)
        + r" \*\n\t\}",
        home,
    )
    assert match, header
    variables = block(f"vars @proxied_{match.group(1)} {{")
    assert "brievie_route public" in variables
    assert "brievie_via unknown_proxy" in variables
    # After the private default, so it wins over it.
    assert home.index("vars @direct {") < home.index(f"vars @proxied_{match.group(1)} {{")


# What `@direct` and `@vpn` leave out: your trusted proxy and Docker's gateway (one `not`, so
# Caddy adapts it to one list).
NOT_HOME = ["{$BRIEVIE_TRUSTED_PROXIES:127.0.0.1/32}", "{$BRIEVIE_DOCKER_GATEWAYS:127.0.0.1/32}"]


def home_ranges() -> list[str]:
    """The source ranges of `@direct`: the only ones that are ever the private route."""
    direct = block("\t@direct {")
    lines = [line.split() for line in code(direct).splitlines() if line.strip()]
    assert lines == [
        ["remote_ip", *lines[0][1:]],
        ["not", "remote_ip", *NOT_HOME],
    ], lines
    return lines[0][1:]


def test_the_private_route_is_only_for_home_and_vpn_source_addresses() -> None:
    """Security audit, finding 1: the route failed open. Any source without a proxy's
    headers was home, so a router port-forward or a VPS put the internet on the private
    route (password-only sign-in, pairing). Now only a source in the home ranges (RFC 1918,
    IPv4 link-local, IPv6 ULA and link-local) that is not a trusted proxy is private, and
    Tailscale's CGNAT range only for the VPN name (`@vpn`); every other source is public
    first."""
    from apps.access.route import HOME_NETWORKS

    assert home_ranges() == [str(network) for network in HOME_NETWORKS]
    # No shorthand whose meaning Caddy may change, no environment variable, no range that
    # holds loopback or the internet.
    for value in home_ranges():
        assert value[0].isalnum(), value
        assert "{" not in value, value
    direct = block("vars @direct {")
    assert "brievie_route private" in direct
    assert "brievie_via home" in direct
    assert "brievie_hsts {$BRIEVIE_HSTS_SECONDS:0}" in direct
    # Every other source not trusted as a proxy: public, before anything else, so each later
    # match (home, a proxy's header, the public name, Cloudflare) only refines it.
    outside = block("vars @outside {")
    assert "brievie_route public" in outside
    assert "brievie_via outside" in outside
    assert "brievie_hsts {$BRIEVIE_HSTS_SECONDS:0}" in outside
    home = site_home()
    first_vars = re.search(r"^\tvars @(\w+) \{", home, re.MULTILINE)
    assert first_vars
    assert first_vars.group(1) == "outside"
    assert home.index("vars @outside {") < home.index("vars @direct {")
    # The route is set private only there and for the VPN name.
    assert code(CADDYFILE).count("brievie_route private") == 2


def test_docker_gateways_are_never_home_unless_the_owner_says_so() -> None:
    """Both home matchers leave out BRIEVIE_DOCKER_GATEWAYS, which entry derives (and gives
    the api too): the gateways of the container's networks, or a range that matches no home
    address while the owner trusts the gateway (BRIEVIE_TRUST_DOCKER_GATEWAY)."""
    for matcher in ("\t@direct {", "\t@vpn {"):
        assert " ".join(["not remote_ip", *NOT_HOME]) in block(matcher), matcher
    # A source that is not home falls to `@outside`: public.
    assert code(CADDYFILE).count("BRIEVIE_DOCKER_GATEWAYS") == 2


def test_tailscales_cgnat_range_is_home_only_for_the_vpn_name() -> None:
    """Security review of PR #142: 100.64.0.0/10 is also the CGNAT range of ISPs. It is home
    only for a request to BRIEVIE_VPN_HOSTNAME (entry derives the match; a name that resolves
    nowhere while unset), from a source that is not a trusted proxy."""
    from apps.access.route import VPN_NETWORKS

    vpn = [line.split() for line in code(block("\t@vpn {")).splitlines() if line.strip()]
    assert vpn == [
        ["remote_ip", *(str(network) for network in VPN_NETWORKS)],
        ["host", "{$BRIEVIE_VPN_HOST_MATCH:vpn-hostname-not-set.invalid}"],
        ["not", "remote_ip", *NOT_HOME],
    ], vpn
    variables = block("vars @vpn {")
    assert "brievie_route private" in variables
    assert "brievie_via home" in variables
    assert "brievie_hsts {$BRIEVIE_HSTS_SECONDS:0}" in variables
    home = site_home()
    # After the public default and before every public match, which wins over it.
    assert home.index("vars @outside {") < home.index("vars @vpn {")
    for name in ("local", "proxied_xff", "public_name", "via_proxy", "cf_ray", "cf_client"):
        assert home.index("vars @vpn {") < home.index(f"vars @{name} {{"), name


def test_every_request_gets_a_route_via_and_hsts() -> None:
    """`@outside` (not a trusted proxy) and `@via_proxy` (a trusted proxy) together cover
    every source, and each sets all three: no request reaches the api with an empty route
    or sends `max-age=` without a value."""
    home = site_home()
    assert "@via_proxy remote_ip {$BRIEVIE_TRUSTED_PROXIES:127.0.0.1/32}" in home
    for name in ("outside", "via_proxy"):
        variables = block(f"vars @{name} {{")
        for key in ("brievie_route", "brievie_via", "brievie_hsts"):
            assert key in variables, (name, key)


def test_each_via_caddy_writes_is_one_django_knows() -> None:
    from apps.access.route import VIAS

    written = set(re.findall(r"brievie_via (\w+)", code(CADDYFILE)))
    assert written == set(VIAS)
