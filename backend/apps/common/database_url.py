"""A database URL as Django's settings dict, with a unix socket directory decoded.

django-environ keeps a percent-encoded host as it is (`%2Frun%2Fpostgresql`), and libpq does
not decode it, so the socket URLs of form `one` (`postgres://role@%2Frun%2Fpostgresql/db`,
spec S 5.5) would name a host that does not exist. A host that is a directory (it starts with
`%2F`) is decoded here; every other URL passes through unchanged.
"""

from urllib.parse import unquote

import environ


def config(url: str) -> dict[str, object]:
    parsed: dict[str, object] = dict(environ.Env.db_url_config(url))
    host = parsed.get("HOST")
    if isinstance(host, str) and host.lower().startswith("%2f"):
        parsed["HOST"] = unquote(host)
    return parsed
