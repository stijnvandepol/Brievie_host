"""The way to an AI service on the own network (`AISettings.Mode.LOCAL`).

The page promises that the text stays on the own network, so the name in the address is not
believed: it is looked up once for every request, only an answer on the own network counts,
and the connection goes to that very address (`apps.common.outbound`, the integrations' own
pinned client). A name that points at the internet, now or a moment later, gets nothing.

It is an httpx transport, so the provider keeps its request, its hooks and its errors.
Nothing here logs an address, a header or a body.
"""

from collections.abc import Callable
from typing import Final

import httpcore
import httpx

from apps.common import outbound
from apps.pipeline.errors import PermanentError

# More of an answer than this is never read: an answer is a small JSON object, and a model
# that reasons first may send its reasoning along.
READ_CAP: Final = 2 * 1024 * 1024


class AddressRefusedError(PermanentError):
    """The name of the local AI service does not lead to the own network. Nothing was sent."""

    def __init__(self) -> None:
        super().__init__("ai_address_refused")


def _dialled(url: httpx.URL) -> str:
    """The address as it is called: without a user and password (httpx makes a header of
    those)."""
    return f"{url.scheme}://{url.netloc.decode('ascii')}{url.raw_path.decode('ascii')}"


def is_usable(url: str) -> bool:
    """Whether the transport can call `url` at all, for the moment it is saved. Not whether it
    is on the own network."""
    try:
        target = outbound.parse_target(_dialled(httpx.URL(url)))
    except httpx.InvalidURL:
        return False
    return not isinstance(target, outbound.Verdict) or target.code != outbound.INVALID


class OwnNetworkTransport(httpx.BaseTransport):
    """One request to an address on the own network, or `AddressRefusedError`."""

    def __init__(
        self,
        *,
        call_seconds: float,
        read_seconds: float,
        resolver: Callable[[str, int], list[str]] = outbound.resolve,
        backend: httpcore.NetworkBackend | None = None,
    ) -> None:
        self._call_seconds = call_seconds
        self._read_seconds = read_seconds
        self._resolver = resolver
        self._backend = backend

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        url = _dialled(request.url)
        verdict = self._judge(url)
        if verdict.code == outbound.UNREACHABLE:
            raise httpx.ConnectError("no address")
        if not verdict.allowed:
            raise AddressRefusedError
        # The body comes back as it was sent, so it may not be compressed.
        headers = {**request.headers, "accept-encoding": "identity"}
        answer = outbound.pinned_request(
            verdict,
            request.method,
            url,
            headers=headers,
            body=request.read(),
            call_seconds=self._call_seconds,
            read_seconds=self._read_seconds,
            read_cap=READ_CAP,
            backend=self._backend,
        )
        if not answer.status:
            raise httpx.ConnectError(answer.code)
        return httpx.Response(answer.status, content=answer.body)

    def _judge(self, url: str) -> outbound.Verdict:
        target = outbound.parse_target(url)
        if isinstance(target, outbound.Verdict):
            return target
        if target.literal is not None:
            return outbound.judge_own_network(url, [str(target.literal)])
        return outbound.judge_own_network(url, self._resolver(target.host, target.port))
