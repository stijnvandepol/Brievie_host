"""Which label names go along with a letter, and how long choosing them takes (final reviews of
AI and privacy, part A). Pure: no database."""

import time
import uuid
from collections.abc import Sequence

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
