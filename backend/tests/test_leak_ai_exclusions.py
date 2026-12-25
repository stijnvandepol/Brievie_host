"""The send log tells nothing about a letter its reader may not see (AI and privacy, part B).

An administrator chooses what stays home ("Nooit naar AI") and reads the workspace's send log,
but not every letter. With one sender or person on "Nooit", a row "kept by a choice" would tell
which hidden letters match. So `send_log.entries` leaves out every row that only a choice may
have made when the letter is not in `visible_documents`: `excluded_choice`, and
`excluded_private` of a service on the own network, which reads private letters otherwise.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

import pytest
from django.db import transaction
from django.test import Client
from django.utils import timezone

from apps.accounts.models import User
from apps.documents import purge
from apps.documents.models import Document
from apps.labels.models import Label
from apps.pipeline import send_log, settings_service
from apps.pipeline.models import AIRequestLog
from apps.workspaces.context import SYSTEM
from apps.workspaces.models import Membership
from tests.ai_privacy_support import external_with_consent, keep_from_ai, own_network
from tests.documents_support import make_document, trashed
from tests.test_pipeline_steps import FakeProvider, answer, run
from tests.visibility_support import Office, as_actor, letter, office, sees

pytestmark = pytest.mark.usefixtures("without_preset_rules")

Outcome = AIRequestLog.Outcome
EXTERNAL: Final = "api.mistral.ai"
LOCAL: Final = "local"
# The rows only a choice may have made: left out for a letter the reader may not see.
TELLING: Final = [
    (Outcome.EXCLUDED_CHOICE, EXTERNAL),
    (Outcome.EXCLUDED_CHOICE, LOCAL),
    (Outcome.EXCLUDED_PRIVATE, LOCAL),
]
SENDER: Final = "Bureau Schuldhulp"


def _client(user: User) -> Client:
    client = Client()
    client.force_login(user)
    return client


def _add_rows(
    o: Office,
    document_id: uuid.UUID,
    outcome: AIRequestLog.Outcome,
    host: str,
    *,
    minutes_ago: Sequence[int],
    now: datetime | None = None,
) -> None:
    """One row per moment, straight into the table: many rows with moments of their own,
    counted back from `now`."""
    now = now or timezone.now()
    with as_actor(o.workspace, SYSTEM):
        rows = AIRequestLog.objects.bulk_create(
            AIRequestLog(workspace=o.workspace, document_id=document_id, host=host, outcome=outcome)
            for _ in minutes_ago
        )
        for row, minutes in zip(rows, minutes_ago, strict=True):
            AIRequestLog.objects.filter(id=row.id).update(
                created_at=now - timedelta(minutes=minutes)
            )


def _log(client: Client, o: Office, **query: str | int) -> list[dict[str, object]]:
    response = client.get(f"/api/v1/workspaces/{o.workspace.id}/ai/request-log", query)
    assert response.status_code == 200, response.content
    rows: list[dict[str, object]] = response.json()
    return rows


def _shown(client: Client, o: Office) -> list[tuple[object, object, object]]:
    return [(row["document_id"], row["outcome"], row["host"]) for row in _log(client, o)]


# --- searching with a choice --------------------------------------------------------------

# What an administrator can ask that says something about the workspace's post, its AI or its
# logs. (The endpoint that lists the choices themselves comes with its own service.)
WORKSPACE_READS: Final = (
    "ai",
    "ai/privacy",
    "ai/choices",
    "ai/autopilot",
    "ai/request-log",
    "ai/request-log?limit=1",
    "audit-events",
    "documents",
    "documents?inbox_state=new",
    "documents?inbox_state=review",
    "documents/archive-facets",
    "documents/status-counts",
    "duplicates",
    "inbox/counts",
    "inbox/lingering",
    "menu/counts",
    "tasks",
    "my-tasks",
    "my-tasks/counts",
    "trash",
    "people",
    "persons",
    "labels",
    "rules",
    "integrations",
    "settings",
)
SERVER_READS: Final = ("server/setup-checklist", "server/audit-events", "me/notices")
LETTER_READS: Final = ("", "/events", "/ai-preview", "/ai-requests")


def _everything_the_admin_reads(
    client: Client, o: Office, hidden: Document
) -> dict[str, tuple[int, object]]:
    workspace = f"workspaces/{o.workspace.id}"
    paths = [
        *(f"{workspace}/{path}" for path in WORKSPACE_READS),
        *SERVER_READS,
        *(f"{workspace}/documents/{hidden.id}{path}" for path in LETTER_READS),
    ]
    found: dict[str, tuple[int, object]] = {}
    for path in paths:
        response = client.get(f"/api/v1/{path}")
        body = response.json()
        if response.status_code == 200 and "audit-events" in path:
            # The two readings write the same log lines (the pause and its end), each with an
            # id and a moment of its own: only those two fields go, code and values stay.
            body = [{k: v for k, v in e.items() if k not in ("id", "created_at")} for e in body]
        found[path] = (response.status_code, body)
    return found


def _set_paused(o: Office, *, paused: bool) -> None:
    with as_actor(o.workspace, SYSTEM):
        settings_service.set_paused(
            workspace_id=o.workspace.id, paused=paused, actor=settings_service.Actor()
        )


def _answers_after(
    client: Client, o: Office, hidden: Document, provider: FakeProvider, *, paused: bool
) -> tuple[list[str], dict[str, tuple[int, object]]]:
    """The outcomes stored about `hidden`, and all the administrator reads, after a choice for
    its sender, a pause that ended again, and its reading: during the pause (`paused`) or right
    after it. Then everything is rolled back, so both readings start from the same rows and the
    answers can be compared whole."""
    with transaction.atomic():
        keep_from_ai(o.workspace, "sender", sender=SENDER)
        _set_paused(o, paused=True)
        if paused:
            run(o.workspace, hidden, provider)
        _set_paused(o, paused=False)
        if not paused:
            run(o.workspace, hidden, provider)
        with as_actor(o.workspace, SYSTEM):
            stored = list(AIRequestLog.objects.values_list("outcome", flat=True))
            assert Document.objects.get(id=hidden.id).status == "needs_review"
        answers = _everything_the_admin_reads(client, o, hidden)
        transaction.set_rollback(True)
    return stored, answers


@pytest.mark.parametrize(
    ("mode", "name", "outcome"),
    [
        ("external", "hr_letter", "excluded_choice"),
        ("local", "hr_letter", "excluded_choice"),
        ("local", "private_femke", "excluded_private"),
    ],
)
def test_a_choice_cannot_search_letters_the_admin_may_not_read(
    mode: str, name: str, outcome: str
) -> None:
    """The same hidden letter, kept by a choice or read during a pause that ended again: every
    answer is the same. Only the table itself knows the difference."""
    o = office()
    hidden = o.letters[name]
    provider = FakeProvider(answer())
    if mode == "local":
        own_network(o.workspace)
        provider.name = LOCAL
    else:
        external_with_consent(o.workspace)
    # The server's log and checklist too.
    User.objects.filter(id=o.admin.id).update(is_server_admin=True)
    with as_actor(o.workspace, SYSTEM):
        # The office puts a preset label on every letter; only the choice may keep this one.
        Label.objects.update(never_to_ai=False)
        Document.objects.filter(id=hidden.id).update(
            ocr_text=f"{SENDER}\nPostbus 12\nBeste lezer, hierbij uw overzicht.",
            status=Document.Status.PROCESSING,
        )
    assert not sees(o.admin, hidden)
    client = _client(o.admin)

    kept_rows, kept = _answers_after(client, o, hidden, provider, paused=False)
    paused_rows, paused = _answers_after(client, o, hidden, provider, paused=True)

    # The two readings did differ, and the letter stayed home in both.
    assert (kept_rows, paused_rows) == ([outcome], [])
    assert provider.requests == []
    # Every question was really asked: the letter itself answers as one that does not exist.
    for path, (status, _body) in kept.items():
        assert status == (404 if str(hidden.id) in path else 200), path
    assert kept == paused


# --- whose letter it is -------------------------------------------------------------------


@pytest.mark.parametrize(("outcome", "host"), TELLING)
def test_the_admin_sees_the_row_of_a_letter_they_may_read(
    outcome: AIRequestLog.Outcome, host: str
) -> None:
    o = office()
    own = letter(o.workspace, on=[o.persons["Anne"]])
    hidden = o.letters["hr_letter"]
    _add_rows(o, own.id, outcome, host, minutes_ago=[1])
    _add_rows(o, hidden.id, outcome, host, minutes_ago=[2])
    Membership.objects.filter(workspace=o.workspace, user=o.hr).update(role=Membership.Role.ADMIN)

    assert _shown(_client(o.admin), o) == [(str(own.id), outcome, host)]
    # Another administrator, of the department the other letter is for.
    assert _shown(_client(o.hr), o) == [(str(hidden.id), outcome, host)]


@pytest.mark.parametrize("name", ["hr_letter", "private_femke"])
def test_a_private_letter_and_an_external_service_stays_as_it_was(name: str) -> None:
    """No external service gets a private letter, with or without a choice, so that row tells
    nothing of one. Every other outcome stays too: none of them is made by a choice."""
    o = office()
    hidden = o.letters[name]
    assert not sees(o.admin, hidden)
    rows = [
        (outcome, host)
        for outcome in Outcome
        for host in (EXTERNAL, LOCAL)
        if (outcome, host) not in TELLING
    ]
    assert (Outcome.EXCLUDED_PRIVATE, EXTERNAL) in rows
    for minutes_ago, (outcome, host) in enumerate(rows):
        _add_rows(o, hidden.id, outcome, host, minutes_ago=[minutes_ago])

    assert _shown(_client(o.admin), o) == [
        (str(hidden.id), outcome.value, host) for outcome, host in rows
    ]


@pytest.mark.parametrize(("outcome", "host"), TELLING)
def test_a_letter_in_the_trash_leaves_no_such_row(outcome: AIRequestLog.Outcome, host: str) -> None:
    """Also for somebody who could read it before."""
    o = office()
    own = letter(o.workspace, on=[o.persons["Anne"]])
    _add_rows(o, own.id, outcome, host, minutes_ago=[1])
    _add_rows(o, own.id, Outcome.SENT, host, minutes_ago=[2])
    client = _client(o.admin)
    assert [row[1] for row in _shown(client, o)] == [outcome, "sent"]

    trashed(own, by=o.admin)

    assert [row[1] for row in _shown(client, o)] == ["sent"]


@pytest.mark.django_db(transaction=True)
def test_a_purged_letter_leaves_no_such_row() -> None:
    """The log keeps its rows after a purge (no foreign key), and nothing says any more who
    could read the letter: the rows a choice may have made go from the answer, not from the
    table."""
    o = office()
    o.state(e=True, d=True, a=False)
    document = make_document(o.workspace)
    for minutes_ago, (outcome, host) in enumerate(TELLING):
        _add_rows(o, document.id, outcome, host, minutes_ago=[minutes_ago])
    _add_rows(o, document.id, Outcome.EXCLUDED_PRIVATE, EXTERNAL, minutes_ago=[9])
    client = _client(o.admin)
    assert len(_shown(client, o)) == len(TELLING) + 1

    trashed(document, by=o.admin, days_ago=31, purge_started=True)
    assert purge.purge_marked(o.workspace.id) == purge.PurgeResult(purged=1, refused=0)

    assert _shown(client, o) == [(str(document.id), "excluded_private", EXTERNAL)]
    with as_actor(o.workspace, SYSTEM):
        assert AIRequestLog.objects.count() == len(TELLING) + 1


# --- paging -------------------------------------------------------------------------------


def _pages(client: Client, o: Office, limit: int) -> list[list[dict[str, object]]]:
    """Every page as the web asks for them: the last row's moment and id for the next one."""
    pages = [_log(client, o, limit=limit)]
    while pages[-1]:
        assert len(pages) < 20
        last = pages[-1][-1]
        pages.append(
            _log(client, o, limit=limit, before=str(last["created_at"]), before_id=str(last["id"]))
        )
    return pages


def test_a_page_is_full_when_rows_were_left_out() -> None:
    """60 rows about hidden letters, newer than, between and at the very moment of the 60 rows
    about the administrator's own letter: every page is the one of a log without them."""
    o = office()
    own = letter(o.workspace, on=[o.persons["Anne"]])
    now = timezone.now()
    _add_rows(o, own.id, Outcome.EXCLUDED_CHOICE, EXTERNAL, minutes_ago=range(30, 90), now=now)
    client = _client(o.admin)
    before = _pages(client, o, send_log.DEFAULT_LIMIT), _pages(client, o, 7)
    assert [len(page) for page in before[0]] == [50, 10, 0]

    _add_rows(
        o,
        o.letters["hr_letter"].id,
        Outcome.EXCLUDED_CHOICE,
        EXTERNAL,
        minutes_ago=range(60),
        now=now,
    )

    after = _pages(client, o, send_log.DEFAULT_LIMIT), _pages(client, o, 7)
    assert after == before
