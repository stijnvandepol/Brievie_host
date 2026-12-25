"""The person and label lists under the letter (`apps.pipeline.choices`), as each preset
sends them.

Persons: with names masked, a person found in the letter goes as their tag
(`P1 = [PERSOON_1]`, under `strict` `P1 = [ONTVANGER]`), so the AI can still say on whose
name the letter is; a person the letter does not name is left out (the AI could not
quote them anyway). With names not masked the list goes as it is; `outgoing.prepare`
first leaves out whom the letter does not name under `named_persons_only`. The aliases
(`P1`) stay as `choices.aliased` gave them, so the answer maps back unchanged.

Labels: a policy with `label_names` off sends none (the AI makes no label picks; rules
still do). Else they go, except a label whose name holds something the guard
(`guard.guard_scan`) would stop (a person's name, an IBAN, under `strict` a known sender),
so the guard does not block the letter on the list. Nor does a label with an address, a number
or a contact detail that is a code in this very letter ("Klant 88412907"), however it is
spaced: beside the code the label would give it away. A policy that masks nothing (`full`, the
own network) holds no label back.

Under `strict` a label whose name the
masker would change stays back too: a name after a title ("Mevrouw Hendriks"), which the guard
does not know, is a code in the letter, so it may not go along in the list either. So does a
label with one word of a person's name, in any case: of every person the workspace knows,
whether the letter names them or not, and of a name masked in this letter ("Dossier Hendriks"
beside "Geachte mevrouw Hendriks"). And one with the street of a masked address ("Kerkstraat"
beside "Kerkstraat 12"). And a label with a known sender without its legal form ("Vattenfall"
for "Vattenfall N.V."), but never one with just a word of a longer sender's name ("Gemeente").
"""

import re
from collections.abc import Sequence

from apps.common.text import normalise
from apps.pipeline.choices import Choice
from apps.pipeline.masking import dictionary, names
from apps.pipeline.masking.guard import guard_scan
from apps.pipeline.masking.masker import mask_text
from apps.pipeline.masking.tags import TAG_PATTERN, TagKind
from apps.pipeline.masking.values import Category, KnownEntities, MaskPolicy, MaskResult

_PERSON_KINDS = frozenset({TagKind.PERSON, TagKind.RECIPIENT, TagKind.PARTNER, TagKind.CHILD})
_PARTICLES = names.PARTICLES | dictionary.PARTICLES
# Titles and words for a household: before a name they are no part of it.
_TITLE_WORDS = frozenset(word.rstrip(".") for word in names.TITLE_WORDS - _PARTICLES) | {
    "mej",
    "gezin",
}
# A word and the break right after it ("" at the end).
_WORDS = re.compile(r"([^\s.,;:/()\-\u2010-\u2015]+)([\s.,;:/()\-\u2010-\u2015]?)")
# A legal form at the end of a normalised name ("vattenfall n.v.", "stroomlijn energie bv").
_LEGAL_FORM = re.compile(
    r"[ ,](?:n\.? ?v|b\.? ?v|v\.? ?o\.? ?f|c\.? ?v|u\.? ?a|b\.? ?a|b\.? ?v\.? ?b\.? ?a|gmbh|ag"
    r"|s\.? ?a|inc|ltd|llc|plc)\.?$"
)
# One before the name, taken off only when more than one word is left: "Stichting Zorg"
# without it would keep back every label about "Zorg".
_LEGAL_PREFIX = re.compile(r"^(?:stichting|vereniging|cooperatie|maatschap) (?=\S+ \S)")
_MIN_VALUE = 4
# An address that names no street: the word alone tells nothing.
_NO_STREET = frozenset({"postbus", "antwoordnummer"})
# The last word of a street counts on its own too ("Kerkweg" of "Utrecht Kerkweg 12"), from
# this length.
_MIN_STREET_WORD = 5


def mask_people_list(
    persons: Sequence[Choice], result: MaskResult, policy: MaskPolicy
) -> tuple[Choice, ...]:
    """The person list to send with the letter `result` was made from."""
    if not policy.masks(Category.NAMES):
        return tuple(persons)
    return tuple(
        Choice(choice.alias, choice.target_id, result.person_tags[choice.target_id])
        for choice in persons
        if choice.target_id in result.person_tags
    )


def mask_label_list(
    labels: Sequence[Choice], known: KnownEntities, policy: MaskPolicy, result: MaskResult
) -> tuple[Choice, ...]:
    """The label list to send with the letter `result` was made from: none with label names
    off, else those the guard lets through that hold no value that is a code in the letter, and
    under `strict` only those that hold nothing the masker makes a code, in the label or in the
    letter."""
    if not policy.label_names:
        return ()
    held_back = _HeldBack(known, policy, result)
    return tuple(
        label
        for label in labels
        if guard_scan(label.name, known, policy).total == 0
        and not (policy.strict and mask_text(label.name, known, policy).text != label.name)
        and not held_back.found_in(label.name)
    )


class _HeldBack:
    """What a label may not hold beside one letter: `values` (addresses, numbers) however they
    are spaced, and under `strict` also `phrases` (names) and `streets` as whole words."""

    def __init__(self, known: KnownEntities, policy: MaskPolicy, result: MaskResult) -> None:
        written: list[str] = []
        values: set[str] = set()
        streets: set[str] = set()
        for tag in result.tag_map.tags():
            match, entry = TAG_PATTERN.fullmatch(tag), result.tag_map.entry(tag)
            if match is None or entry is None:
                continue
            kind = TagKind(match["kind"])
            if kind in _PERSON_KINDS:
                written += entry.surfaces
            elif kind not in (TagKind.SENDER, TagKind.LITERAL):
                values.update(_solid(surface) for surface in entry.surfaces)
            if kind is TagKind.ADDRESS:
                streets.update(*map(_street_names, entry.surfaces))
        self._values = {value for value in values if len(value) >= _MIN_VALUE}
        self._phrases: set[str] = set()
        self._streets: set[str] = set()
        if not policy.strict:
            return
        self._streets = streets
        for person in known.persons:
            written += (person.display_name, *person.variants)
        self._phrases = {word for name in written for word in _name_words(name)} | {
            bare
            for bare in map(without_legal_form, (*known.sender_names, *known.uncounted_senders))
            if len(bare) >= dictionary.MIN_FORM_LENGTH
        }

    def found_in(self, label: str) -> bool:
        folded, solid, spaced = normalise(label), _solid(label), f" {_spaced(label)} "
        return (
            any(value in solid for value in self._values)
            or any(_holds(folded, phrase) for phrase in self._phrases)
            or any(f" {street} " in spaced for street in self._streets)
        )


def _street_names(address: str) -> set[str]:
    """The street of a masked address without its house number ("kerkstraat" of "Kerkstraat
    12"), and its last word on its own."""
    words = _spaced(address).split()
    end = next((i for i, word in enumerate(words) if i and word[0].isdigit()), len(words))
    street = words[:end]
    if not street or street[0] in _NO_STREET:
        return set()
    names = {" ".join(street)}
    if len(street[-1]) >= _MIN_STREET_WORD:
        names.add(street[-1])
    return {name for name in names if len(name) >= dictionary.MIN_FORM_LENGTH}


def _name_words(name: str) -> list[str]:
    """The words of a person's name, folded: no initials, no particles ("van", "de") and no
    title or household word before it ("Familie de Vries", "Fam. de Vries"); joined by a hyphen
    such a word is part of the name ("Heer-Jansen"). The last word is always the name ("Jan de
    Heer")."""
    words = [
        (bare, after)
        for word, after in _WORDS.findall(normalise(name))
        if len(bare := word.strip("'\u2019")) >= dictionary.SHORT_FORM_LENGTH
        and not {word, bare} & _PARTICLES
    ]
    while len(words) > 1:
        first, after = words[0]
        if first not in _TITLE_WORDS or not (after.isspace() or after == "."):
            break
        words.pop(0)
    return [word for word, _after in words]


def without_legal_form(name: str) -> str:
    """A sender's name, folded, without its legal form: "vattenfall" of "Vattenfall N.V."."""
    folded = normalise(name)
    bare = _LEGAL_FORM.sub("", folded).rstrip(" ,") or folded
    return _LEGAL_PREFIX.sub("", bare)


def _solid(text: str) -> str:
    """Letters and digits only, folded: a number or address however it is spaced."""
    return "".join(char for char in normalise(text) if char.isalnum())


def _spaced(text: str) -> str:
    """The words of `text`, folded, with one space between them and no punctuation."""
    return " ".join("".join(c if c.isalnum() else " " for c in normalise(text)).split())


def _holds(text: str, phrase: str) -> bool:
    """Whether `text` holds `phrase` as whole words; both are normalised."""
    start = text.find(phrase)
    while start != -1:
        end = start + len(phrase)
        if not text[start - 1 : start].isalnum() and not text[end : end + 1].isalnum():
            return True
        start = text.find(phrase, start + 1)
    return False
