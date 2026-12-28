"""The send log tells nothing about a letter its reader may not see (0.10.3, taken from main).

An administrator can make a label "nooit naar AI" and a rule that gives it, and reads the
workspace's send log, but not every letter. A row "kept from the service" would tell which
hidden letters match. So `send_log.entries` leaves out every row that says nothing was sent
(`send_log.NOT_SENT`) when the letter is not in `visible_documents`. A request that did leave
is always shown.
"""

import uuid
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Final

import pytest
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
from tests.documents_support import make_document, trashed
from tests.rules_support import add_label, make_rule, text_word
from tests.test_pipeline_steps import FakeProvider, answer, run
from tests.visibility_support import Office, as_actor, letter, office, sees

pytestmark = pytest.mark.usefixtures("without_preset_rules")

Outcome = AIRequestLog.Outcome
EXTERNAL: Final = "api.mistral.ai"
LOCAL: Final = "local"
# Every kind of row that says nothing was sent, for both kinds of service.
KEPT_HOME: Final = [
    (outcome, host) for outcome in sorted(send_log.NOT_SENT) for host in (EXTERNAL, LOCAL)
]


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


def test_every_outcome_has_a_side() -> None:
    """A new outcome is a decision: it left (every administrator sees it), or nothing was sent
    (only who may see the letter). Add it here on its side."""
    left = {Outcome.SENT, Outcome.FAILED}
    not_sent = {
        Outcome.EXCLUDED_PRIVATE,
        Outcome.EXCLUDED_FLAG,
        Outcome.EXCLUDED_LABEL,
        Outcome.BLOCKED_BY_GUARD,
    }
    assert left | not_sent == set(Outcome)
    assert not_sent == send_log.NOT_SENT


@pytest.mark.parametrize("mode", ["auto", "propose"])
def test_a_rule_cannot_search_letters_the_admin_may_not_read(mode: str) -> None:
    """The leak itself: a rule "contains X" with a label "nooit naar AI", and a hidden letter
    that holds X. The letter stays home and the table says so; the administrator's log does not."""
    o = office()
    hidden = o.letters["hr_letter"]
    with as_actor(o.workspace, SYSTEM):
        # The office puts a preset label on every letter: that one keeps nothing home here.
        Label.objects.update(never_to_ai=False)
        label = Label.objects.create(workspace=o.workspace, name="Schuldhulp", never_to_ai=True)
        settings_service.configure(
            workspace_id=o.workspace.id,
            mode="external",
            supplier="mistral",
            base_url="",
            model="",
            api_key="nep-sleutel-voor-tests",
            consent=True,
        )
        Document.objects.filter(id=hidden.id).update(
            ocr_text="Bureau Schuldhulp\nPostbus 12\nBeste lezer, hierbij uw overzicht.",
            status=Document.Status.PROCESSING,
        )
    make_rule(o.workspace, text_word("Schuldhulp"), actions=[add_label(label)], mode=mode)
    assert not sees(o.admin, hidden)
    provider = FakeProvider(answer())

    run(o.workspace, hidden, provider)

    assert provider.requests == []
    with as_actor(o.workspace, SYSTEM):
        stored = list(AIRequestLog.objects.values_list("document_id", "outcome"))
    assert stored == [(hidden.id, "excluded_label")]
    assert _shown(_client(o.admin), o) == []


@pytest.mark.parametrize(("name", "reader"), [("hr_letter", "hr"), ("private_femke", "finance")])
@pytest.mark.parametrize(("outcome", "host"), KEPT_HOME)
def test_a_letter_kept_home_is_told_only_to_who_may_read_it(
    outcome: AIRequestLog.Outcome, host: str, name: str, reader: str
) -> None:
    o = office()
    own = letter(o.workspace, on=[o.persons["Anne"]])
    hidden = o.letters[name]
    _add_rows(o, own.id, outcome, host, minutes_ago=[1])
    _add_rows(o, hidden.id, outcome, host, minutes_ago=[2])
    # Another administrator, who may read the other letter.
    other = o.users[reader]
    Membership.objects.filter(workspace=o.workspace, user=other).update(role=Membership.Role.ADMIN)

    assert _shown(_client(o.admin), o) == [(str(own.id), outcome, host)]
    assert _shown(_client(other), o) == [(str(hidden.id), outcome, host)]


@pytest.mark.parametrize("name", ["hr_letter", "private_femke"])
def test_a_request_that_left_is_told_to_every_administrator(name: str) -> None:
    """What left is what the log is for, also about a letter the reader may not see."""
    o = office()
    hidden = o.letters[name]
    assert not sees(o.admin, hidden)
    rows = [(outcome, host) for outcome in ("sent", "failed") for host in (EXTERNAL, LOCAL)]
    for minutes_ago, (outcome, host) in enumerate(rows):
        _add_rows(o, hidden.id, Outcome(outcome), host, minutes_ago=[minutes_ago])

    assert _shown(_client(o.admin), o) == [
        (str(hidden.id), outcome, host) for outcome, host in rows
    ]


@pytest.mark.parametrize(("outcome", "host"), KEPT_HOME)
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
    could read the letter: the rows that say it was kept go from the answer, not from the
    table."""
    o = office()
    o.state(e=True, d=True, a=False)
    document = make_document(o.workspace)
    for minutes_ago, (outcome, host) in enumerate(KEPT_HOME):
        _add_rows(o, document.id, outcome, host, minutes_ago=[minutes_ago])
    _add_rows(o, document.id, Outcome.SENT, EXTERNAL, minutes_ago=[30])
    client = _client(o.admin)
    assert len(_shown(client, o)) == len(KEPT_HOME) + 1

    trashed(document, by=o.admin, days_ago=31, purge_started=True)
    assert purge.purge_marked(o.workspace.id) == purge.PurgeResult(purged=1, refused=0)

    assert _shown(client, o) == [(str(document.id), "sent", EXTERNAL)]
    with as_actor(o.workspace, SYSTEM):
        assert AIRequestLog.objects.count() == len(KEPT_HOME) + 1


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
    _add_rows(o, own.id, Outcome.EXCLUDED_LABEL, EXTERNAL, minutes_ago=range(30, 90), now=now)
    client = _client(o.admin)
    before = _pages(client, o, send_log.DEFAULT_LIMIT), _pages(client, o, 7)
    assert [len(page) for page in before[0]] == [50, 10, 0]

    _add_rows(
        o,
        o.letters["hr_letter"].id,
        Outcome.EXCLUDED_LABEL,
        EXTERNAL,
        minutes_ago=range(60),
        now=now,
    )

    after = _pages(client, o, send_log.DEFAULT_LIMIT), _pages(client, o, 7)
    assert after == before
