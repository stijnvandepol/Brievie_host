#!/usr/bin/env bash
# The assertions of the CI jobs `stack` and `compose-stack` about the ways in ("Van buiten
# bereikbaar", docs/SELFHOST.md section 25). Brievie runs no tunnel: a user's own cloudflared
# (or Tailscale, or reverse proxy) is simulated by what it sends to Caddy's https port, a
# request for the public name with an X-Forwarded-For from an address that is not in
# BRIEVIE_TRUSTED_PROXIES.
#
#   routes-check.sh caddy        the adapted Caddyfile: one listener, nobody reads CF-Connecting-IP
#   routes-check.sh listeners    HSTS per route, the public name as a user's own cloudflared sends
#                                it, 413s, forged route headers, the VPN name, a request without SNI
#   routes-check.sh session JAR  a signed-in server admin's view (getExternalAccess) at home with
#                                forged address headers, and for the public name (closed unless
#                                BRIEVIE_PUBLIC_WEB; then the admin's session, which passed the
#                                second step, counts, a throwaway session without the step counts
#                                as none (and only because of that step), a password sign-in gets
#                                the outside sentence, and a forwarded address from an untrusted
#                                peer changes nothing)
#   routes-check.sh slow [JAR]   slow readers of the web's largest script, slow headers and slow
#                                bodies (twice as many as the api answers at once) leave the api
#                                free, and Caddy ends the last two; Caddy serves the web's files
#                                with the api's headers; with a signed-in member's JAR: a slow
#                                upload that keeps up is not cut
#   routes-check.sh oldenv       Caddy with only the 0.5.0 variable: the public name is still public
#   routes-check.sh isolation    a request that reaches the api without Caddy counts as public
#   routes-check.sh isolation-two
#                                the two-container form (spec S 4): no TCP listener but 8080 and
#                                8443; only Caddy's uid opens the api's socket; a request from
#                                inside through Caddy is public; PostgreSQL publishes nothing
#   routes-check.sh isolation-one
#                                the same for the one-container form: one service, 8443 only
#   routes-check.sh gateway public|home
#                                the runner's request (it comes from Docker's gateway) is the public
#                                route with BRIEVIE_TRUST_DOCKER_GATEWAY off, the home route with it
#                                on; Caddy and the api hold the same gateway list
#
# Needs COMPOSE, PUBLIC_HOST (the public name the stack serves), VPN_HOST and RUNNER_TEMP.
# The two-container form sets CADDY_EXEC and API_EXEC (how to run a command as Caddy and as
# the api, with that process's own environment), CADDY_LISTEN (:8443) and SERVICE (brievie);
# the defaults are the nine-service form's. Every assertion is the same for both.
set -euo pipefail
umask 077

: "${COMPOSE:?}" "${PUBLIC_HOST:?}" "${VPN_HOST:?}"
CADDY_EXEC=${CADDY_EXEC:-$COMPOSE exec -T caddy}
API_EXEC=${API_EXEC:-$COMPOSE exec -T api}
CADDY_LISTEN=${CADDY_LISTEN:-:443}
export CADDY_LISTEN
# The published https port the requests go to (one-stack runs the file's own 8443 too). The
# public and unknown names are sent as a tunnel sends them: Host without a port.
WEB_PORT=${WEB_PORT:-443}
at=""
if [ "$WEB_PORT" != 443 ]; then at=":$WEB_PORT"; fi
work=$(mktemp -d "${RUNNER_TEMP:?}/routes-check.XXXXXX")
trap 'rm -rf "${work:?}"' EXIT
# Which check failed: the line, never a value.
set -E
trap 'echo "routes-check.sh: a check failed at line $LINENO." >&2' ERR

# A throwaway web session of a member without a factor, straight in the database from
# inside the api container: `start` prints a new session key, `passed KEY` marks it as
# having passed the second step, `end KEY` removes the session and switches the member off.
probe_session() {
	$API_EXEC python - "$@" <<'PY'
import os, sys
import django
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "brievie.settings")
django.setup()
from django.contrib.auth import BACKEND_SESSION_KEY, HASH_SESSION_KEY, SESSION_KEY
from django.contrib.sessions.backends.db import SessionStore
from django.utils import timezone
from apps.accounts.models import User, UserSession
import uuid
action = sys.argv[1]
if action == "start":
    email = f"ci-probe-{uuid.uuid4().hex[:12]}@example.invalid"
    user = User.objects.create_user(email, None, name="CI probe")
    store = SessionStore()
    store[SESSION_KEY] = str(user.pk)
    store[BACKEND_SESSION_KEY] = "django.contrib.auth.backends.ModelBackend"
    store[HASH_SESSION_KEY] = user.get_session_auth_hash()
    store.create()
    UserSession.objects.create(user=user, session_key=store.session_key, method="password",
                               last_used_at=timezone.now())
    print(store.session_key)
elif action == "passed":
    assert UserSession.objects.filter(session_key=sys.argv[2]).update(second_factor=True) == 1
else:
    row = UserSession.objects.select_related("user").get(session_key=sys.argv[2])
    user = row.user
    row.delete()
    SessionStore(session_key=sys.argv[2]).delete()
    user.is_active = False
    user.save(update_fields=["is_active", "updated_at"])
PY
}

# A request as a user's own cloudflared sends it: the https port, Host = the public name.
outside() {
	curl --silent --insecure --connect-to "$PUBLIC_HOST:443:127.0.0.1:$WEB_PORT" "$@"
}

header_of() { sed -n 2p "$1" | python3 -c "import json,sys; print(json.load(sys.stdin).get('$2', ''))"; }
status_of() { sed -n 1p "$1"; }
body_of() { sed -n '3,$p' "$1"; }

# Caddy was recreated with only the 0.5.0 compose file's variable (BRIEVIE_TUNNEL_HOST): a request
# for the public name with no proxy header at all must still be the public route, which
# pairing tells (403 pair_at_home).
check_oldenv() {
	answer=$(outside --retry 10 --retry-delay 2 --retry-all-errors --request POST \
		--header 'Content-Type: application/json' "https://$PUBLIC_HOST/api/v1/devices/pairing-challenges")
	test "$(jq -r .code <<<"$answer")" = pair_at_home
	echo "Old compose variable: the public name is still the public route."
}

check_caddy() {
	$CADDY_EXEC caddy adapt --config /etc/caddy/Caddyfile --adapter caddyfile >"$work/caddy.json"
	python3 - "$work/caddy.json" <<'PY'
import json, os, sys
config = json.load(open(sys.argv[1]))
servers = config["apps"]["http"]["servers"]
assert len(servers) == 1, "one server"
for name, server in servers.items():
    assert server.get("listen") == [os.environ["CADDY_LISTEN"]], (name, server.get("listen"))
    assert server.get("client_ip_headers") is None, (name, server.get("client_ip_headers"))
    assert server["trusted_proxies"]["ranges"], name
proxies = []
def walk(node):
    if isinstance(node, dict):
        if node.get("handler") == "reverse_proxy":
            proxies.append(node)
        for value in node.values():
            walk(value)
    elif isinstance(node, list):
        for value in node:
            walk(value)
walk(config)
assert proxies, "no reverse_proxy"
for proxy in proxies:
    # Caddy stores header names in their canonical spelling (X-Brievie-Client-Ip).
    up = {name.lower(): value for name, value in proxy["headers"]["request"]["set"].items()}
    for header in ("X-Brievie-Route", "X-Brievie-Client-IP", "X-Brievie-Peer-IP", "Host"):
        assert header.lower() in up, (header, up)
    assert up["x-brievie-client-ip"] == ["{http.vars.client_ip}"], up
# Slow connections (audit 28-12, B1): what Caddy itself made of the timeouts and the buffer.
SECOND = 10**9
for name, server in servers.items():
    assert server["read_header_timeout"] == 15 * SECOND, (name, server)
    assert (server["read_idle_timeout"], server["read_min_rate"]) == (30 * SECOND, 8192), name
    assert "read_timeout" not in server and "write_timeout" not in server, name
buffers = sorted(proxy.get("request_buffers", 0) for proxy in proxies)
assert buffers == [0, 65537, 65537], buffers
limits = []
def bodies(node):
    if isinstance(node, dict):
        if node.get("handler") == "request_body":
            limits.append(node["max_size"])
        for value in node.values():
            bodies(value)
    elif isinstance(node, list):
        for value in node:
            bodies(value)
bodies(config)
assert len(limits) == 3 and min(limits) == 65536, limits
# The web app's files: by Caddy itself, only on the routes where the web is open.
files = []
def served(node):
    if isinstance(node, dict):
        if any(isinstance(h, dict) and h.get("handler") == "file_server" for h in node.get("handle") or []):
            files.append(node)
        for value in node.values():
            served(value)
    elif isinstance(node, list):
        for value in node:
            served(value)
served(config)
assert len(files) == 1, files
print(f"Caddy: {len(proxies)} proxies set the edge headers; one listener; no CF-Connecting-IP.")
# Security audit, finding 1: the private route only from the home and VPN ranges, as Caddy
# itself adapted the matcher (not a trusted proxy, and the source in the list).
HOME = ["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "fc00::/7",
        "fe80::/10"]
VPN = ["100.64.0.0/10"]
private = []
def routes(node):
    if isinstance(node, dict):
        handlers = node.get("handle")
        if isinstance(handlers, list):
            for handler in handlers:
                if isinstance(handler, dict) and handler.get("handler") == "vars" \
                        and handler.get("brievie_route") == "private":
                    private.append(node.get("match"))
        for value in node.values():
            routes(value)
    elif isinstance(node, list):
        for value in node:
            routes(value)
routes(config)
assert len(private) == 2, private
ranges = sorted(tuple(match[0]["remote_ip"]["ranges"]) for match in private)
assert ranges == sorted([tuple(HOME), tuple(VPN)]), private
for match in private:
    assert isinstance(match, list) and len(match) == 1, match
    assert match[0]["not"][0]["remote_ip"]["ranges"], match
    if match[0]["remote_ip"]["ranges"] == VPN:
        # Tailscale's CGNAT range only for the VPN name (never for any Host).
        assert match[0]["host"], match
print("Caddy: the private route only from", " ".join(HOME), "(", " ".join(VPN),
      "for the VPN name ) and never a trusted proxy.")
PY
}

# Audit 28-12, B1: the api answers 8 requests at once (2 x 4 threads). Sixteen clients of each
# kind stall in the header, in a sign-in's body and in an upload's body, or let a body trickle
# in; sixteen more ask for the web app's largest script many times over and read nothing. A
# normal request must still be answered at once, and Caddy must end the stalled ones by itself.
# With JAR: an upload that is slow but fast enough, by a signed-in member, is not cut.
check_slow() {
	WEB_PORT="$WEB_PORT" SLOW_JAR="${1:-}" python3 - <<'PY'
import http.client, json, os, re, socket, ssl, time, urllib.request
PORT = int(os.environ["WEB_PORT"])
HOST = "localhost" if PORT == 443 else f"localhost:{PORT}"
context = ssl.create_default_context()
context.check_hostname = False
context.verify_mode = ssl.CERT_NONE

def opened(data: str, receive_buffer: int = 0) -> ssl.SSLSocket:
    raw = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if receive_buffer:
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, receive_buffer)
    raw.settimeout(20)
    raw.connect(("127.0.0.1", PORT))
    client = context.wrap_socket(raw, server_hostname="localhost")
    client.sendall(data.encode())
    return client

def post(path: str, kind: str, length: int) -> str:
    return (f"POST {path} HTTP/1.1\r\nHost: {HOST}\r\nOrigin: https://{HOST}\r\n"
            f"Content-Type: {kind}\r\nContent-Length: {length}\r\n\r\n")

def get(path: str, method: str = "GET") -> http.client.HTTPResponse:
    request = urllib.request.Request(f"https://{HOST}{path}", method=method)
    return urllib.request.urlopen(request, timeout=10, context=context)

def answers_at_once(behind: str) -> None:
    for _ in range(5):
        started = time.monotonic()
        with get("/api/v1/health") as answer:
            assert answer.status == 200, answer.status
        took = time.monotonic() - started
        assert took < 5, f"a normal request waited {took:.1f} s behind {behind}"

# The web app's files, from Caddy: with the headers the api used to give them.
with get("/") as answer:
    names = sorted(set(re.findall(r'"(/assets/[^"]+)"', answer.read().decode())))
sizes = {}
for name in names:
    with get(name, "HEAD") as answer:
        sizes[name] = int(answer.headers["Content-Length"])
        assert answer.headers["Cache-Control"] == "max-age=315360000, public, immutable", name
        assert answer.headers["Cross-Origin-Opener-Policy"] == "same-origin", name
        assert "default-src 'self'" in answer.headers["Content-Security-Policy"], name
        assert answer.headers["X-Content-Type-Options"] == "nosniff", name
        kind = "javascript" if name.endswith(".js") else "css"
        assert kind in answer.headers["Content-Type"], (name, answer.headers["Content-Type"])
largest = max(sizes, key=lambda name: sizes[name])
for missing in ("/assets/missing-1a2b3c4d.js", "/static/x.js"):
    try:
        get(missing).close()
        raise SystemExit(f"{missing} was answered.")
    except urllib.error.HTTPError as error:
        assert error.code == 404, (missing, error.code)
        assert "immutable" not in (error.headers["Cache-Control"] or ""), missing

# Asked for so often that no buffer on the way takes it all in: at least 32 MB each.
times = 32_000_000 // sizes[largest] + 1
script = f"GET {largest} HTTP/1.1\r\nHost: {HOST}\r\n\r\n" * min(times, 400)
readers = [opened(script, receive_buffer=4096) for _ in range(16)]
time.sleep(2)
answers_at_once("slow readers of a script")
for client in readers:
    client.close()
print(f"Slow readers of {largest} ({sizes[largest]} bytes): a normal request is answered at once.")

UPLOAD = "/api/v1/workspaces/00000000-0000-0000-0000-000000000000/documents"
# More than a general request may have, declared at once: refused at once, not passed on and
# waited for (a body that filled Caddy's buffer and then stopped held a request of the api).
for _ in range(16):
    client = opened(post("/api/v1/auth/login", "application/json", 2_000_000) + "{" * 70_000)
    client.settimeout(5)
    refused = b""
    try:
        while b"payload_too_large" not in refused:
            piece = client.recv(4096)
            if not piece:
                break
            refused += piece
    except TimeoutError:
        raise SystemExit("A body that is too large and stops got no answer.") from None
    assert refused.startswith(b"HTTP/1.1 413 "), refused[:40]
    assert b"payload_too_large" in refused, refused[-200:]
    client.close()
print("Too large and then silent: 413 at once.")

# Within the limit, so Caddy waits for the rest.
LOGIN = post("/api/v1/auth/login", "application/json", 60_000) + "{"
KINDS = {
    "header": f"POST /api/v1/auth/login HTTP/1.1\r\nHost: {HOST}\r\nX-Slow: ",
    "body": LOGIN,
    "trickling body": LOGIN,
    "upload": post(UPLOAD, "multipart/form-data; boundary=x", 2_000_000) + "--x",
}
slow = {opened(data): kind for kind, data in KINDS.items() for _ in range(16)}
time.sleep(2)
answers_at_once("slow requests")
print("Slow connections: a normal request is answered at once.")

# 15 s for a header, 30 s for a body, a few more for one that brings 1,000 bytes a second (the
# lowest rate is 8,192): with some room, all have an answer or are closed. An upload from
# nobody was refused before its body was read.
end = time.monotonic() + 60
while slow and time.monotonic() < end:
    for client, kind in list(slow.items()):
        client.settimeout(0.01)
        try:
            client.recv(4096)
        except TimeoutError:
            # Nothing yet. (Only a TLS session ticket ends here too.)
            if kind != "trickling body":
                continue
            client.settimeout(5)
            try:
                client.sendall(b" " * 1000)
                continue
            except OSError:
                pass
        except OSError:
            pass
        client.close()
        del slow[client]
    time.sleep(1)
if slow:
    raise SystemExit(f"Caddy left open: {sorted(set(slow.values()))}")
print("Slow connections: Caddy ends a stalled header and a stalled or trickling body.")

if not os.environ["SLOW_JAR"]:
    raise SystemExit(0)
# A slow phone: 16 KiB a second for 75 s, past the first minute. No real page, so the api
# refuses it (422, and keeps nothing), but only after it had the whole body.
cookies = {}
for line in open(os.environ["SLOW_JAR"]):
    fields = line.rstrip("\n").split("\t")
    if len(fields) == 7:
        cookies[fields[5]] = fields[6]
sent = "; ".join(f"{name}={value}" for name, value in cookies.items())
listed = urllib.request.Request(f"https://{HOST}/api/v1/workspaces", headers={"Cookie": sent})
with urllib.request.urlopen(listed, timeout=10, context=context) as answer:
    workspace = json.load(answer)[0]["id"]
start = b'--x\r\nContent-Disposition: form-data; name="metadata"\r\n\r\n'
finish = b"\r\n--x--\r\n"
CHUNK, SECONDS = 16_384, 75
length = len(start) + CHUNK * SECONDS + len(finish)
phone = opened(
    post(f"/api/v1/workspaces/{workspace}/documents", "multipart/form-data; boundary=x", length)
    .replace("\r\n\r\n", f"\r\nCookie: {sent}\r\nX-CSRFToken: {cookies['csrftoken']}\r\n\r\n")
)
phone.sendall(start)
for _ in range(SECONDS):
    phone.sendall(b"x" * CHUNK)
    time.sleep(1)
phone.settimeout(0.5)
try:
    early = phone.recv(4096)
except TimeoutError:
    pass
else:
    raise SystemExit(f"The slow upload was answered before its end: {early[:40]!r}")
phone.settimeout(30)
phone.sendall(finish)
status = phone.recv(4096).split(b"\r\n", 1)[0].decode()
assert status.split()[1] == "422", status
print(f"A slow upload of {SECONDS} s by a member is not cut: {status}")
PY
}

check_listeners() {
	# The home name: HSTS 0 (the private CA), as before.
	curl --silent --show-error --insecure --dump-header "$work/home.h" --output /dev/null \
		https://localhost$at/api/v1/health
	grep -qi '^strict-transport-security: max-age=0' "$work/home.h"
	# A user's own cloudflared: the https port, Host = the public name, X-Forwarded-For from an
	# address that is not in BRIEVIE_TRUSTED_PROXIES. It is the public route and the app's own
	# paths answer.
	code=$(outside --output /dev/null --write-out '%{http_code}' \
		--header 'X-Forwarded-For: 198.51.100.1' "https://$PUBLIC_HOST/api/v1/health")
	test "$code" = 200
	head -c 3000000 /dev/zero | tr '\0' x >"$work/big"
	code=$(curl --silent --insecure --dump-header "$work/big.h" --output /dev/null --write-out '%{http_code}' \
		--header 'Content-Type: application/json' --data-binary @"$work/big" https://localhost$at/api/v1/auth/login)
	test "$code" = 413
	grep -qi '^strict-transport-security: max-age=0' "$work/big.h"
	# A forged route header changes nothing: for the public name "private" is overwritten to
	# public, so a session-only operation is closed; on :443 at home "public" is overwritten to
	# private, so it is only unauthenticated.
	forged=$(outside --header 'X-Brievie-Route: private' --header 'X-Forwarded-For: 198.51.100.1' \
		"https://$PUBLIC_HOST/api/v1/server/audit-events")
	if [ "${PUBLIC_WEB:-false}" = true ]; then
		# The web is open on the public address: the operation's own auth answers.
		test "$(jq -r .code <<<"$forged")" = not_authenticated
	else
		test "$(jq -r .code <<<"$forged")" = public_web_off
		# A junk Bearer header opens nothing either.
		code=$(outside --output /dev/null --write-out '%{http_code}' --request POST \
			--header 'Authorization: Bearer junk' --header 'X-Brievie-Route: private' \
			--header 'X-Forwarded-For: 198.51.100.1' --header 'Content-Type: application/json' \
			"https://$PUBLIC_HOST/api/v1/auth/login")
		test "$code" = 403
	fi
	body=$(curl --silent --insecure --header 'X-Brievie-Route: public' \
		https://localhost$at/api/v1/server/audit-events)
	test "$(jq -r .code <<<"$body")" = not_authenticated
	# The route is decided by name first (security review of PR #53): the public name from an
	# untrusted source, and Cloudflare's headers on :443, are public whatever the source.
	pub=$(curl --silent --insecure --connect-to "$PUBLIC_HOST:443:127.0.0.1:$WEB_PORT" \
		--header 'X-Brievie-Route: private' --header 'X-Forwarded-For: 198.51.100.1' \
		"https://$PUBLIC_HOST/api/v1/server/audit-events")
	cf=$(curl --silent --insecure --header 'Cf-Ray: 0123456789abcdef-AMS' \
		https://localhost$at/api/v1/server/audit-events)
	if [ "${PUBLIC_WEB:-false}" = true ]; then
		test "$(jq -r .code <<<"$pub")" = not_authenticated
		test "$(jq -r .code <<<"$cf")" = not_authenticated
	else
		test "$(jq -r .code <<<"$pub")" = public_web_off
		test "$(jq -r .code <<<"$cf")" = public_web_off
		code=$(curl --silent --insecure --output /dev/null --write-out '%{http_code}' \
			--connect-to "$PUBLIC_HOST:443:127.0.0.1:$WEB_PORT" "https://$PUBLIC_HOST/")
		test "$code" = 403
	fi
	# A proxy that is not trusted yet (re-review of PR #53): each of its headers on :443 from an
	# untrusted source makes the request public, whatever its Host. Pairing tells public from
	# private in both modes (public: 403 pair_at_home).
	for header in 'X-Forwarded-For: 198.51.100.1' 'X-Forwarded-Host: localhost' \
		'X-Forwarded-Proto: https' 'X-Real-IP: 198.51.100.1' 'Forwarded: for=198.51.100.1' \
		'Via: 1.1 proxy'; do
		answer=$(curl --silent --insecure --request POST --header 'Content-Type: application/json' \
			--header "$header" https://localhost$at/api/v1/devices/pairing-challenges)
		test "$(jq -r .code <<<"$answer")" = pair_at_home || {
			echo "Not public with: ${header%%:*}" >&2
			exit 1
		}
	done
	# Pairing and the server's addresses never go through the public name (pair_at_home), and
	# the app's own paths stay open there.
	answer=$(outside --request POST --header 'Content-Type: application/json' \
		--header 'X-Forwarded-For: 198.51.100.1' "https://$PUBLIC_HOST/api/v1/devices/pairing-challenges")
	test "$(jq -r .code <<<"$answer")" = pair_at_home
	# Caddy publishes the CA only once its local authority has started; wait (bounded) for that,
	# then assert the answer exactly as before.
	for _ in $(seq 1 30); do
		code=$(outside --output /dev/null --write-out '%{http_code}' \
			--header 'X-Forwarded-For: 198.51.100.1' "https://$PUBLIC_HOST/api/v1/server/ca-certificate")
		test "$code" = 200 && break
		sleep 2
	done
	test "$code" = 200
	# An unknown Host is served by no site: it never reaches the api.
	other=$(curl --silent --insecure --connect-to "unknown.example.test:443:127.0.0.1:$WEB_PORT" \
		https://unknown.example.test/api/v1/health || true)
	if grep -q server_version <<<"$other"; then
		echo "An unknown Host reached the api." >&2
		exit 1
	fi
	# The VPN name is served by the private CA, and a call without SNI gets a certificate.
	curl --fail --silent --show-error --insecure --resolve "$VPN_HOST:$WEB_PORT:127.0.0.1" \
		"https://$VPN_HOST$at/api/v1/health" >/dev/null
	curl --fail --silent --show-error --insecure --header 'Host: localhost' \
		https://127.0.0.1$at/api/v1/health >/dev/null
	echo "Listeners: HSTS per route, a user's own cloudflared, 413s, forged routes, VPN name and no SNI."
}

check_session() {
	jar=${1:?usage: routes-check.sh session JAR}
	session=$(awk '$6 == "sessionid" { print $7 }' "$jar" | tail -n 1)
	test -n "$session" || { echo "No session in the cookie jar." >&2; exit 1; }
	echo "::add-mask::$session"
	# :443 with forged address and route headers: Brievie sees the peer, private, https.
	# (CF-Connecting-IP on :443 would make the request public: checked below.)
	# (A proxy's header such as X-Forwarded-For makes it public: checked below and in listeners.)
	curl --silent --show-error --insecure --cookie "sessionid=$session" \
		--header 'X-Brievie-Client-IP: 198.51.100.3' --header 'X-Brievie-Route: public' \
		--header 'X-Brievie-Peer-IP: 198.51.100.4' --header 'X-Brievie-Via: proxy' \
		https://localhost$at/api/v1/server/external-access >"$work/home.json"
	python3 - "$work/home.json" <<'PY'
import json, sys
seen = json.load(open(sys.argv[1]))["seen_as"]
assert seen["route"] == "private", seen
assert seen["secure"] is True, seen
assert seen["client_ip"] == seen["peer_ip"], seen
assert not seen["client_ip"].startswith("198.51.100."), seen
print("Home route: forged address headers change nothing:", seen["route"], "https")
codes = [c["code"] for c in json.load(open(sys.argv[1]))["checks"]]
# Seen by the listeners check before: the public name from an untrusted source (a user's own
# cloudflared that is not in BRIEVIE_TRUSTED_PROXIES yet).
assert "public_name_from_untrusted_source" in codes, codes
assert "cloudflare_on_https_port" not in codes, codes
assert "unknown_proxy" in codes, codes
print("The page shows what the server saw:", codes)
PY
	# CF-Connecting-IP on :443: public (point 1 of the review), and still the peer counts.
	code=$(curl --silent --insecure --cookie "sessionid=$session" --output "$work/cf.json" \
		--write-out '%{http_code}' --header 'CF-Connecting-IP: 198.51.100.2' \
		--header 'X-Forwarded-For: 198.51.100.1' \
		https://localhost$at/api/v1/server/external-access)
	if [ "${PUBLIC_WEB:-false}" = true ]; then
		# The admin's session passed the second step (setting it up is a step of the setup), so
		# it counts on the public route too: what it saw is the public route.
		test "$code" = 200
		test "$(jq -r .seen_as.route "$work/cf.json")" = public
		echo "Cloudflare's and a proxy's headers on :443: public."
	else
		test "$code" = 403
		test "$(jq -r .code "$work/cf.json")" = public_web_off
	fi
	# The same session for the public name, as a user's own cloudflared forwards it: the https
	# port, Host = the public name, an X-Forwarded-For from an untrusted peer.
	forward=(--header 'X-Forwarded-For: 198.51.100.1' --header 'X-Brievie-Client-IP: 198.51.100.3'
		--header 'X-Brievie-Route: private')
	code=$(outside --cookie "sessionid=$session" --output "$work/pub.json" --write-out '%{http_code}' \
		"${forward[@]}" "https://$PUBLIC_HOST/api/v1/server/external-access")
	if [ "${PUBLIC_WEB:-false}" = true ]; then
		# The web is on outside and the session passed the second step: it is let in.
		test "$code" = 200
		test "$(jq -r .seen_as.route "$work/pub.json")" = public
		# The forwarded address of an untrusted peer is not believed: the visitor is the peer.
		python3 - "$work/pub.json" <<'PY'
import json, sys
seen = json.load(open(sys.argv[1]))["seen_as"]
assert seen["client_ip"] == seen["peer_ip"], seen
assert not seen["client_ip"].startswith("198.51.100."), seen
PY
		# A session without the second step counts as none here. Tried on a throwaway session
		# of a member without a factor (the admin's jar is used by later steps, and a session
		# of an account with a factor that skipped the step is ended on its first request):
		# at home it counts, for the public name it is none, and marked as having passed the
		# second step it is let in, so the 401 is the step and nothing else.
		probe=$(probe_session start | tail -n 1)
		echo "::add-mask::$probe"
		# Removed again on any way out of this check, a failed assertion included.
		trap 'probe_session end "$probe" || true; rm -rf "${work:?}"' EXIT
		code=$(curl --silent --insecure --cookie "sessionid=$probe" --output /dev/null \
			--write-out '%{http_code}' "https://localhost$at/api/v1/me")
		test "$code" = 200
		code=$(outside --cookie "sessionid=$probe" --output "$work/probe.json" --write-out '%{http_code}' \
			"${forward[@]}" "https://$PUBLIC_HOST/api/v1/me")
		test "$code" = 401
		test "$(jq -r .code "$work/probe.json")" = not_authenticated
		probe_session passed "$probe"
		code=$(outside --cookie "sessionid=$probe" --output /dev/null --write-out '%{http_code}' \
			"${forward[@]}" "https://$PUBLIC_HOST/api/v1/me")
		probe_session end "$probe"
		trap 'rm -rf "${work:?}"' EXIT
		test "$code" = 200
		echo "Public route: a session without the second step is none; the same one past it counts."
		# A password sign-in for the public name answers the outside sentence (an account
		# without a factor gets the same answer as a wrong password).
		wrong=$(head -c 18 /dev/urandom | base64)
		login=$(jq -cn --arg p "$wrong" '{email: "ci@example.invalid", password: $p}')
		outside --request POST --header 'Content-Type: application/json' --data "$login" \
			"https://$PUBLIC_HOST/api/v1/auth/login" >"$work/t"
		jq -e '.code == "invalid_credentials" and (.message | contains("tweestapsverificatie"))' "$work/t" >/dev/null
		# The visitor's address is the peer, never a forwarded header: six wrong passwords for
		# one new address, each with another X-Forwarded-For, lock that peer (axes, after 5);
		# the per-account slow-down starts only after 10, so only the address makes the sixth a 429.
		email="ci-$(head -c 6 /dev/urandom | od -An -tx1 | tr -d ' \n')@example.invalid"
		login=$(jq -cn --arg e "$email" --arg p "$wrong" '{email: $e, password: $p}')
		for attempt in 1 2 3 4 5 6; do
			code=$(outside --output /dev/null --write-out '%{http_code}' --request POST \
				--header 'Content-Type: application/json' \
				--header "X-Forwarded-For: 198.51.100.$((20 + attempt))" --data "$login" \
				"https://$PUBLIC_HOST/api/v1/auth/login")
			if [ "$attempt" -lt 6 ]; then
				test "$code" = 401
			else
				test "$code" = 429
			fi
		done
		echo "Public route: the visitor is the peer; X-Forwarded-For from an untrusted peer changes nothing."
		echo "Public route: a session needs the second step, and so does a password sign-in."
	else
		test "$code" = 403
		test "$(jq -r .code "$work/pub.json")" = public_web_off
		echo "Public route: a web session is closed while BRIEVIE_PUBLIC_WEB is off."
	fi
}

check_isolation() {
	project=${COMPOSE_PROJECT:-brievie}
	image=$(docker inspect "$($COMPOSE ps -q caddy)" --format '{{.Config.Image}}')
	# A container that does reach the api directly (here the worker) cannot pose as Caddy.
	$COMPOSE exec -T worker python - <<'PY' >"$work/bypass"
import http.client, json
conn = http.client.HTTPConnection("api", 8000, timeout=10)
conn.request("GET", "/api/v1/server/audit-events", headers={
    "Host": "localhost", "X-Brievie-Route": "private", "X-Brievie-Via": "home",
    "X-Brievie-Client-IP": "198.51.100.2", "X-Forwarded-Proto": "https"})
resp = conn.getresponse()
print(resp.status)
print(json.loads(resp.read())["code"])
PY
	if [ "${PUBLIC_WEB:-false}" = true ]; then
		test "$(sed -n 2p "$work/bypass")" = not_authenticated
	else
		test "$(sed -n 1p "$work/bypass")" = 403
		test "$(sed -n 2p "$work/bypass")" = public_web_off
	fi
	echo "Isolation: a request around Caddy is public."
}

# The two-container form (spec S 4): one container, so the walls are the network listeners,
# the socket's directory and Caddy's own classification of a caller from inside.
check_isolation_two() {
	service=${SERVICE:-brievie}
	# 1. No TCP listener in the container but Caddy's 8080 and 8443 (the network namespace is
	#    the container's; /proc/net/tcp lists every socket in it, state 0A = LISTEN). Docker's
	#    own resolver of a compose network listens on 127.0.0.11 (a random port) in every
	#    container: dockerd's, not a process of the container (measured), so it is left out.
	$COMPOSE exec -T "$service" cat /proc/net/tcp /proc/net/tcp6 >"$work/tcp"
	python3 - "$work/tcp" <<'PY'
import sys
DOCKER_DNS = "0B00007F"  # 127.0.0.11, as /proc/net/tcp writes it
ports, docker = set(), 0
for line in open(sys.argv[1]):
    fields = line.split()
    if len(fields) > 3 and fields[3] == "0A":
        address, port = fields[1].rsplit(":", 1)
        if address == DOCKER_DNS:
            docker += 1
            continue
        ports.add(int(port, 16))
assert ports == {8080, 8443}, sorted(ports)
print("Listeners: only", sorted(ports), f"(and Docker's resolver on 127.0.0.11: {docker})")
PY
	# 2. The api's socket: every uid but Caddy's (and the api's own) is refused by its
	#    directory; Caddy's uid gets an answer. Tried in forked children that take each
	#    process's uid, gid and groups (the container's root may; the child then has none).
	$COMPOSE exec -T "$service" /opt/venv/bin/python -I - <<'PY'
import errno, os, socket, sys
sys.path.insert(0, "/app")
from apps.common import ids
SOCKET = "/run/brievie/api/api.sock"
REQUEST = b"GET /api/v1/health HTTP/1.0\r\nHost: localhost\r\n\r\n"
def tried(name: str) -> str:
    row = ids.PROCESSES[name]
    read_end, write_end = os.pipe()
    child = os.fork()
    if child == 0:
        result = b"?"
        try:
            os.setgroups([row.gid, *row.groups])
            os.setgid(row.gid)
            os.setuid(row.uid)
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            client.settimeout(10)
            client.connect(SOCKET)
            client.sendall(REQUEST)
            result = client.recv(12)
        except OSError as error:
            result = errno.errorcode.get(error.errno or 0, "OSError").encode()
        os.write(write_end, result)
        os._exit(0)
    os.close(write_end)
    answer = os.read(read_end, 64).decode()
    os.waitpid(child, 0)
    return answer
seen = {name: tried(name) for name in ("worker", "intake", "courier", "keeper", "parser", "publish", "init", "caddy")}
print("The api's socket per uid:", seen)
for name in ("worker", "intake", "courier", "keeper", "parser", "publish", "init"):
    assert seen[name] == "EACCES", (name, seen[name])
assert seen["caddy"].startswith("HTTP/1."), seen["caddy"]
PY
	# 2b. A peer that may open the socket but is not Caddy (the api's own uid, root) and
	#    forges Caddy's headers is the public route: the api believes them only from Caddy's
	#    uid (SO_PEERCRED; legacy `isolation` does the same around Caddy's address).
	$COMPOSE exec -T "$service" /opt/venv/bin/python -I - <<'PY'
import http.client, json, os, socket, sys
sys.path.insert(0, "/app")
from apps.common import ids
SOCKET = "/run/brievie/api/api.sock"
class Unix(http.client.HTTPConnection):
    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(20)
        self.sock.connect(SOCKET)
def forged(name: str) -> str:
    read_end, write_end = os.pipe()
    child = os.fork()
    if child == 0:
        answer = "?"
        try:
            if name != "root":
                row = ids.PROCESSES[name]
                os.setgroups([row.gid, *row.groups])
                os.setgid(row.gid)
                os.setuid(row.uid)
            conn = Unix("localhost", timeout=20)
            conn.request("POST", "/api/v1/devices/pairing-challenges", body=b"{}", headers={
                "Host": "localhost", "Content-Type": "application/json",
                "X-Brievie-Route": "private", "X-Brievie-Via": "home",
                "X-Brievie-Client-IP": "198.51.100.2", "X-Forwarded-Proto": "https"})
            answer = str(json.loads(conn.getresponse().read()).get("code"))
        except Exception as error:  # noqa: BLE001 (reported, never a pass)
            answer = type(error).__name__
        os.write(write_end, answer.encode())
        os._exit(0)
    os.close(write_end)
    answer = os.read(read_end, 256).decode()
    os.waitpid(child, 0)
    return answer
seen = {name: forged(name) for name in ("api", "root")}
print("Over the socket, not Caddy, with Caddy's headers forged:", seen)
for name, code in seen.items():
    assert code == "pair_at_home", (name, code)
PY
	# 3. A process inside that calls Caddy itself, with a forged route header, is the public
	#    route: from 127.0.0.1 (the default trusted proxy), and from every other address it
	#    can bind as its source (127.0.0.2, ::1 where the container has it, the container's
	#    own address; review of PR #74, runtime L2), whatever BRIEVIE_TRUSTED_PROXIES holds.
	$COMPOSE exec -T "$service" /opt/venv/bin/python -I - <<'PY'
import http.client, json, os, socket, ssl, sys
sys.path.insert(0, "/app")
from apps.common import ids
row = ids.PROCESSES["worker"]
os.setgroups([row.gid, *row.groups])
os.setgid(row.gid)
os.setuid(row.uid)
context = ssl.create_default_context()
context.check_hostname = False
context.verify_mode = ssl.CERT_NONE
own = socket.gethostbyname(socket.gethostname())
tries = [("127.0.0.1", None), ("127.0.0.1", "127.0.0.2"), (own, None)]
try:
    socket.create_connection(("::1", 8443), timeout=5).close()
    tries.append(("::1", None))
except OSError as error:
    print("No ::1 in this container:", type(error).__name__)
seen = {}
for target, source in tries:
    conn = http.client.HTTPSConnection(
        target, 8443, timeout=20, context=context,
        source_address=(source, 0) if source else None)
    conn.request("POST", "/api/v1/devices/pairing-challenges", body=b"{}", headers={
        "Host": "localhost", "Content-Type": "application/json",
        "X-Brievie-Route": "private", "X-Brievie-Via": "home"})
    response = conn.getresponse()
    seen[f"{source or 'any'}->{target}"] = json.loads(response.read()).get("code")
print("From inside through Caddy, with a forged route:", seen)
assert seen and set(seen.values()) == {"pair_at_home"}, seen
PY
	if [ "${FORM:-two}" = one ]; then
		# 4. One container: no other service, and only Caddy's HTTPS port is published.
		$COMPOSE config --format json >"$work/config.json"
		python3 - "$work/config.json" <<'PY'
import json, sys
config = json.load(open(sys.argv[1]))
assert list(config["services"]) == ["brievie"], list(config["services"])
published = [p for s in config["services"].values() for p in s.get("ports") or []]
# The file publishes 8443; the CI override adds 443 to the same port inside.
assert published and {int(p["target"]) for p in published} == {8443}, published
print("One container: no postgres service; published: 8443 only.")
PY
		echo "Isolation (one container): only 8080/8443, the socket for Caddy only, inside is public."
		return
	fi
	# 4. PostgreSQL publishes nothing and is only on the internal network; only Caddy's two
	#    ports are published.
	$COMPOSE config --format json >"$work/config.json"
	python3 - "$work/config.json" <<'PY'
import json, sys
config = json.load(open(sys.argv[1]))
postgres = config["services"]["postgres"]
assert not postgres.get("ports"), postgres.get("ports")
assert list(postgres["networks"]) == ["db"], postgres["networks"]
assert config["networks"]["db"].get("internal") is True, config["networks"]["db"]
published = [p for s in config["services"].values() for p in s.get("ports") or []]
assert sorted(int(p["target"]) for p in published) == [8080, 8443], published
print("PostgreSQL: no port, only on the internal network; published: 8080 and 8443 only.")
PY
	echo "Isolation (two containers): only 8080/8443, the socket for Caddy only, inside is public."
}

# Docker's gateway and the route (the one-stack job runs it twice, once with
# BRIEVIE_TRUST_DOCKER_GATEWAY off: `public`, once on: `home`). The runner reaches
# https://localhost through the gateway. Pairing says the route exactly: the public route
# answers 403 pair_at_home, the home route anything else (a body without that code, not 403).
# Caddy and the api get the one list `entry` derived; it must name the gateway (a range that
# matches no home address would mean it was not found) while off, and none while on.
check_gateway() {
	expect=${1:?usage: routes-check.sh gateway public|home}
	caddy_list=$($CADDY_EXEC sh -c 'echo "$BRIEVIE_DOCKER_GATEWAYS"')
	api_list=$($API_EXEC sh -c 'echo "$BRIEVIE_DOCKER_GATEWAYS"')
	test -n "$caddy_list"
	if [ "$expect" = public ]; then
		test "$caddy_list" = "$api_list"
		test "$caddy_list" != 127.0.0.1/32
	else
		test "$caddy_list" = 127.0.0.1/32
		test -z "$api_list"
	fi
	code=$(curl --silent --insecure --retry 10 --retry-delay 2 --retry-all-errors --request POST \
		--header 'Content-Type: application/json' --output "$work/gw.json" --write-out '%{http_code}' \
		"https://localhost$at/api/v1/devices/pairing-challenges")
	if [ "$expect" = public ]; then
		test "$code" = 403
		test "$(jq -r .code "$work/gw.json")" = pair_at_home
		# Without the web interface outside, a browser from the gateway gets the page that
		# names the switch (browser test of 0.9.8, B1), with its own style sheet. With it on,
		# the web interface answers instead. Either way the log gets the warning.
		if [ "${BRIEVIE_PUBLIC_WEB:-false}" != true ]; then
			curl --silent --insecure --output "$work/gw.html" "https://localhost$at/"
			grep -qF 'BRIEVIE_TRUST_DOCKER_GATEWAY: &quot;true&quot;' "$work/gw.html"
			grep -qF '/_brievie/closed.css' "$work/gw.html"
			css=$(curl --silent --insecure --output /dev/null \
				--write-out '%{http_code} %{content_type}' "https://localhost$at/_brievie/closed.css")
			case $css in "200 text/css"*) ;; *) echo "closed.css: $css" >&2; exit 1 ;; esac
		fi
		$COMPOSE logs --no-color > "$work/gw.log" 2>&1
		grep -qF 'Set BRIEVIE_TRUST_DOCKER_GATEWAY=true only if' "$work/gw.log"
	else
		test "$code" != 403
		test "$(jq -r '.code // ""' "$work/gw.json")" != pair_at_home
	fi
	echo "Docker's gateway with BRIEVIE_TRUST_DOCKER_GATEWAY: the $expect route."
}

case ${1:-} in
caddy) check_caddy ;;
gateway) check_gateway "${2:-}" ;;
isolation) check_isolation ;;
isolation-two) check_isolation_two ;;
isolation-one) FORM=one check_isolation_two ;;
oldenv) check_oldenv ;;
listeners) check_listeners ;;
session) check_session "${2:-}" ;;
slow) check_slow "${2:-}" ;;
*)
	echo "usage: routes-check.sh caddy|gateway public|home|listeners|isolation|isolation-two|isolation-one|oldenv|slow [JAR]|session JAR" >&2
	exit 2
	;;
esac
