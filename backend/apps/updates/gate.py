"""The start gate of a compose install: may this image start on this data? (S 4.6)

Pure: no Django import, no database, no files. `./brievie update` checks the jump, the
PostgreSQL major, the space and the back-up before anything changes; with only a compose
file nothing runs first, so the one-shot `init` container asks this function. It reuses
the sentences of `apps.updates.release` (`refusal_message`).
"""

from dataclasses import dataclass
from typing import Literal

from apps.common.layout import ONE, SERVICES, TWO
from apps.updates.release import Release, Version

# The compose file revisions the image accepts (spec one container S 8.1). Every image of this
# release is the one-container image, and its file says "3" (BRIEVIE_COMPOSE_REVISION in
# deploy/brievie/docker-compose.yml). The files of 0.6.0 (the nine-service file "1", the
# two-container file "2") are not accepted any more: such a start is refused as too old, and
# `compose_too_old_one` says where the new file is. Add a number (and the same one in the
# compose file) when a release needs a new service or volume.
ACCEPTED_REVISIONS: dict[str, frozenset[int]] = {
    "one": frozenset({3}),
}
# The names of the forms an image of 0.6.0 or older could be (`BRIEVIE_LAYOUT`, set in
# deploy/Dockerfile.brievie, never in a compose file). A branch about the data of such a form
# (the move from it, the way back to it) still asks for them; what is accepted does not
# depend on them.
LAYOUTS = (SERVICES, TWO, ONE)
DEFAULT_LAYOUT = SERVICES
# The first release with the two-container image: data of an older version came from the
# nine-service form or `./brievie`, and no two-container image of its version exists.
FIRST_TWO_CONTAINER_VERSION = "0.6.0"
# The first release in one container: data of an older version came from the two-container
# file or from the nine-service file (both 0.6.x), and nothing on the volume says which.
FIRST_ONE_CONTAINER_VERSION = "0.7.0"


def layout_of(text: str) -> str:
    """The layout an image says it is; anything unknown (or nothing) is the nine services
    (the unit tests of the backend run so: no image, no variable)."""
    return text if text in LAYOUTS else DEFAULT_LAYOUT


def accepted_for(layout: str) -> frozenset[int]:
    """The compose file revisions this image accepts: only the one-container file's, whatever
    older form the layout names (`layout` is kept for the callers that ask per form)."""
    return ACCEPTED_REVISIONS[ONE]


def revision_refusal(compose_revision: int, accepted: frozenset[int]) -> str:
    """`""`, `compose_too_old` or `compose_too_new`. Below the lowest accepted is too old,
    above the highest too new, a gap inside too old; 0 (missing or not a number) is too old."""
    if compose_revision in accepted:
        return ""
    if accepted and compose_revision > max(accepted):
        return "compose_too_new"
    return "compose_too_old"


# The images on which a file that is too old is an older form's file, not an older revision of
# the same form: the sentence says where the new file is (`compose_too_old_<layout>`).
_NEW_FILE_LAYOUTS = frozenset({"two", "one"})


def reason_code(code: str, layout: str) -> str:
    """The sentence to show for a refusal: on the two- or one-container image a file that is
    too old is an older form's (on `one`, the two-container file of 0.6.0), and the sentence
    says where the new file is."""
    shown = layout_of(layout)
    if code == "compose_too_old" and shown in _NEW_FILE_LAYOUTS:
        return f"compose_too_old_{shown}"
    return code


@dataclass(frozen=True)
class GateDecision:
    outcome: Literal["fresh", "same", "update", "adopt", "refused"]
    code: str = ""
    go_first: Version | None = None


def _refused(code: str, go_first: Version | None = None) -> GateDecision:
    return GateDecision("refused", code, go_first)


def decide_start(
    *,
    image: Version,
    installed: Version | None,
    release: Release,
    database_major: int | None,
    unknown_migrations: bool,
    compose_revision: int,
    accepted_revisions: frozenset[int],
    adopt_version: Version | None,
    has_data: bool,
    free_bytes: int,
    needed_bytes: int,
    derived: bool = False,
) -> GateDecision:
    """The rules in the order of S 4.6; the first that refuses wins.

    1. an older image than the data, or migrations the image does not know;
    2. a jump past `release.min_upgrade_from`;
    3. another PostgreSQL major than the image is built for;
    4. a compose file of a revision the image does not accept;
    5. too little free space (only for an update or an adoption, which make the emergency
       back-up).

    Data without a recorded version, with `adopt_version` equal to the image, is `adopt`:
    the version is taken over after a back-up (`pre-adopt-X.Y.Z`). `derived`: `installed`
    is not recorded but read from the update history (a `./brievie` install that ran
    `./brievie update`); the two-container form takes such data over too, and the derived
    version still judges the downgrade and the jump.
    """
    if unknown_migrations or (installed is not None and image < installed):
        return _refused("unknown_migrations" if unknown_migrations else "downgrade")
    adopting = has_data and (installed is None or derived)
    if adopting:
        if adopt_version is None:
            return _refused("adopt_needed")
        if adopt_version != image:
            return _refused("adopt_differs")
        installed = installed or image
    if installed is not None and installed != image and release.min_upgrade_from > installed:
        return _refused("jump_too_large", go_first=release.min_upgrade_from)
    if database_major is not None and database_major != release.postgres_major:
        return _refused("postgres_major_differs")
    refusal = revision_refusal(compose_revision, accepted_revisions)
    if refusal:
        return _refused(refusal)
    if installed is None:
        return GateDecision("fresh")
    if installed == image and not adopting:
        return GateDecision("same")
    if free_bytes < needed_bytes:
        return _refused("no_space")
    return GateDecision("adopt" if adopting else "update")
