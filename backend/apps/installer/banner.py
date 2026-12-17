"""The block a start writes in the log once it is ready (0.9.3): where Brievie is, how to set
it up, whether this machine reads letters in the container, and the back-up folder.

Pure: `lines` takes what the start saw and returns the Dutch text (through gettext, so an
English server says it in English). `entry` prints it; it is never a code, a token or a
folder of the host. It does not say the word the installation code's own line starts with
(CI counts those lines).
"""

from collections.abc import Mapping
from typing import Literal

from django.utils.translation import gettext as _

from apps.common import ids
from apps.installer.backup_folder import Folder

# What `/proc/self/status` says (`Seccomp:`); "" when the kernel has no such line.
Reading = Literal["parser", "container", "no_seccomp"]


def reading(seccomp_field: str, *, parser_container: bool) -> Reading:
    """How letters are read here: the parser container when its volume is mounted; else in
    this container when the kernel knows seccomp (any `Seccomp:` value); else not at all."""
    if parser_container:
        return "parser"
    return "container" if seccomp_field.strip() else "no_seccomp"


def seccomp_field(status_text: str) -> str:
    """The value of the `Seccomp:` line of a `/proc/<pid>/status` text; "" without one."""
    for line in status_text.splitlines():
        field, _sep, value = line.partition(":")
        if field == "Seccomp":
            return value.strip()
    return ""


def _address(host: str, port: str) -> str:
    return f"https://{host}" if port in ("", "443") else f"https://{host}:{port}"


def _reading_line(how: Reading) -> str:
    if how == "parser":
        return _("Brieven lezen: via de parsercontainer.")
    if how == "container":
        return _("Brieven lezen: in deze container.")
    return _(
        "Brieven lezen: lukt hier niet, deze computer heeft geen seccomp (vaak een Synology). "
        "Gebruik het bestand met de parsercontainer: brievie-compose-parser.yml "
        "(docs/SELFHOST.md, sectie 24b)."
    )


def _backup_line(environ: Mapping[str, str], folder: Folder | None) -> str:
    if folder is None:
        if environ.get("BRIEVIE_BACKUP_REPOSITORY", "").strip():
            return _("Back-up: naar de opslag van BRIEVIE_BACKUP_REPOSITORY.")
        return _(
            "Back-up: geen back-upmap. Koppel er een aan /backup (docs/SELFHOST.md, sectie "
            "24); zonder map maakt Brievie geen back-ups."
        )
    if not folder.keepers:
        return _(
            "Back-up: Brievie kan niet schrijven in /backup. Typ op de NAS: sudo chown -R "
            "%(uid)s:%(uid)s <je back-upmap>."
        ) % {"uid": ids.KEEPER}
    if not folder.marker:
        return _(
            'Back-up: /backup is nog niet klaargezet. Zet BRIEVIE_BACKUP_AUTO_INIT op "true" '
            "(een lege map), of typ docker compose exec brievie brievie-manage backup_init."
        )
    return _("Back-up: /backup is klaar.")


def lines(
    environ: Mapping[str, str], *, version: str, how: Reading, folder: Folder | None
) -> list[str]:
    """The block, line by line."""
    host = environ.get("BRIEVIE_HOSTNAME", "").strip()
    port = environ.get("BRIEVIE_HTTPS_PORT", "").strip()
    public = environ.get("BRIEVIE_PUBLIC_HOSTNAME", "").strip()
    block = [
        "----",
        _("Brievie %(version)s start.") % {"version": version or "?"},
        _("Webadres: %(address)s") % {"address": _address(host, port)},
    ]
    if public:
        block.append(
            _("Van buiten (alleen de app): %(address)s") % {"address": _address(public, "")}
        )
    block += [
        _(
            "Nog niet ingesteld? De installatiecode staat in dit log. Synology Container "
            "Manager: Container, brievie, Log. Gewoon Docker: docker compose logs brievie."
        ),
        _(
            "Liever een eigen code? Zet BRIEVIE_SETUP_TOKEN (16 tekens of meer) in het "
            "compose-bestand en start opnieuw. Kwijt? Typ docker compose exec brievie "
            "brievie-manage prepare_setup_token --new."
        ),
        _reading_line(how),
        _backup_line(environ, folder),
        "----",
    ]
    return block
