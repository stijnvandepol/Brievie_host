"""The optional settings of the compose file judged at the start (0.9.6): a value that cannot
work refuses the start at once (`refused:setting`, one sentence per setting) instead of a
process that stops on it again and again (`BRIEVIE_BACKUP_HOUR: "25"` took 107 s and some
thousand lines of tracebacks in 0.9.5).

Each rule is the one `brievie.settings` (or `apps.access.gateways`) applies, so a value that
works today is never refused: an int as Python's `int` reads it, with the same bounds; a
yes/no as a word django-environ knows (`true`, `on`, `ok`, `y`, `yes`, `1`, or a no:
`false`, `off`, `n`, `no`, `0`, empty), where an unknown word was silently a no before.
`BRIEVIE_TRUSTED_PROXIES` has its own check (`brievie.E003`, which stops the api at once),
`BRIEVIE_SCAN_GID` its own sentence (the scan folder only). A value is never said: the
sentence names the setting and the rule (the setup token is a secret).

Pure standard library to judge (`entry` runs it before Django); `sentence` uses gettext.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

Kind = Literal["range", "minimum", "yes_no", "choice", "length"]

YES = ("true", "on", "ok", "y", "yes", "1")  # environ.Env.BOOLEAN_TRUE_STRINGS
NO = ("false", "off", "n", "no", "0", "")
SECOND_FACTOR = ("none", "server_admins", "everyone")  # settings.SECOND_FACTOR_RULES
SETUP_TOKEN_MIN = 16
# A setup token that is a known example (0.9.7): words of example values, in any case, or too
# few different characters ("aaaaaaaaaaaaaaaa"). Such a code is not used: the start makes one
# in the log instead (`brievie.settings`, `prepare_setup_token`). Never a built-in code.
EXAMPLE_WORDS = (
    "verander",
    "vervang",
    "voorbeeld",
    "change-me",
    "changeme",
    "change_me",
    "example",
    "placeholder",
    "replace",
    "your-",
    "jouw-",
    "xxxx",
)
EXAMPLE_MIN_DIFFERENT = 6


@dataclass(frozen=True)
class Rule:
    variable: str  # what the process reads
    shown: str  # what the person wrote in the file
    kind: Kind
    low: int = 0
    high: int = 0


RULES = (
    # The file passes BRIEVIE_PORT on as BRIEVIE_HTTPS_PORT.
    Rule("BRIEVIE_HTTPS_PORT", "BRIEVIE_PORT", "range", 1, 65535),
    Rule("BRIEVIE_MAX_UPLOAD_BYTES", "BRIEVIE_MAX_UPLOAD_BYTES", "minimum", 1),
    Rule("BRIEVIE_BACKUP_HOUR", "BRIEVIE_BACKUP_HOUR", "range", 0, 23),
    Rule("BRIEVIE_AUDIT_RETENTION_DAYS", "BRIEVIE_AUDIT_RETENTION_DAYS", "minimum", 90),
    Rule("BRIEVIE_PUBLIC_WEB", "BRIEVIE_PUBLIC_WEB", "yes_no"),
    Rule("BRIEVIE_TRUST_DOCKER_GATEWAY", "BRIEVIE_TRUST_DOCKER_GATEWAY", "yes_no"),
    Rule("BRIEVIE_BACKUP_AUTO_INIT", "BRIEVIE_BACKUP_AUTO_INIT", "yes_no"),
    Rule("BRIEVIE_AI_AUTOPILOT_ALLOWED", "BRIEVIE_AI_AUTOPILOT_ALLOWED", "yes_no"),
    Rule("BRIEVIE_REQUIRE_SECOND_FACTOR", "BRIEVIE_REQUIRE_SECOND_FACTOR", "choice"),
    Rule("BRIEVIE_SETUP_TOKEN", "BRIEVIE_SETUP_TOKEN", "length", SETUP_TOKEN_MIN),
)


def _holds(rule: Rule, value: str) -> bool:
    if rule.kind in ("range", "minimum"):
        try:
            number = int(value)
        except ValueError:
            return False
        if rule.kind == "range":
            return rule.low <= number <= rule.high
        return number >= rule.low
    if rule.kind == "yes_no":
        return value.strip().lower() in YES + NO
    if rule.kind == "choice":
        return value in SECOND_FACTOR
    # An example code is not used, whatever its length (0.9.8, review K1): it is read as
    # empty, the start makes a code in the log and says why.
    if rule.variable == "BRIEVIE_SETUP_TOKEN" and example_setup_token(value):
        return True
    return value.strip() == "" or len(value.strip()) >= rule.low


def wrong(environ: Mapping[str, str]) -> list[Rule]:
    """The rules a set value breaks, in the order of the table; a missing line is the
    default and always holds."""
    return [
        rule
        for rule in RULES
        if rule.variable in environ and not _holds(rule, environ[rule.variable])
    ]


def sentence(rule: Rule) -> str:
    """The one line of the log for a broken rule, in the server's language."""
    from django.utils.translation import gettext as _

    from apps.updates.release import NOTHING_CHANGED

    values = {"name": rule.shown, "low": rule.low, "high": rule.high}
    if rule.kind == "range":
        text = _(
            "%(name)s heeft een waarde die niet kan: gebruik een heel getal van %(low)d tot en "
            "met %(high)d, of haal de regel weg."
        )
    elif rule.kind == "minimum":
        text = _(
            "%(name)s heeft een waarde die niet kan: gebruik een heel getal van %(low)d of "
            "meer, of haal de regel weg."
        )
    elif rule.kind == "yes_no":
        text = _('%(name)s kan alleen "true" of "false" zijn, of haal de regel weg.')
    elif rule.kind == "choice":
        text = _("%(name)s kan alleen none, server_admins of everyone zijn.")
    else:
        # The line is in the compose file (0.9.7): empty is not set.
        text = _("%(name)s moet %(low)d tekens of meer hebben, of laat de waarde leeg.")
    return f"{text % values} {NOTHING_CHANGED}"


def example_setup_token(value: str) -> bool:
    """Whether a (non-empty) setup token is a known example value and is not used."""
    text = value.strip().lower()
    if not text:
        return False
    return any(word in text for word in EXAMPLE_WORDS) or len(set(text)) < EXAMPLE_MIN_DIFFERENT


def server_name(value: str) -> str:
    """A server name as every reader takes it (settings, entry, Caddy's match, the block):
    without the spaces around it, so a name of only spaces is not set (0.9.8, review K2)."""
    return value.strip()


# Said at every start, never refused (review of PR #179): Docker's gateway trusted while a
# public name is set. CI's one-stack runs exactly this on a runner with no forwarded port, and
# Docker Desktop behind a tunnel with no forwarded port is safe too; the danger is a port
# forwarded to this machine, which nothing inside the container can see.
GATEWAY_WITH_PUBLIC_NAME = (
    "brievie entry: BRIEVIE_TRUST_DOCKER_GATEWAY is true while BRIEVIE_PUBLIC_HOSTNAME is set:"
    " every visitor that reaches this machine through a forwarded port now counts as home."
    " Keep it only if no port of this machine is forwarded from the internet (a tunnel such as"
    " cloudflared forwards none); otherwise set BRIEVIE_TRUST_DOCKER_GATEWAY=false."
)


def risky(environ: Mapping[str, str]) -> list[str]:
    """The English lines for the log about settings that work but are risky together."""
    trust = environ.get("BRIEVIE_TRUST_DOCKER_GATEWAY", "").strip().lower() in YES
    public = server_name(environ.get("BRIEVIE_PUBLIC_HOSTNAME", ""))
    return [GATEWAY_WITH_PUBLIC_NAME] if trust and public else []
