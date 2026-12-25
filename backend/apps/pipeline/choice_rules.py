"""Whether a letter meets one of the choices "Nooit naar AI": pure, no database, no AI.

A choice names a person, a sender, a subject or the scan folder. This module only judges;
who made a choice and what follows from it is decided elsewhere.

It catches rather than spares: a letter kept home by mistake costs a summary, a missed
one goes to a service. One thing it spares on purpose: a surname or first name that
several persons share says nothing about one of them, else one choice stops the post of
the whole family.
"""

import re
import unicodedata
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace
from typing import Final
from uuid import UUID

from apps.common.text import Prepared, find_all_phrases, find_phrase, normalise, prepare
from apps.people.matching import PersonNames, match_addressees
from apps.pipeline.masking import KnownEntities, KnownPerson, MaskPolicy, mask_text
from apps.pipeline.masking.dictionary import (
    given_name_of,
    initials_start,
    is_month_beside_digits,
    surname_first_end,
    surname_halves,
    surname_of,
)
from apps.pipeline.masking.lists import without_legal_form
from apps.pipeline.subjects import SUBJECTS, subjects_in

# A sender counts within this many characters: not only in the first block, as many
# letters start with the address of the reader.
SENDER_REACH: Final[int] = 1_000
# Up to this length a sender's name is a piece of ordinary Dutch as well ("ING" and "ing.",
# "NS" and "ns"): it counts only as the administrator typed it.
_SHORT_SENDER: Final[int] = 3

_ANY_SPACE = re.compile(r"\s")


@dataclass(frozen=True)
class Choices:
    """What the workspace keeps from every AI."""

    person_ids: frozenset[UUID] = frozenset()
    senders: tuple[str, ...] = field(default=(), repr=False)
    subjects: frozenset[str] = frozenset()
    scan_folder: bool = False


@dataclass(frozen=True)
class LetterFacts:
    """What is known of a letter before anything is sent."""

    text: str = field(repr=False)
    from_scan_folder: bool
    addressee_ids: frozenset[UUID]
    sender: str = field(default="", repr=False)  # only once a person confirmed it


def kept_by(facts: LetterFacts, choices: Choices, named: Callable[[], frozenset[UUID]]) -> str:
    """The first choice that holds for the letter, or "": `person`, `sender`,
    `subject_health`, `subject_debt`, `subject_justice`, `scan_folder`, in that order.

    `named` gives `named_persons` of the letter. That is the expensive part, so it is asked
    only when a person stands among the choices.
    """
    if choices.person_ids and (
        choices.person_ids & facts.addressee_ids or choices.person_ids & named()
    ):
        return "person"
    if any(_is_from(facts, sender) for sender in choices.senders):
        return "sender"
    if choices.subjects:
        about = choices.subjects & subjects_in(facts.text)
        for subject in SUBJECTS:
            if subject in about:
                return f"subject_{subject}"
    if choices.scan_folder and facts.from_scan_folder:
        return "scan_folder"
    return ""


# --- Persons ------------------------------------------------------------------------------


def named_persons(text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]:
    """Who of `persons` the letter names. `persons` is everybody the workspace knows,
    archived ones included: the others tell which names are shared.

    A person counts by a whole name or a written variant, whoever shares it; by a surname
    or first name nobody else has; or by a surname with an initial that fits.
    """
    return _by_whole_name(text, persons) | _by_own_name(text, persons) | _by_initial(text, persons)


def _is_one_word(name: str) -> bool:
    return " " not in normalise(name)


def _has_capital(written: str) -> bool:
    return next((char for char in written if char.isalpha()), "").isupper()


def _by_whole_name(text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]:
    """By a name as the workspace has it. One of a single word ("Mei", "Roos") is often an
    ordinary word too: it needs a capital and may not be the month of a date."""
    longer = [
        replace(person, names=tuple(name for name in person.names if not _is_one_word(name)))
        for person in persons
    ]
    found = {match.person_id for match in match_addressees(text, longer)}
    prepared = prepare(text)
    for person in persons:
        if any(_stands_alone(prepared, name) for name in person.names if _is_one_word(name)):
            found.add(person.person_id)
    return frozenset(found)


def _stands_alone(prepared: Prepared, name: str) -> bool:
    text = prepared.original
    return len(normalise(name)) >= 3 and any(
        _has_capital(text[start:end]) and not is_month_beside_digits(text, start, end)
        for start, end in find_all_phrases(prepared, name, whole_words=True)
    )


def _by_own_name(text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]:
    """By a name only one person can have, as the masker reads the letter: it gives such a
    name the tag of that person, and a shared one a tag of its own."""
    known = KnownEntities(
        persons=tuple(
            KnownPerson(person.person_id, person.names[0], person.names[1:])
            for person in persons
            if person.names
        )
    )
    masked = mask_text(text, known, MaskPolicy())
    one_word = {
        person.person_id: {_letters(name) for name in person.names if _is_one_word(name)}
        for person in persons
    }
    found: set[UUID] = set()
    for person_id, tag in masked.person_tags.items():
        entry = masked.tag_map.entry(tag)
        # The masker takes a name of one word in any case ("een roos"), and so hides more
        # than the letter names.
        if entry is not None and any(
            _letters(written) not in one_word[person_id]
            or (_has_capital(written) and not _is_month(written))
            for written in entry.surfaces
        ):
            found.add(person_id)
    return frozenset(found)


def _letters(value: str) -> str:
    return "".join(char for char in normalise(value) if char.isalnum())


def _is_month(word: str) -> bool:
    """Whether `word` can be the month of a date. The tag does not say where it stood, so
    `_by_whole_name`, which does know, judges these."""
    return is_month_beside_digits(f"1 {word}", 2, 2 + len(word))


def _by_initial(text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]:
    """By a surname, or half of a double one, with initials before it ("J.P. de Vries") or
    initials or the first name after a comma ("DE VRIES, J."). The first initial decides."""
    # Without accents, but in the case of the letter: "É." is an E.
    plain = "".join(
        char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char)
    )
    prepared = prepare(plain)
    # Initials may stand on the line before. After a comma they may not: a new sentence
    # starts below "Geachte familie De Vries,".
    one_line = _ANY_SPACE.sub(" ", plain)
    # Once per surname: a family shares it.
    places: dict[str, list[tuple[int, int, str]]] = {}
    found: set[UUID] = set()
    for person in persons:
        fitting = {_first_letter(name) for name in person.names} - {""}
        for surname, given in _surnames(person.names):
            needle = normalise(surname)
            if needle not in places:
                places[needle] = [
                    (start, end, _initial_before(one_line, start))
                    for start, end in find_all_phrases(prepared, surname, whole_words=True)
                ]
            if any(
                before in fitting or _initial_after(plain, end, given) in fitting
                for _start, end, before in places[needle]
            ):
                found.add(person.person_id)
                break
    return frozenset(found)


def _surnames(names: Iterable[str]) -> Iterator[tuple[str, str | None]]:
    """Every surname in `names`, halves of a double one too, with the first name beside it."""
    for name in names:
        surname = surname_of(name)
        if surname is not None:
            given = given_name_of(name)
            for part in (surname, *surname_halves(surname)):
                yield part, given


def _first_letter(value: str) -> str:
    return next((char for char in normalise(value) if char.isalpha()), "")


def _initial_before(text: str, start: int) -> str:
    """The first of the initials right before `start`, folded, or ""."""
    begin = start
    # Read back four at a time; between two surnames every initial is read once.
    while (earlier := initials_start(text, begin)) < begin:
        begin = earlier
    return _first_letter(text[begin]) if begin < start else ""


def _initial_after(text: str, end: int, given: str | None) -> str:
    """The first letter of the initials, or of the first name `given`, after a comma right
    behind `end`, folded, or ""."""
    stop = surname_first_end(text, end, given)
    return "" if stop is None else _first_letter(text[end:stop])


# --- Senders ------------------------------------------------------------------------------


def names_sender(text: str, sender: str) -> bool:
    """Whether the first `SENDER_REACH` characters of `text` name `sender`: whole words,
    without its legal form, in any case, but a short name only as it was typed."""
    # The name as typed, so with its capitals, without the legal form.
    bare = find_phrase(sender, without_legal_form(sender), whole_words=True)
    if bare is None:
        return False
    name = unicodedata.normalize("NFC", sender[bare[0] : bare[1]])
    exact = len(name) <= _SHORT_SENDER
    # One character more, to see whether the last word ends there.
    return any(
        end <= SENDER_REACH and (not exact or unicodedata.normalize("NFC", text[start:end]) == name)
        for start, end in find_all_phrases(text[: SENDER_REACH + 1], name, whole_words=True)
    )


def _is_from(facts: LetterFacts, sender: str) -> bool:
    """Whether the letter comes from `sender`: named at its top, or confirmed by a person,
    wherever the letter names it."""
    if names_sender(facts.text, sender) or names_sender(facts.sender, sender):
        return True
    confirmed = without_legal_form(facts.sender)
    return confirmed != "" and confirmed == without_legal_form(sender)
