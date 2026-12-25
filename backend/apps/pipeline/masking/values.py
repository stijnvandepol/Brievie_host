"""The masker's vocabulary: what to mask (`MaskPolicy`), what the workspace knows
(`KnownEntities`), and what comes back (`MaskResult`, `MaskCounts`).

Pure value types. Nothing here holds a database row: the caller turns persons, labels
and settings into these before it calls the masker, so the masker can be tested on
plain data and never reaches the database.

A value from a letter (a name, an IBAN, a tag's original) never appears in a `repr`:
the masked text and the tag map are left out, so a log line or a traceback that prints a
result shows counts only.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType
from typing import cast
from uuid import UUID

from apps.pipeline.masking.tags import TagMap


class Category(StrEnum):
    """A switch of the `masked` and `strict` presets. BSN is no category: it is always
    masked."""

    NAMES = "names"
    ADDRESSES = "addresses"
    CONTACT = "contact"
    NUMBERS = "numbers"


ALL_CATEGORIES: frozenset[Category] = frozenset(Category)


class Preset(StrEnum):
    """How much the masker changes.

    `masked` replaces what it recognises with typed tags and keeps the sender. `strict`
    does that too, and tells the story differently: a person with a known role becomes
    that role (`[ONTVANGER]`, `[PARTNER_1]`), a sender the workspace knows becomes
    `[AFZENDER]`, a name after a title ("dhr.", "mevrouw") is masked even when nobody
    knows it.

    The workspace presets `full` and `local_only` need no masker: `full` is
    `MaskPolicy.bsn_only()` (the BSN mask every text already gets) with
    `named_persons_only`, and `local_only` never calls an external service.
    """

    MASKED = "masked"
    STRICT = "strict"


@dataclass(frozen=True, slots=True)
class MaskPolicy:
    """What one request masks: a preset and the categories switched on."""

    preset: Preset = Preset.MASKED
    categories: frozenset[Category] = ALL_CATEGORIES
    # Whether the label names go along.
    label_names: bool = True
    # With names not masked: whether only the persons the letter may name go along (`full`),
    # or every person (a service on the own network).
    named_persons_only: bool = False

    @classmethod
    def bsn_only(cls) -> "MaskPolicy":
        """Every category off, so only the BSN is masked: the own network, and the base of
        the `full` preset (`settings_service.mask_policy`)."""
        return cls(Preset.MASKED, frozenset())

    @property
    def strict(self) -> bool:
        return self.preset is Preset.STRICT

    def masks(self, category: Category | None) -> bool:
        """Whether a detector of `category` runs. `None` is the masker's own bookkeeping
        (a literal tag in the letter), which always runs."""
        return category is None or category in self.categories


class PersonRole(StrEnum):
    """The role `strict` tells instead of a name. The caller decides it: the masker
    never guesses who a person is to the reader."""

    RECIPIENT = "recipient"
    PARTNER = "partner"
    CHILD = "child"


@dataclass(frozen=True, slots=True)
class KnownPerson:
    """A person of the workspace: the name, how letters write it, and a role if known."""

    person_id: UUID
    display_name: str
    variants: tuple[str, ...] = ()
    role: PersonRole | None = None


@dataclass(frozen=True, slots=True)
class KnownEntities:
    """What the workspace knows and the letter may print: the dictionary layer.

    `addresses` are free text ("Kerkstraat 12, 1234 AB Utrecht"); each part with a digit
    is looked for on its own, because a letter breaks an address over lines.
    `sender_names` are senders confirmed before; only `strict` masks them.
    `uncounted_senders` are masked under `strict` as well: senders known only from private
    letters. The masker and the guard treat them as senders; the caller shows only the
    counts of a run without them (`apps.pipeline.outgoing.prepare`), so no count tells that
    such a letter exists.

    A letter and each of its labels are read with the same entities, so what a reader derives
    from them (the forms of every name) is made once and kept here (`once`): for as long as
    this object lives, never longer.
    """

    persons: tuple[KnownPerson, ...] = ()
    addresses: tuple[str, ...] = ()
    ibans: tuple[str, ...] = ()
    customer_numbers: tuple[str, ...] = ()
    sender_names: tuple[str, ...] = ()
    uncounted_senders: tuple[str, ...] = ()
    _made: dict[object, object] = field(default_factory=dict, init=False, repr=False, compare=False)

    def once[T](self, make: "Callable[[KnownEntities], T]") -> T:
        """`make(self)`, made at the first call and the same object after that. The masker
        and the guard each bring their own `make`: neither reads what the other derived."""
        if make not in self._made:
            self._made[make] = make(self)
        return cast(T, self._made[make])


@dataclass(frozen=True, slots=True)
class MaskCounts:
    """How many places were masked, per category. Counts only: never a value or a tag,
    so they may be logged and stored."""

    names: int = 0
    addresses: int = 0
    contact: int = 0
    numbers: int = 0
    bsn: int = 0

    @property
    def total(self) -> int:
        return self.names + self.addresses + self.contact + self.numbers + self.bsn

    def as_dict(self) -> dict[str, int]:
        return {
            "names": self.names,
            "addresses": self.addresses,
            "contact": self.contact,
            "numbers": self.numbers,
            "bsn": self.bsn,
        }


def _empty_person_tags() -> Mapping[UUID, str]:
    return MappingProxyType({})


@dataclass(frozen=True, slots=True)
class MaskResult:
    """The text to send, the way back (`tag_map`, in memory for this request only) and
    the counts for the send log.

    `person_tags` says which tag each known person got in this letter, so the person list
    of the prompt can name the tag instead of the name (`mask_people_list`). A name that
    several persons share has a tag of its own and no entry there; `named_persons` holds
    everybody a masked name may mean, those who share it included.
    """

    text: str = field(repr=False)
    tag_map: TagMap = field(repr=False)
    counts: MaskCounts = MaskCounts()
    person_tags: Mapping[UUID, str] = field(default_factory=_empty_person_tags, repr=False)
    named_persons: frozenset[UUID] = field(default=frozenset(), repr=False)
