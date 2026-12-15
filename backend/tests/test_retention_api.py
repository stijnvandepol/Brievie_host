"""The retention defaults through the API (design A, Task 8): the workspace's years and a
label's years (admins only, audited, 422 outside 1 to 30), the source of a date, the archive
filter "Bewaartermijn voorbij", and "Ook toepassen op bestaande brieven"."""

from datetime import date, timedelta
from typing import TYPE_CHECKING

import pytest
from django.test import Client
from django.utils import timezone
from procrastinate.contrib.django.models import ProcrastinateJob

from apps.documents import retention_backfill
from apps.documents.models import Document
from apps.labels.models import Label
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.archive_support import own_document
from tests.helpers import post_json
from tests.letter_status_support import T, letter_with_tasks
from tests.members_support import admin_of, as_user, bearer, join, paired, workspace_rows
from tests.my_tasks_support import household
from tests.visibility_support import private_letter

if TYPE_CHECKING:
    from tests.helpers import Response

JSON = "application/json"
LETTER_DAY = date(2026, 3, 1)

pytestmark = pytest.mark.usefixtures("without_preset_rules")


def settings_url(ws: Workspace) -> str:
    return f"/api/v1/workspaces/{ws.id}/settings"


def put_settings(client: Client, ws: Workspace, body: dict[str, object]) -> "Response":
    return client.put(settings_url(ws), body, content_type=JSON)


def label_url(ws: Workspace, label: Label | None = None) -> str:
    base = f"/api/v1/workspaces/{ws.id}/labels"
    return base if label is None else f"{base}/{label.id}"


def _letter(ws: Workspace, **fields: object) -> Document:
    """A confirmed invoice of 1 March 2026 with a task, written as the system."""
    document, _tasks = letter_with_tasks(ws, [T()])
    values: dict[str, object] = {
        "document_type": "invoice",
        "letter_date": LETTER_DAY,
        "confirmed_at": timezone.now(),
        **fields,
    }
    with workspace_context(ws.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(**values)
        return Document.objects.get(id=document.id)


def _fresh(document: Document) -> Document:
    with workspace_context(document.workspace_id, actor=SYSTEM):
        return Document.objects.get(id=document.id)


# --- the workspace's years -------------------------------------------------------------------


def test_the_settings_show_the_years_and_an_admin_changes_them(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    client = as_user(admin)
    assert client.get(settings_url(ws_a)).json()["retention_years"] == 5

    r = put_settings(client, ws_a, {"retention_years": 7})

    assert r.status_code == 200
    assert r.json()["retention_years"] == 7
    assert Workspace.objects.get(id=ws_a.id).retention_years == 7
    (row,) = workspace_rows(ws_a, "retention_default_changed")
    assert (row.actor_id, row.values) == (admin.id, {"years": 7})
    # No second row for the same value, and not the generic setting row either.
    put_settings(client, ws_a, {"retention_years": 7})
    assert len(workspace_rows(ws_a, "retention_default_changed")) == 1
    assert workspace_rows(ws_a, "workspace_setting_changed") == []


def test_the_default_is_switched_off_with_clear_and_audited_as_zero(ws_a: Workspace) -> None:
    client = as_user(admin_of(ws_a))

    r = put_settings(client, ws_a, {"clear_retention_years": True})

    assert r.status_code == 200
    assert r.json()["retention_years"] is None
    assert Workspace.objects.get(id=ws_a.id).retention_years is None
    (row,) = workspace_rows(ws_a, "retention_default_changed")
    assert row.values == {"years": 0}
    # An omitted field leaves it off.
    assert put_settings(client, ws_a, {}).json()["retention_years"] is None


@pytest.mark.parametrize(
    "body", [{"retention_years": 0}, {"retention_years": 31}, {"retention_years": -2}]
)
def test_years_outside_one_to_thirty_are_refused_with_their_own_code(
    ws_a: Workspace, body: dict[str, object]
) -> None:
    r = put_settings(as_user(admin_of(ws_a)), ws_a, body)

    assert r.status_code == 422
    assert r.json() == {
        "code": "retention_years_invalid",
        "message": "Kies een bewaartermijn van 1 tot 30 jaar.",
    }
    assert Workspace.objects.get(id=ws_a.id).retention_years == 5
    assert workspace_rows(ws_a, "retention_default_changed") == []


def test_years_and_clear_together_are_refused(ws_a: Workspace) -> None:
    r = put_settings(
        as_user(admin_of(ws_a)), ws_a, {"retention_years": 7, "clear_retention_years": True}
    )

    assert r.status_code == 422
    assert r.json()["code"] == "retention_years_invalid"


def test_only_an_admin_changes_the_years_and_a_device_cannot(ws_a: Workspace) -> None:
    for role in (Membership.Role.MEMBER, Membership.Role.VIEWER):
        r = put_settings(as_user(join(ws_a, role)), ws_a, {"retention_years": 9})
        assert r.status_code == 403
    admin = admin_of(ws_a)
    _, token = paired(admin)
    r = Client().put(
        settings_url(ws_a), {"retention_years": 9}, content_type=JSON, headers=bearer(token)
    )
    assert r.status_code == 401
    assert Workspace.objects.get(id=ws_a.id).retention_years == 5


# --- a label's years -------------------------------------------------------------------------


def _label(ws: Workspace, name: str = "Erfgoed", years: int | None = None) -> Label:
    with workspace_context(ws.id, actor=SYSTEM):
        return Label.objects.create(workspace=ws, name=name, retention_years=years)


def test_an_admin_sets_and_clears_a_labels_years_and_it_is_audited(ws_a: Workspace) -> None:
    label = _label(ws_a)
    client = as_user(admin_of(ws_a))

    r = client.put(
        label_url(ws_a, label), {"name": "Erfgoed", "retention_years": 10}, content_type=JSON
    )

    assert r.status_code == 200
    assert r.json()["retention_years"] == 10
    (row,) = workspace_rows(ws_a, "label_retention_changed")
    # The label by id, never by name.
    assert (row.target_id, row.target_name, row.values) == (label.id, "", {"years": 10})
    # Leaving the field out keeps it; the same value writes nothing.
    r = client.put(label_url(ws_a, label), {"name": "Erfgoed"}, content_type=JSON)
    assert r.json()["retention_years"] == 10
    client.put(
        label_url(ws_a, label), {"name": "Erfgoed", "retention_years": 10}, content_type=JSON
    )
    assert len(workspace_rows(ws_a, "label_retention_changed")) == 1

    r = client.put(
        label_url(ws_a, label),
        {"name": "Erfgoed", "clear_retention_years": True},
        content_type=JSON,
    )
    assert r.json()["retention_years"] is None
    assert [row.values for row in workspace_rows(ws_a, "label_retention_changed")] == [
        {"years": 10},
        {"years": 0},
    ]


def test_a_device_cannot_set_or_clear_a_labels_years(ws_a: Workspace) -> None:
    """Security review of 0.9.0, K5: as the workspace's default, a label's years are the
    web's; the rest of a label stays open to the app."""
    label = _label(ws_a, years=10)
    _, token = paired(admin_of(ws_a))
    device = Client(headers=bearer(token))
    for body in (
        {"name": "Erfgoed", "retention_years": 1},
        {"name": "Erfgoed", "clear_retention_years": True},
    ):
        r = device.put(label_url(ws_a, label), body, content_type=JSON)
        assert (r.status_code, r.json()["code"]) == (401, "web_session_required"), body
    made = device.post(label_url(ws_a), {"name": "Kort", "retention_years": 1}, content_type=JSON)
    assert (made.status_code, made.json()["code"]) == (401, "web_session_required")
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert Label.objects.get(id=label.id).retention_years == 10
        assert not Label.objects.filter(workspace=ws_a, name="Kort").exists()
    assert workspace_rows(ws_a, "label_retention_changed") == []
    renamed = device.put(label_url(ws_a, label), {"name": "Huis"}, content_type=JSON)
    assert renamed.status_code == 200
    assert renamed.json()["retention_years"] == 10


def test_a_member_cannot_give_a_label_years(ws_a: Workspace) -> None:
    label = _label(ws_a)

    r = as_user(join(ws_a, Membership.Role.MEMBER)).put(
        label_url(ws_a, label), {"name": "Erfgoed", "retention_years": 10}, content_type=JSON
    )

    assert r.status_code == 403
    assert r.json()["code"] == "forbidden"
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert Label.objects.get(id=label.id).retention_years is None
    # Renaming without years stays a member's.
    r = as_user(join(ws_a, Membership.Role.MEMBER)).put(
        label_url(ws_a, label), {"name": "Huis"}, content_type=JSON
    )
    assert r.status_code == 200


@pytest.mark.parametrize("years", [0, 31])
def test_label_years_outside_one_to_thirty_are_refused(ws_a: Workspace, years: int) -> None:
    label = _label(ws_a)

    r = as_user(admin_of(ws_a)).put(
        label_url(ws_a, label), {"name": "Erfgoed", "retention_years": years}, content_type=JSON
    )

    assert r.status_code == 422
    assert r.json()["code"] == "retention_years_invalid"


def test_a_label_is_made_with_years_by_an_admin_only(ws_a: Workspace) -> None:
    r = as_user(admin_of(ws_a)).post(
        label_url(ws_a), {"name": "Pensioen", "retention_years": 20}, content_type=JSON
    )
    assert r.status_code == 201
    assert r.json()["retention_years"] == 20
    (row,) = workspace_rows(ws_a, "label_retention_changed")
    assert row.values == {"years": 20}

    r = as_user(join(ws_a, Membership.Role.MEMBER)).post(
        label_url(ws_a), {"name": "Sport", "retention_years": 20}, content_type=JSON
    )
    assert r.status_code == 403
    r = as_user(join(ws_a, Membership.Role.MEMBER)).post(
        label_url(ws_a), {"name": "Sport"}, content_type=JSON
    )
    assert r.status_code == 201
    assert r.json()["retention_years"] is None


def test_the_start_set_has_a_label_with_ten_years_for_a_new_workspace(
    ws_a: Workspace, ws_b: Workspace
) -> None:
    with workspace_context(ws_a.id, actor=SYSTEM):
        home = Label.objects.get(workspace=ws_a, system_key="woning")
    with workspace_context(ws_b.id, actor=SYSTEM):
        office = Label.objects.get(workspace=ws_b, system_key="onroerend_goed")
    assert (home.name, home.retention_years) == ("Woning", 10)
    assert (office.name, office.retention_years) == ("Onroerend goed", 10)
    # The other start labels have no term of their own.
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert (
            not Label.objects.filter(workspace=ws_a, retention_years__isnull=False)
            .exclude(system_key="woning")
            .exists()
        )


# --- the source of a date --------------------------------------------------------------------


def test_a_hand_edit_makes_the_date_manual_and_so_does_clearing_it(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    document = _letter(ws_a, retain_until=date(2031, 12, 31), retain_until_source="default")
    client = as_user(admin)
    url = f"/api/v1/workspaces/{ws_a.id}/documents/{document.id}/details"

    assert client.patch(url, {"retain_until": "2034-01-01"}, content_type=JSON).status_code == 200
    changed = _fresh(document)
    assert (changed.retain_until, changed.retain_until_source) == (date(2034, 1, 1), "manual")
    got = client.get(f"/api/v1/workspaces/{ws_a.id}/documents/{document.id}")
    assert got.json()["retain_until_source"] == "manual"

    assert client.patch(url, {"clear_retain_until": True}, content_type=JSON).status_code == 200
    cleared = _fresh(document)
    assert (cleared.retain_until, cleared.retain_until_source) == (None, "manual")


# --- the archive filter ----------------------------------------------------------------------


def test_the_archive_filters_on_a_retention_term_that_is_over(ws_a: Workspace) -> None:
    admin = admin_of(ws_a)
    today = timezone.localdate()
    over = _letter(ws_a, retain_until=today - timedelta(days=1))
    kept = _letter(ws_a, retain_until=today + timedelta(days=1))
    none = _letter(ws_a)
    on_the_day = _letter(ws_a, retain_until=today)
    client = as_user(admin)
    url = f"/workspaces/{ws_a.id}/documents/archive"

    everything = {row["id"] for row in post_json(client, url, {}).json()}
    only = {row["id"] for row in post_json(client, url, {"retention_over": True}).json()}

    assert everything >= {str(d.id) for d in (over, kept, none, on_the_day)}
    assert only == {str(over.id)}


# --- "Ook toepassen op bestaande brieven" -----------------------------------------------------


def test_the_run_gives_old_letters_their_date_and_never_shortens(ws_a: Workspace) -> None:
    h_admin = admin_of(ws_a)
    woning = _label(ws_a, "Erfgoed", 10)
    plain = _letter(ws_a)
    longer = _letter(ws_a, retain_until=date(2050, 1, 1), retain_until_source="manual")
    labelled = _letter(ws_a)
    information = _letter(ws_a, document_type="information")
    trashed = _letter(ws_a, trashed_at=timezone.now())
    unconfirmed = _letter(ws_a, status="needs_review")
    own = own_document(ws_a, scanned_by=h_admin)
    with workspace_context(ws_a.id, actor=SYSTEM):
        from apps.documents.models import DocumentLabel

        DocumentLabel.objects.create(workspace=ws_a, document=labelled, label=woning)

    changed = retention_backfill.run(ws_a.id)

    assert changed == 2
    assert (_fresh(plain).retain_until, _fresh(plain).retain_until_source) == (
        date(2031, 12, 31),
        "default",
    )
    assert (_fresh(labelled).retain_until, _fresh(labelled).retain_until_source) == (
        date(2036, 12, 31),
        "label",
    )
    assert _fresh(longer).retain_until == date(2050, 1, 1)
    for untouched in (information, trashed, unconfirmed, own):
        assert _fresh(untouched).retain_until is None
    (row,) = workspace_rows(ws_a, "retention_backfill_run")
    assert (row.actor_kind, row.actor_id, row.values) == ("system", None, {"count": 2})
    # Run again: nothing left to lengthen, one more row with the count 0.
    assert retention_backfill.run(ws_a.id) == 0
    assert [r.values for r in workspace_rows(ws_a, "retention_backfill_run")] == [
        {"count": 2},
        {"count": 0},
    ]


def _confirmed_now(document: Document) -> Document:
    with workspace_context(document.workspace_id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(
            document_type="invoice", letter_date=LETTER_DAY, confirmed_at=timezone.now()
        )
        return Document.objects.get(id=document.id)


def test_the_run_reaches_a_private_letter_the_admin_cannot_read() -> None:
    h = household()
    private = _confirmed_now(private_letter(h.workspace, scanned_by=h.piet))

    assert retention_backfill.run(h.workspace.id) == 1
    assert _fresh(private).retain_until == date(2031, 12, 31)


def test_the_run_with_no_years_anywhere_changes_nothing(ws_a: Workspace) -> None:
    Workspace.objects.filter(id=ws_a.id).update(retention_years=None)
    document = _letter(ws_a)

    assert retention_backfill.run(ws_a.id) == 0
    assert _fresh(document).retain_until is None


def _backfill_url(ws: Workspace) -> str:
    return f"/api/v1/workspaces/{ws.id}/retention/backfill"


def _jobs(ws: Workspace) -> int:
    return ProcrastinateJob.objects.filter(
        task_name="apply_retention_defaults", args__workspace_id=str(ws.id)
    ).count()


def test_the_button_counts_and_queues_one_job(ws_a: Workspace) -> None:
    for _ in range(3):
        _letter(ws_a)
    _letter(ws_a, retain_until=date(2050, 1, 1))
    client = as_user(admin_of(ws_a))

    assert client.get(_backfill_url(ws_a)).json() == {"count": 3}
    assert _jobs(ws_a) == 0
    r = post_json(client, f"/workspaces/{ws_a.id}/retention/backfill")
    assert (r.status_code, r.json()) == (200, {"count": 3})
    assert _jobs(ws_a) == 1
    # Asking again while one waits queues nothing more.
    post_json(client, f"/workspaces/{ws_a.id}/retention/backfill")
    assert _jobs(ws_a) == 1
    # The request itself changed nothing: that is the job's work.
    assert client.get(_backfill_url(ws_a)).json() == {"count": 3}


def test_the_count_leaves_out_a_date_a_person_set_or_cleared(ws_a: Workspace) -> None:
    """Security review of 0.9.0, K11: the run never changes a date set by hand, so the
    count does not count it either."""
    _letter(ws_a)
    _letter(ws_a, retain_until=date(2027, 1, 1), retain_until_source="manual")
    _letter(ws_a, retain_until=None, retain_until_source="manual")
    client = as_user(admin_of(ws_a))

    assert client.get(_backfill_url(ws_a)).json() == {"count": 1}
    assert retention_backfill.run(ws_a.id) == 1


def test_the_count_is_what_the_admin_sees_not_the_hidden_letters() -> None:
    h = household()
    _letter(h.workspace)
    _confirmed_now(private_letter(h.workspace, scanned_by=h.piet))

    seen = as_user(h.anne).get(_backfill_url(h.workspace)).json()["count"]

    assert seen == 1


def test_only_an_admin_asks_and_a_device_cannot(ws_a: Workspace) -> None:
    for role in (Membership.Role.MEMBER, Membership.Role.VIEWER):
        client = as_user(join(ws_a, role))
        assert client.get(_backfill_url(ws_a)).status_code == 403
        assert post_json(client, f"/workspaces/{ws_a.id}/retention/backfill").status_code == 403
    _, token = paired(admin_of(ws_a))
    assert Client().get(_backfill_url(ws_a), headers=bearer(token)).status_code == 401
    assert _jobs(ws_a) == 0
