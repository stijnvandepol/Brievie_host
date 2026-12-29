"""The gate of export-integration plan Task 3 (job `outbound-pin`): the pinned client of
`apps.common.outbound` dials the judged address, keeps the name for TLS (SNI) and the Host
header, verifies the certificate against the name, follows no redirect, reads at most 64 KiB
and ends a dripping answer at its deadline.

Run from `backend/` with its environment:
`uv run python ../.github/scripts/outbound-pin.py`.
It makes a throwaway CA and two server certificates (cryptography, already a dependency),
starts HTTPS servers on 127.0.0.1 only, and connects through `pinned_request` to a name that
the runner's /etc/hosts points at an unroutable decoy (`PIN_DECOY`, set by the job). Nothing
here is a secret; nothing leaves the runner.

The AI of mode `local` goes through the same client (`apps.pipeline.own_network`): it is
reached at the given address with its name as Host, and a name that leads off the own network
gets nothing.

Each check has its negative control: the same server with a certificate for another name
fails, the system CA bundle does not trust the throwaway CA, and the name itself resolves to
the decoy (so a connection that resolved the name again would never reach the server).
"""

import datetime
import http.server
import ipaddress
import os
import socket
import ssl
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

import httpcore
import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from apps.common import outbound
from apps.pipeline.own_network import AddressRefusedError, OwnNetworkTransport

NAME = "pin.brievie.test"
OTHER = "other.brievie.test"
PINNED = "127.0.0.1"
problems: list[str] = []


def check(ok: bool, what: str) -> None:
    print(("ok   " if ok else "FAIL ") + what)
    if not ok:
        problems.append(what)


def _name(common: str) -> x509.Name:
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])


def make_ca() -> tuple[ec.EllipticCurvePrivateKey, x509.Certificate]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name("outbound-pin CA"))
        .issuer_name(_name("outbound-pin CA"))
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False, key_cert_sign=True,
                crl_sign=True, encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, hashes.SHA256())
    )  # fmt: skip
    return key, cert


def make_leaf(
    ca_key: ec.EllipticCurvePrivateKey, ca: x509.Certificate, dns: str, folder: Path
) -> tuple[Path, Path]:
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(_name(dns))
        .issuer_name(ca.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=5))
        .not_valid_after(now + datetime.timedelta(hours=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(dns)]), critical=False)
        # Python 3.13 verifies strictly (VERIFY_X509_STRICT): the key identifiers are needed.
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    cert_path = folder / f"{dns}.crt"
    key_path = folder / f"{dns}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


class Server:
    """An HTTPS server on 127.0.0.1 that records the SNI, the Host header and the path of
    every request; the path picks the answer."""

    def __init__(self, cert: Path, key: Path) -> None:
        self.seen: list[dict[str, str]] = []
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.load_cert_chain(cert, key)
        self.context.sni_callback = self._sni
        self._sni_name = ""
        self.listener = socket.create_server((PINNED, 0))
        self.port = int(self.listener.getsockname()[1])
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _sni(self, _sock: ssl.SSLSocket, name: str | None, _context: ssl.SSLContext) -> None:
        self._sni_name = name or ""

    def _serve(self) -> None:
        while not self._stop:
            try:
                raw, peer = self.listener.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(raw, peer), daemon=True).start()

    def _one(self, raw: socket.socket, peer: tuple[str, int]) -> None:
        raw.settimeout(20)
        self._sni_name = ""
        try:
            conn = self.context.wrap_socket(raw, server_side=True)
        except (ssl.SSLError, OSError):
            self.seen.append({"handshake": "failed", "sni": self._sni_name})
            raw.close()
            return
        # TLS 1.3: the server's side ends before the client checks the certificate.
        self.seen.append({"handshake": "done", "sni": self._sni_name})
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                data += chunk
            lines = data.split(b"\r\n\r\n", 1)[0].decode("latin-1").split("\r\n")
            path = lines[0].split(" ")[1]
            headers = {
                k.strip().lower(): v.strip() for k, v in (h.split(":", 1) for h in lines[1:])
            }
            self.seen.append(
                {"sni": self._sni_name, "host": headers.get("host", ""), "path": path,
                 "peer": peer[0]}
            )  # fmt: skip
            if path == "/redirect":
                conn.sendall(
                    b"HTTP/1.1 302 Found\r\nLocation: https://127.0.0.1:1/elsewhere\r\n"
                    b"Content-Length: 0\r\nConnection: close\r\n\r\n"
                )
            elif path == "/big":
                body = b"x" * (1024 * 1024)
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                    % len(body)
                )
                conn.sendall(body)
            elif path == "/drip":
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 100000\r\n\r\n")
                for _ in range(200):
                    conn.sendall(b"x")
                    time.sleep(0.5)
            else:
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        except OSError:
            pass
        finally:
            conn.close()

    def close(self) -> None:
        self._stop = True
        self.listener.close()


def verdict(port: int, host: str = NAME) -> outbound.Verdict:
    """What `judge` would answer for a receiver at a public address, pinned here to the test
    server's 127.0.0.1 (the judge refuses loopback; this gate proves the transport)."""
    return outbound.Verdict(
        code="", reason="allowed", scheme="https", host=host, port=port, address=PINNED
    )


@contextmanager
def servers(folder: Path, ca_pem: str) -> Iterator[tuple[Server, Server]]:
    ca_key, ca = CA
    right = Server(*make_leaf(ca_key, ca, NAME, folder))
    wrong = Server(*make_leaf(ca_key, ca, OTHER, folder))
    try:
        yield right, wrong
    finally:
        right.close()
        wrong.close()


CA = make_ca()


def own_network(decoy: str) -> None:
    """The second user of the pinned client: the AI of mode `local`. Plain http to a server
    of its own on 127.0.0.1, by name, with the resolver given; and the real resolver, whose
    answer (the decoy) is not on the own network."""
    seen: list[tuple[str, bytes]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.headers["Host"], body))
            answer = b'{"choices": [{"message": {"content": "{}"}}]}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)

        def log_message(self, *args: object) -> None:
            pass

    server = http.server.HTTPServer((PINNED, 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://{NAME}:{server.server_port}/v1"

    def ask(resolver: Callable[[str, int], list[str]]) -> str:
        transport = OwnNetworkTransport(call_seconds=10, read_seconds=10, resolver=resolver)
        with httpx.Client(transport=transport) as client:
            try:
                return str(client.post(base + "/chat/completions", json={"a": 1}).status_code)
            except AddressRefusedError as error:
                return error.code

    try:
        # [::1] first, where nobody listens: the next judged address is tried.
        check(ask(lambda host, port: ["::1", PINNED]) == "200", "the local AI is reached by name")
        host = f"{NAME}:{server.server_port}"
        check(seen == [(host, b'{"a":1}')], f"it saw the name as Host and the body ({len(seen)})")
        if decoy:
            check(
                ask(outbound.resolve) == "ai_address_refused",
                "a local AI whose name leads off the own network is refused",
            )
            check(len(seen) == 1, "and got nothing")
    finally:
        server.shutdown()
        server.server_close()


def main() -> int:
    ca_pem = CA[1].public_bytes(serialization.Encoding.PEM).decode()
    decoy = os.environ.get("PIN_DECOY", "")
    if decoy:
        answers = outbound.resolve(NAME, 443)
        check(answers == [decoy], f"{NAME} resolves to the decoy only ({answers})")
        check(
            ipaddress.ip_address(decoy) != ipaddress.ip_address(PINNED),
            "the decoy is not the server",
        )
    with tempfile.TemporaryDirectory() as tmp, servers(Path(tmp), ca_pem) as (right, wrong):
        url = f"https://{NAME}:{right.port}/ok"
        answer = outbound.pinned_request(verdict(right.port), "GET", url, ca_pem=ca_pem)
        check(answer.ok and answer.status == 200 and answer.body == b"ok", "the pinned call works")
        last = right.seen[-1] if right.seen else {}
        check(last.get("sni") == NAME, f"the server saw SNI {last.get('sni')!r}")
        check(last.get("host") == f"{NAME}:{right.port}", f"Host header {last.get('host')!r}")
        check(last.get("peer") == PINNED, "the connection reached the pinned address")

        # A certificate for another name, the same CA: the name is checked.
        wrong_url = f"https://{NAME}:{wrong.port}/ok"
        answer = outbound.pinned_request(verdict(wrong.port), "GET", wrong_url, ca_pem=ca_pem)
        check(answer.code == outbound.TLS_FAILED, f"another name's certificate: {answer.code}")
        # The server's thread records the failed handshake a moment after the client gave up.
        settle = time.monotonic() + 5
        while not wrong.seen and time.monotonic() < settle:
            time.sleep(0.05)
        check(not any("path" in s for s in wrong.seen), "no request went over that connection")
        check(
            any(s.get("sni") == NAME for s in wrong.seen),
            "that handshake also carried the name as SNI",
        )

        # The system bundle does not know the throwaway CA: verification is on.
        answer = outbound.pinned_request(verdict(right.port), "GET", url)
        check(answer.code == outbound.TLS_FAILED, f"an unknown CA: {answer.code}")

        # No redirect is followed: one request, the 3xx is the failure.
        before = len([s for s in right.seen if "path" in s])
        redirect = f"https://{NAME}:{right.port}/redirect"
        answer = outbound.pinned_request(verdict(right.port), "GET", redirect, ca_pem=ca_pem)
        after = len([s for s in right.seen if "path" in s])
        check(
            answer.code == outbound.REDIRECTED and answer.status == 302,
            f"a redirect: {answer.code}",
        )
        check(after == before + 1, "the redirect was not followed")

        # At most 64 KiB of an answer is read.
        big = f"https://{NAME}:{right.port}/big"
        answer = outbound.pinned_request(verdict(right.port), "GET", big, ca_pem=ca_pem)
        check(
            answer.ok and len(answer.body) == outbound.READ_CAP and answer.truncated,
            f"a large answer is cut at {len(answer.body)} bytes",
        )

        # A receiver that drips one byte every half second ends at the call's deadline.
        drip = f"https://{NAME}:{right.port}/drip"
        started = time.monotonic()
        answer = outbound.pinned_request(
            verdict(right.port), "GET", drip, ca_pem=ca_pem, call_seconds=4
        )
        took = time.monotonic() - started
        check(answer.code == outbound.TIMEOUT and took < 8, f"a dripping answer: {answer.code}")

        # The backend dials only the judged origin.
        backend = outbound.PinnedBackend(NAME, right.port, PINNED, deadline=time.monotonic() + 5)
        for host, port in (("evil.example", right.port), (NAME, right.port + 1)):
            try:
                backend.connect_tcp(host, port).close()
                check(False, f"dialled another origin {host}:{port}")
            except httpcore.ConnectError:
                check(True, "another origin is refused")
        check(backend.dialled == [], "nothing was dialled for another origin")

        # The whole call: the judge resolves the name itself and refuses where it points.
        if decoy:
            answer = outbound.call("GET", url, ca_pem=ca_pem)
            check(answer.code == outbound.REFUSED_ADDRESS, f"the decoy is refused: {answer.code}")
        loop = f"https://127.0.0.1:{right.port}/ok"
        seen = len(right.seen)
        answer = outbound.call("GET", loop, ca_pem=ca_pem)
        check(answer.code == outbound.REFUSED_ADDRESS, f"loopback is refused: {answer.code}")
        check(len(right.seen) == seen, "no connection was made to loopback")

        own_network(decoy)
    if problems:
        print(f"outbound-pin: {len(problems)} check(s) failed", file=sys.stderr)
        return 1
    print("outbound-pin: the pinned transport keeps the name and verifies it")
    return 0


if __name__ == "__main__":
    sys.exit(main())
