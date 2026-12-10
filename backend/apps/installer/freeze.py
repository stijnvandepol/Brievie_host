"""The write stop of an update: the database goes read-only for everyone but `init`.

In compose the old api and worker keep running until `init` has finished, and the
emergency back-up and the migrations must not race a write. `ALTER DATABASE ... SET
default_transaction_read_only = on` makes every NEW session read-only, whichever version
of the api opens it; the sessions of the app role that exist are ended, so the old api
reconnects read-only. A connection that must write (`init`'s own) sets
`default_transaction_read_only=off` in its options (settings: BRIEVIE_INIT_WRITABLE).
Superuser only, through a connection to the `postgres` database.
"""

from psycopg import sql

from apps.installer.database import Connect, Connection, Names

SETTING = "default_transaction_read_only"
# Set once the back-up is done and the migrations start: a frozen database without it was
# frozen by a start that never got to migrate, so its back-up can simply be made again.
MIGRATING = "brievie.migrating"


# A restore is filling the database (review of PR #130, I2; spec 2026-12-09 B13): set before
# the dump is loaded, removed only by the transaction that pauses every grant to post the
# dump brought back (`apps.backup.restore.close_interrupted_runs`). A setting of the
# database, so it is outside the dump and outlives a load that was killed. While it is set
# every start refuses (`prepare.judge`, `restore_incomplete`): a half-done restore never
# serves the dump's grants.
RESTORING = "brievie.restoring"


def mark_restoring(conn: Connection) -> None:
    """On the database being restored, as the superuser, before anything is loaded."""
    conn.execute(
        sql.SQL("ALTER DATABASE {} SET brievie.restoring = 'on'").format(
            sql.Identifier(conn.info.dbname)
        )
    )


def clear_restoring(conn: Connection) -> None:
    """In the caller's transaction, after the pause: the mark goes only with it. A session
    sees the database's settings from its start, so a database never marked has nothing to
    reset (and the owner role of the tests needs no right to)."""
    row = conn.execute("SELECT current_setting('brievie.restoring', true)").fetchone()
    if row is not None and row[0] == "on":
        conn.execute(
            sql.SQL("ALTER DATABASE {} RESET brievie.restoring").format(
                sql.Identifier(conn.info.dbname)
            )
        )


def freeze(connect: Connect, names: Names) -> None:
    with connect("postgres") as server:
        server.execute(
            sql.SQL("ALTER DATABASE {} SET default_transaction_read_only = on").format(
                sql.Identifier(names.database)
            )
        )
        server.execute(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity"
            " WHERE datname = %s AND usename = %s AND pid <> pg_backend_pid()",
            [names.database, names.app],
        )


def mark_migrating(connect: Connect, names: Names) -> None:
    with connect("postgres") as server:
        server.execute(
            sql.SQL("ALTER DATABASE {} SET brievie.migrating = 'on'").format(
                sql.Identifier(names.database)
            )
        )


def thaw(connect: Connect, names: Names) -> None:
    with connect("postgres") as server:
        for setting in (SETTING, MIGRATING):
            server.execute(
                sql.SQL("ALTER DATABASE {} RESET {}").format(
                    sql.Identifier(names.database), sql.SQL(setting)
                )
            )


def _settings(connect: Connect, names: Names) -> list[str]:
    with connect("postgres") as server:
        rows = server.execute(
            "SELECT s.setconfig FROM pg_db_role_setting s JOIN pg_database d"
            " ON d.oid = s.setdatabase WHERE d.datname = %s AND s.setrole = 0",
            [names.database],
        ).fetchall()
    return [str(entry).replace(" ", "").lower() for (config,) in rows for entry in (config or [])]


def is_frozen(connect: Connect, names: Names) -> bool:
    return f"{SETTING}=on" in _settings(connect, names)


def is_migrating(connect: Connect, names: Names) -> bool:
    """Whether a start went on to migrate after the back-up (the schema may have changed)."""
    return f"{MIGRATING}='on'" in _settings(connect, names) or f"{MIGRATING}=on" in _settings(
        connect, names
    )


def is_restoring(connect: Connect, names: Names) -> bool:
    """Whether a restore of the database did not finish (`mark_restoring`)."""
    found = _settings(connect, names)
    return f"{RESTORING}='on'" in found or f"{RESTORING}=on" in found


# What any session of the database sees of the mark (ALTER DATABASE ... SET applies to every
# new session): the keeper's back-up phase has no superuser password to read the catalogue.
SESSION_MIGRATING = "SELECT current_setting('brievie.migrating', true)"


def session_is_migrating(conn: Connection) -> bool:
    """The migrating mark as this session sees it (any role; read at its start)."""
    row = conn.execute(SESSION_MIGRATING).fetchone()
    return row is not None and str(row[0] or "").strip().lower() == "on"
