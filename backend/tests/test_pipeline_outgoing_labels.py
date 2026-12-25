"""Which label names go along with a letter, and how long choosing them takes (final reviews of
AI and privacy, part A). Pure: no database."""

import time
import uuid
from collections.abc import Sequence
from dataclasses import replace

import pytest

from apps.pipeline.choices import AI_TASKS, ExtractionRequest, aliased
from apps.pipeline.masking import KnownEntities, KnownPerson, MaskPolicy, Preset, dictionary
from apps.pipeline.outgoing import Letter, Outgoing, prepare

ALL = frozenset(AI_TASKS)
STRICT = MaskPolicy(Preset.STRICT)
# As the existing time bounds of the masker: generous, for CI with coverage on a shared runner.
_BOUND_SECONDS = 10.0


def _prepared(
    text: str, names: Sequence[str], known: KnownEntities, preset: str, policy: MaskPolicy
) -> Outgoing:
    persons, labels = aliased(
        [(p.person_id, p.display_name, p.variants) for p in known.persons],
        [(uuid.UUID(int=1000 + index), name) for index, name in enumerate(names)],
    )
    return prepare(Letter(ExtractionRequest(text, persons, labels), known), preset, policy, ALL)


# --- Speed ---------------------------------------------------------------------------------


def _many_senders() -> KnownEntities:
    return KnownEntities(
        persons=tuple(
            KnownPerson(uuid.UUID(int=index + 1), f"Jan Achternaam{index}", (f"J. Naam{index}",))
            for index in range(20)
        ),
        sender_names=tuple(f"Afzender{index} Dienst{index} B.V." for index in range(2000)),
        uncounted_senders=tuple(f"Hulp{index} Verlening{index}" for index in range(500)),
    )


def test_many_senders_and_labels_do_not_make_a_letter_slow() -> None:
    """The most senders and labels a letter is read with. With the forms of every sender made
    anew for each label this took more than a minute."""
    names = [f"Label nummer{index}" for index in range(100)]
    text = "Geachte heer Achternaam3,\n" + "U moet betalen vóór 1 januari 2027.\n" * 200

    started = time.perf_counter()
    out = _prepared(text, names, _many_senders(), "strict", STRICT)

    assert time.perf_counter() - started < _BOUND_SECONDS
    assert len(out.request.labels) == len(names)
    assert not out.blocked


def test_the_forms_of_the_names_are_made_once_per_pass(monkeypatch: pytest.MonkeyPatch) -> None:
    """Once for the request, once for the counts without the private senders; never per label."""
    made: list[int] = []
    real = dictionary.person_forms

    def counted(persons: Sequence[KnownPerson]) -> dictionary.PersonForms:
        made.append(len(persons))
        return real(persons)

    monkeypatch.setattr(dictionary, "person_forms", counted)

    _prepared("Beste Jan,", [f"Label {n}" for n in range(30)], _many_senders(), "strict", STRICT)

    assert made == [20, 20]


# --- What gives something away ------------------------------------------------------------

PIET = KnownPerson(uuid.UUID(int=1), "Piet Smit")
SANNE = KnownPerson(uuid.UUID(int=2), "Sanne de Bakker", ("S. Bakker-Oosterling",))
KNOWN = KnownEntities(persons=(PIET, SANNE))
LETTER = (
    "Aan de bewoners\nKerkstraat 12\n3571 KB Utrecht\n"
    "Uw klantnummer: 88412907. Dossiernummer 2026-118804. Bel 06-12345678."
)


def _kept(names: Sequence[str], preset: str, policy: MaskPolicy, text: str = LETTER) -> list[str]:
    out = _prepared(text, names, KNOWN, preset, policy)
    assert not out.blocked
    return [choice.name for choice in out.request.labels]


@pytest.mark.parametrize(
    "name",
    ["smit", "zorg smit", "dossier piet smit", "zorg piet", "sanne", "scheiding bakker",
     "zaak oosterling", "smit/2026"],
)  # fmt: skip
def test_strict_keeps_back_a_known_name_the_letter_does_not_name(name: str) -> None:
    assert _kept([name, "Zorg"], "strict", STRICT) == ["Zorg"]


def test_strict_keeps_a_label_that_only_looks_like_a_name() -> None:
    names = ["Bakkerij", "Pietluttig", "Smitsen", "Van alles", "Zaak de"]

    assert _kept(names, "strict", STRICT) == sorted(names, key=str.casefold)


@pytest.mark.parametrize(
    ("text", "name"),
    [
        (LETTER, "kerkstraat"),
        (LETTER, "Huis Kerkstraat"),
        (LETTER, "Kerkstraat 14"),
        ("Dr. Schaepmanstraat 4\n3571 KB Utrecht\nUw huis.", "huis dr schaepmanstraat"),
        ("Dr. Schaepmanstraat 4\n3571 KB Utrecht\nUw huis.", "Schaepmanstraat"),
    ],
)
def test_strict_keeps_back_the_street_of_an_address(text: str, name: str) -> None:
    assert _kept([name, "Zorg", "Straat"], "strict", STRICT, text) == ["Straat", "Zorg"]


def test_a_post_office_box_is_no_street() -> None:
    text = "Postbus 1234\n3571 KB Utrecht\nUw brief."

    assert _kept(["Postbus"], "strict", STRICT, text) == ["Postbus"]


VALUES = ["88412907", "Klant 88412907", "klant 884 129 07", "zaak 2026-118804", "kerkstraat 12"]


@pytest.mark.parametrize(("preset", "policy"), [("masked", MaskPolicy()), ("strict", STRICT)])
@pytest.mark.parametrize("name", VALUES)
def test_a_value_that_is_a_code_in_the_letter_stays_back(
    name: str, preset: str, policy: MaskPolicy
) -> None:
    assert _kept([name, "Zorg 2026"], preset, policy) == ["Zorg 2026"]


def test_masked_holds_back_no_more_than_the_values() -> None:
    """A value of another letter, a street without its number and a name in lower case: what
    Gemaskeerd leaves readable in a letter, it leaves in a label."""
    names = ["kerkstraat", "Klant 77412907", "zorg smit"]

    assert _kept(names, "masked", MaskPolicy()) == ["kerkstraat", "Klant 77412907", "zorg smit"]


def test_where_nothing_is_masked_no_label_is_held_back() -> None:
    """The own network, and Volledig: the letter itself shows all of it."""
    names = [*VALUES, "kerkstraat", "Piet Smit", "smit"]
    own_network = MaskPolicy.bsn_only()
    full = replace(own_network, named_persons_only=True)

    assert sorted(_kept(names, "full", own_network)) == sorted(names)
    assert sorted(_kept(names, "full", full)) == sorted(names)
