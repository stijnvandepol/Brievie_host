"""The language of the log (0.9.7): English, whatever language the server speaks to people.

What Brievie writes to the container log (`docker logs`, the start, the checks, the
management commands, `brievie-manage`) is read by whoever runs the server, often with help
from a search engine or an AI: one language, English. What people read in the web interface,
the app and the API's `message` stays Dutch first, through gettext (CLAUDE.md).

How each writer gets there:
- `entry` and the other steps before Django (`init_secrets._bootstrap_translation`) set up
  their translation in `LOG_LANGUAGE`.
- A management command (`manage.py`, so every `brievie-manage` command and every phase of
  `prepare_server`) runs in `LOG_LANGUAGE`: `manage.py` marks it in the environment
  (`mark_command`) and `apps.common` activates it once Django is ready (`activate_marked`).
  The Procrastinate workers are not marked: their jobs write mail, webhooks and notices for
  people, in the server's language.
- The system checks say their hints in `LOG_LANGUAGE` in every process (`apps.common.checks`).
- Text a command stores or makes for people to read later (a back-up run's reason, the
  preset labels and rules of a new workspace, the recovery sheet) is made in the server's
  language (`server_language`, `stored`), not the log's.

Pure standard library at import (`entry` imports it before Django).
"""

import contextlib
import os
from collections.abc import Iterator, Sequence

LOG_LANGUAGE = "en"
# Set by manage.py for a command that runs in the log's language; read by apps.common.
MARK = "BRIEVIE_COMMAND_LANGUAGE"
# Commands whose work is for people (the workers' jobs) or a file of the repository (the API
# schema, the catalogue): the server's language.
NOT_MARKED = frozenset({"procrastinate", "export_openapi", "update_messages"})


def mark_command(argv: Sequence[str], environ: "os._Environ[str] | dict[str, str]") -> None:
    """In `manage.py`, before Django starts: a command (not a worker) runs in the log's
    language."""
    if len(argv) > 1 and argv[1] not in NOT_MARKED:
        environ[MARK] = LOG_LANGUAGE
    else:
        environ.pop(MARK, None)


def activate_marked() -> None:
    """In `apps.common`'s `ready`: the log's language for the rest of a marked command."""
    if os.environ.get(MARK) == LOG_LANGUAGE:
        from django.utils import translation

        translation.activate(LOG_LANGUAGE)


def log_gettext(message: str) -> str:
    """`gettext` in the log's language (the catalogue extracts it under the name `_`)."""
    from django.utils import translation

    with translation.override(LOG_LANGUAGE):
        return translation.gettext(message)


@contextlib.contextmanager
def server_language() -> Iterator[None]:
    """What a command makes for people (stored, or a page to print): the server's language."""
    from django.conf import settings
    from django.utils import translation

    with translation.override(settings.LANGUAGE_CODE):
        yield


def stored(text: object) -> str:
    """A (lazy) text a command stores for people: in the server's language."""
    with server_language():
        return str(text)
