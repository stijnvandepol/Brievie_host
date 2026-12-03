"""The forms an image can be (`BRIEVIE_LAYOUT`) and what they have in common.

`services`: the nine-service file. `two`: two containers, every Brievie process under s6 in
one of them, PostgreSQL in the other. `one`: the same process model, PostgreSQL inside the
same container. A branch about the process model (uids, sockets, volumes, the parser as its
own service) asks `supervised`; a branch about a separate PostgreSQL container, its password
or its volume must name `two` itself. Pure: no Django, no database.
"""

SERVICES = "services"
TWO = "two"
ONE = "one"


def supervised(layout: str) -> bool:
    """Whether the processes run under s6 in one image (forms `two` and `one`)."""
    return layout in (TWO, ONE)
