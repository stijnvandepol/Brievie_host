"""Layer 1: what the workspace already knows, found in the letter.

Persons are found by every form the workspace has for them (display name and the
variants members typed) through `apps.common.text.find_all_phrases`: accents and case
ignored, whole words only, a line break inside a name allowed. Two forms are derived
from each name: the surname ("de Vries" of "Jan de Vries", also of each variant) and the
given name ("Jan"). A derived surname or given name counts where the letter writes it with
a capital; a surname of more than one word ("de Vries") counts in any case. A single
word of a surname counts with a capital ("Groot", "GROOT") or, in lower case, only right
after name context: a salutation or title ("dhr.", "geachte", "t.a.v."), initials or a
known given name ("dhr. groot", "j. bakker"); "een groot bedrag" stays as written. A
whole name and a one-word name the workspace typed count in any case. This is what the
guard stops: everything it would flag is masked, as a block costs the whole letter. A
month word beside a day or a year ("1 Jan 2027") is a date, never a name, and a derived
form gives way to a date or an amount. A name split by spaces, hyphens or a line break
("Jan de Vr-\\nies") is found as well. Each half of a double surname counts as a surname
("mevrouw Jansen", "A.M. van den Berg" for "van den Berg-Jansen"), and a name word of two
letters ("Jo", "Ng") only whole, with a capital, right after name context ("Beste Jo,").
Initials before a surname, with or without dots ("J.P. de Vries", "J de Vries",
"DE HEER J DE VRIES"), are masked with it, and so is a comma with initials or the given
name after it ("BAKKER, P.", "Bakker, Pieter"). A given name and a surname word of one person
right beside each other count in any case ("bakker, pieter", "bakker pieter"). A form
that belongs to more than one person (two members of one family share a surname) gets a
tag of its own, never the tag of one of them.

The guard (`apps.pipeline.masking.guard`) looks for the same forms with its own, looser
comparison; what it finds and this layer does not, blocks the letter.

Known IBANs and customer numbers are compared without spaces, dots and hyphens, so
"NL91 ABNA 0417 1643 00" and "NL91ABNA0417164300" are the same value.
"""

import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import IntEnum
from types import MappingProxyType
from uuid import UUID

from apps.common.text import Prepared, find_all_phrases, normalise
from apps.pipeline.masking.spans import Rank, Span
from apps.pipeline.masking.tags import TagKind
from apps.pipeline.masking.values import KnownPerson

MIN_FORM_LENGTH = 3
# A name word of two letters ("Jo", "Ad", "Li", "Ng") counts only whole, with a capital,
# right after name context ("Beste Jo,", "Geachte heer Ng,", "dhr. E. Ng").
SHORT_FORM_LENGTH = 2

PARTICLES = frozenset(
    {"van", "de", "der", "den", "ter", "ten", "te", "het", "'t", "in", "op", "la", "le",
     "du", "von", "vande", "vander", "d'"}
)  # fmt: skip

# Between the characters of a printed number: at most two of these.
_NUMBER_GAPS = frozenset(" .-/\u00a0\u2009\u202f")
_MIN_NUMBER_LENGTH = 4
_ADDRESS_PARTS = re.compile(r"[,;\n]")
_POSTCODE_PART = re.compile(r"[1-9][0-9]{3}[ \u00a0]{0,2}[A-Za-z]{2}")
# A house-number addition the letter may print after a known street and number ("12 III",
# "12-3hg", "12bis"): masked with it.
_ADDITION = re.compile(
    r"(?:[A-Za-z]{1,3}\b| (?:[A-Z]{1,3}|hs|bis|zw|rd)\b|[-/][0-9A-Za-z]{1,5})(?![0-9A-Za-z])"
)


class Shape(IntEnum):
    """How much proof a form needs in the letter; lower is more lenient."""

    FULL = 0  # more than one word: a whole-word match is enough
    SINGLE = 1  # one word the workspace typed: any case
    SURNAME = 2  # derived: one word needs a capital or name context, more words any case
    GIVEN = 3  # derived: needs a capital, loses to a date or an amount
    WORD = 4  # one word of a surname: a capital or name context ("dhr. bakker")
    SHORT = 5  # a name word of two letters: whole, a capital and name context ("Beste Jo,")


@dataclass(frozen=True, slots=True)
class NameForm:
    phrase: str
    shape: Shape
    person_ids: frozenset[UUID]


def surname_of(display_name: str) -> str | None:
    """The surname of a Dutch name: from the first particle after the given name ("de
    Vries" of "Jan de Vries"), else the last word. None for a one-word name."""
    words = display_name.split()
    if len(words) < 2:
        return None
    for index in range(1, len(words) - 1):
        if words[index].casefold() in PARTICLES:
            return " ".join(words[index:])
    return words[-1]


def given_name_of(display_name: str) -> str | None:
    """The first word of a name of two or more words, unless it is an initial."""
    words = display_name.split()
    if len(words) < 2 or "." in words[0] or len(words[0]) < MIN_FORM_LENGTH:
        return None
    return words[0]


def is_short_word(word: str) -> bool:
    """A name word of two letters that is no particle ("Jo", "Li", "Ng"; not "de")."""
    return len(word) == SHORT_FORM_LENGTH and word.isalpha() and word.casefold() not in PARTICLES


def surname_halves(surname: str) -> list[str]:
    """The halves of a double surname joined by a hyphen: "van den Berg" and "Jansen" of
    "van den Berg-Jansen", "Van Dijk" and "de Groot" of "Van Dijk-de Groot"."""
    if "-" not in surname:
        return []
    return [half.strip() for half in surname.split("-") if half.strip()]


def name_forms(persons: Sequence[KnownPerson]) -> list[NameForm]:
    """Every form to look for, once per normalised form, with the persons it may mean."""
    table: dict[tuple[str, bool], tuple[str, Shape, set[UUID]]] = {}

    def add(phrase: str, shape: Shape, person_id: UUID) -> None:
        needle = normalise(phrase)
        if len(needle) < MIN_FORM_LENGTH and shape is not Shape.SHORT:
            return
        if " " not in needle and shape is Shape.FULL:
            shape = Shape.SINGLE
        # A surname word is looked for apart: it must not take the place of the surname
        # form that masks the initials with it.
        slot = (needle, shape is Shape.WORD)
        known = table.get(slot)
        if known is None:
            table[slot] = (phrase, shape, {person_id})
        else:
            known[2].add(person_id)
            table[slot] = (known[0], min(known[1], shape), known[2])

    for person in persons:
        for phrase in (person.display_name, *person.variants):
            add(phrase, Shape.FULL, person.person_id)
        for phrase in (person.display_name, *person.variants):
            surname = surname_of(phrase)
            if surname is not None:
                add(surname, Shape.SURNAME, person.person_id)
                # Each half of a double surname is a surname of its own ("mevrouw Jansen",
                # "A.M. van den Berg" for "Anne-Marie van den Berg-Jansen").
                for half in surname_halves(surname):
                    add(half, Shape.SURNAME, person.person_id)
        for phrase in (person.display_name, *person.variants):
            given = given_name_of(phrase)
            if given is not None:
                add(given, Shape.GIVEN, person.person_id)
                # Each half of a double given name is a given name ("Beste Marie," for
                # "Anne-Marie").
                for half in given.split("-") if "-" in given else []:
                    add(half, Shape.GIVEN, person.person_id)
            for word, shape in _word_forms(phrase):
                add(word, shape, person.person_id)
    return [NameForm(phrase, shape, frozenset(ids)) for phrase, shape, ids in table.values()]


def _word_forms(phrase: str) -> Iterator[tuple[str, Shape]]:
    """The single words of a name: each word after the first (and each part of it around
    a hyphen) that is no particle, and every word of two letters."""
    words = [word.strip(".,'") for word in phrase.split()]
    for word in words[1:] if len(words) > 1 else []:
        for part in dict.fromkeys([word, *word.split("-")]):
            # "Vander" is a word of the name for the guard, so for this layer too.
            if part.casefold() not in PARTICLES or part.casefold() in ("vande", "vander"):
                yield part, Shape.WORD
    for word in words:
        for part in word.split("-"):
            if is_short_word(part):
                yield part, Shape.SHORT


def initials_start(text: str, start: int) -> int:
    """Where initials written just before `start` begin ("J.P. ", "J. P. ", "J.P.", or
    without dots "J " and "J P "), or `start` itself. Reads back at most four initials;
    one without a dot needs a space after it."""
    position = start
    for _ in range(4):
        cursor = position
        spaces = 0
        while cursor > 0 and text[cursor - 1] == " " and spaces < 2:
            cursor -= 1
            spaces += 1
        dotted = cursor >= 2 and text[cursor - 1] == "."
        letter = cursor - 2 if dotted else cursor - 1
        is_initial = (
            letter >= 0
            and (dotted or spaces > 0)
            and text[letter].isupper()
            and (letter == 0 or not text[letter - 1].isalpha())
        )
        if not is_initial:
            break
        position = letter
    return position


# A comma and initials after a surname ("BAKKER, P.", "Bakker, P.J.", "Bakker, P").
_INITIALS_AFTER = re.compile(
    r",[ \u00a0]{1,2}(?:[A-Z]\.[ ]?){1,4}|,[ \u00a0]{1,2}[A-Z]"
    # No initial but the start of a name: "É" (decomposed), "D'Arcy", "A-lin".
    r"(?![\w.\u0300-\u036f'\u2019\-])"
)
_CAPITAL_AFTER = re.compile(r",[ \u00a0]{1,2}[A-Z](?![^\W\d_])")
_COMMA_GAP = re.compile(r",[ \u00a0]{1,2}")


def surname_first_end(text: str, end: int, given: str | None) -> int | None:
    """Where a surname written first ends with what follows it: a comma and initials,
    or a comma and the person's given name; None when neither follows."""
    initials = _INITIALS_AFTER.match(text, end)
    if initials is not None:
        return initials.end() - (1 if initials.group().endswith(" ") else 0)
    gap = _COMMA_GAP.match(text, end)
    if gap is None or given is None:
        return None
    after = gap.end() + len(given)
    word = text[gap.end() : after]
    glued = after < len(text) and text[after].isalpha()
    if normalise(word) == normalise(given) and word[:1].isupper() and not glued:
        return after
    return None


def _capitalised(text: str, start: int, end: int, *, last_word: bool) -> bool:
    words = text[start:end].split()
    word = words[-1] if last_word else words[0]
    letter = next((char for char in word if char.isalpha()), "")
    return letter.isupper()


_MONTH_WORDS = frozenset({
    "januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september",
    "oktober", "november", "december", "jan", "feb", "mrt", "apr", "jun", "jul", "aug", "sep",
    "sept", "okt", "nov", "dec",
})  # fmt: skip
# A day (1 to 31, a whole number) right before the month word, or a year right after it.
_DAY_BEFORE = re.compile(r"(?<![0-9])(?:[1-9]|0[1-9]|[12][0-9]|3[01])[ \u00a0]{1,2}$")
_YEAR_AFTER = re.compile(r"[ \u00a0]{1,2}(?:19|20)[0-9]{2}(?![0-9])")


def is_month_beside_digits(text: str, start: int, end: int) -> bool:
    """Whether `text[start:end]` is a month word in a date shape: a day (1 to 31) right
    before it or a year (1900 to 2099) right after it. "Jan 0612345678" and "Mei 3" are
    no date."""
    if text[start:end].casefold() not in _MONTH_WORDS:
        return False
    before = _DAY_BEFORE.search(text, max(0, start - 5), start) is not None
    return before or _YEAR_AFTER.match(text, end) is not None


# Name context right before a lone surname word in lower case: a salutation or title
# (with initials and particles after it), initials, or (checked apart) a given name.
_NAME_PARTICLES = r"(?:(?:van|de|der|den|ter|ten|te|het|in|op|la|le|du|von)[ \u00a0]{1,2}){0,3}"
_CONTEXT_BEFORE = re.compile(
    r"(?<![A-Za-z])(?:(?:geachte|beste|lieve|hallo|hoi|heer|mevrouw|mevr|mw|dhr|mr|dr|drs|ir"
    r"|ing|prof|fam|familie|t\.?[ \u00a0]?a\.?[ \u00a0]?v)\.?:?|aan:)[ \u00a0]{1,3}"
    r"(?:[A-Za-z]\.[ \u00a0]?|[A-Z][ \u00a0]){0,4}" + _NAME_PARTICLES + r"$"
    r"|(?<![A-Za-z.])(?:[A-Za-z]\.[ \u00a0]?){1,4}[ \u00a0]?" + _NAME_PARTICLES + r"$",
    re.IGNORECASE,
)
_CONTEXT_REACH = 48


# A salutation at the start of the line, and no punctuation after it up to the name.
_SALUTATION_LINE = re.compile(
    r"(?:(?:^|\n|[.!?][ \t]{1,3})[ \t]*(?:beste|lieve|geachte|hallo|hoi|dag|goedemorgen"
    r"|goedemiddag|goedenavond|hi|hey)"
    # Mid-line, a greeting word with a capital ("... nl Beste Sanne, Ed en Jo,").
    r"|(?<=[ \t])(?-i:Beste|Lieve|Geachte|Hallo|Hoi|Dag|Goedemorgen|Goedemiddag|Goedenavond"
    r"|Hi|Hey))(?![A-Za-z])[^\n.;:!?]{0,80}$"
    # The line after a closing ("Met vriendelijke groet,\nJo"), up to two empty lines on.
    r"|(?<![A-Za-z])(?:groet|groeten|groetjes|liefs|mvg|bedankt)[ \t]{0,3}[,.!]?[ \t]{0,3}"
    r"(?:\n[ \t]{0,3}){1,3}$",
    re.IGNORECASE,
)


def in_salutation(text: str, start: int) -> bool:
    """Whether `start` is in a salutation that opens a line or a sentence, before a full
    stop or the like (commas go on): "Beste Sanne en daan,", "Beste Sanne, Ed en Jo,",
    "Dank. Beste Mei en Jo,"; mid-line after a greeting word with a capital; or on the
    line after a closing ("Met vriendelijke groet,\nJo"). The guard reads the same."""
    return _SALUTATION_LINE.search(text, max(0, start - 100), start) is not None


def name_context(text: str, start: int, givens: frozenset[str]) -> bool:
    """Whether a salutation, a title, initials or a known given name (folded) stands
    right before `start`."""
    window = text[max(0, start - _CONTEXT_REACH) : start]
    if _CONTEXT_BEFORE.search(window):
        return True
    if not window[-1:].isspace():
        return False
    words = window.split()
    while words and words[-1].casefold() in PARTICLES:
        words.pop()
    return bool(words) and _letters(words[-1]) in givens


def _letters(word: str) -> str:
    """A word folded, with only its letters and digits ("Jo," is "jo")."""
    return "".join(char for char in normalise(word) if char.isalnum())


def name_after(text: str, end: int, givens: frozenset[str]) -> int | None:
    """Where a surname written first ends with what follows it: a comma and initials
    ("Ng, E.") or a comma and a known given name ("Li, Mei"); None otherwise."""
    initials = _INITIALS_AFTER.match(text, end)
    if initials is not None:
        return initials.end() - (1 if initials.group().endswith(" ") else 0)
    gap = _COMMA_GAP.match(text, end)
    if gap is None:
        return None
    word = _NEXT_WORD.match(text, gap.end())
    if word is not None and word.group()[:1].isupper() and _letters(word.group()) in givens:
        return word.end()
    return None


# The word before and after a name word, past at most six spaces, line breaks and marks and
# three particles ("verbeek, sanne", "verbeek sanne", "verbeek/sanne", "jan, de vries").
_NAME_WORD = r"[^\W\d_](?:[^\W\d_]|[\u0300-\u036f'\u2019\-]){0,40}"
_ACROSS = (
    r"[\s,;:()\[\]/|.\-\u2013]{1,6}"
    r"(?:(?i:van|de|der|den|ter|ten|te|het|in|op|la|le|du|von)[ \u00a0]{1,2}){0,3}"
)
_WORD_ACROSS_BEFORE = re.compile(rf"(?<![^\W_])({_NAME_WORD}){_ACROSS}$")
_WORD_ACROSS_AFTER = re.compile(rf"{_ACROSS}({_NAME_WORD})(?![^\W_])")
_WORD_NEXT = re.compile(rf"[\s,;:()\[\]/|.\-\u2013]{{1,6}}({_NAME_WORD})(?![^\W_])")
_ACROSS_REACH = 68

Partners = Mapping[str, frozenset[str]]


# Words of a name that say nothing beside another word ("van de berg", "jan t/m mrt" for
# "Jan van 't Hof"), without their apostrophes; nor does a single letter. The first word
# is a given name ("Al Bakker", "Le Nguyen") or an initial ("D. Verbeek"), unless it is a
# Dutch particle itself ("Van der Meer", "'t Hart").
_NEVER_PARTNER = frozenset(
    {"van", "de", "der", "den", "ter", "ten", "te", "het", "in", "op", "vande", "vander"}
)  # fmt: skip
_NO_PARTNER = _NEVER_PARTNER | {"la", "le", "du", "von", "da", "di", "el", "al"}


def _partner_forms(word: str, *, first: bool) -> set[str]:
    folded = {_letters(part) for part in (word, *word.split("-"))} - {""}
    if first and word[:1] not in ("'", "\u2019"):
        return folded - _NEVER_PARTNER
    return {part for part in folded if len(part) > 1} - _NO_PARTNER


def partner_words(persons: Sequence[KnownPerson]) -> Partners:
    """Per word of a name (folded; halves of a double name too) the other words of that
    name: beside one of them it names the person."""
    table: dict[str, set[str]] = {}
    for person in persons:
        for phrase in (person.display_name, *person.variants):
            words = [
                _partner_forms(word, first=place == 0) for place, word in enumerate(phrase.split())
            ]
            for index, forms in enumerate(words):
                others = frozenset().union(*words[:index], *words[index + 1 :])
                for form in forms:
                    table.setdefault(form, set()).update(others)
    return {word: frozenset(others) for word, others in table.items()}


def beside_partner(text: str, start: int, end: int, partners: Partners) -> bool:
    """Whether the other half of the name stands right beside this one, in any case and
    across a comma or the like: "verbeek, sanne", "verbeek sanne", "vries, jan de"."""
    others = partners.get(_letters(text[start:end]))
    if not others:
        return False
    before = _WORD_ACROSS_BEFORE.search(text, max(0, start - _ACROSS_REACH), start)
    if before is not None and _letters(before.group(1)) in others:
        return True
    after = _WORD_ACROSS_AFTER.match(text, end)
    if after is not None and _letters(after.group(1)) in others:
        return True
    # "Le" of "nguyen, le" reads as a particle above: the very next word counts too.
    following = _WORD_NEXT.match(text, end)
    return following is not None and _letters(following.group(1)) in others


_NEXT_WORD = re.compile(r"[^\W\d_]{2,40}(?![^\W_])")


_NO_PARTNERS: Partners = MappingProxyType({})


def _accepted_span(
    text: str,
    form: NameForm,
    span: tuple[int, int],
    given: str | None,
    givens: frozenset[str] = frozenset(),
    partners: Partners = _NO_PARTNERS,
) -> Span | None:
    """The span to mask when this match of `form` counts (key and primary still empty),
    else None. `given`: the given name of the form's person, for a surname written first."""
    start, end = span
    if form.shape is Shape.FULL:
        return Span(start, end, TagKind.PERSON, "", Rank.DICTIONARY)
    if form.shape is Shape.SHORT:
        # Two letters are a word as often as a name ("Ma", "Ad"): only with a capital
        # right after a salutation, a title or initials, or in a salutation line.
        after = name_after(text, end, givens)
        # A comma and any capital on its own is proof too, as for the guard ("Os, E-mail"):
        # then the two letters alone are masked.
        named = (
            name_context(text, start, givens)
            or in_salutation(text, start)
            or _CAPITAL_AFTER.match(text, end) is not None
        )
        if not (
            _capitalised(text, start, end, last_word=False) and (named or after)
        ) and not beside_partner(text, start, end, partners):
            return None
        stop = end if after is None else after
        return Span(initials_start(text, start), stop, TagKind.PERSON, "", Rank.KEYWORD)

    if form.shape is Shape.GIVEN and is_month_beside_digits(text, start, end):
        # "1 Jan 2027", "Mei 2026": a date. Only the bare given name gives way; a full
        # name or a form the workspace typed never does.
        return None
    if form.shape is Shape.SINGLE:
        return Span(start, end, TagKind.PERSON, "", Rank.DICTIONARY)
    lone = " " not in normalise(form.phrase)
    capital = _capitalised(text, start, end, last_word=form.shape is Shape.SURNAME)
    # A salutation line is name context too: "Beste anne en berg,", "Lieve Marie en jansen,".
    # And so is the other half of the name beside it: "verbeek, sanne".
    beside = not capital and beside_partner(text, start, end, partners)
    named = beside or name_context(text, start, givens) or in_salutation(text, start)
    if form.shape is Shape.WORD:
        if not (capital or named):
            return None  # "een groot bedrag": a word, not the surname
        return Span(start, end, TagKind.PERSON, "", Rank.KEYWORD)
    if form.shape is Shape.SURNAME:
        if lone and not (capital or named):
            return None
    elif not (
        capital or beside or name_context(text, start, frozenset()) or in_salutation(text, start)
    ):
        # A given name in lower case only in a salutation ("Beste X en daan,") or beside
        # its surname.
        return None
    if form.shape is Shape.GIVEN:
        return Span(start, end, TagKind.PERSON, "", Rank.KEYWORD)
    begin = initials_start(text, start)
    after = surname_first_end(text, end, given)
    return Span(begin, end if after is None else after, TagKind.PERSON, "", Rank.KEYWORD)


_BREAKS = frozenset(",;:()[]")
# What stands between two breaks, from its first letter or digit to its last.
_PIECE = re.compile(r"[^\W_](?:[^,;:()\[\]]*[^\W_])?")


def _letters_only(prepared: Prepared) -> tuple[str, tuple[int, ...]]:
    """The normalised letter with only its letters and digits, and per character its
    index in the original."""
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(prepared.normalised):
        if char.isalnum():
            chars.append(char)
            origin.append(prepared.origin[index])
    return "".join(chars), tuple(origin)


def _flat(phrase: str) -> str:
    """The letters and digits of `phrase`, folded. However a letter spaces, splits or
    pluralises the phrase, its own letters and digits (`_letters_only`) hold this: when they
    do not, the phrase is not there."""
    return "".join(char for char in normalise(phrase) if char.isalnum())


def _split_spans(
    original: str, letters: tuple[str, tuple[int, ...]], phrase: str
) -> Iterator[tuple[int, int]]:
    """Where `phrase` stands with spaces, hyphens, dots or line breaks anywhere inside it
    ("Jan de Vr-\\nies", "D E V R I E S"), as a whole: no letter or digit right around
    it. Across a comma, colon, semicolon or bracket each piece of a longer name is a span
    of its own ("Lotte, Hoekstra" is two), as the guard reads the name across it."""
    flat, origin = letters
    needle = _flat(phrase)
    if len(needle) < MIN_FORM_LENGTH:
        return
    position = flat.find(needle)
    while position != -1:
        start, end = origin[position], origin[position + len(needle) - 1] + 1
        whole = (start == 0 or not original[start - 1].isalnum()) and (
            end == len(original) or not original[end].isalnum()
        )
        if whole and not _BREAKS.intersection(original[start:end]):
            yield start, end
        elif whole and " " in phrase.strip():
            for piece in _PIECE.finditer(original, start, end):
                yield piece.span()
        position = flat.find(needle, position + 1)


def _with_s(
    prepared: Prepared, letters: tuple[str, tuple[int, ...]], phrase: str
) -> Iterator[tuple[int, int]]:
    """Where `phrase` stands with an "s" right behind it. Never the S of the next word:
    before a decomposed accent that S looks like the end of a word."""
    text = prepared.original
    for start, end in (
        *find_all_phrases(prepared, phrase + "s", whole_words=True),
        *_split_spans(text, letters, phrase + "s"),
    ):
        before = text[end - 2 : end - 1]
        if before.isalnum() or "\u0300" <= before <= "\u036f":
            yield start, end


@dataclass(frozen=True, slots=True)
class _Wanted:
    """One form to look for, with what a match of it means."""

    form: NameForm
    flat: str
    key: str
    primary: str
    everyone: frozenset[UUID]
    given: str | None


@dataclass(frozen=True, slots=True)
class PersonForms:
    """Every form of the known persons, ready to look for in any number of texts."""

    wanted: tuple[_Wanted, ...]
    givens: frozenset[str]
    partners: Partners


def person_forms(persons: Sequence[KnownPerson]) -> PersonForms:
    """What `person_spans` looks for: made once per request, not once per text."""
    forms = name_forms(persons)
    display = {person.person_id: person.display_name for person in persons}
    given_names = {person.person_id: given_name_of(person.display_name) for person in persons}
    # Name context: the first word of every name of two words or more, as the guard reads
    # it ("Jo," before "Li", "J." before "Jansen").
    every_given = frozenset(
        _letters(words[0])
        for person in persons
        for phrase in (person.display_name, *person.variants)
        if len(words := phrase.split()) > 1
    )
    sharing: dict[str, frozenset[UUID]] = {}
    for form in forms:
        needle = normalise(form.phrase)
        sharing[needle] = sharing.get(needle, frozenset()) | form.person_ids
    wanted: list[_Wanted] = []
    for form in sorted(forms, key=lambda f: f.shape):
        needle = normalise(form.phrase)
        key, primary, given = f"name:{needle}", "", None
        if len(form.person_ids) == 1:
            (person_id,) = form.person_ids
            key, primary = f"person:{person_id}", display[person_id]
            given = given_names[person_id]
        wanted.append(_Wanted(form, _flat(form.phrase), key, primary, sharing[needle], given))
    return PersonForms(tuple(wanted), every_given, partner_words(persons))


def person_spans(prepared: Prepared, known: PersonForms) -> Iterator[Span]:
    """Every place a known person is named. One person: key `person:<id>`, restored to
    the display name by default. A form of several persons: key `name:<form>`. Either way
    `Span.persons` holds everybody who has the form, whatever its shape: "Groot" is the
    surname of Kees Groot and a word of the surname of Jan de Groot.

    A derived form (surname, given name) has the rank of a keyword: it loses to a date or
    an amount it touches, which a form the workspace typed never does.
    """
    text = prepared.original
    letters = _letters_only(prepared)
    for wanted in known.wanted:
        if wanted.flat not in letters[0]:
            continue
        form = wanted.form
        found: set[tuple[int, int]] = set()
        if form.shape is Shape.SHORT:
            # Whole as written: never split ("J. O."), never with an "s" ("Jos").
            found.update(find_all_phrases(prepared, form.phrase, whole_words=True))
        else:
            found.update(find_all_phrases(prepared, form.phrase, whole_words=True))
            found.update(_split_spans(text, letters, form.phrase))
            found.update(_with_s(prepared, letters, form.phrase))  # "Verbeeks", "VerbeekS"
        for span in sorted(found):
            accepted = _accepted_span(text, form, span, wanted.given, known.givens, known.partners)
            if accepted is not None:
                named = replace(
                    accepted, key=wanted.key, primary=wanted.primary, persons=wanted.everyone
                )
                yield named
                if form.shape is Shape.SHORT and (accepted.start, accepted.end) != span:
                    # The two letters alone as well: "Ng, Marie" may lose to another span
                    # over "Marie", and no other form covers "Ng".
                    yield replace(named, start=span[0], end=span[1])


@dataclass(frozen=True, slots=True)
class SenderForm:
    name: str
    needle: str
    flat: str


def sender_forms(sender_names: Iterable[str]) -> tuple[SenderForm, ...]:
    """What `sender_spans` looks for: made once per request, not once per text."""
    forms = (SenderForm(name, normalise(name), _flat(name)) for name in sender_names)
    return tuple(form for form in forms if len(form.needle) >= MIN_FORM_LENGTH)


def sender_spans(prepared: Prepared, senders: Sequence[SenderForm]) -> Iterator[Span]:
    """Every place a known sender is named (`strict` only)."""
    letters = _letters_only(prepared)
    for sender in senders:
        if sender.flat not in letters[0]:
            continue
        name = sender.name
        found: set[tuple[int, int]] = set()
        # With an "s" too ("Rabobanks"), as for persons: the guard reads it so.
        found.update(find_all_phrases(prepared, name, whole_words=True))
        # "Stroomlijn Energie BV" for "B.V.", "stroomlijnenergiebv.nl": as the guard.
        found.update(_split_spans(prepared.original, letters, name))
        found.update(_with_s(prepared, letters, name))
        for start, end in sorted(found):
            yield Span(start, end, TagKind.SENDER, f"sender:{sender.needle}", Rank.DICTIONARY)


def address_spans(prepared: Prepared, addresses: Sequence[str]) -> Iterator[Span]:
    """Every part of a known address that holds a digit (street and number, postcode)."""
    for address in addresses:
        for raw in _ADDRESS_PARTS.split(address):
            part = raw.strip()
            needle = normalise(part)
            if len(needle) < _MIN_NUMBER_LENGTH or not any(c.isdigit() for c in part):
                continue
            if _POSTCODE_PART.fullmatch(part):
                kind, key = TagKind.POSTCODE, f"postcode:{squeeze(part)}"
            else:
                kind, key = TagKind.ADDRESS, f"address:{needle}"
            for start, end in find_all_phrases(prepared, part, whole_words=True):
                addition = _ADDITION.match(prepared.original, end) if part[-1].isdigit() else None
                if addition is not None:
                    end = addition.end()
                yield Span(start, end, kind, key, Rank.DICTIONARY)


# --- Numbers compared without their separators -------------------------------------------


def squeeze(value: str) -> str:
    """Letters and digits only, upper case: "nl91 abna-0417" is "NL91ABNA0417"."""
    return "".join(char for char in value if char.isascii() and char.isalnum()).upper()


@dataclass(frozen=True, slots=True)
class Squeezed:
    """A text with only its ASCII letters and digits, upper case, and per character its
    index in the original: to find a number however it is spaced."""

    original: str
    text: str
    origin: tuple[int, ...]


def squeezed(text: str) -> Squeezed:
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        if char.isascii() and char.isalnum():
            chars.append(char.upper())
            origin.append(index)
    return Squeezed(text, "".join(chars), tuple(origin))


def _printed_as_one(text: str, start: int, end: int) -> bool:
    """Whether `text[start:end]` is one printed number: nothing alphanumeric touches it,
    and between its characters stand at most two separators at a time."""
    if start > 0 and text[start - 1].isalnum():
        return False
    if end < len(text) and text[end].isalnum():
        return False
    gap = 0
    for char in text[start:end]:
        if char.isascii() and char.isalnum():
            gap = 0
        elif char in _NUMBER_GAPS and gap < 2:
            gap += 1
        else:
            return False
    return True


def number_spans(
    haystack: Squeezed, values: Sequence[str], kind: TagKind, prefix: str
) -> Iterator[Span]:
    """Every place one of `values` is printed, spaced or not. Key `<prefix>:<value>`."""
    for value in values:
        needle = squeeze(value)
        if len(needle) < _MIN_NUMBER_LENGTH:
            continue
        position = haystack.text.find(needle)
        while position != -1:
            start = haystack.origin[position]
            end = haystack.origin[position + len(needle) - 1] + 1
            if _printed_as_one(haystack.original, start, end):
                yield Span(start, end, kind, f"{prefix}:{needle}", Rank.DICTIONARY)
            position = haystack.text.find(needle, position + 1)
