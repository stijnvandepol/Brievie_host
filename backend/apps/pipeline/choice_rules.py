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
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Final
from uuid import UUID

from apps.common.text import Prepared, find_all_phrases, find_phrase, normalise, prepare
from apps.people.matching import PersonNames, match_addressees
from apps.pipeline.initials import by_initial, letters
from apps.pipeline.masking import Category, KnownEntities, KnownPerson, MaskPolicy, mask_text
from apps.pipeline.masking.dictionary import is_month_beside_digits, name_context, name_forms
from apps.pipeline.masking.lists import without_legal_form
from apps.pipeline.subjects import SUBJECTS, join_broken, subjects_in

# A sender counts within this many characters: not only in the first block, as many
# letters start with the address of the reader.
SENDER_REACH: Final[int] = 1_000
# Up to this length a sender's name is a piece of ordinary Dutch as well ("ING" and "ing.",
# "NS" and "ns"): it counts only as the administrator typed it, or in capitals.
_SHORT_SENDER: Final[int] = 3
# The same for the name of a person or department of one word ("HR", "Bo").
_SHORT_NAME: Final[int] = 2

# Only names: with the other categories on, a name inside an address or an e-mail address
# is masked as part of that and stands for nobody.
_NAMES_ONLY: Final = MaskPolicy(categories=frozenset({Category.NAMES}))

# A word glued to a number, as in "12-Mei-2027" or "mei/2027".
_AFTER_NUMBER = re.compile(r"(?<=[0-9])[-/.]([^\W\d_]{3,9})(?![^\W\d_])")
_BEFORE_YEAR = re.compile(r"(?<![^\W\d_])([^\W\d_]{3,9})[-/.](?=(?:19|20)[0-9]{2}(?![0-9]))")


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
    if choices.senders and _is_from_one_of(facts, choices.senders):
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
    or first name nobody else has; or by a surname with an initial that fits. "Eva de Vries,
    J. Jansen" counts for Jan de Vries too, as a list of names reads like a surname with its
    initial behind it: accepted, it only keeps more at home.
    """
    text = _with_spaced_dates(text)
    return _by_whole_name(text, persons) | _by_own_name(text, persons) | by_initial(text, persons)


def share_a_name(one: Sequence[str], other: Sequence[str]) -> bool:
    """Whether two persons with these names (`PersonNames.names`) have a surname, a part of it,
    a first name or a whole name in common: such a name counts less for each of them. As the
    masker takes names apart, which `_by_own_name` goes by."""
    return not _name_parts(one).isdisjoint(_name_parts(other))


def _name_parts(names: Sequence[str]) -> frozenset[str]:
    if not names:
        return frozenset()
    nobody = UUID(int=0)
    forms = name_forms([KnownPerson(nobody, names[0], tuple(names[1:]))])
    parts = (letters(form.phrase) for form in forms)
    # Not the number of "Jan Bakker (2)".
    return frozenset(part for part in parts if not part.isdigit())


def _with_spaced_dates(text: str) -> str:
    """`text`, as long as it was, with "12-Mei-2027" as "12 Mei 2027": a date, no name."""

    def spaced(match: re.Match[str]) -> str:
        written = match.group()
        return re.sub(r"[-/.]", " ", written) if _is_month(match[1]) else written

    return _BEFORE_YEAR.sub(spaced, _AFTER_NUMBER.sub(spaced, text))


def _is_one_word(name: str) -> bool:
    return " " not in normalise(name)


def _has_capital(written: str) -> bool:
    return next((char for char in written if char.isalpha()), "").isupper()


def _by_whole_name(text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]:
    """By a name as the workspace has it. One of a single word ("Mei", "Roos") is often an
    ordinary word too: it needs a capital, or a salutation, title or initial right before it
    ("Beste roos,"), and may not be the month of a date. One of two characters ("HR", "Bo") counts
    only as stored or in capitals, one in a script without capitals wherever it stands."""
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
    length = len(normalise(name))
    if length < _SHORT_NAME:
        return False
    # One way of writing in both: no upper and lower case.
    caseless = all(char.title() == char.lower() for char in name)

    def counts(start: int, end: int) -> bool:
        written = text[start:end]
        if caseless:
            return True
        if length == _SHORT_NAME:
            return _as_typed_or_capitals(written, name)
        return (
            _has_capital(written) or name_context(text, start, frozenset())
        ) and not is_month_beside_digits(text, start, end)

    return any(counts(*span) for span in find_all_phrases(prepared, name, whole_words=True))


def _as_typed_or_capitals(written: str, name: str) -> bool:
    """How a short name counts, which is a piece of ordinary Dutch as well: "HR", not "hr."."""
    return written.isupper() or unicodedata.normalize("NFC", written) == unicodedata.normalize(
        "NFC", name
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
    masked = mask_text(text, known, _NAMES_ONLY)
    one_word = {
        person.person_id: {letters(name) for name in person.names if _is_one_word(name)}
        for person in persons
    }
    found: set[UUID] = set()
    for person_id, tag in masked.person_tags.items():
        entry = masked.tag_map.entry(tag)
        # The masker takes a name of one word in any case ("een roos"), and so hides more
        # than the letter names.
        if entry is not None and any(
            letters(written) not in one_word[person_id]
            or (_has_capital(written) and not _is_month(written))
            for written in entry.surfaces
        ):
            found.add(person_id)
    return frozenset(found)


def _is_month(word: str) -> bool:
    """Whether `word` can be the month of a date. The tag does not say where it stood, so
    `_by_whole_name`, which does know, judges these."""
    return is_month_beside_digits(f"1 {word}", 2, 2 + len(word))


# --- Senders ------------------------------------------------------------------------------


def names_sender(text: str, sender: str) -> bool:
    """Whether the first `SENDER_REACH` characters of `text` name `sender`: whole words,
    without its legal form, in any case, but a short name only as it was typed
    or in capitals. A name that a hyphen breaks at the end of a line counts too."""
    return _names_sender(_head(text), sender)


@dataclass(frozen=True)
class _Head:
    """The part of a letter that may name a sender, normalised once for every sender: as it
    is, and with the words that a line breaks in one piece ("Belasting-/dienst"), also with
    their hyphen ("Coca-/Cola")."""

    forms: tuple[Prepared, ...] = field(repr=False)
    # Whether the letter goes on: then the last character only tells whether a word ends there.
    is_cut: bool


def _head(text: str) -> _Head:
    top = text[: SENDER_REACH + 1]
    forms = dict.fromkeys((top, join_broken(top), join_broken(top, "-")))
    return _Head(tuple(prepare(form) for form in forms), len(top) > SENDER_REACH)


def _names_sender(head: _Head, sender: str) -> bool:
    # The name as typed, so with its capitals, without the legal form.
    bare = find_phrase(sender, without_legal_form(sender), whole_words=True)
    if bare is None:
        return False
    name = unicodedata.normalize("NFC", sender[bare[0] : bare[1]])
    short = len(name) <= _SHORT_SENDER
    return any(
        end <= len(form.original) - head.is_cut
        and (not short or _as_typed_or_capitals(form.original[start:end], name))
        for form in head.forms
        for start, end in find_all_phrases(form, name, whole_words=True)
    )


def _is_from_one_of(facts: LetterFacts, senders: Sequence[str]) -> bool:
    """Whether the top of the letter names one of `senders`."""
    head = _head(facts.text)
    return any(_names_sender(head, sender) for sender in senders)
