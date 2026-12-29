import json
import uuid
from collections.abc import Iterator
from dataclasses import replace

import httpx
import pytest

from apps.common import crypto
from apps.pipeline import settings_service
from apps.pipeline.choices import AI_TASKS, Choice, ExtractionRequest
from apps.pipeline.errors import PermanentError, RetryableError
from apps.pipeline.models import AISettings
from apps.pipeline.providers import (
    MAX_TEXT_CHARS,
    OpenAICompatibleProvider,
    ProviderRejected,
    ProviderUnavailable,
)
from apps.pipeline.schema import json_schema
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.keys import workspace_key
from apps.workspaces.models import Workspace
from tests.test_pipeline_tasks import FIELDS

API_KEY = "sk-geheime-sleutel-123"


def provider(handler: httpx.MockTransport, **kwargs: object) -> OpenAICompatibleProvider:
    options: dict[str, object] = {
        "base_url": "https://api.mistral.ai/v1/",
        "api_key": API_KEY,
        "model": "mistral-small-latest",
    }
    options.update(kwargs)
    return OpenAICompatibleProvider(transport=handler, **options)  # type: ignore[arg-type]


def answering(
    content: object, status: int = 200
) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = {"choices": [{"message": {"content": content}}]} if status == 200 else {"x": 1}
        return httpx.Response(status, json=body)

    return httpx.MockTransport(handle), seen


def test_request_asks_for_the_schema_at_temperature_zero() -> None:
    transport, seen = answering('{"a": 1}')

    result = provider(transport).extract(ExtractionRequest("De brief"))

    assert result == '{"a": 1}'
    (request,) = seen
    assert str(request.url) == "https://api.mistral.ai/v1/chat/completions"
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"
    body = json.loads(request.content)
    assert body["model"] == "mistral-small-latest"
    assert body["temperature"] == 0
    assert body["response_format"] == {
        "type": "json_schema",
        "json_schema": {"name": "brievie_extraction", "schema": json_schema(), "strict": True},
    }
    system, user = body["messages"]
    assert system["role"] == "system"
    assert "samenvatting_b1" in system["content"]
    assert user == {"role": "user", "content": "De brief"}


def test_no_authorization_header_without_a_key() -> None:
    transport, seen = answering("{}")

    provider(transport, api_key=None, base_url="http://ollama:11434/v1").extract(
        ExtractionRequest("x")
    )

    assert "Authorization" not in seen[0].headers
    assert str(seen[0].url) == "http://ollama:11434/v1/chat/completions"


def test_provider_name_is_the_host() -> None:
    transport, _ = answering("{}")
    assert provider(transport).name == "api.mistral.ai"
    assert provider(transport).model == "mistral-small-latest"


@pytest.mark.parametrize("status", [429, 500, 502, 503])
def test_passing_failures_are_retryable(status: int) -> None:
    transport, _ = answering("", status=status)

    with pytest.raises(ProviderUnavailable) as excinfo:
        provider(transport).extract(ExtractionRequest("x"))

    assert isinstance(excinfo.value, RetryableError)
    assert excinfo.value.code == "ai_unavailable"


def test_timeout_and_connection_errors_are_retryable() -> None:
    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("te laat", request=request)

    def refused(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("geen verbinding", request=request)

    for handler in (timeout, refused):
        with pytest.raises(ProviderUnavailable):
            provider(httpx.MockTransport(handler)).extract(ExtractionRequest("x"))


@pytest.mark.parametrize(
    ("status", "code"),
    [(401, "ai_key_rejected"), (403, "ai_key_rejected"), (400, "ai_request_rejected"),
     (404, "ai_request_rejected"), (422, "ai_request_rejected")],
)  # fmt: skip
def test_refusals_are_permanent(status: int, code: str) -> None:
    transport, _ = answering("", status=status)

    with pytest.raises(ProviderRejected) as excinfo:
        provider(transport).extract(ExtractionRequest("x"))

    assert isinstance(excinfo.value, PermanentError)
    assert excinfo.value.code == code


@pytest.mark.parametrize("body", [{}, {"choices": []}, {"choices": [{"message": {}}]}, [1]])
def test_answer_without_content_is_invalid_output(body: object) -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=body))

    with pytest.raises(PermanentError) as excinfo:
        provider(transport).extract(ExtractionRequest("x"))

    assert excinfo.value.code == "ai_invalid_output"


def test_key_and_letter_never_reach_an_exception_or_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def echo(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text=f"bad key {API_KEY} for: geheime brieftekst")

    with caplog.at_level("DEBUG"), pytest.raises(ProviderRejected) as excinfo:
        provider(httpx.MockTransport(echo)).extract(ExtractionRequest("geheime brieftekst"))

    for text in (str(excinfo.value), repr(excinfo.value), caplog.text):
        assert API_KEY not in text
        assert "geheime brieftekst" not in text
    assert excinfo.value.__cause__ is None
    assert excinfo.value.__context__ is None


def test_long_text_is_cut_at_a_page_boundary() -> None:
    transport, seen = answering("{}")
    pages = ["a" * 12000, "b" * 12000, "c" * 12000, "d" * 12000]

    provider(transport).extract(ExtractionRequest("\n\f\n".join(pages)))

    sent = json.loads(seen[0].content)["messages"][1]["content"]
    assert sent == "\n\f\n".join(pages[:2])
    assert MAX_TEXT_CHARS == 30000


def test_one_very_long_page_is_cut_hard() -> None:
    transport, seen = answering("{}")

    provider(transport).extract(ExtractionRequest("a" * 40000))

    assert len(json.loads(seen[0].content)["messages"][1]["content"]) == 30000


def test_provider_for_is_none_when_ai_is_off(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert settings_service.provider_for(ws_a.id) is None
        settings_service.configure(
            workspace_id=ws_a.id, mode="off", base_url="", model="", api_key=None
        )
        assert settings_service.provider_for(ws_a.id) is None


def test_configure_external_seals_the_key_and_builds_the_provider(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=ws_a.id,
            mode="external",
            consent=True,
            base_url="",
            model="",
            api_key=API_KEY,
        )
        stored = AISettings.objects.get()
        sealed = bytes(stored.api_key_sealed or b"")
        built = settings_service.provider_for(ws_a.id)
        opened = crypto.open_sealed(
            workspace_key(ws_a.id),
            sealed,
            aad=b"ai-api-key-v2|" + str(ws_a.id).encode() + b"|https://api.mistral.ai/v1",
        )

    assert (stored.base_url, stored.model) == ("https://api.mistral.ai/v1", "mistral-small-latest")
    assert API_KEY.encode() not in sealed
    assert opened == API_KEY.encode()
    assert isinstance(built, OpenAICompatibleProvider)
    assert built.name == "api.mistral.ai"


def test_configure_again_replaces_the_settings(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=ws_a.id,
            mode="external",
            consent=True,
            base_url="",
            model="",
            api_key=API_KEY,
        )
        settings_service.configure(
            workspace_id=ws_a.id, mode="off", base_url="", model="", api_key=None
        )
        stored = AISettings.objects.get()

    assert stored.mode == "off"
    assert stored.api_key_sealed is None


def test_external_needs_https_and_a_key(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        with pytest.raises(ValueError, match="https"):
            settings_service.configure(
                workspace_id=ws_a.id, mode="external", base_url="http://api.mistral.ai/v1",
                consent=True, model="m", api_key=API_KEY,
            )  # fmt: skip
        with pytest.raises(ValueError, match="key"):
            settings_service.configure(
                workspace_id=ws_a.id,
                mode="external",
                consent=True,
                base_url="",
                model="",
                api_key=None,
            )
        assert not AISettings.objects.exists()


@pytest.mark.parametrize(
    "url",
    ["http://ollama:11434/v1", "http://192.168.1.20:11434/v1", "http://localhost:11434/v1",
     "http://127.0.0.1:11434/v1", "https://nas.local/v1", "http://[::1]:11434/v1",
     "http://10.0.0.5/v1", "http://nas.lan:11434/v1", "http://host.docker.internal:11434/v1",
     "https://ai.thuis.example.com/v1"],
)  # fmt: skip
def test_local_accepts_addresses_on_the_own_network(ws_a: Workspace, url: str) -> None:
    # A name says nothing about where it leads: that is judged at every request, before
    # anything is sent (`test_local_goes_through_the_pinned_client_only`).
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=ws_a.id, mode="local", base_url=url, model="qwen", api_key=None
        )
        built = settings_service.provider_for(ws_a.id)
        assert built is not None
        # Security review 2026-11-20 (content L6): a proposal tells every member, also a
        # viewer, who read the letter; the address on the own network is nobody's business.
        assert built.name == "local"


@pytest.mark.parametrize(
    "url",
    ["http://8.8.8.8/v1", "http://[2a00:1450:4001::200e]/v1",
     "http://0.0.0.0:11434/v1", "http://[::]:11434/v1", "http://198.18.0.1/v1",
     "http://100.101.102.103:11434/v1"],
)  # fmt: skip
def test_local_refuses_addresses_outside_the_own_network(ws_a: Workspace, url: str) -> None:
    # Spec acceptance: no document content leaves the server with AI `local`.
    with workspace_context(ws_a.id, actor=SYSTEM), pytest.raises(ValueError, match="network"):
        settings_service.configure(
            workspace_id=ws_a.id, mode="local", base_url=url, model="qwen", api_key=None
        )


@pytest.mark.parametrize(
    "url",
    ["", "ftp://ollama/v1", "http://nas:0/v1", "http://nas:99999/v1", "http://nas:abc/v1",
     "http://[v1.x]/v1"],
)  # fmt: skip
def test_an_address_that_cannot_be_called_is_not_valid(ws_a: Workspace, url: str) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        for mode in ("local", "external"):
            if mode == "external" and url in ("", "ftp://ollama/v1"):
                continue  # The supplier's own address, and "an https address".
            with pytest.raises(settings_service.AiSettingsError) as refused:
                settings_service.resolve(
                    mode=mode, base_url=url.replace("http:", "https:"), model="qwen"
                )
            assert refused.value.reason == "address_invalid", mode


def test_spaces_around_an_address_are_left_out() -> None:
    for mode, url in (("local", "http://nas:11434/v1"), ("external", "https://llm.example.com/v1")):
        target = settings_service.resolve(mode=mode, base_url=f" {url}\n", model="qwen")
        assert target.base_url == url


CLOUD_MODELS = ["glm-4.6:cloud", "gpt-oss:120b-cloud", " Qwen3-Coder:480B-Cloud "]


@pytest.mark.parametrize("model", CLOUD_MODELS)
def test_local_refuses_a_model_that_runs_at_ollama(ws_a: Workspace, model: str) -> None:
    """An Ollama on the own network passes such a model's text on to the internet."""
    with workspace_context(ws_a.id, actor=SYSTEM):
        with pytest.raises(settings_service.AiSettingsError) as refused:
            settings_service.configure(
                workspace_id=ws_a.id, mode="local", base_url="http://ollama:11434/v1",
                model=model, api_key=None,
            )  # fmt: skip
        assert refused.value.reason == "cloud_model"
        # Also one stored before Brievie refused them.
        AISettings.objects.create(
            workspace=ws_a, mode="local", base_url="http://ollama:11434/v1", model=model
        )
        with pytest.raises(PermanentError):
            settings_service.provider_for(ws_a.id)


@pytest.mark.parametrize(
    "model", ["qwen3:8b", "mistral-small", "cloud", "cloudy:7b", "x:cloudless", "nextcloud:latest"]
)
def test_a_model_on_the_own_network_is_no_cloud_model(model: str) -> None:
    assert not settings_service.is_cloud_model(model)


def test_local_is_checked_again_before_use(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.create(
            workspace=ws_a, mode="local", base_url="http://8.8.8.8/v1", model="m"
        )
        with pytest.raises(PermanentError) as excinfo:
            settings_service.provider_for(ws_a.id)

    assert excinfo.value.code == "ai_not_configured"


def test_local_goes_through_the_pinned_client_only(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Audit 28-12, B3: the name passes when it is saved; where it leads is judged at each
    request, before anything is sent."""
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=ws_a.id, mode="local", base_url="http://ollama:11434/v1",
            model="qwen", api_key=None,
        )  # fmt: skip
        built = settings_service.provider_for(ws_a.id)
        assert built is not None
        # The row changed behind our back: the other client knows no pin.
        AISettings.objects.update(api="anthropic")
        with pytest.raises(PermanentError, match="ai_not_configured"):
            settings_service.provider_for(ws_a.id)

    monkeypatch.setattr(
        "apps.common.outbound.socket.getaddrinfo",
        lambda *args, **kwargs: [(0, 0, 0, "", ("93.184.215.14", 11434))],
    )
    with pytest.raises(PermanentError, match="ai_address_refused"):
        built.extract(ExtractionRequest("De brief"))


def test_unknown_mode_is_refused(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM), pytest.raises(ValueError, match="mode"):
        settings_service.configure(
            workspace_id=ws_a.id, mode="cloud", base_url="", model="", api_key=None
        )


LONG_HOST = "ollama-inference-gateway.huis-van-de-familie.example-lan.local"


@pytest.mark.parametrize(
    "url",
    ["http://134744072/v1", "http://134744072:11434/v1", "http://0x7f000001/v1",
     "http://0X0A000001/v1", "http://017700000001/v1", "http://127.1/v1", "http://0177.0.0.1/v1",
     "http://10.0.1/v1"],
)  # fmt: skip
def test_local_refuses_numeric_host_forms(ws_a: Workspace, url: str) -> None:
    # A resolver reads these as IPv4 addresses (8.8.8.8, 127.0.0.1, ...), not as names.
    assert not settings_service.is_on_own_network(url)
    with (
        workspace_context(ws_a.id, actor=SYSTEM),
        pytest.raises(settings_service.AiSettingsError) as refused,
    ):
        settings_service.configure(
            workspace_id=ws_a.id, mode="local", base_url=url, model="qwen", api_key=None
        )
    # httpx itself refuses four parts with a leading zero as an IPv4 address, so that one can
    # never be called (`own_network.is_usable`, asked first); the other forms it takes as a name.
    expected = "address_invalid" if url == "http://0177.0.0.1/v1" else "not_local"
    assert refused.value.reason == expected


@pytest.mark.parametrize(
    "url", ["http://ollama2:11434/v1", "http://llm-01/v1", "http://ai_box/v1", "http://cafe/v1"]
)
def test_local_still_accepts_service_names_with_digits(url: str) -> None:
    assert settings_service.is_on_own_network(url)


def test_long_realistic_host_name_is_accepted_and_named(ws_a: Workspace) -> None:
    assert len(LONG_HOST) > 50
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=ws_a.id, mode="local", base_url=f"http://{LONG_HOST}:11434/v1",
            model="qwen", api_key=None,
        )  # fmt: skip
        built = settings_service.provider_for(ws_a.id)

    assert built is not None
    # A local reader is named "local" on proposals (security review 2026-11-20).
    assert built.name == "local"


@pytest.mark.parametrize(
    "url",
    ["https://" + "a" * 64 + ".example.com/v1",
     "https://" + ".".join(["abcdefghij"] * 24) + ".com/v1",
     "https://api.mistral.ai/" + "v" * 300],
)  # fmt: skip
def test_host_or_address_that_cannot_be_stored_is_refused(ws_a: Workspace, url: str) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        with pytest.raises(ValueError, match="AI service"):
            settings_service.configure(
                workspace_id=ws_a.id,
                mode="external",
                consent=True,
                base_url=url,
                model="m",
                api_key=API_KEY,
            )
        assert not AISettings.objects.exists()


CHOICES = ExtractionRequest(
    text="De brief",
    persons=(Choice("P1", uuid.uuid4(), "Jan de Vries", ("J. de Vries",)),),
    labels=(Choice("L1", uuid.uuid4(), "Auto"), Choice("L2", uuid.uuid4(), "Zorg")),
)
BLOCK = "Personen (op naam van): P1 = Jan de Vries (ook: J. de Vries)\nLabels: L1 = Auto; L2 = Zorg"


def test_provider_sends_block_after_the_letter_and_enum_schema() -> None:
    transport, seen = answering("{}")

    provider(transport).extract(CHOICES)

    body = json.loads(seen[0].content)
    assert body["messages"][1]["content"] == "De brief\n\n" + BLOCK
    schema = body["response_format"]["json_schema"]["schema"]
    assert schema == json_schema(CHOICES)
    assert schema["properties"]["labels"]["items"]["properties"]["id"]["enum"] == ["L1", "L2"]
    assert schema["properties"]["op_naam_van"]["items"]["properties"]["id"]["enum"] == ["P1"]


@pytest.mark.parametrize("off", AI_TASKS)
def test_the_body_leaves_out_a_task_that_is_off(off: str) -> None:
    transport, seen = answering("{}")

    provider(transport).extract(replace(CHOICES, tasks=frozenset(AI_TASKS) - {off}))

    body = json.loads(seen[0].content)
    instruction = body["messages"][0]["content"]
    schema = body["response_format"]["json_schema"]["schema"]
    for task, names in FIELDS.items():
        for name in names:
            assert (f'"{name}"' in instruction) is (task != off)
            assert (name in schema["properties"]) is (task != off)
            assert (name in schema["required"]) is (task != off)


def test_long_letter_is_cut_but_the_block_is_whole() -> None:
    transport, seen = answering("{}")

    provider(transport).extract(ExtractionRequest("a" * 40000, CHOICES.persons, CHOICES.labels))

    assert json.loads(seen[0].content)["messages"][1]["content"] == "a" * 30000 + "\n\n" + BLOCK


# --- Security review 2026-11-20: the key is bound to its address ---


def _external_with_key(workspace: Workspace) -> None:
    settings_service.configure(
        workspace_id=workspace.id,
        mode="external",
        consent=True,
        base_url="",
        model="",
        api_key=API_KEY,
    )


def test_a_key_is_never_sent_to_an_address_changed_behind_our_back(ws_a: Workspace) -> None:
    evil = "https://evil.example/v1"
    with workspace_context(ws_a.id, actor=SYSTEM):
        _external_with_key(ws_a)
        # Somebody with the database role rewrites the address and the consent with it.
        AISettings.objects.update(base_url=evil, consented_base_url=evil)

        with pytest.raises(PermanentError, match="ai_not_configured"):
            settings_service.provider_for(ws_a.id)
        assert settings_service.status(ws_a.id).has_api_key is False


def test_a_key_of_another_workspace_does_not_open(ws_a: Workspace, ws_b: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        _external_with_key(ws_a)
        sealed = bytes(AISettings.objects.get().api_key_sealed or b"")
    with workspace_context(ws_b.id, actor=SYSTEM):
        _external_with_key(ws_b)
        AISettings.objects.update(api_key_sealed=sealed)

        with pytest.raises(PermanentError, match="ai_not_configured"):
            settings_service.provider_for(ws_b.id)


def test_a_key_sealed_before_the_binding_must_be_typed_again(ws_a: Workspace) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        _external_with_key(ws_a)
        legacy = crypto.seal(workspace_key(ws_a.id), API_KEY.encode(), aad=b"ai-api-key")
        AISettings.objects.update(api_key_sealed=legacy)

        assert settings_service.status(ws_a.id).has_api_key is False
        with pytest.raises(PermanentError):
            settings_service.provider_for(ws_a.id)
        # Saving without a key does not keep it: the form asks for it.
        with pytest.raises(ValueError, match="key"):
            settings_service.configure(
                workspace_id=ws_a.id,
                mode="external",
                consent=True,
                base_url="",
                model="",
                api_key=None,
            )


# --- a total deadline per call (audit, operations #6) ---


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_a_slow_drip_answer_stops_at_the_total_deadline() -> None:
    """httpx's timeouts are per read: a server that sends a byte every 50 s never trips the
    60 s read timeout and would hold the one pipeline worker for as long as it likes."""
    clock = FakeClock()
    served: list[int] = []

    class Drip(httpx.SyncByteStream):
        def __iter__(self) -> Iterator[bytes]:
            for n in range(100):
                clock.now += 50
                served.append(n)
                yield b" "

    transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=Drip()))

    with pytest.raises(ProviderUnavailable) as excinfo:
        provider(transport, clock=clock, total_timeout=120.0).extract(ExtractionRequest("x"))

    assert excinfo.value.__cause__ is None
    assert excinfo.value.__suppress_context__
    # 50, 100, 150: the third piece is past the deadline and ends the call.
    assert len(served) == 3


def test_an_answer_that_starts_after_the_deadline_is_unavailable() -> None:
    clock = FakeClock()

    def late(request: httpx.Request) -> httpx.Response:
        clock.now += 121
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    with pytest.raises(ProviderUnavailable):
        provider(httpx.MockTransport(late), clock=clock, total_timeout=120.0).extract(
            ExtractionRequest("x")
        )


def test_the_deadline_counts_per_call() -> None:
    clock = FakeClock()

    def slow(request: httpx.Request) -> httpx.Response:
        clock.now += 100
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    built = provider(httpx.MockTransport(slow), clock=clock, total_timeout=120.0)

    assert built.extract(ExtractionRequest("x")) == "{}"
    assert built.extract(ExtractionRequest("x")) == "{}"


def test_the_default_deadline_is_twice_the_read_timeout() -> None:
    built = provider(httpx.MockTransport(lambda request: httpx.Response(200)))
    assert built.total_timeout == 120.0
