"""The privacy preset over the API and the command line, and the two previews of what the
AI service would get (AI privacy, PR B2): `getAiPrivacy`, `updateAiPrivacy`,
`previewAiPrivacySample`, `previewAiRequest` and `configure_ai --privacy`."""

import uuid
from io import StringIO
from typing import TYPE_CHECKING

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import Client

from apps.audit.models import WorkspaceAuditEvent
from apps.documents.models import Document
from apps.people.models import Person
from apps.pipeline import settings_service
from apps.pipeline.models import AIConsentEvent, AIRequestLog, AISettings
from apps.pipeline.settings_service import Choice
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership, Workspace
from tests.ai_privacy_support import (
    agree_to_privacy,
    choose_privacy,
    everything_stored,
    external_with_consent,
    own_network,
)
from tests.documents_support import admin_of, bearer_for
from tests.factories import UserFactory
from tests.helpers import post_json
from tests.test_pipeline_privacy_presets import BSN, LETTER

if TYPE_CHECKING:
    from apps.accounts.models import User
    from tests.helpers import Response

pytestmark = pytest.mark.usefixtures("without_preset_rules")


def _url(workspace: Workspace) -> str:
    return f"/api/v1/workspaces/{workspace.id}/ai/privacy"


def _client(user: "User") -> Client:
    client = Client()
    client.force_login(user)
    return client


def _member(workspace: Workspace) -> "User":
    user = UserFactory.create()
    Membership.objects.create(user=user, workspace=workspace, role=Membership.Role.MEMBER)
    return user


def _put(client: Client, workspace: Workspace, body: dict[str, object]) -> "Response":
    return client.put(_url(workspace), body, content_type="application/json")


def _sample(client: Client, workspace: Workspace, body: dict[str, object]) -> "Response":
    return post_json(client, f"/workspaces/{workspace.id}/ai/privacy/sample", body)


def _audit(workspace: Workspace) -> list[dict[str, object]]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return [
            dict(row.values)
            for row in WorkspaceAuditEvent.objects.filter(code="ai_privacy_changed").order_by(
                "created_at", "id"
            )
        ]


def _settings(workspace: Workspace) -> AISettings:
    with workspace_context(workspace.id, actor=SYSTEM):
        return AISettings.objects.get()


# --- the stored preset --------------------------------------------------------------------


def test_the_default_is_masked_with_every_category(ws_a: Workspace) -> None:
    response = _client(_member(ws_a)).get(_url(ws_a))

    assert response.status_code == 200, response.json()
    body = response.json()
    assert (body["preset"], body["categories"], body["in_force"]) == (
        "masked",
        ["addresses", "contact", "names", "numbers"],
        "masked",
    )
    # AI is off: the preset applies to an external service only.
    assert body["applies"] is False
    assert body["notice_outdated"] is False
    assert "gemaskeerd" in body["notice"].lower()
    assert "anoniem" not in body["notice"].lower().replace("niet anoniem", "")
    assert body["notice_version"] == settings_service.EXTERNAL_NOTICE_VERSION


def test_the_migration_gives_every_row_masked_and_every_category() -> None:
    """The columns' database defaults: what the migration gave the rows that existed."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT column_name, column_default FROM information_schema.columns "
            "WHERE table_name = 'pipeline_aisettings' "
            "AND column_name IN ('privacy_preset', 'privacy_categories')"
        )
        defaults = dict(cursor.fetchall())

    assert "'masked'" in defaults["privacy_preset"]
    assert '["addresses", "contact", "names", "numbers"]' in defaults["privacy_categories"]


def test_an_admin_chooses_strict_and_every_change_is_audited(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))

    choice: dict[str, object] = {"preset": "strict", "categories": ["names", "numbers"]}
    response = agree_to_privacy(client, ws_a, choice)

    assert response.status_code == 200, response.json()
    body = response.json()
    assert (body["preset"], body["in_force"], body["applies"]) == ("strict", "strict", True)
    assert body["categories"] == ["names", "numbers"]
    rows = _audit(ws_a)
    assert len(rows) == 4
    version = settings_service.EXTERNAL_NOTICE_VERSION
    assert {"preset": "strict", "notice_version": version} in rows
    assert sorted((str(r.get("category")), r.get("on")) for r in rows if "category" in r) == [
        ("addresses", False),
        ("contact", False),
        ("label_names", False),
    ]

    # The same again changes nothing and writes no row.
    _put(client, ws_a, {"preset": "strict", "categories": ["numbers", "names"]})
    assert len(_audit(ws_a)) == 4


def test_full_needs_the_notice_agreed_to(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))

    # What `full` asks agreement to: the whole external notice (version 2) for the service in
    # force, with Volledig chosen, since agreeing stores that version with the consent.
    notice = client.get(_url(ws_a)).json()["notice"]
    for part in ("verwerker", "Nu gekozen: Volledig", "30 dagen", "api.mistral.ai"):
        assert part in notice, part
    # AI is on already: the notice names the act agreed to, not switching AI on.
    assert notice.startswith("Je kiest Volledig voor werkruimte")
    assert "Je zet AI aan" not in notice

    refused = _put(client, ws_a, {"preset": "full"})

    assert refused.status_code == 409
    assert refused.json()["code"] == "ai_privacy_ack_required"
    assert _settings(ws_a).privacy_preset == "masked"
    assert _audit(ws_a) == []

    agreed = agree_to_privacy(client, ws_a, {"preset": "full"})

    assert agreed.status_code == 200, agreed.json()
    assert agreed.json()["in_force"] == "full"


def test_agreeing_to_full_under_a_newer_notice_is_in_the_consent_history(
    ws_a: Workspace,
) -> None:
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=1)
        before = AIConsentEvent.objects.count()
    admin = admin_of(ws_a)

    agree_to_privacy(_client(admin), ws_a, {"preset": "full"})

    with workspace_context(ws_a.id, actor=SYSTEM):
        rows = list(AIConsentEvent.objects.order_by("created_at"))
    assert len(rows) == before + 1
    event = rows[-1]
    assert (event.event, event.notice_version, event.preset, event.host, event.actor_id) == (
        "notice_agreed",
        settings_service.EXTERNAL_NOTICE_VERSION,
        "full",
        "api.mistral.ai",
        admin.id,
    )


@pytest.mark.parametrize(
    ("start", "choice", "item"),
    [
        ({}, {"preset": "masked", "categories": ["names", "addresses", "contact"]}, "numbers"),
        ({"preset": "strict"}, {"preset": "masked"}, "sender"),
        ({"preset": "masked", "label_names": False}, {"preset": "masked", "label_names": True},
         "label_names"),
        ({"preset": "strict"}, {"preset": "strict", "categories": ["names"]}, "contact"),
    ],
)  # fmt: skip
def test_a_choice_that_sends_more_needs_agreement_and_is_in_the_history(
    ws_a: Workspace, start: dict[str, object], choice: dict[str, object], item: str
) -> None:
    """The notice says what becomes a code: letting more through asks again (0.10.1)."""
    external_with_consent(ws_a)
    admin = admin_of(ws_a)
    client = _client(admin)
    if start:
        assert _put(client, ws_a, start).status_code == 200  # sends less: never asks
    before = client.get(_url(ws_a)).json()
    with workspace_context(ws_a.id, actor=SYSTEM):
        events = AIConsentEvent.objects.count()

    refused = _put(client, ws_a, choice)

    assert (refused.status_code, refused.json()["code"]) == (409, "ai_privacy_ack_required")
    assert client.get(_url(ws_a)).json() == before
    assert "Je laat meer meesturen" in before["more_notice"]
    assert "Nu gekozen" not in before["more_notice"]

    agreed = agree_to_privacy(client, ws_a, choice)

    assert agreed.status_code == 200, agreed.json()
    assert agreed.json()["notice_outdated"] is False
    with workspace_context(ws_a.id, actor=SYSTEM):
        rows = list(AIConsentEvent.objects.order_by("created_at"))
    assert len(rows) == events + 1
    assert (rows[-1].event, rows[-1].actor_id) == ("notice_agreed", admin.id)
    assert rows[-1].notice_version == settings_service.EXTERNAL_NOTICE_VERSION
    assert item in rows[-1].shared


def test_a_choice_that_sends_less_never_asks(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    client = _client(admin_of(ws_a))

    choices: list[dict[str, object]] = [
        {"preset": "full", "label_names": False},
        # Another preset would switch the label names on again.
        {"preset": "masked", "categories": ["names", "contact"], "label_names": False},
        {"preset": "masked"},
        {"preset": "strict"},
    ]
    for choice in choices:
        assert _put(client, ws_a, choice).status_code == 200, choice


def test_a_category_switched_off_under_notice_2_is_masked_until_agreed_again(
    ws_a: Workspace,
) -> None:
    """Notice 2 said that addresses, contact details and numbers become codes."""
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict", ["names", "contact"])
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=2)
    client = _client(admin_of(ws_a))

    body = client.get(_url(ws_a)).json()

    assert (body["in_force"], body["notice_outdated"]) == ("strict", True)
    assert body["categories"] == ["contact", "names"]
    assert body["categories_in_force"] == ["addresses", "contact", "names", "numbers"]
    same: dict[str, object] = {"preset": "strict", "categories": ["names", "contact"]}
    assert _put(client, ws_a, same).status_code == 409
    agreed = agree_to_privacy(client, ws_a, same).json()
    assert agreed["notice_outdated"] is False
    assert agreed["categories_in_force"] == ["contact", "names"]


def test_less_than_full_under_notice_2_is_saved_and_masked_until_agreed(ws_a: Workspace) -> None:
    """From `full` under notice 2 to `masked` without numbers sends less: no question. Notice
    2 did not say that numbers can stay, so they are masked until somebody agrees."""
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=2)
    client = _client(admin_of(ws_a))
    choice: dict[str, object] = {"preset": "masked", "categories": ["names"]}

    assert client.get(_url(ws_a)).json()["notice_outdated"] is False
    saved = _put(client, ws_a, choice)

    assert saved.status_code == 200, saved.json()
    assert saved.json()["notice_outdated"] is True
    assert "numbers" in saved.json()["categories_in_force"]
    assert agree_to_privacy(client, ws_a, choice).json()["notice_outdated"] is False


def test_the_notice_of_full_never_says_label_names_stay(ws_a: Workspace) -> None:
    """The switch can go on in the save that chooses `full`."""
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))
    _put(client, ws_a, {"preset": "masked", "label_names": False})

    notice = client.get(_url(ws_a)).json()["notice"]

    assert "Nu gekozen: Volledig." in notice
    assert "De namen van labels gaan niet mee." not in notice


def test_label_names_left_out_stay_as_stored(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))

    assert client.get(_url(ws_a)).json()["label_names"] is True
    assert _put(client, ws_a, {"preset": "masked", "label_names": False}).status_code == 200
    body = _put(client, ws_a, {"preset": "masked"}).json()

    assert body["label_names"] is False
    assert _audit(ws_a) == [{"category": "label_names", "on": False}]


def test_another_preset_sets_labels_to_its_default(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))

    # To Streng: off, and no question.
    assert _put(client, ws_a, {"preset": "strict"}).json()["label_names"] is False
    # Back: on, so it asks (the sender and the names of the labels go along again).
    assert _put(client, ws_a, {"preset": "masked"}).status_code == 409
    back = agree_to_privacy(client, ws_a, {"preset": "masked"}).json()
    assert back["label_names"] is True
    # The same preset keeps what is stored, and what is given always wins.
    off: dict[str, object] = {"preset": "masked", "label_names": False}
    assert _put(client, ws_a, off).json()["label_names"] is False
    assert _put(client, ws_a, {"preset": "masked"}).json()["label_names"] is False
    given = agree_to_privacy(client, ws_a, {"preset": "strict", "label_names": True})
    assert given.json()["label_names"] is True
    assert _put(client, ws_a, {"preset": "strict"}).json()["label_names"] is True


@pytest.mark.parametrize("mode", ["off", "local"])
def test_without_an_external_service_nothing_asks(ws_a: Workspace, mode: str) -> None:
    """Consent for a service on the internet, later, names everything that is on then. From the
    own network the label names go off under Streng: nobody chose there that they may go."""
    if mode == "local":
        own_network(ws_a)
    client = _client(admin_of(ws_a))
    choice: dict[str, object] = {
        "preset": "strict", "categories": ["names", "contact"], "label_names": True,
    }  # fmt: skip

    assert _put(client, ws_a, {"preset": "full"}).status_code == 200
    asked = post_json(client, f"/workspaces/{ws_a.id}/ai/privacy/preview", choice).json()
    assert asked == {"needs_consent": False, "notice": "", "address": "", "fingerprint": ""}
    assert _put(client, ws_a, choice).status_code == 200

    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not AIConsentEvent.objects.filter(event="notice_agreed").exists()
        found = settings_service.preview(
            workspace_id=ws_a.id, workspace_name="Thuis", mode="external", base_url="", model=""
        )
    assert found.needs_consent
    assert "Nu gekozen: Streng. Dit wordt geen code en gaat gewoon mee: adressen" in found.notice
    names_go = mode == "off"
    assert ("Ook bij Streng gaan de namen van labels nu mee." in found.notice) is names_go
    assert ("De namen van labels gaan niet mee." in found.notice) is not names_go
    before = _audit(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        # The fingerprint is of the state after the move.
        settings_service.configure(
            workspace_id=ws_a.id,
            mode="external",
            base_url="",
            model="",
            api_key="nep-sleutel",
            consent_address=found.address,
            consent_fingerprint=found.fingerprint,
        )
        granted = AIConsentEvent.objects.get(event="granted")
    shared = ["addresses", *(["label_names"] if names_go else []), "numbers", "persons"]
    assert granted.shared == shared
    assert _settings(ws_a).privacy_label_names is names_go
    switched = [] if names_go else [{"category": "label_names", "on": False}]
    assert _audit(ws_a)[len(before) :] == switched


def test_switching_ai_off_on_the_own_network_switches_the_labels_off_too(ws_a: Workspace) -> None:
    """Under Streng, by way of "off", a service on the internet does not get them either."""
    own_network(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(privacy_preset="strict", privacy_label_names=True)
        settings_service.configure(
            workspace_id=ws_a.id, mode="off", base_url="", model="", api_key=None
        )

    assert _settings(ws_a).privacy_label_names is False
    assert _audit(ws_a) == [{"category": "label_names", "on": False}]

    external_with_consent(ws_a)

    with workspace_context(ws_a.id, actor=SYSTEM):
        granted = AIConsentEvent.objects.get(event="granted")
    assert "label_names" not in granted.shared
    assert _settings(ws_a).privacy_label_names is False
    assert _audit(ws_a) == [{"category": "label_names", "on": False}]


@pytest.mark.parametrize(("preset", "mode"), [("strict", "local"), ("masked", "off")])
def test_labels_stay_on_the_own_network_and_under_another_preset(
    ws_a: Workspace, preset: str, mode: str
) -> None:
    own_network(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(privacy_preset=preset, privacy_label_names=True)
        settings_service.configure(
            workspace_id=ws_a.id,
            mode=mode,
            base_url="http://ollama:11434/v1",
            model="llama",
            api_key=None,
        )

    assert _settings(ws_a).privacy_label_names is True
    assert _audit(ws_a) == []


def test_an_agreement_names_and_covers_labels_that_wait(ws_a: Workspace) -> None:
    """Streng with labels on, stored under notice 3: another change that asks lets them go
    along too, so its notice names them."""
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(privacy_preset="strict", external_notice_version=3)
    client = _client(admin_of(ws_a))
    choice: dict[str, object] = {"preset": "strict", "categories": ["names", "contact", "numbers"]}

    # The general notice does not know what will be chosen: it says so, names what waits
    # apart and never claims to be the whole choice.
    general = client.get(_url(ws_a)).json()["more_notice"]
    assert (
        "Wat je nu kiest, geldt zodra je akkoord geeft. Dit is al eerder gekozen, maar "
        "wacht nog op akkoord: de namen van labels bij Streng."
    ) in general
    assert "Je akkoord geldt voor deze hele keuze." not in general
    assert "Nu gekozen:" not in general
    asked = post_json(client, f"/workspaces/{ws_a.id}/ai/privacy/preview", choice).json()

    assert asked["needs_consent"] is True
    assert "gaat gewoon mee: adressen en postcodes. Ook bij Streng gaan" in asked["notice"]
    assert "Je akkoord geldt voor deze hele keuze." in asked["notice"]
    agreed = _put(
        client,
        ws_a,
        {**choice, "acknowledged": True, "consent_fingerprint": asked["fingerprint"]},
    )
    assert agreed.json()["notice_outdated"] is False
    with workspace_context(ws_a.id, actor=SYSTEM):
        event = AIConsentEvent.objects.get(event="notice_agreed")
    assert event.shared == ["addresses", "label_names", "persons"]


def test_masking_more_never_asks_while_something_waits(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict", ["names", "contact"])
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=2)

    response = _put(
        _client(admin_of(ws_a)),
        ws_a,
        {"preset": "strict", "categories": ["names", "contact", "numbers"]},
    )

    assert response.status_code == 200, response.json()
    # What is left still waits: nothing readable was added.
    assert response.json()["notice_outdated"] is True
    assert len(response.json()["categories_in_force"]) == 4
    assert _settings(ws_a).external_notice_version == 2


@pytest.mark.parametrize(
    "changed",
    [
        {
            "base_url": "https://elders.example/v1",
            "consented_base_url": "https://elders.example/v1",
        },
        {"tasks": ["summary", "actions", "payment"]},
        {"mode": "off", "base_url": "", "consented_base_url": ""},
    ],
    ids=["address", "tasks", "off"],
)
def test_an_agreement_to_something_else_stores_nothing(
    ws_a: Workspace, changed: dict[str, object]
) -> None:
    """Another administrator changed the service or a choice after the notice was read."""
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))
    choice: dict[str, object] = {"preset": "full"}
    path = f"/workspaces/{ws_a.id}/ai/privacy/preview"
    asked = post_json(client, path, choice).json()
    agreed = {**choice, "acknowledged": True, "consent_fingerprint": asked["fingerprint"]}
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(**changed)

    refused = _put(client, ws_a, agreed)

    assert (refused.status_code, refused.json()["code"]) == (409, "ai_consent_required")
    assert _settings(ws_a).privacy_preset == "masked"
    assert _audit(ws_a) == []


@pytest.mark.parametrize("consented", [True, False])
def test_a_yes_that_names_no_notice_stores_nothing(ws_a: Workspace, consented: bool) -> None:
    """Without the fingerprint nobody can tell what was read. A choice that needs no yes is
    saved without one, also when it says `acknowledged`."""
    external_with_consent(ws_a)
    if not consented:
        with workspace_context(ws_a.id, actor=SYSTEM):
            AISettings.objects.update(consented_base_url="")
    client = _client(admin_of(ws_a))
    before = everything_stored(ws_a)

    refused = _put(client, ws_a, {"preset": "full", "acknowledged": True})

    assert (refused.status_code, refused.json()["code"]) == (409, "ai_consent_required")
    assert _settings(ws_a).privacy_preset == "masked"
    assert everything_stored(ws_a) == before
    less: dict[str, object] = {"preset": "strict", "acknowledged": True}
    assert _put(client, ws_a, less).status_code == 200


def test_an_agreement_is_for_the_choice_it_was_given_for(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))
    path = f"/workspaces/{ws_a.id}/ai/privacy/preview"
    asked = post_json(client, path, {"preset": "full", "label_names": False}).json()
    agreed: dict[str, object] = {
        "preset": "full", "acknowledged": True, "consent_fingerprint": asked["fingerprint"],
    }  # fmt: skip

    assert _put(client, ws_a, {**agreed, "label_names": True}).status_code == 409
    assert _put(client, ws_a, {**agreed, "label_names": False}).status_code == 200


def test_a_change_of_the_choice_stops_the_consent_for_a_service(ws_a: Workspace) -> None:
    client = _client(admin_of(ws_a))
    path = f"/workspaces/{ws_a.id}/ai"
    asked = post_json(client, f"{path}/preview", {"mode": "external"}).json()
    body = {
        "mode": "external",
        "api_key": "nep-sleutel",
        "consent_address": asked["address"],
        "consent_fingerprint": asked["fingerprint"],
    }
    choose_privacy(ws_a, "full")

    refused = client.put(f"/api/v1{path}", body, content_type="application/json")

    assert (refused.status_code, refused.json()["code"]) == (409, "ai_consent_required")
    assert _settings(ws_a).mode == "off"
    choose_privacy(ws_a, "masked")
    agreed = client.put(f"/api/v1{path}", body, content_type="application/json")
    assert agreed.status_code == 200, agreed.json()


def test_a_preview_honours_a_preset_and_the_switches_together(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))
    choices = f"/api/v1/workspaces/{ws_a.id}/ai/choices"
    off = {"persons": False}
    assert client.put(choices, off, content_type="application/json").status_code == 200
    path = f"/workspaces/{ws_a.id}/ai/privacy/preview"

    # Streng sends less, so only `persons` asks; the notice names both.
    asked = post_json(client, path, {"preset": "strict", "persons": True}).json()

    assert asked["needs_consent"] is True
    assert (
        "Nu gekozen: Streng. De namen van labels gaan niet mee. De lijst van personen gaat mee, "
        "met codes. Je akkoord geldt voor deze hele keuze."
    ) in asked["notice"]
    assert _put(client, ws_a, {"preset": "strict"}).status_code == 200
    on = {"persons": True, "acknowledged": True, "consent_fingerprint": asked["fingerprint"]}
    last = client.put(choices, on, content_type="application/json")
    assert last.status_code == 200, last.json()


def test_the_fingerprint_covers_each_part_of_what_is_agreed_to() -> None:
    base = Choice()
    others = [
        settings_service.fingerprint("https://b.example/v1", base),
        *(
            settings_service.fingerprint("https://a.example/v1", other)
            for other in (
                Choice("strict"),
                Choice(categories=("names", "contact")),
                Choice(label_names=False),
                Choice(tasks=frozenset({"persons"})),
            )
        ),
    ]
    found = settings_service.fingerprint("https://a.example/v1", base)

    assert len({found, *others}) == 6
    assert len(found) == 64
    assert "example" not in found
    # The order in which the categories are written says nothing.
    turned = Choice(categories=tuple(reversed(base.categories)))
    assert settings_service.fingerprint("https://a.example/v1", turned) == found


def test_the_change_preview_is_for_admins_and_refuses_an_unknown_preset(ws_a: Workspace) -> None:
    path = f"/workspaces/{ws_a.id}/ai/privacy/preview"

    assert post_json(_client(_member(ws_a)), path, {"preset": "masked"}).status_code == 403
    client = _client(admin_of(ws_a))
    assert post_json(client, path, {"preset": "anoniem"}).json()["code"] == "ai_privacy_invalid"
    nameless = post_json(client, path, {"preset": "masked", "categories": []})
    assert nameless.json()["code"] == "ai_privacy_names_required"


def test_the_notice_says_it() -> None:
    notice = settings_service.presets_notice()

    for sentence in (
        "Een beheerder kan ze ook bij Streng laten meegaan.",
        "Een beheerder kan deze lijst uitzetten.",
        "alleen personen uit deze werkruimte van wie Brievie de naam in de brief herkent",
        # Who shares a name is on the list under Volledig only.
        "Dan zet die naam bij Gemaskeerd en Streng niemand op de lijst",
        "Brievie herkent niet elke naam.",
    ):
        assert sentence in notice, sentence
    assert settings_service.EXTERNAL_NOTICE_VERSION == 4


@pytest.mark.parametrize(
    ("choice", "sentence"),
    [
        (Choice("strict", label_names=True), "Ook bij Streng gaan de namen van labels nu mee."),
        (Choice("strict", label_names=False), "De namen van labels gaan niet mee."),
        (Choice(tasks=frozenset()), "De lijst van personen gaat niet mee."),
        (Choice(), "De lijst van personen gaat mee, met codes."),
        (Choice("full"), "De lijst van personen gaat mee, met hun namen."),
    ],
)
def test_the_choice_names_labels_and_persons(choice: Choice, sentence: str) -> None:
    assert sentence in choice.sentence()


def test_the_consent_notice_names_what_stays_readable(ws_a: Workspace) -> None:
    choose_privacy(ws_a, "masked", ["names", "contact"])
    with workspace_context(ws_a.id, actor=SYSTEM):
        notice = settings_service.preview(
            workspace_id=ws_a.id, workspace_name="Thuis", mode="external", base_url="", model=""
        ).notice

    assert "Nu gekozen: Gemaskeerd. Dit wordt geen code" in notice
    assert "adressen en postcodes; nummers, zoals een IBAN." in notice
    # Health goes along whatever is chosen, and the notice says so.
    assert "ook bij Streng, leest de AI-dienst waar de brief over gaat" in notice
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        granted = AIConsentEvent.objects.get(event="granted")
    assert granted.shared == ["addresses", "label_names", "numbers", "persons", "sender"]


def test_a_grant_records_its_notice_version_and_preset(ws_a: Workspace) -> None:
    external_with_consent(ws_a)

    with workspace_context(ws_a.id, actor=SYSTEM):
        granted = AIConsentEvent.objects.get(event="granted")
    assert (granted.notice_version, granted.preset) == (
        settings_service.EXTERNAL_NOTICE_VERSION,
        "masked",
    )


@pytest.mark.parametrize("preset", ["masked", "strict"])
def test_names_cannot_be_switched_off_under_masked_or_strict(ws_a: Workspace, preset: str) -> None:
    """Without names it would send what `full` sends, without its agreement."""
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))

    for categories in ([], ["addresses", "contact", "numbers"]):
        response = _put(client, ws_a, {"preset": preset, "categories": categories})
        assert response.status_code == 422, categories
        assert response.json()["code"] == "ai_privacy_names_required"
    assert _settings(ws_a).privacy_preset == "masked"
    assert _sample(client, ws_a, {"preset": preset, "categories": []}).status_code == 422


def test_full_agreed_to_under_notice_1_is_outdated_until_agreed_again(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "full")
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=1)
    client = _client(admin_of(ws_a))

    body = client.get(_url(ws_a)).json()
    assert (body["preset"], body["in_force"], body["notice_outdated"]) == (
        "full",
        "masked",
        True,
    )
    # Keeping `full` asks for the new notice too.
    assert _put(client, ws_a, {"preset": "full"}).status_code == 409

    agreed = agree_to_privacy(client, ws_a, {"preset": "full"}).json()

    assert (agreed["in_force"], agreed["notice_outdated"]) == ("full", False)
    assert _settings(ws_a).external_notice_version == settings_service.EXTERNAL_NOTICE_VERSION
    assert _audit(ws_a)[-1] == {
        "preset": "full",
        "notice_version": settings_service.EXTERNAL_NOTICE_VERSION,
    }


def test_masked_and_strict_stay_valid_under_notice_1(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=1)

    body = _put(_client(admin_of(ws_a)), ws_a, {"preset": "strict"}).json()

    assert (body["in_force"], body["notice_outdated"]) == ("strict", False)


@pytest.mark.parametrize(
    "body", [{"preset": "anoniem"}, {"preset": "masked", "categories": ["names", "health"]}]
)
def test_an_unknown_preset_or_category_is_422(ws_a: Workspace, body: dict[str, object]) -> None:
    response = _put(_client(admin_of(ws_a)), ws_a, body)

    assert response.status_code == 422
    assert response.json()["code"] in ("ai_privacy_invalid", "validation_error")


def test_a_member_who_is_no_admin_gets_no_model_or_address(ws_a: Workspace) -> None:
    """The whole notice names the model and the full address: an administrator's (as in
    `getAiSettings`). A member reads what each preset sends."""
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        model, address = AISettings.objects.values_list("model", "base_url").get()

    notice = _client(_member(ws_a)).get(_url(ws_a)).json()["notice"]

    assert notice == settings_service.presets_notice()
    assert model not in notice
    assert address not in notice
    assert "api.mistral.ai" not in notice
    assert model in _client(admin_of(ws_a)).get(_url(ws_a)).json()["notice"]


def test_a_member_who_is_no_admin_may_read_but_not_change(ws_a: Workspace) -> None:
    client = _client(_member(ws_a))

    response = _put(client, ws_a, {"preset": "strict"})

    assert response.status_code == 403
    assert response.json()["code"] == "forbidden"
    assert client.get(_url(ws_a)).status_code == 200


def test_a_device_token_gets_401_also_for_an_admin(ws_a: Workspace) -> None:
    token = bearer_for(admin_of(ws_a))

    response = Client().put(
        _url(ws_a), {"preset": "strict"}, content_type="application/json", headers=token
    )
    sample = Client().post(
        f"{_url(ws_a)}/sample",
        {"preset": "strict"},
        content_type="application/json",
        headers=token,
    )

    read = Client().get(_url(ws_a), headers=token)

    assert (response.status_code, sample.status_code, read.status_code) == (401, 401, 401)


def test_local_ignores_the_preset_but_keeps_it(ws_a: Workspace) -> None:
    choose_privacy(ws_a, "strict")
    with workspace_context(ws_a.id, actor=SYSTEM):
        settings_service.configure(
            workspace_id=ws_a.id,
            mode="local",
            base_url="http://ollama:11434/v1",
            model="qwen",
            api_key=None,
        )

    body = _client(admin_of(ws_a)).get(_url(ws_a)).json()

    assert (body["preset"], body["applies"]) == ("strict", False)


# --- the command line ---------------------------------------------------------------------


def _command(*args: str) -> str:
    out = StringIO()
    call_command("configure_ai", *args, stdout=out)
    return out.getvalue()


def test_the_command_sets_the_preset(ws_a: Workspace, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")

    output = _command(
        "--workspace", str(ws_a.id), "--mode", "external", "--privacy", "strict",
        "--accept-external-ai",
    )  # fmt: skip

    assert _settings(ws_a).privacy_preset == "strict"
    assert "privacy strict" in output
    assert "Streng" in output  # the notice names the chosen preset
    assert _audit(ws_a) == [{"preset": "strict"}, {"category": "label_names", "on": False}]
    # The consent's own history names the preset that applies.
    with workspace_context(ws_a.id, actor=SYSTEM):
        granted = AIConsentEvent.objects.get(event="granted")
    assert (granted.preset, granted.shared) == ("strict", ["persons"])


@pytest.mark.parametrize("chosen", [(), ("--privacy", "strict"), ("--privacy", "full")])
def test_a_choice_changed_before_the_yes_stops_the_command(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, chosen: tuple[str, ...]
) -> None:
    def key() -> str:
        # Another administrator, while this one reads the notice and types.
        with workspace_context(ws_a.id, actor=SYSTEM):
            AISettings.objects.update_or_create(
                workspace_id=ws_a.id, defaults={"tasks": ["summary"], "privacy_preset": "full"}
            )
        return "nep-sleutel-voor-tests"

    monkeypatch.delenv("BRIEVIE_AI_API_KEY", raising=False)
    monkeypatch.setattr(
        "apps.pipeline.management.commands.configure_ai.getpass", lambda _prompt: key()
    )

    with pytest.raises(CommandError, match="Er is niets veranderd"):
        _command("--workspace", str(ws_a.id), "--mode", "external", "--accept-external-ai", *chosen)

    row = _settings(ws_a)
    assert (row.mode, row.privacy_preset, row.tasks) == ("off", "full", ["summary"])
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not AIConsentEvent.objects.exists()


def test_the_command_moves_to_another_service_with_a_preset(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The agreement is for the new service: nothing is agreed to for the one in use."""
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")
    external_with_consent(ws_a)

    _command(
        "--workspace", str(ws_a.id), "--mode", "external", "--supplier", "claude",
        "--privacy", "full", "--accept-external-ai",
    )  # fmt: skip

    assert _settings(ws_a).privacy_preset == "full"
    with workspace_context(ws_a.id, actor=SYSTEM):
        events = list(AIConsentEvent.objects.order_by("created_at", "id"))
    assert {event.host for event in events[1:]} == {"api.anthropic.com"}
    # Every row of this agreement names the preset that was agreed to, not the one before it.
    assert [(event.event, event.preset) for event in events[1:]] == [
        ("granted", "full"),
        ("notice_agreed", "full"),
    ]
    assert events[1].shared == events[2].shared
    assert (events[-1].event, events[-1].preset) == ("notice_agreed", "full")


def test_the_command_moves_to_another_service_with_a_narrower_preset(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")
    external_with_consent(ws_a)

    _command(
        "--workspace", str(ws_a.id), "--mode", "external", "--supplier", "claude",
        "--privacy", "strict", "--accept-external-ai",
    )  # fmt: skip

    assert _settings(ws_a).privacy_preset == "strict"
    with workspace_context(ws_a.id, actor=SYSTEM):
        granted = AIConsentEvent.objects.get(event="granted", host="api.anthropic.com")
    assert (granted.preset, granted.shared) == ("strict", ["persons"])


@pytest.mark.parametrize("paused", [True, False])
def test_the_command_says_that_the_ai_is_paused(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, paused: bool
) -> None:
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(paused=paused)

    on = _command("--workspace", str(ws_a.id), "--mode", "external")
    off = _command("--workspace", str(ws_a.id), "--mode", "off")

    assert ("De AI staat op pauze. Er gaat geen brief naar de AI." in on) is paused
    assert "pauze" not in off


def test_the_command_asks_agreement_for_full(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")
    _command("--workspace", str(ws_a.id), "--mode", "external", "--accept-external-ai")
    # No keyboard here (CI): without the flag, `full` is refused before anything changes.
    with pytest.raises(CommandError, match="--accept-external-ai"):
        _command("--workspace", str(ws_a.id), "--mode", "external", "--privacy", "full")
    assert _settings(ws_a).privacy_preset == "masked"

    _command(
        "--workspace", str(ws_a.id), "--mode", "external", "--privacy", "full",
        "--accept-external-ai",
    )  # fmt: skip
    assert _settings(ws_a).privacy_preset == "full"


def test_the_command_asks_to_type_the_word_for_full_not_to_switch_ai_on(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")
    _command("--workspace", str(ws_a.id), "--mode", "external", "--accept-external-ai")
    monkeypatch.setattr("sys.stdin", _Terminal("akkoord\n"))

    output = _command("--workspace", str(ws_a.id), "--mode", "external", "--privacy", "full")

    assert output.startswith("Je kiest Volledig voor werkruimte")
    assert 'Typ "akkoord" om Volledig te kiezen:' in output
    assert "AI aan te zetten" not in output
    assert _settings(ws_a).privacy_preset == "full"


def test_the_command_asks_agreement_from_strict_to_masked(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict")
    monkeypatch.setattr("sys.stdin", _Terminal("akkoord\n"))

    output = _command("--workspace", str(ws_a.id), "--mode", "external", "--privacy", "masked")

    assert output.startswith("Je laat meer meesturen naar de AI-dienst")
    assert "Nu gekozen: Gemaskeerd. De namen van labels gaan mee." in output
    assert 'Typ "akkoord" om Gemaskeerd te kiezen:' in output
    assert _settings(ws_a).privacy_preset == "masked"
    assert _settings(ws_a).privacy_label_names is True


def test_the_command_names_what_stays_readable(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")
    external_with_consent(ws_a)
    choose_privacy(ws_a, "masked", ["names", "addresses", "contact"])
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.update(external_notice_version=2)

    output = _command(
        "--workspace", str(ws_a.id), "--mode", "external", "--privacy", "masked",
        "--accept-external-ai",
    )  # fmt: skip

    assert "gaat gewoon mee: nummers, zoals een IBAN." in output
    assert _settings(ws_a).external_notice_version == settings_service.EXTERNAL_NOTICE_VERSION


@pytest.mark.parametrize("mode", ["off", "local"])
def test_the_command_asks_nothing_when_no_service_gets_more(ws_a: Workspace, mode: str) -> None:
    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict")
    where = ("--base-url", "http://ollama:11434/v1", "--model", "qwen") if mode == "local" else ()

    output = _command("--workspace", str(ws_a.id), "--mode", mode, "--privacy", "full", *where)

    assert "akkoord" not in output
    row = _settings(ws_a)
    assert (row.mode, row.privacy_preset, row.consented_base_url) == (mode, "full", "")


@pytest.mark.parametrize(("start", "chosen", "names"), [
    ("strict", "masked", True), ("masked", "strict", False), ("strict", "strict", True),
])  # fmt: skip
def test_the_command_asks_about_what_it_will_store(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch, start: str, chosen: str, names: bool
) -> None:
    """Another preset sets the label names to its default; the same one keeps them, here on
    under Streng (agreed to with the consent that is asked)."""
    monkeypatch.setenv("BRIEVIE_AI_API_KEY", "nep-sleutel-voor-tests")
    choose_privacy(ws_a, start)
    if start == chosen:
        with workspace_context(ws_a.id, actor=SYSTEM):
            AISettings.objects.update(privacy_label_names=True)

    output = _command(
        "--workspace", str(ws_a.id), "--mode", "external", "--privacy", chosen,
        "--accept-external-ai",
    )  # fmt: skip

    row = _settings(ws_a)
    assert (row.privacy_preset, row.privacy_label_names) == (chosen, names)
    assert ("De namen van labels gaan niet mee." in output) is not names
    assert ("Ook bij Streng gaan de namen van labels nu mee." in output) is (start == chosen)


def test_a_cloud_model_stored_before_shows_that_nothing_goes(ws_a: Workspace) -> None:
    document = _letter(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.create(
            workspace=ws_a, mode="local", base_url="http://ollama:11434/v1", model="glm-4.6:cloud"
        )

    body = _client(admin_of(ws_a)).get(_preview_url(ws_a, document.id)).json()

    assert (body["sends"], body["kept"], body["text"]) == (False, "cloud_model", "")
    # Every member is told: the letters are not read, and it is no AI on the own network.
    status = _client(_member(ws_a)).get(f"/api/v1/workspaces/{ws_a.id}/ai").json()
    assert (status["mode"], status["cloud_model"], status["model"]) == ("local", True, None)


def test_the_command_says_a_privacy_refusal_in_a_sentence(
    ws_a: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(**_kwargs: object) -> None:
        raise settings_service.PrivacyError("ack_required")

    monkeypatch.setattr(settings_service, "configure_privacy", refuse)

    with pytest.raises(CommandError) as refused:
        _command("--workspace", str(ws_a.id), "--mode", "off", "--privacy", "strict")

    assert str(refused.value) == settings_service.privacy_error_message("ack_required")
    assert "ack_required" not in str(refused.value)


class _Terminal(StringIO):
    def isatty(self) -> bool:
        return True


# --- "Wat ziet de AI?" for a letter -------------------------------------------------------
# A letter the member may not read: `test_leak_document_operations.py` (`previewAiRequest`).


def _preview_url(workspace: Workspace, document_id: uuid.UUID) -> str:
    return f"/api/v1/workspaces/{workspace.id}/documents/{document_id}/ai-preview"


def _letter(workspace: Workspace) -> Document:
    with workspace_context(workspace.id, actor=SYSTEM):
        Person.objects.create(
            workspace=workspace, display_name="Sanne Verbeek", name_variants=["S. Verbeek"]
        )
        return Document.objects.create(
            workspace=workspace,
            client_id=uuid.uuid4(),
            page_count=1,
            ocr_text=LETTER,
            status="needs_review",
        )


def test_a_member_sees_what_the_ai_would_get_and_nothing_is_stored(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)

    response = _client(admin_of(ws_a)).get(_preview_url(ws_a, document.id))

    assert response.status_code == 200, response.json()
    assert response["Cache-Control"] == "no-store"
    body = response.json()
    assert (body["mode"], body["preset"], body["sends"], body["kept"]) == (
        "external",
        "masked",
        True,
        "",
    )
    assert "Verbeek" not in body["text"]
    assert BSN not in body["text"]
    assert "[PERSOON_1]" in body["text"]
    assert [p["name"] for p in body["persons"]] == ["[PERSOON_1]"]
    assert body["masked_counts"]["bsn"] == 1
    assert sum(body["found_counts"].values()) == 0
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not AIRequestLog.objects.exists()


def test_a_letter_kept_back_shows_why_and_no_text(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(never_to_ai=True)

    body = _client(admin_of(ws_a)).get(_preview_url(ws_a, document.id)).json()

    assert (body["sends"], body["kept"], body["text"], body["persons"]) == (
        False,
        "excluded_flag",
        "",
        [],
    )


def test_one_count_of_previews_for_all_letters(ws_a: Workspace) -> None:
    """Each preview masks a letter: another letter does not start a new count."""
    external_with_consent(ws_a)
    client = _client(admin_of(ws_a))
    first = _letter(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        second = Document.objects.create(
            workspace=ws_a,
            client_id=uuid.uuid4(),
            page_count=1,
            ocr_text=LETTER,
            status="needs_review",
        )

    codes = [client.get(_preview_url(ws_a, first.id)).status_code for _ in range(60)]

    assert set(codes) == {200}
    assert client.get(_preview_url(ws_a, second.id)).status_code == 429
    # The second letter itself is there to read: only the count refuses it.
    assert client.get(f"/api/v1/workspaces/{ws_a.id}/documents/{second.id}").status_code == 200


@pytest.mark.parametrize(
    ("path", "body"), [("/preview", {"mode": "off"}), ("/privacy/preview", {"persons": False})]
)
def test_what_a_change_would_ask_is_throttled(
    ws_a: Workspace, path: str, body: dict[str, object]
) -> None:
    client = _client(admin_of(ws_a))

    codes = [
        post_json(client, f"/workspaces/{ws_a.id}/ai{path}", body).status_code for _ in range(61)
    ]

    assert codes == [200] * 60 + [429]


def test_with_ai_off_nothing_would_go(ws_a: Workspace) -> None:
    document = _letter(ws_a)

    body = _client(admin_of(ws_a)).get(_preview_url(ws_a, document.id)).json()

    assert (body["mode"], body["sends"], body["kept"], body["text"]) == (
        "off",
        False,
        "ai_off",
        "",
    )


def test_without_consent_for_the_address_nothing_would_go(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        AISettings.objects.filter(workspace=ws_a).update(
            consented_base_url="https://elders.example/v1"
        )
    document = _letter(ws_a)

    body = _client(admin_of(ws_a)).get(_preview_url(ws_a, document.id)).json()

    assert (body["mode"], body["sends"], body["kept"], body["text"]) == (
        "external",
        False,
        "no_consent",
        "",
    )


def test_an_own_document_would_not_go(ws_a: Workspace) -> None:
    external_with_consent(ws_a)
    document = _letter(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(kind=Document.Kind.DOCUMENT)

    body = _client(admin_of(ws_a)).get(_preview_url(ws_a, document.id)).json()

    assert (body["sends"], body["kept"], body["text"], body["persons"]) == (
        False,
        "own_document",
        "",
        [],
    )


def test_the_letter_preview_refuses_a_device_token(ws_a: Workspace) -> None:
    document = _letter(ws_a)

    response = Client().get(_preview_url(ws_a, document.id), headers=bearer_for(admin_of(ws_a)))

    assert response.status_code == 401


# --- the sample letter --------------------------------------------------------------------


def _first_person(workspace: Workspace) -> None:
    """A person whose name sorts before the members' own: the sample's addressee."""
    with workspace_context(workspace.id, actor=SYSTEM):
        Person.objects.create(
            workspace=workspace, display_name="Aad Aalbers", name_variants=["A. Aalbers"]
        )


def test_the_sample_shows_each_preset_before_it_is_saved(ws_a: Workspace) -> None:
    _first_person(ws_a)
    client = _client(admin_of(ws_a))

    masked = _sample(client, ws_a, {"preset": "masked"})
    strict = _sample(client, ws_a, {"preset": "strict"}).json()
    full = _sample(client, ws_a, {"preset": "full"}).json()

    assert masked.status_code == 200, masked.json()
    assert masked["Cache-Control"] == "no-store"
    body = masked.json()
    assert body["sends"] is True
    for value in ("Aalbers", "NL91 ABNA 0417 1643 00", "020-1234567", "111222333", "1234 AB"):
        assert value not in body["text"], value
    assert "€ 312,40" in body["text"]
    assert "[AFZENDER]" in strict["text"]
    assert strict["labels"] == []
    assert body["labels"]
    assert _sample(client, ws_a, {"preset": "strict", "label_names": True}).json()["labels"]
    assert _sample(client, ws_a, {"preset": "masked", "label_names": False}).json()["labels"] == []
    assert "Aad Aalbers" in full["text"]
    assert "111222333" not in full["text"]
    # Nothing was saved.
    with workspace_context(ws_a.id, actor=SYSTEM):
        assert not AISettings.objects.exists()


def test_the_sample_follows_the_stored_tasks(ws_a: Workspace) -> None:
    _first_person(ws_a)
    client = _client(admin_of(ws_a))
    assert _sample(client, ws_a, {"preset": "full"}).json()["persons"]
    # The page shows the switch before it is saved, off as well as on.
    assert _sample(client, ws_a, {"preset": "full", "persons": False}).json()["persons"] == []
    with workspace_context(ws_a.id, actor=SYSTEM):
        # Nothing was stored yet: the sample itself makes no row.
        assert not AISettings.objects.exists()
        settings_service.configure_tasks(
            workspace_id=ws_a.id,
            changes={"persons": False},
            acknowledged=False,
            actor=settings_service.Actor(),
        )

    assert _sample(client, ws_a, {"preset": "full"}).json()["persons"] == []
    assert _sample(client, ws_a, {"preset": "full", "persons": True}).json()["persons"]
    assert "persons" not in _settings(ws_a).tasks


def test_the_sample_is_addressed_to_the_first_person_of_the_workspace(ws_a: Workspace) -> None:
    _first_person(ws_a)

    full = _sample(_client(admin_of(ws_a)), ws_a, {"preset": "full"}).json()

    assert "Aad Aalbers" in full["text"]
    # The made-up addressee only stands in for a workspace without persons.
    assert "Jan de Vries" not in full["text"]


def test_the_sample_is_for_admins_and_refuses_an_unknown_preset(ws_a: Workspace) -> None:
    assert _sample(_client(_member(ws_a)), ws_a, {"preset": "masked"}).status_code == 403

    response = _sample(_client(admin_of(ws_a)), ws_a, {"preset": "anoniem"})

    assert response.status_code == 422
    assert response.json()["code"] == "ai_privacy_invalid"


def test_the_preview_is_exactly_what_the_pipeline_sends(ws_a: Workspace) -> None:
    """One builder for both: the text and the lists the member is shown are the request
    the service gets for the same letter under the same preset."""
    from apps.pipeline.providers import cut
    from tests.test_pipeline_steps import FakeProvider, run

    external_with_consent(ws_a)
    choose_privacy(ws_a, "strict")
    admin = admin_of(ws_a)
    document = _letter(ws_a)
    with workspace_context(ws_a.id, actor=SYSTEM):
        Document.objects.filter(id=document.id).update(
            status=Document.Status.PROCESSING, scanned_by=admin
        )
    shown = _client(admin).get(_preview_url(ws_a, document.id)).json()
    provider = FakeProvider(
        '{"afzender": {"naam": "", "bron": "", "zekerheid": 0}, "documenttype": "", '
        '"dagtekening": {"waarde": null, "bron": null, "zekerheid": 0}, '
        '"samenvatting_b1": "", "acties": [], "factuur": null}'
    )

    run(ws_a, document, provider)

    [request] = provider.requests
    assert shown["text"] == cut(request.text)
    assert [(p["alias"], p["name"], p["also"]) for p in shown["persons"]] == [
        (c.alias, c.name, list(c.also)) for c in request.persons
    ]
    assert [(p["alias"], p["name"]) for p in shown["labels"]] == [
        (c.alias, c.name) for c in request.labels
    ]
    [row] = _log_rows(ws_a)
    assert (row.preset, row.masked_counts) == (shown["preset"], shown["masked_counts"])


def _log_rows(workspace: Workspace) -> list[AIRequestLog]:
    with workspace_context(workspace.id, actor=SYSTEM):
        return list(AIRequestLog.objects.all())


# --- Review of PR 192 (F3): a private letter's sender leaves no trace ------------------------

_QUIET_ANSWER = (
    '{"afzender": {"naam": "", "bron": "", "zekerheid": 0}, "documenttype": "", '
    '"dagtekening": {"waarde": null, "bron": null, "zekerheid": 0}, '
    '"samenvatting_b1": "", "acties": [], "factuur": null}'
)


def _private_letter_from(workspace: Workspace, sender: str) -> None:
    """A confirmed private letter with no reader: its admin may not see it."""
    from django.utils import timezone

    with workspace_context(workspace.id, actor=SYSTEM):
        Document.objects.create(
            workspace=workspace,
            client_id=uuid.uuid4(),
            page_count=1,
            ocr_text=f"Een eerdere brief van {sender}.",
            status="done",
            sender=sender,
            confirmed_at=timezone.now(),
            visibility=Document.Visibility.RESTRICTED,
        )


def test_a_private_letters_sender_is_masked_but_counted_and_previewed_nowhere(
    ws_a: Workspace, ws_b: Workspace
) -> None:
    """ws_b has a private letter from the sender its admin may not see; ws_a has none. The
    real request of ws_b masks the sender, yet the preview and the logged counts are the
    same in both: nothing tells that the private letter exists."""
    from tests.test_pipeline_privacy_presets import SENDER
    from tests.test_pipeline_steps import FakeProvider, run

    _private_letter_from(ws_b, SENDER)
    shown: dict[str, dict[str, object]] = {}
    sent: dict[str, str] = {}
    counts: dict[str, dict[str, int]] = {}
    for name, workspace in (("without", ws_a), ("with", ws_b)):
        external_with_consent(workspace)
        choose_privacy(workspace, "strict")
        admin = admin_of(workspace)
        document = _letter(workspace)
        with workspace_context(workspace.id, actor=SYSTEM):
            Document.objects.filter(id=document.id).update(
                status=Document.Status.PROCESSING, scanned_by=admin
            )
        body = _client(admin).get(_preview_url(workspace, document.id)).json()
        shown[name] = {key: body[key] for key in ("text", "masked_counts", "found_counts")}
        provider = FakeProvider(_QUIET_ANSWER)
        run(workspace, document, provider)
        [request] = provider.requests
        sent[name] = request.text
        [row] = _log_rows(workspace)
        counts[name] = row.masked_counts

    assert SENDER in sent["without"]
    assert SENDER not in sent["with"]
    assert "[AFZENDER]" in sent["with"]
    assert shown["with"] == shown["without"]
    assert counts["with"] == counts["without"]
