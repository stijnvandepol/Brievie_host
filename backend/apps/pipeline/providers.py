"""The AI services that read a letter. One interface, with a fake in the tests."""

import logging
import time
from collections.abc import Callable, Iterator
from functools import cache
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

import anthropic
import httpx
import httpx2

from apps.pipeline.choices import AI_TASKS, ExtractionRequest, choices_block
from apps.pipeline.errors import PermanentError, PipelineError, RetryableError
from apps.pipeline.schema import json_schema

# Of an OpenAI-compatible service: the longest wait for a piece of the answer, and for the
# whole call.
READ_SECONDS = 60.0
TOTAL_SECONDS = 120.0
# More text than this is cut off (at a page boundary when possible).
MAX_TEXT_CHARS = 30000
# Claude may reason before it answers; the answer itself is a small JSON object.
_MAX_OUTPUT_TOKENS = 16000
_PAGE_BREAK = "\f"
# The SDK logs whole request bodies (the letter) at DEBUG; keep that out of every log.
logging.getLogger("anthropic").setLevel(logging.WARNING)
# Both clients log the whole address of every request at INFO: where the AI on the own network
# is, and a password or key somebody put in it.
for _client in ("httpx", "httpx2"):
    logging.getLogger(_client).setLevel(logging.WARNING)
_PROMPT = Path(__file__).parent / "prompts" / "extract_nl.txt"
# The language of the generated text (the summary and each action's description) per
# workspace setting `summary_language`: only these two places of the prompt change. The
# instructions stay Dutch, the letter is read as it is, and every other value and every
# quote ("bron") is taken from the letter unchanged.
_SUMMARY_LANGUAGE: dict[str, dict[str, str]] = {
    "nl": {
        "{{samenvatting_taal}}": "in eenvoudig Nederlands (taalniveau B1), in de je-vorm",
        "{{omschrijving_taal}}": "in de je-vorm",
    },
    "en": {
        "{{samenvatting_taal}}": (
            'in eenvoudig Engels (plain English, niveau B1), gericht aan de lezer met "you". '
            'Alleen deze samenvatting en elke "omschrijving" schrijf je in het Engels; elke '
            'andere waarde en elke "bron" neem je over zoals ze in de brief staan'
        ),
        "{{omschrijving_taal}}": 'in eenvoudig Engels, gericht aan de lezer met "you"',
    },
}
# With the summary off its line is gone, and with it what stays as in the letter: then the
# line of the actions says so. Dutch has nothing to keep apart.
_ONLY_DESCRIPTIONS: dict[str, str] = {
    "en": (
        ' Alleen elke "omschrijving" schrijf je in het Engels; elke andere waarde en elke '
        '"bron" neem je over zoals ze in de brief staan.'
    ),
}
_ACTIONS_LINE = '- "acties"'
# The lines of the prompt that belong to a task, by how they start: left out when it is off.
_TASK_LINES: dict[str, tuple[str, ...]] = {
    "summary": ('- "samenvatting_b1"',),
    "actions": (_ACTIONS_LINE,),
    "payment": ('- "factuur"', '- In "factuur"'),
    "persons": ('- "op_naam_van"', '- "nieuwe_personen"'),
}
# The lines about a list to choose from: left out when the request holds no such list, as its
# property is from the schema (`schema.json_schema`).
_PERSONS_LINE = '- "op_naam_van"'
_LABELS_LINE = '- "labels"'
# The one line about both lists, and what is left of it with only one of them.
_BOTH_LISTS = '- Kies bij "op_naam_van" en "labels"'
_LABELS_ONLY = '- Kies bij "labels" nooit een label dat niet in de lijst staat.\n'
_PERSONS_ONLY = '- Kies bij "op_naam_van" nooit een naam die niet in de lijst staat.\n'


Clock = Callable[[], float]
_DEADLINE = "brievie_deadline"


class DeadlinePassedError(Exception):
    """The call took longer than its total deadline (`_Deadline`)."""


class _DeadlineStream(httpx.SyncByteStream, httpx2.SyncByteStream):
    """The answer's body, cut off once the call's deadline has passed."""

    def __init__(
        self, inner: httpx.SyncByteStream | httpx2.SyncByteStream, deadline: float, clock: Clock
    ) -> None:
        self._inner = inner
        self._deadline = deadline
        self._clock = clock

    def __iter__(self) -> Iterator[bytes]:
        for chunk in self._inner:
            if self._clock() > self._deadline:
                raise DeadlinePassedError
            yield chunk

    def close(self) -> None:
        self._inner.close()


class _Deadline:
    """A total deadline per call, on top of httpx's timeouts, which hold per operation
    (connect, each read): a server that sends a byte now and then would otherwise hold
    the one pipeline worker for as long as it likes (audit, operations #6).

    Event hooks of the client, so it works with the SDK's own client too (its settings,
    proxies and socket options stay as they are): the request hook starts the clock, the
    response hook refuses an answer whose headers came too late and wraps its body, which
    is checked after every piece. So a call ends at most one read timeout past the
    deadline (the read that was waiting when it passed)."""

    def __init__(self, total: float, clock: Clock) -> None:
        self._total = total
        self._clock = clock

    def hooks(self) -> dict[str, list[Callable[..., object]]]:
        return {"request": [self.start], "response": [self.check]}

    def start(self, request: httpx.Request | httpx2.Request) -> None:
        request.extensions[_DEADLINE] = self._clock() + self._total

    def check(self, response: httpx.Response | httpx2.Response) -> None:
        deadline = response.request.extensions.get(_DEADLINE)
        if not isinstance(deadline, float):
            return
        if self._clock() > deadline:
            raise DeadlinePassedError
        stream = response.stream
        if isinstance(stream, httpx.SyncByteStream | httpx2.SyncByteStream):
            response.stream = _DeadlineStream(stream, deadline, self._clock)


class ProviderUnavailable(RetryableError):  # noqa: N818 - named for what happened
    """The service did not answer, or asked us to come back later."""

    def __init__(self) -> None:
        super().__init__("ai_unavailable")


class ProviderRejected(PermanentError):  # noqa: N818
    """The service refused the request; trying again will not help."""


class LLMProvider(Protocol):
    name: str
    model: str

    def extract(self, request: ExtractionRequest) -> str:
        """The model's answer for the letter in `request`: a JSON string."""
        ...


class OpenAICompatibleProvider:
    """Any service that speaks the OpenAI chat-completions API: Mistral, Ollama, ..."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float = READ_SECONDS,
        total_timeout: float = TOTAL_SECONDS,
        transport: httpx.BaseTransport | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._api_key = api_key
        self._timeout = timeout
        self.total_timeout = total_timeout
        self._deadline = _Deadline(total_timeout, clock)
        self._transport = transport
        self.name = urlsplit(base_url).hostname or "unknown"
        self.model = model
        self.base_url = base_url

    def extract(self, request: ExtractionRequest) -> str:
        body = {
            "model": self.model,
            "temperature": 0,
            "messages": [
                {
                    "role": "system",
                    "content": instructions(request),
                },
                {"role": "user", "content": user_message(request)},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "brievie_extraction",
                    "schema": json_schema(request),
                    "strict": True,
                },
            },
        }
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else {}
        # Errors are raised `from None`: httpx's own exceptions and the response body
        # can carry the key or the letter, and must not travel with ours.
        try:
            with httpx.Client(
                timeout=self._timeout,
                transport=self._transport,
                event_hooks=self._deadline.hooks(),
            ) as client:
                response = client.post(self._url, json=body, headers=headers)
        except (httpx.HTTPError, DeadlinePassedError):
            raise ProviderUnavailable from None
        if response.status_code == 429 or response.status_code >= 500:
            raise ProviderUnavailable
        if response.status_code in (401, 403):
            raise ProviderRejected("ai_key_rejected")
        if response.status_code != 200:
            raise ProviderRejected("ai_request_rejected")
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, LookupError, TypeError):
            raise PermanentError("ai_invalid_output") from None
        if not isinstance(content, str):
            raise PermanentError("ai_invalid_output")
        return content


class AnthropicProvider:
    """Claude, through the official SDK: the Messages API is not OpenAI-compatible."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str | None,
        model: str,
        timeout: float = 120.0,
        total_timeout: float = 240.0,
        http_client: anthropic.DefaultHttpxClient | None = None,
        clock: Clock = time.monotonic,
    ) -> None:
        # The SDK's own client follows redirects: a redirect would carry the letter to a
        # host nobody agreed to. The OpenAI-compatible client does not follow them either.
        http_client = http_client or anthropic.DefaultHttpxClient(follow_redirects=False)
        # The total deadline per call; the SDK turns its error into APIConnectionError.
        self.total_timeout = total_timeout
        hooks = _Deadline(total_timeout, clock).hooks()
        http_client.event_hooks = {
            name: [*http_client.event_hooks.get(name, []), *added] for name, added in hooks.items()
        }
        # The job queue retries, not the SDK.
        self._client = anthropic.Anthropic(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
            max_retries=0,
            http_client=http_client,
        )
        self.name = urlsplit(base_url).hostname or "unknown"
        self.model = model
        self.base_url = base_url

    def extract(self, request: ExtractionRequest) -> str:
        # The error is built inside the handler but raised outside it, `from None`: the
        # SDK's exceptions and the response body can carry the key or the letter and
        # must not travel with ours, not even as implicit context.
        error: PipelineError
        try:
            response = self._client.messages.create(
                model=self.model,
                max_tokens=_MAX_OUTPUT_TOKENS,
                system=instructions(request),
                messages=[{"role": "user", "content": user_message(request)}],
                output_config={"format": {"type": "json_schema", "schema": json_schema(request)}},
            )
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            error = ProviderRejected("ai_key_rejected")
        except anthropic.RateLimitError:
            error = ProviderUnavailable()
        except anthropic.APIStatusError as exc:
            if exc.status_code >= 500 or exc.status_code in (408, 409):
                error = ProviderUnavailable()
            else:
                error = ProviderRejected("ai_request_rejected")
        except anthropic.APIConnectionError:
            error = ProviderUnavailable()
        else:
            if response.stop_reason == "end_turn":
                for block in response.content:
                    if block.type == "text":
                        return block.text
            error = PermanentError("ai_invalid_output")
        raise error from None


def instructions(request: ExtractionRequest) -> str:
    """The instructions that go with `request`: they ask for exactly the fields of its schema."""
    return system_prompt(
        request.summary_language,
        request.tasks,
        persons=bool(request.persons),
        labels=bool(request.labels),
    )


@cache
def system_prompt(
    summary_language: str = "nl",
    tasks: frozenset[str] = frozenset(AI_TASKS),
    *,
    persons: bool = True,
    labels: bool = True,
) -> str:
    """The instructions for `tasks` only, with the summary and descriptions asked in
    `summary_language` (Dutch for a language it does not know). `persons` and `labels`: whether
    the request holds that list to choose from."""
    persons = persons and "persons" in tasks
    off = tuple(start for task in AI_TASKS if task not in tasks for start in _TASK_LINES[task])
    if not persons:
        off += (_PERSONS_LINE,)
    if not labels:
        off += (_LABELS_LINE,)
    if not persons and not labels:
        off += (_BOTH_LISTS,)
    lines = _PROMPT.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = []
    for line in lines:
        if line.startswith(off):
            continue
        if line.startswith(_BOTH_LISTS) and not (persons and labels):
            line = _PERSONS_ONLY if persons else _LABELS_ONLY
        elif "summary" not in tasks and line.startswith(_ACTIONS_LINE):
            line = line.rstrip("\n") + _ONLY_DESCRIPTIONS.get(summary_language, "") + "\n"
        kept.append(line)
    prompt = "".join(kept)
    for token, text in _SUMMARY_LANGUAGE.get(summary_language, _SUMMARY_LANGUAGE["nl"]).items():
        prompt = prompt.replace(token, text)
    return prompt


def user_message(request: ExtractionRequest) -> str:
    """The letter, cut to size, and under it the lists to choose from (never cut): what
    goes to the service besides the fixed instructions. The last guard reads exactly this
    (`apps.pipeline.outgoing`)."""
    block = choices_block(request)
    letter = cut(request.text)
    return f"{letter}\n\n{block}" if block else letter


def cut(text: str) -> str:
    """At most MAX_TEXT_CHARS: whole pages while they fit, else a hard cut."""
    if len(text) <= MAX_TEXT_CHARS:
        return text
    kept = text[:MAX_TEXT_CHARS]
    boundary = kept.rfind(_PAGE_BREAK)
    if boundary <= 0:
        return kept
    return kept[:boundary].rstrip("\n")
