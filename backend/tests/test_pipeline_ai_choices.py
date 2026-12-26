"""What the AI does with a letter, chosen per workspace (AI and privacy, part A): the stored
tasks, what they make of the real request and of its preview, when switching one on needs
agreement, and `getAiChoices` / `updateAiChoices`."""

import json
import uuid
from typing import TYPE_CHECKING, Final

import pytest
from django.db import connection
from django.test import Client
from django.utils import timezone

from apps.audit.models import WorkspaceAuditEvent
from apps.documents.models import Document
from apps.people.models import Person
from apps.pipeline import settings_service
from apps.pipeline.choices import AI_TASKS
from apps.pipeline.models import PRIVACY_CATEGORIES, AIConsentEvent, AISettings
from apps.pipeline.preview import letter_preview
from apps.pipeline.schema import json_schema
from apps.pipeline.settings_service import (
    EXTERNAL_NOTICE_VERSION,
    Actor,
    ConsentRequiredError,
    Privacy,
    applied,
    deviations,
    send_state,
)
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.ai_privacy_support import (
    agree_to_choices,
    choose_privacy,
    everything_stored,
    external_with_consent,
    own_network,
)
from tests.documents_support import admin_of, bearer_for
from tests.factories import UserFactory
from tests.helpers import post_json
from tests.test_pipeline_privacy_presets import LETTER
from tests.test_pipeline_steps import TODAY, FakeProvider, answer, make_document, run

if TYPE_CHECKING:
    from apps.accounts.models import User
    from tests.helpers import Response

pytestmark = pytest.mark.usefixtures("without_preset_rules")

ALL: Final = frozenset(AI_TASKS)
# What each task asks for in the answer.
FIELDS: Final[dict[str, set[str]]] = {
    "summary": {"samenvatting_b1"},
    "actions": {"acties"},
    "payment": {"factuur"},
    "persons": {"op_naam_van", "nieuwe_personen"},
}
SWITCHES: Final = (*AI_TASKS, "labels")


def _url(workspace: Workspace) -> str:
    return f"/api/v1/workspaces/{workspace.id}/ai/choices"


def _client(user: "User") -> Client:
    client = Client()
    client.force_login(user)
    return client


def _put(client: Client, workspace: Workspace, body: dict[str, object]) -> "Response":
    return client.put(_url(workspace), body, content_type="application/json")


def _preview(client: Client, workspace: Workspace, body: dict[str, object]) -> "Response":
    return post_json(client, f"/workspaces/{workspace.id}/ai/privacy/preview", body)


def _switch(workspace: Workspace, name: str, on: bool) -> None:
    """By the command line, agreed to."""
    with workspace_context(workspace.id, actor=SYSTEM):
        settings_service.configure_tasks(
            workspace_id=workspace.id, changes={name: on}, acknowledged=True, actor=Actor()
        )


def _settings(workspace: Workspace) -> AISettings:
    with workspace_context(workspace.id, actor=SYSTEM):
        return AISettings.objects.get()


def _audit(workspace: Workspace) -> list[dict[str, object]]:
    """The rows about the choices, not the one that AI went on."""
    with workspace_context(workspace.id, actor=SYSTEM):
        rows = list(WorkspaceAuditEvent.objects.order_by("created_at", "id"))
    return [
        dict(row.values)
        for row in rows
        if row.code == "ai_privacy_changed"
        or str(row.values.get("setting", "")).startswith("ai_task_")
    ]


def _agreements(workspace: Workspace) -> list[AIConsentEvent]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(AIConsentEvent.objects.filter(event="notice_agreed").order_by("created_at"))


def _service(workspace: Workspace, mode: str, *answers: str) -> FakeProvider:
    """AI on, and the service that records what it is asked."""
    provider = FakeProvider(*answers)
    if mode == "local":
        own_network(workspace)
        provider.name = "local"
    else:
        external_with_consent(workspace)
    return provider


def _letter(workspace: Workspace) -> Document:
    """A letter to a person the workspace knows."""
    with workspace_context(workspace.id, actor=SYSTEM):
        Person.objects.get_or_create(workspace=workspace, display_name="Sanne Verbeek")
    return make_document(workspace, text=LETTER, scanned_by_id=admin_of(workspace).id)


def _answer_without(*tasks: str) -> str:
    data = json.loads(answer())
    for task in tasks:
        for name in FIELDS[task]:
            data.pop(name, None)
    return json.dumps(data)


def _asked(provider: FakeProvider, number: int = 0) -> set[str]:
    properties = json_schema(provider.requests[number])["properties"]
    assert isinstance(properties, dict)
    return set(properties)


# --- what is stored -----------------------------------------------------------------------


def test_every_existing_workspace_keeps_every_task(ws_a: Workspace, ws_b: Workspace) -> None:
    external_with_consent(ws_a)
    # A row that names no new column gets the database's defaults, as the migration gave them
    # to the rows that existed.
    with workspace_context(ws_b.id, actor=SYSTEM), connection.cursor() as cursor:
        cursor.execute(
            "INSERT INTO pipeline_aisettings (id, created_at, updated_at, workspace_id, mode, "
            "api, base_url, model, consented_base_url, auto_organise, auto_confirm, "
            "autopilot_notice_version, external_notice_version, privacy_preset, "
            "privacy_categories, privacy_label_names) VALUES (%s, %s, %s, %s, 'off', 'openai', "
            "'', '', '', false, false, 0, 0, 'masked', '[\"names\"]'::jsonb, true)",
            [uuid.uuid4(), timezone.now(), timezone.now(), ws_b.id],
        )
        cursor.execute(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_name = 'pipeline_airequestlog' AND column_name = 'shared'"
        )
        assert cursor.fetchone() == ("'[]'::jsonb",)

    for workspace in (ws_a, ws_b):
        row = _settings(workspace)
        assert (row.tasks, row.paused) == (list(AI_TASKS), False)


@pytest.mark.parametrize("mode", ["external", "local"])
@pytest.mark.parametrize("stored", ["kapot", [1], ["unknown"], ["summary", 1], None, {}])
def test_a_broken_task_list_asks_nothing_extra(mode: str, stored: object) -> None:
    assert applied(AISettings(mode=mode, tasks=stored)).tasks == frozenset()


def test_an_unknown_task_beside_a_known_one_is_skipped() -> None:
    row = AISettings(mode="external", tasks=["summary", "unknown"])

    assert applied(row).tasks == {"summary"}


# --- the real request ---------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["external", "local"])
@pytest.mark.parametrize("task", AI_TASKS)
def test_a_task_switched_off_changes_the_real_request(
    ws_a: Workspace, mode: str, task: str
) -> None:
    # The answer leaves out what was not asked: it is usable only when it is read by the
    # tasks of the request, so a second try would show here.
    provider = _service(ws_a, mode, _answer_without(task))
    _switch(ws_a, task, False)
    document = _letter(ws_a)

    run(ws_a, document, provider)

    [request] = provider.requests
    assert request.tasks == ALL - {task}
    asked = _asked(provider)
    assert not FIELDS[task] & asked
    for other in ALL - {task}:
        assert FIELDS[other] <= asked, other
    assert (request.persons == ()) is (task == "persons")
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert Document.objects.get(id=document.id).status == "needs_review"


@pytest.mark.parametrize("mode", ["external", "local"])
def test_labels_off_holds_on_the_own_network_too(ws_a: Workspace, mode: str) -> None:
    provider = _service(ws_a, mode, answer())
    run(ws_a, _letter(ws_a), provider)
    _switch(ws_a, "labels", False)

    run(ws_a, _letter(ws_a), provider)

    first, second = provider.requests
    assert first.labels
    assert second.labels == ()
    assert "labels" not in _asked(provider, 1)


@pytest.mark.parametrize("task", ["persons", "summary"])
def test_a_task_changed_between_two_tries_counts_for_the_second(ws_a: Workspace, task: str) -> None:
    provider = _service(ws_a, "external", "geen json", _answer_without(task))

    def switched_off_during_the_first_try() -> None:
        provider.during_call = lambda: None
        _switch(ws_a, task, False)

    provider.during_call = switched_off_during_the_first_try

    run(ws_a, _letter(ws_a), provider)

    first, second = provider.requests
    assert (first.tasks, second.tasks) == (ALL, ALL - {task})
    assert first.persons
    assert (second.persons == ()) is (task == "persons")


@pytest.mark.parametrize("mode", ["external", "local"])
@pytest.mark.parametrize("switch", SWITCHES)
def test_the_preview_is_what_leaves_for_every_task(ws_a: Workspace, mode: str, switch: str) -> None:
    provider = _service(ws_a, mode, _answer_without(*({switch} & ALL)))
    _switch(ws_a, switch, False)
    document = _letter(ws_a)
    membership = Membership.objects.get(workspace=ws_a, role=Membership.Role.ADMIN)
    with workspace_context(ws_a.id, actor=membership.user_id):
        shown = letter_preview(membership, document.id, today=TODAY)

    run(ws_a, document, provider)

    [request] = provider.requests
    assert shown.sends
    assert shown.outgoing is not None
    # The whole request: text, lists, language and tasks.
    assert shown.outgoing.request == request


@pytest.mark.parametrize(
    ("preset", "readable"), [("full", True), ("masked", False), ("strict", False)]
)
def test_persons_as_codes_are_not_called_readable(
    ws_a: Workspace, preset: str, readable: bool
) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, preset)
    with workspace_context(ws_a.id, actor=SYSTEM):
        sending = send_state(ws_a.id, FakeProvider(answer()))

    assert sending is not None
    assert ("persons" in sending.shared) is readable


def test_what_goes_readable_follows_the_choices() -> None:
    row = AISettings(
        mode="external",
        external_notice_version=EXTERNAL_NOTICE_VERSION,
        privacy_categories=["names", "addresses", "contact"],
    )

    assert applied(row).shared == ("label_names", "numbers", "sender")
    # Nothing leaves the own network, and there every person goes to the AI.
    local = applied(AISettings(mode="local", privacy_preset="strict"))
    assert (local.preset, local.shared) == ("full", ())
    assert local.policy.label_names
    assert not local.policy.named_persons_only


# --- agreement ----------------------------------------------------------------------------


@pytest.mark.parametrize("name", SWITCHES)
def test_switching_off_never_asks(ws_a: Workspace, name: str) -> None:
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))

    response = _put(client, ws_a, {name: False})

    assert response.status_code == 200, response.json()
    assert {switch: response.json()[switch] for switch in SWITCHES} == {
        switch: switch != name for switch in SWITCHES
    }
    row: dict[str, object] = (
        {"category": "label_names", "on": False}
        if name == "labels"
        else {"setting": f"ai_task_{name}", "value": False}
    )
    assert _audit(ws_a) == [row]
    # The same again changes nothing and writes no row.
    assert _put(client, ws_a, {name: False}).status_code == 200
    assert _audit(ws_a) == [row]
    assert _agreements(ws_a) == []


@pytest.mark.parametrize("preset", ["masked", "strict", "full"])
@pytest.mark.parametrize(("name", "code"), [("persons", "persons"), ("labels", "label_names")])
def test_persons_or_labels_on_asks(ws_a: Workspace, preset: str, name: str, code: str) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, preset)
    _switch(ws_a, name, False)
    rows, agreements = len(_audit(ws_a)), len(_agreements(ws_a))
    admin = admin_of(ws_a)
    client = _client(admin)

    refused = _put(client, ws_a, {name: True})

    assert (refused.status_code, refused.json()["code"]) == (409, "ai_privacy_ack_required")
    assert client.get(_url(ws_a)).json()[name] is False
    assert len(_audit(ws_a)) == rows

    agreed = agree_to_choices(client, ws_a, {name: True})

    assert agreed.status_code == 200, agreed.json()
    assert agreed.json()[name] is True
    events = _agreements(ws_a)
    assert len(events) == agreements + 1
    event = events[-1]
    assert (event.preset, event.notice_version, event.actor_id) == (
        preset,
        EXTERNAL_NOTICE_VERSION,
        admin.id,
    )
    assert code in event.shared
    new = _audit(ws_a)[rows:]
    assert len(new) == 2
    assert {"preset": preset, "notice_version": EXTERNAL_NOTICE_VERSION} in new


@pytest.mark.parametrize("mode", ["local", "off"])
def test_the_own_network_never_asks(ws_a: Workspace, mode: str) -> None:
    if mode == "local":
        own_network(ws_a)
    client = _client(admin_of(ws_a))
    both_off: dict[str, object] = {"persons": False, "labels": False}
    assert _put(client, ws_a, both_off).status_code == 200

    response = _put(client, ws_a, {"persons": True, "labels": True})

    assert response.status_code == 200, response.json()
    assert (response.json()["persons"], response.json()["labels"]) == (True, True)
    assert _agreements(ws_a) == []
    # A service on the internet asks for consent to everything that is on.
    with workspace_context(ws_a.id, actor=SYSTEM), pytest.raises(ConsentRequiredError):
        settings_service.configure(
            workspace_id=ws_a.id, mode="external", base_url="", model="", api_key="nep-sleutel"
        )
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        granted = AIConsentEvent.objects.get(event="granted")
    assert {"persons", "label_names"} <= set(granted.shared)


@pytest.mark.parametrize("name", ["summary", "actions", "payment"])
def test_summary_actions_and_payment_on_never_ask(ws_a: Workspace, name: str) -> None:
    external_with_consent(ws_a)
    _switch(ws_a, name, False)

    response = _put(_client(admin_of(ws_a)), ws_a, {name: True})

    assert response.status_code == 200, response.json()
    assert response.json()[name] is True
    assert _agreements(ws_a) == []


@pytest.mark.parametrize("version", [1, 2, 3])
def test_an_agreement_of_0_10_1_stays_enough(ws_a: Workspace, version: int) -> None:
    """The upgrade: `persons` is a new code of what goes along, not something new that goes."""
    provider = _service(ws_a, "external", answer())
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=version)
        AIConsentEvent.objects.update(notice_version=version, shared=["label_names", "sender"])
    client = _client(admin_of(ws_a))
    privacy_url = f"/api/v1/workspaces/{ws_a.id}/ai/privacy"

    assert client.get(privacy_url).json()["notice_outdated"] is False
    assert client.get(_url(ws_a)).json()["differs"] == []
    # What is on already asks nothing, and neither does the first change that sends less.
    same = {"preset": "masked"}
    assert client.put(privacy_url, same, content_type="application/json").status_code == 200
    assert _put(client, ws_a, dict.fromkeys(SWITCHES, True)).status_code == 200
    assert (_audit(ws_a), _agreements(ws_a)) == ([], [])
    assert _settings(ws_a).external_notice_version == version

    run(ws_a, _letter(ws_a), provider)

    [request] = provider.requests
    assert request.tasks == ALL
    assert [person.name for person in request.persons] == ["[PERSOON_1]"]
    assert request.labels
    strict = {"preset": "strict"}
    assert client.put(privacy_url, strict, content_type="application/json").status_code == 200


def test_an_agreement_covers_everything_that_waits(ws_a: Workspace) -> None:
    """`full` agreed to under notice 1 runs as `masked`. Whoever then agrees to the persons
    agrees to the current notice for the whole stored choice, and is told so first."""
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=1)
    client = _client(admin_of(ws_a))
    # What waits for a newer notice does not make another switch ask.
    assert _put(client, ws_a, {"summary": False, "persons": False}).status_code == 200
    assert _settings(ws_a).external_notice_version == 1
    assert _put(client, ws_a, {"persons": True}).status_code == 409

    asked = _preview(client, ws_a, {"persons": True}).json()

    assert asked["needs_consent"] is True
    assert asked["notice"].startswith("Je kiest Volledig voor werkruimte")
    assert "Nu gekozen: Volledig. De namen van labels gaan mee." in asked["notice"]
    assert "De lijst van personen gaat mee, met hun namen." in asked["notice"]
    assert agree_to_choices(client, ws_a, {"persons": True}).status_code == 200
    with workspace_context(ws_a.id, actor=SYSTEM):
        found = settings_service.privacy(ws_a.id)
    assert (found.in_force, found.notice_outdated) == ("full", False)
    assert _settings(ws_a).external_notice_version == EXTERNAL_NOTICE_VERSION
    event = _agreements(ws_a)[-1]
    assert (event.preset, event.notice_version) == ("full", EXTERNAL_NOTICE_VERSION)
    assert event.shared == sorted([*PRIVACY_CATEGORIES, "label_names", "persons", "sender"])
    # The same question never returns.
    assert _put(client, ws_a, {"persons": True}).status_code == 200
    assert _preview(client, ws_a, {"persons": True}).json()["needs_consent"] is False


def test_a_preview_of_a_switch_that_asks_nothing(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))

    body = _preview(client, ws_a, {"persons": False, "label_names": False}).json()

    assert body == {
        "needs_consent": False,
        "notice": "",
        "address": "https://api.mistral.ai/v1",
        "fingerprint": "",
    }
    assert _settings(ws_a).tasks == list(AI_TASKS)


@pytest.mark.parametrize("acknowledged", [False, True])
def test_persons_on_without_consent_sends_nothing(ws_a: Workspace, acknowledged: bool) -> None:
    """An external service nobody agreed to: the switch still asks, and a yes to it is no
    consent for the service."""
    provider = _service(ws_a, "external", answer())
    _switch(ws_a, "persons", False)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(consented_base_url="")

    client = _client(admin_of(ws_a))
    save = agree_to_choices if acknowledged else _put

    response = save(client, ws_a, {"persons": True})

    assert response.status_code == (200 if acknowledged else 409)
    assert ("persons" in _settings(ws_a).tasks) is acknowledged
    assert _agreements(ws_a) == []
    run(ws_a, _letter(ws_a), provider)
    assert provider.requests == []


def test_an_agreement_to_something_else_stores_nothing(ws_a: Workspace) -> None:
    """A choice changed after the notice was read, or more is saved than was asked about."""
    external_with_consent(ws_a)
    _switch(ws_a, "persons", False)
    client = _client(admin_of(ws_a))
    body: dict[str, object] = {"persons": True, "acknowledged": True}
    asked = _preview(client, ws_a, {"persons": True}).json()
    assert asked["address"] == _settings(ws_a).base_url
    body["consent_fingerprint"] = asked["fingerprint"]

    refused = _put(client, ws_a, {**body, "payment": False})

    assert (refused.status_code, refused.json()["code"]) == (409, "ai_consent_required")
    choose_privacy(ws_a, "strict")
    assert _put(client, ws_a, body).status_code == 409
    assert "persons" not in _settings(ws_a).tasks
    assert _agreements(ws_a) == []
    choose_privacy(ws_a, "masked")
    assert _put(client, ws_a, body).status_code == 200
    # A preview that names every switch of the save fits that save.
    _switch(ws_a, "persons", False)
    both: dict[str, object] = {"persons": True, "payment": False}
    code = _preview(client, ws_a, both).json()["fingerprint"]
    agreed = {**both, "acknowledged": True, "consent_fingerprint": code}
    assert _put(client, ws_a, agreed).status_code == 200


def test_a_yes_that_names_no_notice_stores_nothing(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    _switch(ws_a, "persons", False)
    client = _client(admin_of(ws_a))
    before = everything_stored(ws_a)

    refused = _put(client, ws_a, {"persons": True, "summary": False, "acknowledged": True})

    assert (refused.status_code, refused.json()["code"]) == (409, "ai_consent_required")
    assert "persons" not in _settings(ws_a).tasks
    assert "summary" in _settings(ws_a).tasks
    assert everything_stored(ws_a) == before
    # A switch that needs no yes is saved without one.
    assert _put(client, ws_a, {"summary": False, "acknowledged": True}).status_code == 200


def test_the_first_change_makes_the_row_and_a_no_op_writes_no_audit(ws_a: Workspace) -> None:
    client = _client(admin_of(ws_a))

    assert _put(client, ws_a, {"summary": True}).status_code == 200
    assert _audit(ws_a) == []
    assert _put(client, ws_a, {"summary": False}).status_code == 200
    assert _audit(ws_a) == [{"setting": "ai_task_summary", "value": False}]


def test_agreeing_under_an_older_notice_stores_the_current_version(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    _switch(ws_a, "persons", False)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=1)

    agree_to_choices(_client(admin_of(ws_a)), ws_a, {"persons": True})

    assert _settings(ws_a).external_notice_version == EXTERNAL_NOTICE_VERSION


# --- the API ------------------------------------------------------------------------------


def test_only_the_switches_sent_change(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    first_admin = admin_of(ws_a)
    other = UserFactory.create()
    Membership.objects.create(user=other, workspace=ws_a, role=Membership.Role.ADMIN)
    # The first admin's page was opened before the other one switched this off.
    first = _client(first_admin)
    assert _put(_client(other), ws_a, {"payment": False}).status_code == 200

    body = _put(first, ws_a, {"summary": False}).json()

    assert (body["summary"], body["payment"], body["actions"]) == (False, False, True)
    assert _settings(ws_a).tasks == ["actions", "persons"]


def test_a_member_reads_the_choices_and_changes_nothing(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    member = UserFactory.create()
    Membership.objects.create(user=member, workspace=ws_a, role=Membership.Role.MEMBER)
    client = _client(member)

    read = client.get(_url(ws_a))
    refused = _put(client, ws_a, {"summary": False})

    assert read.status_code == 200
    assert read.json() == {
        **dict.fromkeys(SWITCHES, True),
        "paused": False,
        "differs": [],
        "exceptions": False,
    }
    assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")
    token = bearer_for(admin_of(ws_a))
    assert Client().get(_url(ws_a), headers=token).status_code == 401
    assert (
        Client()
        .put(_url(ws_a), {"summary": False}, content_type="application/json", headers=token)
        .status_code
        == 401
    )
    assert _settings(ws_a).tasks == list(AI_TASKS)


def _privacy(preset: str = "masked", **changes: object) -> Privacy:
    fields: dict[str, object] = {
        "preset": preset,
        "categories": PRIVACY_CATEGORIES,
        "in_force": preset,
        "applies": True,
        **changes,
    }
    return Privacy(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("found", "codes"),
    [
        (_privacy(), ()),
        # Under `strict` the label names stay back: that is its standard.
        (_privacy("strict", label_names=False), ()),
        (_privacy("strict"), ("label_names_on",)),
        (_privacy("strict", labels_outdated=True), ()),
        (_privacy("full", categories=()), ()),
        (
            _privacy(categories=("names",)),
            ("addresses_shown", "contact_shown", "numbers_shown"),
        ),
        # Masked all the same until somebody agrees again.
        (_privacy(categories=("names",), categories_outdated=True), ()),
        (_privacy(label_names=False), ("label_names_off",)),
        (
            _privacy(tasks=frozenset()),
            ("summary_off", "actions_off", "payment_off", "persons_off"),
        ),
        # No preset applies on the own network; the switches do.
        (
            _privacy("strict", categories=("names",), own_network=True, applies=False),
            (),
        ),
        (
            _privacy("strict", label_names=False, own_network=True, applies=False),
            ("label_names_off",),
        ),
    ],
)
def test_deviations_name_what_differs_from_the_standard(
    found: Privacy, codes: tuple[str, ...]
) -> None:
    assert deviations(found) == codes
