"""Mode `local` promises that the text stays on the own network (audit 28-12, B3): the name is
looked up once per request, judged, and only an address at home is dialled. No socket is
opened here: the resolver and the network are given."""

import json
import logging

import httpcore
import pytest

from apps.pipeline import own_network
from apps.pipeline.choices import ExtractionRequest
from apps.pipeline.errors import PermanentError
from apps.pipeline.own_network import AddressRefusedError, OwnNetworkTransport
from apps.pipeline.providers import OpenAICompatibleProvider, ProviderUnavailable

API_KEY = "sk-geheime-sleutel-123"
LETTER = "geheime brieftekst"
PUBLIC = "93.184.215.14"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests are pure."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


@pytest.fixture(autouse=True)
def _storage_and_master_key() -> None:
    """Overrides the suite's fixture: no storage or key is used here."""


def http(content: str, status: str = "200 OK") -> bytes:
    body = json.dumps({"choices": [{"message": {"content": content}}]}).encode()
    head = f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\n\r\n"
    return head.encode() + body


class Stream(httpcore.NetworkStream):
    def __init__(self, network: "Network") -> None:
        self._network = network
        self._left = [network.answer]

    def read(self, max_bytes: int, timeout: float | None = None) -> bytes:
        if not self._left:
            return b""
        data = self._left.pop()
        if len(data) > max_bytes:
            self._left.append(data[max_bytes:])
        return data[:max_bytes]

    def write(self, buffer: bytes, timeout: float | None = None) -> None:
        self._network.sent += buffer

    def close(self) -> None:
        pass


class Network(httpcore.NetworkBackend):
    """Records who is dialled and what is sent, and answers every request with `answer`."""

    def __init__(self, answer: bytes = b"", down: tuple[str, ...] = ()) -> None:
        self.answer = answer
        self.down = down
        self.dialled: list[tuple[str, int]] = []
        self.sent = b""

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: object = None,
    ) -> httpcore.NetworkStream:
        self.dialled.append((host, port))
        if host in self.down:
            raise httpcore.ConnectError("refused")
        return Stream(self)


class Names:
    """A resolver with one list of addresses per lookup."""

    def __init__(self, *answers: list[str]) -> None:
        self._answers = list(answers)
        self.asked: list[tuple[str, int]] = []

    def __call__(self, host: str, port: int) -> list[str]:
        self.asked.append((host, port))
        return self._answers.pop(0)


def local(
    network: Network, names: Names, base_url: str = "http://ollama:11434/v1"
) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        base_url=base_url,
        api_key=API_KEY,
        model="qwen",
        transport=OwnNetworkTransport(
            call_seconds=5, read_seconds=5, resolver=names, backend=network
        ),
    )


def test_the_letter_goes_to_the_looked_up_address_with_the_name_in_the_host_header() -> None:
    network, names = Network(http('{"a": 1}')), Names(["172.18.0.9"])

    assert local(network, names).extract(ExtractionRequest(LETTER)) == '{"a": 1}'

    assert names.asked == [("ollama", 11434)]
    assert network.dialled == [("172.18.0.9", 11434)]
    head, _, body = network.sent.partition(b"\r\n\r\n")
    lines = head.decode().split("\r\n")
    assert lines[0] == "POST /v1/chat/completions HTTP/1.1"
    assert "Host: ollama:11434" in lines
    assert f"Bearer {API_KEY}" in head.decode()
    assert "identity" in head.decode()
    assert json.loads(body)["messages"][1]["content"] == LETTER


@pytest.mark.parametrize("address", [PUBLIC, "169.254.169.254", "2606:2800:21f:cb07::1"])
def test_a_name_that_leads_off_the_network_gets_nothing(
    address: str, caplog: pytest.LogCaptureFixture
) -> None:
    network, names = Network(http("{}")), Names([address])

    with caplog.at_level(logging.DEBUG), pytest.raises(AddressRefusedError) as refused:
        local(network, names).extract(ExtractionRequest(LETTER))

    assert isinstance(refused.value, PermanentError)
    assert refused.value.code == "ai_address_refused"
    assert (network.dialled, network.sent) == ([], b"")
    for text in (str(refused.value), repr(refused.value), caplog.text):
        for secret in (API_KEY, LETTER, "ollama", address):
            assert secret not in text


def test_every_request_judges_the_name_again() -> None:
    """DNS rebinding: at home for the first request, on the internet for the next."""
    network, names = Network(http("{}")), Names(["192.168.1.20"], [PUBLIC])
    provider = local(network, names)

    provider.extract(ExtractionRequest(LETTER))
    with pytest.raises(AddressRefusedError):
        provider.extract(ExtractionRequest(LETTER))

    assert network.dialled == [("192.168.1.20", 11434)]


def test_an_address_is_never_looked_up() -> None:
    network, names = Network(http("{}")), Names()

    local(network, names, "http://192.168.1.20:11434/v1").extract(ExtractionRequest(LETTER))

    assert (names.asked, network.dialled) == ([], [("192.168.1.20", 11434)])


def test_the_next_address_of_the_name_is_tried_when_the_first_is_down() -> None:
    network, names = Network(http("{}"), down=("::1",)), Names(["::1", "127.0.0.1"])

    local(network, names, "http://localhost:11434/v1").extract(ExtractionRequest(LETTER))

    assert network.dialled == [("::1", 11434), ("127.0.0.1", 11434)]


def test_a_name_that_leads_nowhere_or_a_service_that_is_down_is_tried_again() -> None:
    gone = Network(http("{}"))
    with pytest.raises(ProviderUnavailable):
        local(gone, Names([])).extract(ExtractionRequest(LETTER))
    assert gone.dialled == []

    down = Network(http("{}"), down=("172.18.0.9",))
    with pytest.raises(ProviderUnavailable):
        local(down, Names(["172.18.0.9"])).extract(ExtractionRequest(LETTER))
    assert down.sent == b""


def test_a_user_and_password_in_the_address_become_a_header_and_no_log_line(
    caplog: pytest.LogCaptureFixture,
) -> None:
    network, names = Network(http("{}")), Names(["10.0.0.7"])
    provider = OpenAICompatibleProvider(
        base_url="http://jan:geheim@nas:11434/v1",
        api_key=None,
        model="qwen",
        transport=OwnNetworkTransport(
            call_seconds=5, read_seconds=5, resolver=names, backend=network
        ),
    )

    with caplog.at_level(logging.INFO):
        provider.extract(ExtractionRequest(LETTER))

    assert "geheim" not in caplog.text
    assert "11434" not in caplog.text
    head = network.sent.partition(b"\r\n\r\n")[0].decode()
    assert "Basic amFuOmdlaGVpbQ==" in head
    assert "Host: nas:11434" in head
    assert "geheim@" not in head


def test_an_answer_without_end_is_cut_off_and_unusable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(own_network, "READ_CAP", 100)
    network, names = Network(http("x" * 1000)), Names(["10.0.0.7"])

    with pytest.raises(PermanentError) as unusable:
        local(network, names).extract(ExtractionRequest(LETTER))

    assert unusable.value.code == "ai_invalid_output"
