"""Who a letter means by a surname with initials: pure, no database, no AI.

A surname that several persons share says nothing about one of them; an initial beside it
does. Letters write the two in many ways: "J.P. de Vries", "HR JP DE VRIES", "DE VRIES, J.",
"Vries J. de", "J. en E. de Vries", "Mevrouw E. Bakker-de Vries". So every place the surname
stands is read word by word, outwards: to the left for what stands before it, to the right
for what stands behind it. Each side is at most `_REACH` characters, which keeps the time
linear in the length of the letter. After `_MAX_PLACES` places in one letter nothing more is
read: everybody with a surname that stands there after that counts.

The first initial decides: "P.J. de Vries" is not Jan. In doubt a person counts, as a letter
kept home by mistake costs a summary and a missed one goes to a service.
"""

import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from enum import Enum
from typing import Final
from uuid import UUID

from apps.common.text import normalise
from apps.people.matching import PersonNames
from apps.pipeline.masking import names as titled
from apps.pipeline.masking.dictionary import PARTICLES, surname_halves, surname_of

# How far from a surname its initials are looked for.
_REACH: Final = 90
# How many people one surname may stand for: "J., E. en K. de Vries".
_MAX_PEOPLE: Final = 4
# At most this many places are read in one letter, for all surnames together. A long letter about
# one family has some hundreds; this many take about half a second.
_MAX_PLACES: Final = 4_000
# How many first names in a row are read before a surname: "Johannes Petrus Maria de Vries".
_MAX_NAMES: Final = 4

_PARTICLES = PARTICLES | titled.PARTICLES
# Words before a name that are no part of it.
_TITLES = {word.rstrip(".") for word in titled.TITLE_WORDS - _PARTICLES} | {
    "hr", "mej", "fam", "gezin", "wed", "weduwe", "erven", "jhr", "ds", "mr", "dr", "drs", "ir",
}  # fmt: skip
# Other words that stand beside a name, in capitals or not, and are no initials or first name.
_SMALL_WORDS = frozenset({
    "aan", "als", "bij", "dan", "dat", "die", "dit", "door", "een", "en", "er", "gb", "geb",
    "heeft", "is", "met", "na", "naam", "naar", "niet", "nr", "of", "om", "ons", "onze", "per",
    "sr", "jr", "tav", "tel", "tnv", "tot", "uit", "uw", "via", "voor", "was", "wat", "wij",
    "ze", "zij", "ab", "bv", "nv", "co", "vof", "attn", "afd", "geachte", "beste", "lieve",
    "hallo", "hoi", "dag", "betreft", "betr", "firma", "fa", "kind", "zoon", "de", "nl",
})  # fmt: skip
_JOINERS = frozenset({"en", "of", "&", "+", "/", ",", "e/o", "en/of"})
# Never a name, wherever they stand. A small word is one right after a title: "HR AB DE VRIES".
_NEVER_NAME = _TITLES | _PARTICLES | _JOINERS
# Between a married name and the name somebody was born with.
_HALF_MARKS = frozenset({"-", "geb", "geb.", "geboren", "gb."})

# One way of writing hyphens and apostrophes.
_PLAIN = str.maketrans(
    dict.fromkeys("\u2010\u2012\u2013\u2014\u2212", "-")
    | dict.fromkeys("\u2018\u2019\u02bc", "'")
    | {"\u00df": "ss"}
)
_LINE_BREAK = re.compile(r"[\n\r\f\v\x85\u2028\u2029]")
# "e/o", the particle "'t", a word with its dot ("Th.", "Anne-Marie"), or any other character
# by itself. A word may stand right behind an opening quote, but not behind the apostrophe of
# another word.
_TOKEN = re.compile(
    r"(?<!\w)(?:e/o|en/of)(?!\w)"
    r"|(?<!\w)'t(?![\w.])"
    r"|(?<!\w)(?<!\w')[^\W\d_](?:[^\W\d_]|['-](?=[^\W\d_])){0,40}\.?"
    r"|\w+|\S",
    re.IGNORECASE,
)

# "t.a.v." and the like look like initials. In small letters they never count as such; in
# capitals ("T.A.V. J. DE VRIES", "E.A. DE VRIES") the letter is read both ways. The last
# ones are left alone unless an initial follows.
_ABBREVIATION = re.compile(
    r"(?<![\w.])(?:(?:t\. ?a\. ?v|t\.n\.v|t\.b\.v|t\.o\.v|n\.a\.v|m\.b\.t|i\.v\.m|o\.v\.v|d\.m\.v"
    r"|a\.u\.b|z\.o\.z|o\.a|e\.a|e\.d|c\.s|c\.q|d\.d|m\.n)\."
    r"|(?:p\.a|i\.o|b\.v|n\.v)\.(?=\s{1,2}[a-z](?![\w'])))",
    re.IGNORECASE,
)

# Between two letters of a surname: a line break, a hyphen, spaces ("de Vr-\nies").
_INSIDE = r"[\s.'-]{0,6}"
# "van den" and "van der" are also "v.d.", "v/d" and "vd".
_SHORT_PARTICLES = {"van": "v", "de": "d", "den": "d", "der": "d"}


def letters(value: str) -> str:
    """The letters and digits of `value`, folded."""
    return "".join(char for char in normalise(value) if char.isalnum())


class _Kind(Enum):
    INITIAL = 1  # "J", "Th": the first name starts with it
    CAPITALS = 2  # "JP", "TH", "JAN": initials without dots, or a first name
    NAME = 3  # "Jan": the first name itself, or "Johannes", when nobody known is called that
    SURELY = 4  # as NAME, but only the first name itself


@dataclass(frozen=True, slots=True)
class _Written:
    """What the letter has beside a surname, folded."""

    kind: _Kind
    letters: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Known:
    """How the workspace knows a person's first name."""

    names: frozenset[str] = field(repr=False)
    initials: frozenset[str] = field(repr=False)

    def fits(self, written: _Written, family: set[str]) -> bool:
        """Whether `written` can be this person; `family` holds the first names of everybody
        with the same surname."""
        kind, word = written.kind, written.letters
        if kind is _Kind.CAPITALS:
            # Two letters are a name and initials at once: "AD DE VRIES" is Ad or Anton Dirk.
            if len(word) == 2 or word not in family:
                return self._starts(word) or self._starts(word[0])
            kind = _Kind.NAME  # "JAN DE VRIES" is Jan and not Joke
        if kind is _Kind.INITIAL:
            return self._starts(word)
        if word in self.names:
            return True
        if kind is not _Kind.NAME:
            return False
        # Known as "J. de Vries" only: any name with a J may be this person.
        if not self.names and any(word.startswith(initial) for initial in self.initials):
            return True
        # Official post writes "Johannes" to who is called Jan here.
        return word not in family and self._starts(word[0])

    def _starts(self, word: str) -> bool:
        return any(name.startswith(word) for name in self.names) or any(
            initial.startswith(word) or word.startswith(initial) for initial in self.initials
        )


def _known(person: PersonNames) -> _Known:
    names: set[str] = set()
    initials: set[str] = set()
    for name in person.names:
        words = name.split()
        while len(words) > 1 and words[0].rstrip(".").casefold() in _TITLES:
            words.pop(0)
        if not words:
            continue
        first = words[0]
        if "." in first:
            initials.add(letters(first.split(".")[0]))  # "J.P." is a J, "Th." is a Th
        elif len(first) == 1:
            initials.add(letters(first))
        elif len(words) > 1 and len(first) <= 3 and first.isupper() and not name.isupper():
            initials.add(letters(first[0]))  # "JP de Vries"
        else:
            names.add(letters(first))
    return _Known(frozenset(names - {""}), frozenset(initials - {""}))


def _surnames(names: Sequence[str]) -> Iterator[str]:
    """What may be the surname in each of `names`: from the first particle or else the last
    word, each half of a double one, and all but the first word ("El Amrani")."""
    for name in names:
        surname = surname_of(name)
        if surname is not None:
            yield from (surname, *surname_halves(surname), " ".join(name.split()[1:]))


def by_initial(text: str, persons: Sequence[PersonNames]) -> frozenset[UUID]:
    """Who of `persons` stands in `text` with a surname, or half of a double one, and an
    initial or first name beside it that fits. Of a surname that stands there past
    `_MAX_PLACES` everybody."""
    letter = _Letter(text)
    known = {person.person_id: _known(person) for person in persons}
    surnames = {
        person.person_id: {normalise(surname): surname for surname in _surnames(person.names)}
        for person in persons
    }
    families: dict[str, set[str]] = {}
    spelled: dict[str, str] = {}
    for person_id, own in surnames.items():
        spelled.update(own)
        for needle in own:
            families.setdefault(needle, set()).update(known[person_id].names)
    # Once per surname: a family shares it. In a fixed order, as only so many places are read
    # and the persons come in any.
    beside = {needle: letter.beside(spelled[needle]) for needle in sorted(spelled)}

    def stands(person_id: UUID, needle: str) -> bool:
        written = beside[needle]
        if written is None:
            return True
        return any(known[person_id].fits(one, families[needle]) for one in written)

    return frozenset(
        person_id
        for person_id, own in surnames.items()
        if any(stands(person_id, needle) for needle in own)
    )


# --- Reading the letter -------------------------------------------------------------------


def _spelled(words: Sequence[str]) -> str:
    """A pattern for a surname as a whole, in any case, however a line breaks it."""
    parts: list[str] = []
    for index, word in enumerate(words):
        spelled = _INSIDE.join(map(re.escape, letters(word)))
        short = _SHORT_PARTICLES.get(word.casefold())
        after_van = index == 1 and words[0].casefold() == "van"
        if short is not None and (after_van or (index == 0 and word.casefold() == "van")):
            spelled = f"(?:{spelled}|{short})"
        if spelled:
            parts.append(spelled)
    inside = r"[\s.'/-]{0,6}" if words[0].casefold() == "van" else _INSIDE
    return rf"(?<![^\W_])(?i:{inside.join(parts)})(?![^\W_])"


class _Letter:
    """A letter, ready to read what stands beside a surname, at `_MAX_PLACES` places in all."""

    def __init__(self, text: str) -> None:
        self._places_left = _MAX_PLACES
        # Without accents, but in the case of the letter: "\u00c9." is an E.
        self._text = "".join(
            char
            for char in unicodedata.normalize("NFKD", text)
            if not unicodedata.combining(char) and unicodedata.category(char) != "Cf"
        ).translate(_PLAIN)

        def blank(match: re.Match[str]) -> str:
            return "|" * len(match.group())

        def blank_small(match: re.Match[str]) -> str:
            return match.group() if match.group().isupper() else blank(match)

        # As long as the text itself, so a place in one is a place in the other.
        self._readings = {
            _ABBREVIATION.sub(blank_small, self._text),
            _ABBREVIATION.sub(blank, self._text),
        }

    def beside(self, surname: str) -> frozenset[_Written] | None:
        """The initials and first names at every place `surname` stands. None when it stands
        at a place that is not read any more: then it can be with any first name."""
        found: set[_Written] = set()
        words = surname.split()
        if not letters(surname):
            return frozenset()
        for start, end in self._places(words):
            if not self._may_read():
                return None
            for text in self._readings:
                found.update(_before(text, start))
                found.update(written for written, _stop in _behind(text, end))
        # A letter may put the particles last ("VRIES, J. DE") or in between ("Vries, de, J.").
        lead = 0
        while lead < len(words) - 1 and words[lead].casefold() in _PARTICLES:
            lead += 1
        if lead and letters(" ".join(words[lead:])):
            particles = re.compile(r"\s{0,2}" + _spelled(words[:lead]))
            between = re.compile(r" {0,2},? {0,2}" + _spelled(words[:lead]) + r"\.?(?= {0,2},)")
            for _start, end in self._places(words[lead:]):
                if not self._may_read():
                    return None
                for text in self._readings:
                    middle = between.match(text, end)
                    if middle is not None:
                        found.update(written for written, _stop in _behind(text, middle.end()))
                    people = _behind(text, end)
                    if any(particles.match(text, stop) for _written, stop in people):
                        found.update(written for written, _stop in people)
        return frozenset(found)

    def _may_read(self) -> bool:
        """Whether one more place may be read; counts it."""
        self._places_left -= 1
        return self._places_left >= 0

    def _places(self, words: Sequence[str]) -> Iterator[tuple[int, int]]:
        for match in re.finditer(_spelled(words), self._text):
            start, end = match.span()
            # The apostrophe of "'t Hof" belongs to the name.
            yield start - (self._text[max(0, start - 1) : start] == "'"), end


@dataclass(frozen=True, slots=True)
class _Token:
    text: str = field(repr=False)
    end: int
    # The next word (to the right) stands on the same line.
    same_line: bool
    after_title: bool

    @property
    def bare(self) -> str:
        return self.text.rstrip(".")

    @property
    def folded(self) -> str:
        return self.bare.casefold()

    @property
    def dotted(self) -> bool:
        return len(self.text) > 1 and self.text.endswith(".")

    def is_word(self) -> bool:
        return self.text[0].isalpha()

    def is_title(self) -> bool:
        return self.folded in _TITLES

    def is_particle(self) -> bool:
        return self.folded in _PARTICLES or self.text == "t"  # "van t Hof"

    def is_other_word(self) -> bool:
        """Whether this is a word that is no name here."""
        return self.folded in _NEVER_NAME or (self.folded in _SMALL_WORDS and not self.after_title)

    def as_initial(self) -> _Written | None:
        """This word as an initial, or as a few in capitals: "J.", "J", "j", "Th.", "JP"."""
        if self.text == "'T" and self.same_line:
            return _Written(_Kind.INITIAL, "t")  # "'T DE VRIES'", in quotes
        bare = self.bare
        if not self.is_word() or not (self.dotted or self.same_line) or len(bare) > 4:
            return None
        if len(bare) == 1:
            # "Zoals u de Vries kent".
            return None if self.text == "u" else _Written(_Kind.INITIAL, letters(bare))
        if self.is_other_word():
            # "Uw. de Vries" is Uwe. No first letter of it counts: "NR. DE VRIES" is nobody.
            is_short_name = self.dotted and self.folded not in _TITLES | _JOINERS
            return _Written(_Kind.INITIAL, letters(bare)) if is_short_name else None
        if bare.isupper():
            return _Written(_Kind.CAPITALS, letters(bare))
        return _Written(_Kind.INITIAL, letters(bare)) if self.dotted else None

    def as_name(self, kind: _Kind) -> _Written | None:
        """This word as a first name written out."""
        if not (self.is_word() and self.text[0].isupper() and len(self.bare) > 1):
            return None
        if not self.same_line or self.folded in _TITLES | _JOINERS:
            return None
        # "De Vries, Uw brief" is nobody, but "De Vries, Ab" is Ab.
        return _Written(_Kind.SURELY if self.is_other_word() else kind, letters(self.bare))


def _tokens(text: str, start: int, end: int) -> list[_Token]:
    matches = list(_TOKEN.finditer(text, start, end))
    if not matches:
        return []
    follows = [match.start() for match in matches[1:]] + [end]
    tokens: list[_Token] = []
    for match, after in zip(matches, follows, strict=True):
        same_line = _LINE_BREAK.search(text, match.end(), after) is None
        after_title = bool(tokens) and tokens[-1].is_title()
        tokens.append(_Token(match.group(), match.end(), same_line, after_title))
    return tokens


def _skip_half(tokens: Sequence[_Token], place: int, step: int) -> int:
    """Past the other half of a double name ("Bakker-", "van den Berg geb."), when it stands
    at `place`; else `place`. `step` is the direction."""
    at = place
    if step < 0 and _folded(tokens, at) in _HALF_MARKS:
        at -= 1
        at -= _folded(tokens, at) == ","  # "E. Bakker, geb. de Vries"
        if not (_folded(tokens, at) and tokens[at].is_word() and len(tokens[at].bare) > 1):
            return place
        at -= 1
        while at >= 0 and tokens[at].is_particle():
            at -= 1
        return at
    if step > 0 and _folded(tokens, at) in _HALF_MARKS:
        at += 1
        while at < len(tokens) and tokens[at].is_particle():
            at += 1
        if _folded(tokens, at) and tokens[at].is_word() and len(tokens[at].bare) > 1:
            return at + 1
    return place


def _folded(tokens: Sequence[_Token], place: int) -> str:
    """The word at `place`, folded and without its dot, or "" outside the letter."""
    if not 0 <= place < len(tokens):
        return ""
    return tokens[place].folded or tokens[place].text


def _before(text: str, start: int) -> Iterator[_Written]:
    """The first initial or the first names of everybody named right before `start`."""
    low = max(0, start - _REACH)
    while 0 < low < start and text[low - 1].isalnum() and text[low].isalnum():
        low += 1  # the rest of a word that was cut
    tokens = _tokens(text, low, start)
    place = _skip_half(tokens, len(tokens) - 1, -1)
    for _person in range(_MAX_PEOPLE):
        first: _Written | None = None
        small = dotted = False
        begin = place
        while place >= 0 and (written := tokens[place].as_initial()) is not None:
            token = tokens[place]
            if first is not None and token.text.islower() is not small:
                break  # "z.o.z. J. de Vries", "optie a. J. de Vries"
            if first is not None and (len(token.bare) > 1 or token.dotted is not dotted):
                # "ZIE J. DE VRIES", "KLAS A J. DE VRIES": what stands before the initial may
                # be no initial, so both count.
                yield first
            first, small, dotted = written, token.text.islower(), token.dotted
            place -= 1
            if written.kind is _Kind.CAPITALS and not token.dotted:
                break  # "JP" is all of them
            if _folded(tokens, place) == "-" and tokens[place - 1].dotted:
                place -= 1  # "J.-P."
        if first is not None:
            yield first
        # "Jan P. de Vries", "Johannes Petrus de Vries", and "Jan en Eva de Vries".
        for _name in range(_MAX_NAMES):
            name = tokens[place].as_name(_Kind.NAME) if place >= 0 else None
            if name is None:
                break
            yield name
            place -= 1
        while place >= 0 and tokens[place].is_title():
            place -= 1
        if place == begin or _folded(tokens, place) not in _JOINERS:
            return
        place -= 1


def _behind(text: str, end: int) -> list[tuple[_Written, int]]:
    """The first initial or the first name of everybody named right behind `end` on the same
    line, each with where it may stop: after every initial, as the "v.d." of "Berg, B. v.d."
    reads like two more. Below "Geachte familie De Vries," a new sentence starts."""
    high = min(len(text), end + _REACH)
    line_end = _LINE_BREAK.search(text, end, high)
    tokens = _tokens(text, end, high if line_end is None else line_end.start())
    place = _skip_half(tokens, 0, 1)
    comma = _folded(tokens, place) == ","
    place += comma
    found: list[tuple[_Written, int]] = []
    for person in range(_MAX_PEOPLE):
        while place < len(tokens) and tokens[place].is_title():
            place += 1
        if place >= len(tokens):
            break
        token = tokens[place]
        written = token.as_initial()
        if written is not None and not comma and not _stands_out(tokens, place):
            written = None
        if written is None:
            # Without a comma only the very name: "De Vries Dorpsstraat 1" is not D. de Vries.
            written = token.as_name(_Kind.NAME if comma and person == 0 else _Kind.SURELY)
        if written is None:
            break
        found.append((written, token.end))
        place += 1
        if written.kind in (_Kind.INITIAL, _Kind.CAPITALS):
            while place < len(tokens) and tokens[place].as_initial() is not None:
                found.append((written, tokens[place].end))
                place += 1
        if _folded(tokens, place) not in _JOINERS:
            break
        place += 1
    return found


def _stands_out(tokens: Sequence[_Token], place: int) -> bool:
    """Whether the word at `place`, right behind a surname without a comma, is an initial: it
    has a capital, and a few capitals without dots are the end of the name."""
    token = tokens[place]
    if len(token.bare) == 1:
        return token.dotted or token.text.isupper()
    if not token.text[0].isupper():
        return False
    following = tokens[place + 1] if place + 1 < len(tokens) else None
    return (
        token.dotted
        or following is None
        or not following.is_word()
        or following.folded in _PARTICLES | _JOINERS
    )
