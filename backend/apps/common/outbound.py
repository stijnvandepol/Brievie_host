"""The one guarded way out for an integration (export-integration spec S 5.2).

Every outgoing call of an integration (Paperless, the webhook, later SMTP and IMAP) asks
here where it may go and goes there through the pinned client. So does the AI on the own
network (`judge_own_network`, through `apps.pipeline.own_network`); an AI service on the
internet keeps its own client.

The parts:

- `judge_address(url, resolved, own_addresses, ...)` is pure: no socket, no Django. It says
  whether a URL may be called, given every address its name resolved to and every address
  of the container itself, and which address the connection is pinned to.
- `judge_own_network(url, resolved)` is pure too, with the opposite question: only an address
  on the own network will do.
- `call(...)` is the impure part: it resolves the name once, judges, and makes exactly one
  request to the judged address. The TLS handshake carries the name (SNI) and the
  certificate is checked against the name; the Host header carries the name. A second
  lookup never happens, so a name that answers a public address to the judge and loopback
  to the connection (DNS rebinding) reaches nothing.

No redirect is followed (a 3xx is the failure `redirected`); connect 5 s, the whole call
60 s, at most 64 KiB of the answer is read; the answer's body goes back to the caller and
nowhere else (never a log line). No proxy from the environment is used: the client is
httpcore's own connection pool, which reads no environment variable.

Nothing here logs a URL, a header or a body.
"""

import ipaddress
import logging
import re
import socket
import ssl
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final
from urllib.parse import urlsplit

import httpcore

# Times (spec S 5.2): connecting, and the whole call (an upload of 25 MB on a LAN).
CONNECT_SECONDS: Final = 5.0
CALL_SECONDS: Final = 60.0
# The most of an answer that is read; the rest is never received.
READ_CAP: Final = 64 * 1024
MAX_URL: Final = 2048

logger = logging.getLogger(__name__)

# Verdict codes. `address_invalid`: not a URL Brievie can call; `address_refused`: a URL
# that may not be called (where it points, or http where only https may go);
# `unreachable`: the name resolves to nothing.
INVALID: Final = "address_invalid"
REFUSED: Final = "address_refused"
UNREACHABLE: Final = "unreachable"

# Failure codes of a call (spec S 15), as `OutboundDelivery.failure_code` stores them.
REFUSED_ADDRESS: Final = "refused_address"
REDIRECTED: Final = "redirected"
TIMEOUT: Final = "timeout"
TLS_FAILED: Final = "tls_failed"
UNAUTHORIZED: Final = "unauthorized"
FORBIDDEN: Final = "forbidden"
SERVER_ERROR: Final = "server_error"
RATE_LIMITED: Final = "rate_limited"
TOO_LARGE: Final = "too_large"
# Any other 4xx answer: the receiver refuses this request as it is (not in the spec's
# list, which names no generic client error).
REJECTED: Final = "rejected"
# The container's own addresses could not be read (`/proc/net`), so no address can be
# judged: every call is refused, with this code and an error line (never silently).
ADDRESSES_UNKNOWN: Final = "own_addresses_unknown"

# Private ranges a receiver may be on (Paperless on the NAS or LAN), CGNAT included
# (100.64/10, Tailscale). Everything else that is not globally routable is refused.
PRIVATE_NETWORKS: Final = tuple(
    ipaddress.ip_network(net)
    for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "fc00::/7")
)
CGNAT: Final = ipaddress.ip_network("100.64.0.0/10")
# Never, whatever Python's flags say: "this network", and the IPv6 forms that tunnel to an
# IPv4 address the judge cannot see (6to4, Teredo).
ALWAYS_REFUSED: Final = tuple(
    ipaddress.ip_network(net) for net in ("0.0.0.0/8", "2002::/16", "2001::/32")
)
# NAT64's well-known prefix carries an IPv4 address in its last 32 bits: judged as that one.
NAT64: Final = ipaddress.ip_network("64:ff9b::/96")

# Integer, octal and hex forms of an IPv4 address that a resolver reads (`134744072`,
# `0x7f000001`, `0177.0.0.1`, `127.1`): a host whose every label is a number is one of
# these unless it is a plain dotted quad.
_NUMBER_LABEL = re.compile(r"(0x[0-9a-f]*|[0-9]+)", re.IGNORECASE)
_HOST_LABEL = re.compile(r"[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?", re.IGNORECASE)

type Address = ipaddress.IPv4Address | ipaddress.IPv6Address


@dataclass(frozen=True)
class Verdict:
    """Whether a URL may be called. `code` is "" when it may; `reason` is one word for
    tests and logs (never the address); `address` is the one address to connect to.
    `others`: judged addresses of the same name to try, in order, when no connection to
    `address` can be made (`judge_own_network` only)."""

    code: str
    reason: str
    scheme: str = ""
    host: str = ""
    port: int = 0
    address: str = ""
    others: tuple[str, ...] = ()

    @property
    def allowed(self) -> bool:
        return self.code == ""


def _refused(reason: str, code: str = REFUSED) -> Verdict:
    return Verdict(code=code, reason=reason)


def _numeric_host(host: str) -> bool:
    labels = host.rstrip(".").split(".")
    return all(_NUMBER_LABEL.fullmatch(label) for label in labels)


def _plain(address: Address) -> Address:
    """The IPv4 address inside an IPv4-mapped or NAT64 IPv6 address, else itself."""
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return address.ipv4_mapped
        if address in NAT64:
            return ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return address


def _is_private(address: Address) -> bool:
    return any(address in net for net in PRIVATE_NETWORKS if net.version == address.version)


def judge_one(address: Address, own: Collection[Address], *, allow_private: bool = True) -> str:
    """Empty when a connection to `address` may be made, else the reason in one word."""
    if any(address in net for net in ALWAYS_REFUSED if net.version == address.version):
        return "tunnel_or_this_network"
    if isinstance(address, ipaddress.IPv6Address) and address.teredo is not None:
        return "tunnel_or_this_network"
    plain = _plain(address)
    if plain is not address:
        return judge_one(plain, own, allow_private=allow_private)
    if address in own:
        return "own_address"
    if address.is_loopback:
        return "loopback"
    if address.is_unspecified:
        return "unspecified"
    # Link-local is where a cloud keeps its metadata service (169.254.169.254, fe80::/10).
    if address.is_link_local:
        return "link_local"
    if address.is_multicast:
        return "multicast"
    if isinstance(address, ipaddress.IPv6Address) and address.is_site_local:
        return "reserved"
    if _is_private(address):
        return "" if allow_private else "private"
    if address.is_reserved or not address.is_global:
        return "reserved"
    return ""


def _own(own_addresses: Iterable[str]) -> frozenset[Address]:
    found: set[Address] = set()
    for text in own_addresses:
        try:
            address = ipaddress.ip_address(text.split("%", 1)[0])
        except ValueError:
            continue
        found.add(address)
        found.add(_plain(address))
    return frozenset(found)


@dataclass(frozen=True)
class Target:
    """A URL taken apart: lower-case scheme and host (no brackets), port, and the host as
    an address when it is one."""

    scheme: str
    host: str
    port: int
    literal: Address | None


def parse_target(url: str) -> Target | Verdict:
    """The parts of a URL Brievie may call, or a refusing `Verdict` (`address_invalid` for
    what is not such a URL, `address_refused` for a numeric short form of an address)."""
    if not url or len(url) > MAX_URL or not url.isascii():
        return _refused("not_a_url", INVALID)
    if any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7F for c in url):
        return _refused("not_a_url", INVALID)
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return _refused("not_a_url", INVALID)
    scheme = parts.scheme.lower()
    if scheme not in ("https", "http"):
        return _refused("scheme", INVALID)
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        return _refused("userinfo", INVALID)
    host = (parts.hostname or "").lower()
    if not host or "%" in host:
        return _refused("host", INVALID)
    if port is None:
        port = 443 if scheme == "https" else 80
    if port == 0:
        return _refused("port", INVALID)
    try:
        literal: Address | None = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is None:
        if _numeric_host(host):
            return _refused("numeric_host")
        labels = host.rstrip(".").split(".")
        if len(host) > 253 or not all(_HOST_LABEL.fullmatch(label) for label in labels):
            return _refused("host", INVALID)
    return Target(scheme, host, port, literal)


def judge_address(
    url: str,
    resolved: Sequence[str],
    own_addresses: Iterable[str],
    *,
    allow_plain_http: bool = False,
    allow_private: bool = True,
) -> Verdict:
    """Whether `url` may be called (spec S 5.2), with `resolved` every A/AAAA answer for its
    host (the literal itself for an address) and `own_addresses` every address of the
    container's own interfaces (Caddy listens there).

    - `https` on any port but 0; `http` only with `allow_plain_http` (the admin's tick)
      *and* every resolved address private or CGNAT.
    - No user or password in the URL, no zone id, no numeric short forms of an address.
    - Every resolved address must pass (`judge_one`): loopback, unspecified, link-local,
      multicast, reserved and broadcast, the container's own addresses, and the
      IPv4-mapped, NAT64, 6to4 and Teredo forms of these are refused. Private ranges are
      allowed (unless `allow_private` is false).
    - The connection is pinned to the first resolved address.
    """
    target = parse_target(url)
    if isinstance(target, Verdict):
        return target
    addresses: list[Address] = []
    for text in resolved:
        try:
            if "%" in text:
                raise ValueError(text)
            addresses.append(ipaddress.ip_address(text))
        except ValueError:
            # A scoped IPv6 answer (`fe80::1%eth0`) or anything else odd: refused.
            return _refused("odd_answer")
    if target.literal is not None and addresses != [target.literal]:
        return _refused("odd_answer")
    if not addresses:
        return _refused("no_address", UNREACHABLE)
    own = _own(own_addresses)
    for address in addresses:
        reason = judge_one(address, own, allow_private=allow_private)
        if reason:
            return _refused(reason)
    if target.scheme == "http":
        if not allow_plain_http:
            return _refused("plain_http")
        if not all(_is_private(_plain(address)) for address in addresses):
            return _refused("plain_http_public")
    return Verdict(
        code="",
        reason="allowed",
        scheme=target.scheme,
        host=target.host,
        port=target.port,
        address=str(addresses[0]),
    )


def _on_own_network(address: Address) -> bool:
    """Loopback or a private range. Not link-local (a cloud's metadata service), and no IPv6
    form that leads to an IPv4 address elsewhere (6to4, Teredo, NAT64). Not CGNAT either,
    unlike for an integration: that is Tailscale's range, but also the network of an internet
    provider (an open product choice, DECISIONS 2026-12-29)."""
    if address.version == 6 and address in NAT64:
        return False
    if any(address in net for net in ALWAYS_REFUSED if net.version == address.version):
        return False
    plain = _plain(address)
    return plain.is_loopback or (_is_private(plain) and plain not in CGNAT)


def may_be_on_own_network(host: str) -> bool:
    """Whether `host` (a name, or an address without brackets) may be saved as the place of a
    service on the own network. An address is judged by the rule of the connection itself
    (`judge_own_network`), a number that a resolver reads as an address is refused, and any
    name is accepted: where it leads is judged at every request, before anything is sent."""
    if not host or "%" in host:
        return False
    try:
        return _on_own_network(ipaddress.ip_address(host))
    except ValueError:
        return not _numeric_host(host)


def judge_own_network(url: str, resolved: Sequence[str]) -> Verdict:
    """Whether `url` leads to a host on the own network, with `resolved` every A/AAAA answer
    for its host: for the AI that promises that the text stays there.

    Only the answers on the own network count, and the connection is pinned to those: a name
    at home often has a public IPv6 address too, which is then never dialled. None of them
    on the own network refuses the name. Plain http is allowed, as it is inside the network.
    The container itself (loopback) is allowed: nothing leaves through it."""
    target = parse_target(url)
    if isinstance(target, Verdict):
        return target
    if not resolved:
        return _refused("no_address", UNREACHABLE)
    kept: list[str] = []
    for text in resolved:
        try:
            address = ipaddress.ip_address(text)
        except ValueError:
            continue
        if _on_own_network(address):
            kept.append(str(address))
    if not kept:
        return _refused("not_own_network")
    return Verdict(
        code="",
        reason="allowed",
        scheme=target.scheme,
        host=target.host,
        port=target.port,
        address=kept[0],
        others=tuple(kept[1:]),
    )


def failure_for_status(status: int) -> str:
    """The failure code of an HTTP answer; "" for any 2xx."""
    if 200 <= status < 300:
        return ""
    if 300 <= status < 400:
        return REDIRECTED
    if status == 401:
        return UNAUTHORIZED
    if status == 403:
        return FORBIDDEN
    if status == 413:
        return TOO_LARGE
    if status == 429:
        return RATE_LIMITED
    if status >= 500:
        return SERVER_ERROR
    return REJECTED


# --- the pinned client ---------------------------------------------------------------------


class _DeadlineStream(httpcore.NetworkStream):
    """A connection whose every read and write ends by one deadline: httpcore's timeouts
    are per operation, so a receiver that drips one byte a second would never time out."""

    def __init__(self, inner: httpcore.NetworkStream, deadline: float) -> None:
        self._inner = inner
        self._deadline = deadline

    def _left(self, timeout: float | None, error: type[Exception]) -> float:
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise error("the call took too long")
        return left if timeout is None else min(timeout, left)

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        return self._inner.read(max_bytes, self._left(timeout, httpcore.ReadTimeout))

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._inner.write(buffer, self._left(timeout, httpcore.WriteTimeout))

    def close(self) -> None:
        self._inner.close()

    def start_tls(
        self,
        ssl_context: ssl.SSLContext,
        server_hostname: str | None = None,
        timeout: float | None = None,
    ) -> httpcore.NetworkStream:
        inner = self._inner.start_tls(
            ssl_context, server_hostname, self._left(timeout, httpcore.ConnectTimeout)
        )
        return _DeadlineStream(inner, self._deadline)

    def get_extra_info(self, info: str) -> object:
        return self._inner.get_extra_info(info)


class PinnedBackend(httpcore.NetworkBackend):
    """httpcore's network backend that dials one judged address for one origin (or, with
    `others`, the next judged one when no connection can be made).

    httpcore asks for the origin's name and port; this dials `address` instead, and refuses
    any other origin and any unix socket. TLS then starts on that connection with the
    origin's name as `server_hostname` (httpcore's own code), so SNI and the certificate
    check use the name, never the address."""

    def __init__(
        self,
        host: str,
        port: int,
        address: str,
        *,
        deadline: float,
        inner: httpcore.NetworkBackend | None = None,
        others: Sequence[str] = (),
    ) -> None:
        self._host = host.lower()
        self._port = port
        self._addresses = (address, *others)
        self._deadline = deadline
        self._inner = inner or httpcore.SyncBackend()
        self.dialled: list[tuple[str, int]] = []

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[object] | None = None,
    ) -> httpcore.NetworkStream:
        if host.lower().strip("[]") != self._host.strip("[]") or port != self._port:
            raise httpcore.ConnectError("not the judged origin")
        for index, address in enumerate(self._addresses, start=1):
            left = self._deadline - time.monotonic()
            if left <= 0:
                raise httpcore.ConnectTimeout("the call took too long")
            limit = min(CONNECT_SECONDS, left) if timeout is None else min(timeout, left)
            self.dialled.append((address, port))
            try:
                stream = self._inner.connect_tcp(address, port, limit, local_address)
            except (httpcore.ConnectError, httpcore.ConnectTimeout):
                if index == len(self._addresses):
                    raise
                continue
            return _DeadlineStream(stream, self._deadline)
        raise httpcore.ConnectError("no address")

    def connect_unix_socket(
        self,
        path: str,
        timeout: float | None = None,
        socket_options: Iterable[object] | None = None,
    ) -> httpcore.NetworkStream:
        raise httpcore.ConnectError("no unix socket")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


def tls_context(ca_pem: str = "") -> ssl.SSLContext:
    """The system's CA bundle, or only `ca_pem` (an integration's own CA, not secret)
    when given. Always: the certificate verified, the name checked, TLS 1.2 or newer."""
    context = ssl.create_default_context(cadata=ca_pem) if ca_pem else ssl.create_default_context()
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    return context


@dataclass(frozen=True)
class Answer:
    """What a call came back with: a failure code ("" for a 2xx), the status (0 when no
    answer came), and at most the read cap of the body, for the caller only."""

    code: str
    status: int = 0
    body: bytes = field(default=b"", repr=False)
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.code == ""


def _host_header(host: str, port: int, scheme: str) -> str:
    shown = f"[{host}]" if ":" in host else host
    default = 443 if scheme == "https" else 80
    return shown if port == default else f"{shown}:{port}"


def _caused_by_tls(error: BaseException) -> bool:
    seen = 0
    current: BaseException | None = error
    while current is not None and seen < 8:
        if isinstance(current, ssl.SSLError | ssl.CertificateError):
            return True
        current = current.__cause__ or current.__context__
        seen += 1
    return False


def pinned_request(
    verdict: Verdict,
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes = b"",
    ca_pem: str = "",
    call_seconds: float = CALL_SECONDS,
    read_seconds: float | None = None,
    read_cap: int = READ_CAP,
    backend: httpcore.NetworkBackend | None = None,
) -> Answer:
    """One request to `verdict.address` for `url`, whose origin must be the verdict's.

    Exactly one connection, no retry, HTTP/1.1, no redirect followed, the body read up to
    `read_cap`. `read_seconds`: the longest wait for one piece of the answer (default: the
    whole call). A failure comes back as a code, never as an exception, and never with the
    URL or the body in a message."""
    if not verdict.allowed:
        return Answer(REFUSED_ADDRESS)
    parts = urlsplit(url)
    try:
        port = parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        return Answer(REFUSED_ADDRESS)
    if (parts.scheme, (parts.hostname or "").lower(), port) != (
        verdict.scheme,
        verdict.host,
        verdict.port,
    ):
        return Answer(REFUSED_ADDRESS)
    deadline = time.monotonic() + call_seconds
    pinned = PinnedBackend(
        verdict.host,
        verdict.port,
        verdict.address,
        deadline=deadline,
        inner=backend,
        others=verdict.others,
    )
    sent = request_headers(verdict, method, headers, body)
    try:
        context = tls_context(ca_pem) if verdict.scheme == "https" else None
    except (ssl.SSLError, ValueError):
        return Answer(TLS_FAILED)
    timeouts = {
        "connect": CONNECT_SECONDS,
        "read": call_seconds if read_seconds is None else read_seconds,
        "write": call_seconds,
    }
    try:
        with (
            httpcore.ConnectionPool(
                ssl_context=context,
                max_connections=1,
                max_keepalive_connections=0,
                retries=0,
                http1=True,
                http2=False,
                network_backend=pinned,
            ) as pool,
            pool.stream(
                method.upper(),
                url,
                headers=list(sent.items()),
                content=body or None,
                extensions={"timeout": timeouts},
            ) as response,
        ):
            status = response.status
            received, truncated = _read_capped(response.iter_stream(), deadline, read_cap)
    except httpcore.TimeoutException:
        return Answer(TIMEOUT)
    except (httpcore.ConnectError, httpcore.NetworkError, httpcore.ProtocolError) as error:
        return Answer(TLS_FAILED if _caused_by_tls(error) else UNREACHABLE)
    except (ssl.SSLError, ssl.CertificateError):
        return Answer(TLS_FAILED)
    except OSError:
        return Answer(UNREACHABLE)
    return Answer(failure_for_status(status), status, received, truncated)


# Headers that frame or switch the connection: only `request_headers` sets them, whatever a
# caller passes (in any case).
FRAMING_HEADERS: Final = frozenset(
    {"host", "content-length", "connection", "transfer-encoding", "expect", "upgrade", "te"}
)


def request_headers(
    verdict: Verdict, method: str, headers: Mapping[str, str] | None, body: bytes
) -> dict[str, str]:
    """The caller's headers without any framing header, then ours: one Host, a
    Content-Length for a body, and `Connection: close`."""
    sent = {k: v for k, v in (headers or {}).items() if k.lower() not in FRAMING_HEADERS}
    sent["Host"] = _host_header(verdict.host, verdict.port, verdict.scheme)
    if body or method.upper() in ("POST", "PUT", "PATCH"):
        sent["Content-Length"] = str(len(body))
    sent["Connection"] = "close"
    return sent


def _read_capped(chunks: Iterator[bytes], deadline: float, cap: int) -> tuple[bytes, bool]:
    """At most `cap` bytes; the rest is never read (closing the response drops it)."""
    received = bytearray()
    for chunk in chunks:
        received += chunk
        if len(received) >= cap:
            return bytes(received[:cap]), True
        if time.monotonic() > deadline:
            raise httpcore.ReadTimeout("the call took too long")
    return bytes(received), False


# --- the whole call: resolve once, judge, pin ---------------------------------------------


def resolve(host: str, port: int) -> list[str]:
    """Every A and AAAA answer for `host` (the literal itself for an address), in the
    resolver's order, without repeats; empty when the name resolves to nothing."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    except (OSError, UnicodeError):
        return []
    found: list[str] = []
    for info in infos:
        text = str(info[4][0])
        if text not in found:
            found.append(text)
    return found


def container_addresses() -> list[str] | None:
    """The addresses of this network namespace's interfaces, or None when they cannot be
    read (then every call is refused: fail closed)."""
    from apps.installer.entry import AddressesUnknownError, own_addresses

    try:
        return own_addresses()
    except AddressesUnknownError:
        return None


def judge(
    url: str,
    *,
    allow_plain_http: bool = False,
    allow_private: bool = True,
    resolver: Callable[[str, int], list[str]] = resolve,
    own: Callable[[], list[str] | None] = container_addresses,
) -> Verdict:
    """`judge_address` with the name resolved once and the container's own addresses."""
    target = parse_target(url)
    if isinstance(target, Verdict):
        return target
    addresses = own()
    if addresses is None:
        return _refused(ADDRESSES_UNKNOWN)
    resolved = (
        [str(target.literal)] if target.literal is not None else resolver(target.host, target.port)
    )
    return judge_address(
        url,
        resolved,
        addresses,
        allow_plain_http=allow_plain_http,
        allow_private=allow_private,
    )


# One error line per process per hour for the same fault, not one per attempt.
ADDRESSES_UNKNOWN_EVERY: Final = 3600.0
_addresses_unknown_said: list[float] = []


def _say_addresses_unknown() -> None:
    now = time.monotonic()
    if _addresses_unknown_said and now - _addresses_unknown_said[-1] < ADDRESSES_UNKNOWN_EVERY:
        return
    _addresses_unknown_said[:] = [now]
    logger.error("Outgoing calls refused: this process cannot read its own addresses (/proc/net).")


def call(
    method: str,
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    body: bytes = b"",
    allow_plain_http: bool = False,
    ca_pem: str = "",
) -> Answer:
    """Judge `url` and make one pinned request: the only way an integration calls out."""
    verdict = judge(url, allow_plain_http=allow_plain_http)
    if verdict.reason == ADDRESSES_UNKNOWN:
        _say_addresses_unknown()
        return Answer(ADDRESSES_UNKNOWN)
    if not verdict.allowed:
        return Answer(UNREACHABLE if verdict.code == UNREACHABLE else REFUSED_ADDRESS)
    return pinned_request(verdict, method, url, headers=headers, body=body, ca_pem=ca_pem)


__all__ = [
    "CALL_SECONDS",
    "CONNECT_SECONDS",
    "READ_CAP",
    "Answer",
    "PinnedBackend",
    "Target",
    "Verdict",
    "call",
    "failure_for_status",
    "judge",
    "judge_address",
    "judge_one",
    "judge_own_network",
    "parse_target",
    "pinned_request",
    "resolve",
    "tls_context",
]
