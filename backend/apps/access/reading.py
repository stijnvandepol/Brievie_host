"""Whether this server reads letters at all (owner decision E1).

In the one-container form the parser refuses to run where the kernel has no filter for it (a
Synology): the server starts, the app's scans are kept and none is read; a PDF is refused
(`reading_unavailable`, its pages are counted by the parser). Every member is told, not
only the server admin, so a letter that stays "being read" has a reason. Reads the parser's
own word (`apps.parser.client.state`); other forms say nothing. Where the optional parser
container serves instead (design 2026-12-15), reading works (`client.choose`)."""

import os

from django.utils.translation import gettext as _

from apps.common.layout import ONE


def reading_unavailable() -> bool:
    if os.environ.get("BRIEVIE_LAYOUT", "") != ONE:
        return False
    from apps import parser
    from apps.parser import client

    builtin = client.state()
    if builtin != parser.UNAVAILABLE:
        return False
    return client.choose(builtin, client.external_state()) == ""


def kernel_refuses() -> bool:
    """The cause is the kernel and it does not pass by itself: the one container, the
    built-in parser's own refusal (`client.refused`), and no parser container mounted or
    speaking. A parser container that starts or stopped, or a built-in parser that hangs, is
    not this (review of PR #180, B-2): those say "try again later"."""
    if os.environ.get("BRIEVIE_LAYOUT", "") != ONE:
        return False
    from apps import parser
    from apps.common.mountpoint import is_mount_point
    from apps.parser import client

    if not client.refused():
        return False
    return not is_mount_point(parser.EXTERNAL) and client.external_state() == ""


def reading_unavailable_reason() -> str:
    """The Dutch sentence (or English, by the caller's language) for the banner; "" when
    reading works."""
    if not reading_unavailable():
        return ""
    from apps import parser
    from apps.common.mountpoint import is_mount_point
    from apps.parser import client

    if is_mount_point(parser.EXTERNAL) or client.external_state() != "":
        # The parser container is there but does not serve now: stopped, starting or
        # refusing (e2e test of 0.9.0, K14). Not the kernel's sentence.
        return _(
            "De aparte parsercontainer leest nu geen post: hij is gestopt, start nog of "
            "weigert. Brieven worden gelezen zodra hij weer draait."
        )
    if not kernel_refuses():
        # The built-in parser hangs or restarts on a kernel that has the filter.
        return _(
            "Brievie kan nu even geen post lezen: het lezen start nog of reageert niet. "
            "Brieven worden gelezen zodra het weer werkt."
        )
    # 0.9.9 (Synology test of 0.9.8, B2): a PDF is refused here (counting its pages needs
    # the parser); only the app's scans are kept, unread.
    return _(
        "Deze server laat de afscherming van het lezen niet toe (de kernel mist het filter, "
        "zoals op een Synology). Een PDF kan Brievie hier niet aannemen; scans uit de app "
        "worden bewaard, maar niet gelezen. Gebruik het compose-bestand met de "
        "parsercontainer (brievie-compose-parser.yml)."
    )
