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
from apps.pipeline.masking import Category, KnownEntities, KnownPerson, MaskPolicy, mask_text
from apps.pipeline.masking.dictionary import (
    PARTICLES,
    initials_start,
    is_month_beside_digits,
    name_context,
    surname_first_end,
    surname_halves,
    surname_of,
)
from apps.pipeline.masking.lists import without_legal_form
from apps.pipeline.masking.names import TITLE_WORDS
from apps.pipeline.subjects import SUBJECTS, subjects_in

# A sender counts within this many characters: not only in the first block, as many
# letters start with the address of the reader.
SENDER_REACH: Final[int] = 1_000
# Up to this length a sender's name is a piece of ordinary Dutch as well ("ING" and "ing.",
# "NS" and "ns"): it counts only as the administrator typed it.
_SHORT_SENDER: Final[int] = 3

# Only names: with the other categories on, a name inside an address or an e-mail address
# is masked as part of that and stands for nobody.
_NAMES_ONLY: Final = MaskPolicy(categories=frozenset({Category.NAMES}))

# A word glued to a number, as in "12-Mei-2027" or "mei/2027".
_AFTER_NUMBER = re.compile(r"(?<=[0-9])[-/.]([^\W\d_]{3,9})(?![^\W\d_])")
_BEFORE_YEAR = re.compile(r"(?<![^\W\d_])([^\W\d_]{3,9})[-/.](?=(?:19|20)[0-9]{2}(?![0-9]))")

# --- What may stand around a surname. Every quantifier is bounded.
_ANY_SPACE = re.compile(r"\s")
# Between two letters of a surname: a line break, a hyphen, spaces ("de Vr-\nies").
_INSIDE = r"[\s.'\u2019-]{0,6}"
_PARTICLE = "(?:" + "|".join(sorted(map(re.escape, PARTICLES), key=len, reverse=True)) + ")"
# The other half of a double name: "Bakker-de Vries", "de Vries-van den Berg".
_HALF = rf"(?:(?i:{_PARTICLE})\s{{1,2}}){{0,3}}[^\W\d_]{{2,40}}"
_HALF_BEFORE = re.compile(rf"(?<![^\W_]){_HALF} ?- ?$")
_HALF_AFTER = re.compile(rf" ?- ?{_HALF}(?![^\W_])")
_HALF_REACH = 70
# An initial of more letters: "Th.", "Chr.", "TH.".
_LONG_BEFORE = re.compile(r"(?<![^\W_])([A-Z][A-Za-z]{1,3})\. {0,2}$")
_LONG_AFTER = re.compile(r", {1,2}([A-Z][A-Za-z]{1,3})\.")
_LONG_REACH = 7
_WORD_AFTER = re.compile(r", {1,2}([A-Z][\w'\u2019-]{1,40})(?![\w.])")
# A lower-case letter with a dot reads as an initial ("j. de vries"), but not in these: "t.a.v.
# de Vries" says nothing about Theo. The last ones may be initials too, so they give way only
# to the initial that follows them.
_DOTTED = re.compile(r"(?<![^\W_])[a-z](?=\.)")
_ABBREVIATION = re.compile(
    r"(?<![\w.])(?:(?:t\. ?a\. ?v|t\.n\.v|t\.b\.v|t\.o\.v|n\.a\.v|m\.b\.t|i\.v\.m|o\.v\.v|d\.m\.v"
    r"|a\.u\.b)\.|(?:p\.a|o\.a|c\.q|i\.o|b\.v|n\.v)\.(?=\s{1,2}[a-z]\.))",
    re.IGNORECASE,
)
# Marks the end of a first name written in full: "Jan" is Jan, not Janneke.
_WHOLE = "|"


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
    or first name nobody else has; or by a surname with an initial that fits. "Eva de Vries,
    J. Jansen" counts for Jan de Vries too, as a list of names reads like a surname with its
    initial behind it: accepted, it only keeps more at home.
    """
    text = _with_spaced_dates(text)
    return _by_whole_name(text, persons) | _by_own_name(text, persons) | _by_initial(text, persons)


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
    ("Beste roos,"), and may not be the month of a date."""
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
        (_has_capital(text[start:end]) or name_context(text, start, frozenset()))
        and not is_month_beside_digits(text, start, end)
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
    masked = mask_text(text, known, _NAMES_ONLY)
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
    letter = _Letter(text)
    # Once per surname: a family shares it.
    beside: dict[str, frozenset[str]] = {}
    found: set[UUID] = set()
    for person in persons:
        firsts = [_letters(name.split()[0]) + _WHOLE for name in person.names if name.split()]
        for surname in _surnames(person.names):
            needle = normalise(surname)
            if needle not in beside:
                beside[needle] = letter.beside(surname)
            if any(first.startswith(initial) for first in firsts for initial in beside[needle]):
                found.add(person.person_id)
                break
    return frozenset(found)


def _surnames(names: Sequence[str]) -> list[str]:
    """Every surname in `names`, the halves of a double one too."""
    surnames = [surname for name in names if (surname := surname_of(name)) is not None]
    return [part for surname in surnames for part in (surname, *surname_halves(surname))]


def _spelled(name: str) -> str:
    """A pattern for `name` as a whole, in any case, however a line breaks it."""
    return rf"(?<![^\W_])(?i:{_INSIDE.join(map(re.escape, _letters(name)))})(?![^\W_])"


class _Letter:
    """A letter, ready to read the initials beside a surname."""

    def __init__(self, text: str) -> None:
        # Without accents, but in the case of the letter: "\u00c9." is an E.
        plain = "".join(
            char
            for char in unicodedata.normalize("NFKD", text)
            if not unicodedata.combining(char) and unicodedata.category(char) != "Cf"
        ).replace("\u00df", "ss")
        # As written, and with "j." as "J." and without abbreviations. Both count: "P.A." is
        # "per adres" or Pieter Adriaan.
        bare = _ABBREVIATION.sub(lambda match: "|" * len(match.group()), plain)
        raised = _DOTTED.sub(lambda match: match.group().upper(), bare)
        self._plain = plain
        self._readings = [(view, _ANY_SPACE.sub(" ", view)) for view in (plain, raised)]

    def beside(self, surname: str) -> frozenset[str]:
        """The first initial (or the whole first name) at every place `surname` stands with
        one, folded."""
        initials: set[str] = set()
        words = surname.split()
        lead = 0
        while lead < len(words) - 1 and words[lead].casefold() in PARTICLES:
            lead += 1
        # A letter may put the particle last: "VRIES, J. DE".
        spellings: list[tuple[str, re.Pattern[str] | None]] = [(surname, None)]
        if lead:
            particles = re.compile(r"\s{0,2}" + _spelled(" ".join(words[:lead])))
            spellings.append((" ".join(words[lead:]), particles))
        for spelling, last in spellings:
            if not _letters(spelling):
                continue
            for match in re.finditer(_spelled(spelling), self._plain):
                start, end = match.span()
                # The apostrophe of "'t Hof" belongs to the name.
                start -= self._plain[start - 1 : start] in ("'", "\u2019")
                for view, one_line in self._readings:
                    # Initials may stand on the line before. After a comma they may not: a
                    # new sentence starts below "Geachte familie De Vries,".
                    if last is None:
                        initials |= _initials_before(one_line, start)
                    initials |= {
                        initial
                        for initial, stop in _initials_after(view, end)
                        if last is None or last.match(view, stop)
                    }
        return frozenset(initials - {"", _WHOLE})


def _initials_before(text: str, start: int) -> set[str]:
    """The first of the initials right before `start`, or before the other half of a double
    name that ends there."""
    starts = [start]
    half = _HALF_BEFORE.search(text, max(0, start - _HALF_REACH), start)
    if half is not None:
        starts.append(half.start())
    found: set[str] = set()
    for name_start in starts:
        begin = name_start
        # Read back four at a time; between two surnames every initial is read once.
        while (earlier := initials_start(text, begin)) < begin:
            begin = earlier
        if begin < name_start:
            found.add(_letters(text[begin]))
        longer = _LONG_BEFORE.search(text, max(0, begin - _LONG_REACH), begin)
        if longer is not None and not _is_title(longer[1]):
            found.add(_letters(longer[1]))
    return found


def _initials_after(text: str, end: int) -> list[tuple[str, int]]:
    """The first of the initials, or the whole first name, after a comma behind `end` or
    behind the other half of a double name; each with where it stops."""
    ends = [end]
    half = _HALF_AFTER.match(text, end)
    if half is not None:
        ends.append(half.end())
    found: list[tuple[str, int]] = []
    for name_end in ends:
        stop = surname_first_end(text, name_end, None)
        if stop is not None:
            found.append((_letters(text[name_end:stop])[:1], stop))
        longer = _LONG_AFTER.match(text, name_end)
        if longer is not None and not _is_title(longer[1]):
            found.append((_letters(longer[1]), longer.end()))
        word = _WORD_AFTER.match(text, name_end)
        if word is not None:
            found.append((_letters(word[1]) + _WHOLE, word.end()))
    return found


def _is_title(word: str) -> bool:
    return f"{word.casefold()}." in TITLE_WORDS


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
