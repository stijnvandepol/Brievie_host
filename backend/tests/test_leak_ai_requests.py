"""What went to the AI service, per letter (`listDocumentAiRequests`): for whoever may read
the letter, and nobody else. It never says that a letter was kept from the AI or why (a flag,
a label, private), and never where a service on the own network is. The whole workspace's
log stays an administrator's."""

import uuid
from collections.abc import Iterable
from datetime import timedelta
from typing import TYPE_CHECKING, Final

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.documents.models import Document
from apps.pipeline import send_log, settings_service
from apps.pipeline.models import AIRequestLog
from apps.pipeline.providers import LLMProvider
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Workspace
from tests.ai_privacy_support import choose_privacy, external_with_consent
from tests.documents_support import bearer_for, documents_url, make_document, trashed
from tests.test_pipeline_steps import FakeProvider, answer, run
from tests.visibility_support import as_actor, office
from tests.visibility_support import letter as new_letter

if TYPE_CHECKING:
    from tests.helpers import Response

Outcome = AIRequestLog.Outcome

NOT_FOUND: Final = {
    "code": "document_not_found",
    "message": "We kunnen dit document niet vinden.",
}


COUNTS: Final = {"names": 2, "addresses": 1, "contact": 3, "numbers": 4, "bsn": 1}


class Provider:
    name = "api.mistral.ai"
    model = "mistral-small-latest"

    def extract(self, request: object) -> str:
        raise AssertionError("the send log never asks the service")


class LocalProvider(Provider):
    name = "local"


def _row(
    letter: Document,
    outcome: AIRequestLog.Outcome = Outcome.SENT,
    *,
    minutes_ago: int = 0,
    preset: str = "masked",
    shared: Iterable[str] = (),
    provider: LLMProvider | None = None,
    counts: dict[str, int] = COUNTS,
) -> None:
    """A row about `letter` through the one writer, then aged as the owner."""
    with as_actor(letter.workspace, SYSTEM):
        before = set(AIRequestLog.objects.values_list("id", flat=True))
    send_log.record(
        letter.workspace_id,
        letter.id,
        provider=provider or Provider(),
        notice_version=4,
        outcome=outcome,
        preset=preset,
        counts=counts,
        shared=shared,
    )
    with as_actor(letter.workspace, SYSTEM):
        AIRequestLog.objects.exclude(id__in=before).update(
            created_at=timezone.now() - timedelta(minutes=minutes_ago)
        )


def _url(workspace: Workspace, document_id: uuid.UUID) -> str:
    return f"{documents_url(workspace.id)}/{document_id}/ai-requests"


def _get(user: User, workspace: Workspace, document_id: uuid.UUID) -> "Response":
    client = Client()
    client.force_login(user)
    return client.get(_url(workspace, document_id))


def test_a_reader_sees_every_request_that_left() -> None:
    o = office()
    letter = o.letters["finance_letter"]
    # Written newest first, so the order comes from the moment, not from the writing.
    _row(letter, Outcome.SENT, minutes_ago=1, shared=["sender", "numbers"])
    _row(letter, Outcome.FAILED, minutes_ago=2, preset="full")
    _row(o.letters["hr_letter"], minutes_ago=0)

    response = _get(o.finance, o.workspace, letter.id)

    assert response.status_code == 200, response.content
    assert response.headers["Cache-Control"] == "no-store"
    rows = response.json()
    assert [(row["outcome"], row["preset"]) for row in rows] == [
        ("sent", "masked"),
        ("failed", "full"),
    ]
    assert rows[0].pop("created_at")
    # Exactly these: no row id, no notice version.
    assert rows[0] == {
        "host": "api.mistral.ai",
        "model": "mistral-small-latest",
        "preset": "masked",
        "outcome": "sent",
        "masked_counts": COUNTS,
        "shared": ["numbers", "sender"],
    }


def test_at_most_twenty_the_newest() -> None:
    o = office()
    letter = o.letters["own_piet"]
    _row(letter, Outcome.FAILED, minutes_ago=60)
    for minutes_ago in range(send_log.LETTER_LIMIT):
        _row(letter, minutes_ago=minutes_ago)

    rows = _get(o.plain, o.workspace, letter.id).json()

    assert [row["outcome"] for row in rows] == ["sent"] * 20


# Every outcome but the two of a request that left, so a later reason is tested too.
KEPT: Final = [outcome for outcome in Outcome if outcome not in (Outcome.SENT, Outcome.FAILED)]


@pytest.mark.parametrize("outcome", KEPT)
def test_a_kept_letter_tells_no_reason(outcome: AIRequestLog.Outcome) -> None:
    o = office()
    letter = o.letters["finance_letter"]
    never_read = _get(o.finance, o.workspace, letter.id)
    _row(letter, outcome)

    kept = _get(o.finance, o.workspace, letter.id)

    assert (kept.status_code, kept.json()) == (200, [])
    # The same answer as for a letter no AI was ever asked about.
    assert never_read.json() == []

    _row(letter, minutes_ago=5)
    assert [r["outcome"] for r in _get(o.finance, o.workspace, letter.id).json()] == ["sent"]


def test_who_cannot_read_the_letter_gets_404(ws_b: Workspace) -> None:
    o = office()
    hidden = o.letters["finance_letter"]
    private = o.letters["private_femke"]
    in_trash = trashed(o.letters["own_piet"], by=o.plain)
    elsewhere = make_document(ws_b)
    for letter in (hidden, private, in_trash, elsewhere):
        _row(letter)

    # Piet may see his own letter in the trash: `getDocument` says where it is.
    client = Client()
    client.force_login(o.plain)
    own = client.get(f"{documents_url(o.workspace.id)}/{in_trash.id}")
    assert own.json()["code"] == "document_in_trash"

    for name, user, document_id in (
        ("hidden", o.hr, hidden.id),
        ("hidden from an administrator", o.admin, hidden.id),
        ("private", o.sorter, private.id),
        ("in the trash", o.plain, in_trash.id),
        ("another workspace", o.finance, elsewhere.id),
        ("unknown", o.finance, uuid.uuid4()),
    ):
        response = _get(user, o.workspace, document_id)
        assert (response.status_code, response.json()) == (404, NOT_FOUND), name

    # Who may read them does get the rows, so the 404s are about sight.
    for letter in (hidden, private):
        assert len(_get(o.finance, o.workspace, letter.id).json()) == 1


def test_the_other_workspace_itself_is_not_found(ws_b: Workspace) -> None:
    o = office()
    elsewhere = make_document(ws_b)
    _row(elsewhere)

    response = _get(o.finance, ws_b, elsewhere.id)

    assert (response.status_code, response.json()["code"]) == (404, "workspace_not_found")


def test_a_device_token_gets_401() -> None:
    o = office()
    letter = o.letters["finance_letter"]
    _row(letter)

    response = Client().get(_url(o.workspace, letter.id), headers=bearer_for(o.finance))

    assert response.status_code == 401


def test_the_whole_log_stays_an_administrators() -> None:
    o = office()
    _row(o.letters["finance_letter"])
    url = f"/api/v1/workspaces/{o.workspace.id}/ai/request-log"

    for user, status in ((o.finance, 403), (o.sorter, 403), (o.viewer, 403), (o.admin, 200)):
        client = Client()
        client.force_login(user)
        assert client.get(url).status_code == status, user.name


@pytest.mark.parametrize(
    ("preset", "counts"),
    [("masked", COUNTS), ("full", COUNTS), ("strict", {}), ("a_later_preset", {})],
)
def test_only_masked_and_full_give_counts(preset: str, counts: dict[str, int]) -> None:
    o = office()
    letter = o.letters["finance_letter"]
    _row(letter, preset=preset)

    [row] = _get(o.finance, o.workspace, letter.id).json()

    assert row["masked_counts"] == counts
    # An administrator's list keeps every count.
    client = Client()
    client.force_login(o.admin)
    [logged] = client.get(f"/api/v1/workspaces/{o.workspace.id}/ai/request-log").json()
    assert logged["masked_counts"] == COUNTS


OLD_COUNTS: Final = {"names": 2, "addresses": 1, "bsn": 0}


@pytest.mark.parametrize(
    ("outcome", "preset", "provider", "counts", "shared"),
    [
        (Outcome.SENT, "strict", Provider(), OLD_COUNTS, ["contact", "numbers"]),
        (Outcome.FAILED, "masked", Provider(), OLD_COUNTS, ["contact", "numbers"]),
        # Every category was masked.
        (Outcome.SENT, "strict", Provider(), COUNTS, []),
        # `full` masks no category: its counts say nothing about one.
        (Outcome.SENT, "full", Provider(), {"bsn": 1}, []),
        (Outcome.SENT, "full", LocalProvider(), {"bsn": 1}, []),
        (Outcome.SENT, "masked", LocalProvider(), OLD_COUNTS, []),
        # Nothing known.
        (Outcome.SENT, "strict", Provider(), {}, []),
        # A kept letter: only for an administrator who may read it, and nothing went.
        (Outcome.BLOCKED_BY_GUARD, "strict", Provider(), OLD_COUNTS, []),
        (Outcome.EXCLUDED_FLAG, "strict", Provider(), OLD_COUNTS, []),
    ],
)
def test_a_row_from_before_shared_says_which_categories_were_not_masked(
    outcome: AIRequestLog.Outcome,
    preset: str,
    provider: LLMProvider,
    counts: dict[str, int],
    shared: list[str],
) -> None:
    o = office()
    # The administrator sees the letter too: else the log leaves out that it was kept.
    o.state(e=True, d=True, a=False)
    letter = o.letters["finance_letter"]
    _row(letter, outcome, preset=preset, provider=provider, counts=counts)

    shown = _get(o.finance, o.workspace, letter.id).json()
    client = Client()
    client.force_login(o.admin)
    [logged] = client.get(f"/api/v1/workspaces/{o.workspace.id}/ai/request-log").json()

    left = outcome in (Outcome.SENT, Outcome.FAILED)
    assert [row["shared"] for row in shown] == ([shared] if left else [])
    assert logged["shared"] == shared
    # What is stored stays as it was.
    with as_actor(o.workspace, SYSTEM):
        assert AIRequestLog.objects.get().shared == []


def test_a_newer_row_gets_no_kind_twice() -> None:
    o = office()
    letter = o.letters["finance_letter"]
    _row(letter, shared=["sender", "contact", "numbers"], counts=OLD_COUNTS)

    [row] = _get(o.finance, o.workspace, letter.id).json()

    assert row["shared"] == ["contact", "numbers", "sender"]


@pytest.mark.usefixtures("without_preset_rules")
@pytest.mark.parametrize(
    ("text", "sender", "unknown", "known"),
    [
        # The sender is in the e-mail address too.
        (
            "Stroomlijn\nMail service@stroomlijn.nl of bel 030-2345678.",
            "Stroomlijn",
            {"names": 0, "contact": 2},
            {"names": 2, "contact": 1},
        ),
        # The code is short enough for "BSN" to reach the number behind it.
        (
            "Vermeld uw BSN bij Stichting Pensioenfonds Zorg en Welzijn 12345678 a.u.b.",
            "Stichting Pensioenfonds Zorg en Welzijn",
            {"names": 0, "bsn": 0},
            {"names": 1, "bsn": 1},
        ),
    ],
)
def test_a_sender_known_from_a_letter_of_others_changes_nothing(
    text: str, sender: str, unknown: dict[str, int], known: dict[str, int]
) -> None:
    """The same letter is read twice under `strict`: before and after Hans's letter, which
    Femke may not see, made its sender known. More than the number of names changes in the
    log, and nothing in the answer."""
    o = office()
    external_with_consent(o.workspace)
    choose_privacy(o.workspace, "strict")
    answers, stored = [], []
    for sender_known in (False, True):
        if sender_known:
            assert "hr_letter" not in o.visible(o.finance.id)
            with as_actor(o.workspace, SYSTEM):
                Document.objects.filter(id=o.letters["hr_letter"].id).update(
                    sender=sender, confirmed_at=timezone.now()
                )
        letter = new_letter(
            o.workspace, on=[o.persons["Finance"]], scanned_by=o.finance, status="processing"
        )
        with as_actor(o.workspace, SYSTEM):
            Document.objects.filter(id=letter.id).update(ocr_text=text)

        run(o.workspace, letter, FakeProvider(answer()))

        [row] = _get(o.finance, o.workspace, letter.id).json()
        del row["created_at"]
        answers.append(row)
        with as_actor(o.workspace, SYSTEM):
            stored.append(AIRequestLog.objects.get(document_id=letter.id).masked_counts)

    # The control: the log itself does tell the two apart, in more than one count.
    assert [{name: counts[name] for name in unknown} for counts in stored] == [unknown, known]
    assert answers[0] == answers[1]
    assert (answers[0]["outcome"], answers[0]["masked_counts"]) == ("sent", {})


def test_the_address_on_the_own_network_is_not_told() -> None:
    o = office()
    letter = o.letters["finance_letter"]
    with as_actor(o.workspace, SYSTEM):
        settings_service.configure(
            workspace_id=o.workspace.id,
            mode="local",
            base_url="http://192.168.7.31:11434/v1",
            model="qwen",
            api_key=None,
        )
        provider = settings_service.provider_for(o.workspace.id)
    assert provider is not None
    _row(letter, provider=provider, preset="full")

    response = _get(o.finance, o.workspace, letter.id)

    [row] = response.json()
    assert (row["host"], row["shared"]) == ("local", [])
    assert "192.168" not in response.content.decode()
    assert "11434" not in response.content.decode()
