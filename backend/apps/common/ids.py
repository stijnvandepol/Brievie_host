"""The fixed uids and gids of the brievie image (spec S 3.3 of the two-container design, S 5.1
of the one-container design).

Pure: no Django import. `deploy/brievie/ids` holds the same table as `NAME=number` lines for
the shell scripts of the image; `tests/test_one_image.py` compares the two.
"""

from dataclasses import dataclass

KEEPER = 10001  # today's single uid: the back-up folder and the scan share carry it
API = 10002
WORKER = 10003
INTAKE = 10004
CADDY = 10005
PARSER = 10006
INIT = 10007
# Calls out for an integration (export-integration spec S 5.1): queues `outbound` and `mail`.
COURIER = 10008

DATA_GID = 10010  # the documents tree
WEB_GID = 10011  # may open the api's socket: only Caddy
PARSE_GID = 10012  # may open the parser's socket
AUTHORITY_GID = 10013  # the CA copy for the back-up
DB_GID = 10014  # may open PostgreSQL's socket; the socket directory is set-group-id `db`

POSTGRES = 999  # the uid and gid of the stock postgres image, kept so a 0.6.0 volume is its own

# The capabilities the compose file gives the container (spec S 3.6), by kernel number.
CONTAINER_CAPABILITIES: dict[str, int] = {
    "CHOWN": 0,
    "DAC_OVERRIDE": 1,
    "FOWNER": 3,
    "KILL": 5,
    "SETGID": 6,
    "SETUID": 7,
}


@dataclass(frozen=True)
class Process:
    uid: int
    gid: int
    groups: tuple[int, ...]


PROCESSES: dict[str, Process] = {
    "entry": Process(0, 0, ()),
    "keeper": Process(KEEPER, KEEPER, (DATA_GID, AUTHORITY_GID, DB_GID)),
    "api": Process(API, API, (DATA_GID, PARSE_GID, DB_GID)),
    "worker": Process(WORKER, WORKER, (DATA_GID, PARSE_GID, DB_GID)),
    # plus the scan gid at run time
    "intake": Process(INTAKE, INTAKE, (DATA_GID, PARSE_GID, DB_GID)),
    "caddy": Process(CADDY, CADDY, (WEB_GID,)),
    "parser": Process(PARSER, PARSER, ()),
    "init": Process(INIT, INIT, (DB_GID,)),
    # Opens pages to send (`data`), every mail through the parser (`parse`); no scan group.
    "courier": Process(COURIER, COURIER, (DATA_GID, PARSE_GID, DB_GID)),
    "publish": Process(CADDY, CADDY, (AUTHORITY_GID,)),
    # In no group, not even `db`: the socket gets its group from its directory (S 5.3).
    "postgres": Process(POSTGRES, POSTGRES, ()),
}
