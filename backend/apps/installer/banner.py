"""The block a start writes in the log once it is ready (0.9.3): where Brievie is, how to set
it up, whether this machine reads letters in the container, and the back-up folder.

Pure: `lines` takes what the start saw and returns the text through gettext (Dutch is the
source); `entry` prints it in the log's language, English (`apps.common.log_language`). It is
never a code, a token or a folder of the host. It does not say the words the installation
code's own line starts with ("Setup code:"; CI counts those lines).
"""

from collections.abc import Mapping
from typing import Literal

from django.utils.translation import gettext as _

from apps.common import ids
from apps.installer.backup_folder import Folder
from apps.installer.setting_values import YES, example_setup_token, server_name

# How letters are read here (0.9.6): through the parser container, in this container (0.9.8:
# `container_spare` when a parser container is there too and waits), or not at all because
# the kernel refuses the parser's socket filter.
Reading = Literal["parser", "container", "container_spare", "no_filter"]


def reading(*, filter_works: bool, parser_container: bool) -> Reading:
    """How letters are read here, as `apps.parser.client.choose` picks: in this container
    when the filter really installs here (`nosocket.available`, the parser's own test, not
    only the `Seccomp:` line of the kernel); else the parser container when its volume is
    mounted; else not at all."""
    if filter_works:
        return "container_spare" if parser_container else "container"
    return "parser" if parser_container else "no_filter"


def _address(host: str, port: str) -> str:
    return f"https://{host}" if port in ("", "443") else f"https://{host}:{port}"


def _reading_line(how: Reading) -> str:
    if how == "parser":
        return _("Brieven lezen: via de parsercontainer.")
    if how == "container":
        return _("Brieven lezen: in deze container.")
    if how == "container_spare":
        return _(
            "Brieven lezen: in deze container. De parsercontainer draait ook, maar is hier niet "
            "nodig: die leest alleen waar de kernel de afscherming niet toelaat."
        )
    return _(
        "Brieven lezen: werkt niet met dit bestand, deze kernel laat de afscherming van het "
        "lezen niet toe (vaak een Synology). Gebruik brievie-compose-parser.yml "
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
    if not folder.marker and _auto_init_on(environ):
        return _(
            "Back-up: /backup is nog niet klaargezet. BRIEVIE_BACKUP_AUTO_INIT zet alleen een "
            "lege map vanzelf klaar, en alleen als hier nooit eerder een back-upbestemming was "
            "(de reden staat dan hierboven in dit log). Is dit de goede map? Typ docker compose "
            "exec brievie brievie-manage backup_init."
        )
    if not folder.marker:
        return _(
            'Back-up: /backup is nog niet klaargezet. Zet BRIEVIE_BACKUP_AUTO_INIT op "true" '
            "(een lege map), of typ docker compose exec brievie brievie-manage backup_init."
        )
    return _("Back-up: /backup is klaar.")


def _auto_init_on(environ: Mapping[str, str]) -> bool:
    return environ.get("BRIEVIE_BACKUP_AUTO_INIT", "").strip().lower() in YES


def _own_code(environ: Mapping[str, str]) -> bool:
    # The setting has no `_FILE` form (`brievie.settings` reads the value only); an example
    # value is not used, so the code is in the log then.
    value = environ.get("BRIEVIE_SETUP_TOKEN", "").strip()
    return bool(value) and not example_setup_token(value)


def _code_lines(environ: Mapping[str, str], set_up: bool | None) -> list[str]:
    """Where the installation code is (0.9.7): only while nobody has set Brievie up, or when
    that is not known (`set_up` None); with an own BRIEVIE_SETUP_TOKEN no code is in the log,
    so the block says to use that one."""
    if set_up:
        return []
    if _own_code(environ):
        return [_("Nog niet ingesteld? Gebruik je eigen code uit BRIEVIE_SETUP_TOKEN.")]
    return [
        _(
            "Nog niet ingesteld? De installatiecode staat in dit log. Synology Container "
            "Manager: Container, brievie, Log. Gewoon Docker: docker compose logs brievie."
        ),
        _(
            "Liever een eigen code? Zet BRIEVIE_SETUP_TOKEN (16 tekens of meer, maak er een "
            "met openssl rand -hex 12) in het compose-bestand en start opnieuw. Na de "
            "installatie doet de code niets meer. Kwijt? Typ docker compose exec brievie "
            "brievie-manage prepare_setup_token --new."
        ),
    ]


def lines(
    environ: Mapping[str, str],
    *,
    version: str,
    how: Reading,
    folder: Folder | None,
    set_up: bool | None = None,
) -> list[str]:
    """The block, line by line. `set_up`: whether an account exists (None: not known)."""
    host = server_name(environ.get("BRIEVIE_HOSTNAME", ""))
    port = environ.get("BRIEVIE_HTTPS_PORT", "").strip()
    public = server_name(environ.get("BRIEVIE_PUBLIC_HOSTNAME", ""))
    block = [
        "----",
        _("Brievie %(version)s start.") % {"version": version or "?"},
        _("Webadres: %(address)s") % {"address": _address(host, port)},
    ]
    if public:
        block.append(
            _("Van buiten (alleen de app): %(address)s") % {"address": _address(public, "")}
        )
    block += _code_lines(environ, set_up)
    block += [
        _reading_line(how),
        _backup_line(environ, folder),
        "----",
    ]
    return block
