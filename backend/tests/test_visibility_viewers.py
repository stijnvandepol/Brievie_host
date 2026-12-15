"""`viewers()` answers "who sees this letter" with the policy's own condition (S 4.9.1)."""

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from django.utils import translation

from apps.documents.models import Document
from apps.documents.visibility import viewer_reasons, viewers
from apps.people.models import PostGrant
from apps.workspaces.context import SYSTEM
from tests.post_grants_support import expire_raw, piet_gives_hans
from tests.visibility_support import ALL_16_STATES, Office, as_actor, office


@pytest.mark.parametrize("state", ALL_16_STATES)
def test_viewers_equal_the_policy_for_every_actor_and_letter(state: dict[str, bool]) -> None:
    o: Office = office()
    o.state(**state)
    seen_by = {name: o.visible(user.id) for name, user in o.users.items()}

    with as_actor(o.workspace, SYSTEM):
        answer = viewers([d.id for d in o.letters.values()])

    for letter, document in o.letters.items():
        expected = {u.id for name, u in o.users.items() if letter in seen_by[name]}
        assert answer[document.id] == expected, (state, letter)


def test_viewers_of_nothing_is_empty() -> None:
    o = office()
    with as_actor(o.workspace, SYSTEM):
        assert viewers([]) == {}


def test_viewer_reasons_grant_line() -> None:
    """Toegang tot je post (spec 2026-12-09 S 8.1): "Piet gaf toegang tot 12 januari", the
    end's day in the Netherlands; a day picked in a client ends at its last moment (M10).
    Without an end: "Piet gaf toegang". In English, in English."""
    o = office()
    end = datetime(2099, 1, 12, 23, 59, 59, tzinfo=ZoneInfo("Europe/Amsterdam"))
    grant = piet_gives_hans(o, ends_at=end)
    with as_actor(o.workspace, SYSTEM):
        letter = Document.objects.get(id=o.letters["own_piet"].id)
        assert viewer_reasons(letter)[o.hr.id] == ["Piet gaf toegang tot 12 januari"]
        with translation.override("en"):
            assert viewer_reasons(letter)[o.hr.id] == ["Piet gave access until 12 January"]
        PostGrant.objects.filter(id=grant.id).update(ends_at=None)
        assert viewer_reasons(letter)[o.hr.id] == ["Piet gaf toegang"]
        # Piet's own line is unchanged.
        assert viewer_reasons(letter)[o.plain.id] == ["op naam van Piet"]
    expire_raw(o, grant)
    with as_actor(o.workspace, SYSTEM):
        assert o.hr.id not in viewer_reasons(letter)
