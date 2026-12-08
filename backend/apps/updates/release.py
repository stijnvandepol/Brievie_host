"""Versions, `deploy/release.json` and the Dutch sentences of the start gate's refusals.

Pure: no database, no files, no Django but the lazy Dutch texts. A release that needs
another start gate says so with a `format` this code does not know.
"""

import json
import re
from dataclasses import dataclass
from typing import Literal

from django.utils.functional import Promise
from django.utils.translation import gettext_lazy as _

RELEASE_FORMAT = 1
# Room for building the target's image (layers, the web build, the virtualenv).
BUILD_RESERVE_BYTES = 4 * 1024**3

# ASCII digits only (`\d` would take any script's digits); at most four per part.
_PART = r"(0|[1-9][0-9]{0,3})"
_VERSION = re.compile(rf"v?{_PART}\.{_PART}\.{_PART}")
_RELEASE_KEYS = frozenset({"format", "version", "min_upgrade_from", "postgres_major"})
_POSTGRES_MAJORS = range(10, 100)


class ReleaseError(Exception):
    """A refusal by code; the sentence is in REASONS."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, order=True)
class Version:
    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, text: str) -> "Version":
        """`X.Y.Z` or `vX.Y.Z`, nothing around it; anything else `version_invalid`."""
        match = _VERSION.fullmatch(text)
        if match is None:
            raise ReleaseError("version_invalid")
        return cls(int(match.group(1)), int(match.group(2)), int(match.group(3)))

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


@dataclass(frozen=True)
class Release:
    version: Version
    min_upgrade_from: Version
    postgres_major: int


@dataclass(frozen=True)
class Decision:
    outcome: Literal["allowed", "already", "refused"]
    code: str = ""
    go_first: Version | None = None


def _plain_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _version_field(value: object) -> Version:
    if not isinstance(value, str):
        raise ReleaseError("release_invalid")
    try:
        return Version.parse(value)
    except ReleaseError:
        raise ReleaseError("release_invalid") from None


def parse_release(text: str) -> Release:
    """One `deploy/release.json`. A `format` other than 1 is `release_format_unknown`
    (a later release that this updater cannot do); any other fault `release_invalid`."""
    try:
        data = json.loads(text)
    except ValueError:
        raise ReleaseError("release_invalid") from None
    if not isinstance(data, dict):
        raise ReleaseError("release_invalid")
    if "format" not in data:
        raise ReleaseError("release_invalid")
    if not _plain_int(data["format"]) or data["format"] != RELEASE_FORMAT:
        raise ReleaseError("release_format_unknown")
    if set(data) != _RELEASE_KEYS:
        raise ReleaseError("release_invalid")
    version = _version_field(data["version"])
    minimum = _version_field(data["min_upgrade_from"])
    major = data["postgres_major"]
    if not _plain_int(major) or major not in _POSTGRES_MAJORS:
        raise ReleaseError("release_invalid")
    if minimum > version:
        raise ReleaseError("release_invalid")
    return Release(version=version, min_upgrade_from=minimum, postgres_major=major)


def space_needed(*, documents_bytes: int, database_bytes: int, fallback: bool) -> int:
    """Free bytes an update needs: the build, plus a copy of the data for the fallback."""
    return BUILD_RESERVE_BYTES + (documents_bytes + database_bytes if fallback else 0)


NOTHING_CHANGED = _("Er is niets veranderd.")

# Dutch (B1). {installed}, {target}, {go_first} and {postgres_major} are filled in.
REASONS: dict[str, Promise] = {
    "version_invalid": _("Een versie ziet eruit als 0.3.0."),
    "downgrade": _(
        "Een oudere versie installeren kan niet. Terug ga je met een herstel van de back-up "
        "van vóór het bijwerken."
    ),
    "release_invalid": _("De gegevens van versie {target} (deploy/release.json) kloppen niet."),
    "release_format_unknown": _(
        "Versie {target} moet op een nieuwere manier worden bijgewerkt dan deze versie kent. "
        'Lees "Voor je bijwerkt" in CHANGELOG.md.'
    ),
    "unknown_migrations": _(
        "Je zet een oudere versie op nieuwere gegevens: de database heeft stappen die versie "
        "{target} niet kent. Zet de nieuwere versie terug, of herstel de back-up van vóór het "
        "bijwerken (pre-update-<versie>)."
    ),
    # True for every {go_first}: from 0.5.x the step is 0.6.0, whose image is not the
    # one-container form and refuses this file (`compose_too_new`), so the step is that
    # version with its own file and instructions (spec one container S 8.4).
    "jump_too_large": _(
        "Van versie {installed} kun je niet in één keer naar {target}. "
        "Werk eerst bij naar versie {go_first}, met het compose-bestand en de uitleg van "
        "versie {go_first}. Start daarna versie {target}."
    ),
    "postgres_major_differs": _(
        "Versie {target} hoort bij PostgreSQL {postgres_major}, maar de database draait op een "
        "andere hoofdversie. Die overstap maakt het bijwerken niet. "
        'Lees "Voor je bijwerkt" in CHANGELOG.md.'
    ),
    "compose_too_old": _(
        "Dit compose-bestand is te oud voor versie {target}. Haal het nieuwe bestand op "
        "(bij de release) en plak het in de plaats van dit bestand."
    ),
    # The same refusal on the two-container image (apps.updates.gate.reason_code).
    "compose_too_old_two": _(
        "Dit bestand hoort bij de oude vorm van Brievie. "
        "Gebruik het nieuwe bestand van brievie.com/nl/install."
    ),
    # The two-container file of 0.6.0 (revision 2) on the one-container image: its own
    # `postgres` container keeps running until the new file replaces it (S 8.1).
    "compose_too_old_one": _(
        "Dit bestand hoort bij Brievie in twee containers. Brievie draait nu in één "
        "container. Gebruik het nieuwe bestand van brievie.com/nl/install en neem je eigen "
        "instellingen over. De oude container postgres draait tot dan gewoon door."
    ),
    "compose_too_new": _(
        "Dit compose-bestand is nieuwer dan versie {target} kent. Gebruik het compose-bestand "
        "van versie {target}, of zet de versie in het bestand op de nieuwere versie."
    ),
    "no_space": _(
        "Er is te weinig vrije ruimte om bij te werken met een back-up vooraf. "
        "Maak ruimte vrij en start opnieuw."
    ),
    "adopt_needed": _(
        "Er zijn gegevens, maar niet vastgelegd welke versie erbij hoort. "
        "Zet BRIEVIE_ADOPT_VERSION={target} in de instellingen als dit de versie is die nu draait."
    ),
    "adopt_differs": _(
        "BRIEVIE_ADOPT_VERSION is niet gelijk aan de versie van dit image ({target}). "
        "Neem de versie over die nu draait; bijwerken doe je daarna."
    ),
}


def refusal_message(
    decision: Decision, *, installed: Version, target: Version, postgres_major: int
) -> str:
    """The Dutch sentence for a refused jump, ending in "Er is niets veranderd."."""
    template = str(REASONS.get(decision.code, REASONS["release_invalid"]))
    text = template.format(
        installed=installed,
        target=target,
        go_first=decision.go_first or "",
        postgres_major=postgres_major,
    )
    # A sentence that ends in a command keeps it alone on its line, to copy it.
    separator = " " if text.endswith(".") else "\n"
    return f"{text}{separator}{NOTHING_CHANGED}"
