"""`prepare.run` against a scratch database: the gate, the freeze, the order of the steps.

The pieces outside the database (migrate, back-up, record) are fakes that log their calls,
so every branch is driven; the freeze is the real one on a real PostgreSQL.
"""

import os
import secrets
from dataclasses import dataclass, field, replace
from pathlib import Path
from uuid import UUID, uuid4

import psycopg
import pytest

from apps.installer import freeze, prepare
from apps.installer.database import Connect, Names, ensure_roles_and_database
from apps.installer.prepare import BackupResult, Deps, MigrateError, unknown_migrations
from apps.updates import gate
from apps.updates.release import Release, Version
from tests.installer_support import PASSWORDS, connect_as

IMAGE = Version.parse("0.5.0")
RELEASE = Release(IMAGE, Version.parse("0.3.0"), 18)
RUN_ID = uuid4()


def v(text: str) -> Version:
    return Version.parse(text)


@dataclass
class Fakes:
    """What `run` did, in order, and what the fakes answer."""

    calls: list[str] = field(default_factory=list)
    said: list[str] = field(default_factory=list)
    complained: list[str] = field(default_factory=list)
    frozen_during: dict[str, bool] = field(default_factory=dict)
    backup_ok: bool = True
    backup_raises: bool = False
    verify_ok: bool = True
    record_raises: bool = False
    migrate_error: MigrateError | None = None
    earlier: UUID | None = None
    recorded: list[tuple[Version | None, Version, UUID | None]] = field(default_factory=list)
    connect: Connect | None = None
    names: Names | None = None

    def is_frozen(self) -> bool:
        assert self.connect is not None
        assert self.names is not None
        return freeze.is_frozen(self.connect, self.names)

    auto_init_note: str = ""
    migrating_during: bool = False

    def auto_init(self) -> str:
        self.calls.append("auto_init")
        return self.auto_init_note

    def migrate(self) -> None:
        self.calls.append("migrate")
        self.frozen_during["migrate"] = self.is_frozen()
        assert self.connect is not None
        assert self.names is not None
        self.migrating_during = freeze.is_migrating(self.connect, self.names)
        if self.migrate_error is not None:
            raise self.migrate_error

    def backup(self, label: str) -> BackupResult:
        self.calls.append(f"backup:{label}")
        self.frozen_during["backup"] = self.is_frozen()
        if self.backup_raises:
            raise RuntimeError("the destination went away mid-run")
        return BackupResult(ok=self.backup_ok, run_id=RUN_ID if self.backup_ok else None)

    def verify_backup(self, run_id: UUID | None) -> bool:
        self.calls.append("verify")
        self.frozen_during["verify"] = self.is_frozen()
        return self.verify_ok

    def earlier_backup(self, label: str) -> UUID | None:
        self.calls.append(f"earlier:{label}")
        return self.earlier

    def record(self, installed: Version | None, image: Version, run_id: UUID | None) -> None:
        self.calls.append("record")
        self.frozen_during["record"] = self.is_frozen()
        if self.record_raises:
            raise RuntimeError("the record could not be written")
        self.recorded.append((installed, image, run_id))


def make_deps(
    connect: Connect,
    names: Names,
    fakes: Fakes,
    *,
    hostname: str = "mijnnas.local",
    compose_revision: int = 1,
    layout: str = "services",
    adopt: Version | None = None,
    free: int = 10**12,
    needed: int = 1,
    known: frozenset[tuple[str, str]] = frozenset({("documents", "0001_initial")}),
) -> Deps:
    fakes.connect, fakes.names = connect, names
    return Deps(
        connect=connect,
        names=names,
        passwords=PASSWORDS,
        image=IMAGE,
        release=RELEASE,
        compose_revision=compose_revision,
        accepted_revisions=gate.accepted_for(layout),
        adopt_version=adopt,
        hostname=hostname,
        known_migrations=known,
        own_apps=frozenset({"documents", "updates"}),
        auto_init=fakes.auto_init,
        migrate=fakes.migrate,
        backup=fakes.backup,
        verify_backup=fakes.verify_backup,
        earlier_backup=fakes.earlier_backup,
        record=fakes.record,
        store_settings_copy=lambda: fakes.calls.append("copy"),
        preflight=lambda: (free, needed),
        say=fakes.said.append,
        complain=fakes.complained.append,
        layout=layout,
    )


def seed(
    connect: Connect,
    names: Names,
    *,
    installed: str | None,
    applied: bool = True,
    updated_to: str | None = None,
) -> None:
    """A database as an earlier version left it: migrations, a recorded version, and (as
    `./brievie update` leaves it) an update history that ends at `updated_to`."""
    with connect(names.database) as conn:
        if updated_to is not None:
            conn.execute(
                "CREATE TABLE updates_serverupdate (from_version text, to_version text,"
                " finished_at timestamptz)"
            )
            conn.execute(
                "INSERT INTO updates_serverupdate VALUES ('0.4.0', %s, now())", [updated_to]
            )
        if applied:
            conn.execute("CREATE TABLE django_migrations (app text, name text)")
            conn.execute("INSERT INTO django_migrations VALUES ('documents', '0001_initial')")
        if installed is not None:
            conn.execute(
                "CREATE TABLE updates_installedversion (version text, updated_at timestamptz)"
            )
            conn.execute("INSERT INTO updates_installedversion VALUES (%s, now())", [installed])
        for role in (names.app, names.owner):
            conn.execute(f'GRANT ALL ON ALL TABLES IN SCHEMA public TO "{role}"')


def database_exists(connect: Connect, names: Names) -> bool:
    with connect("postgres") as server:
        return (
            server.execute(
                "SELECT 1 FROM pg_database WHERE datname = %s", [names.database]
            ).fetchone()
            is not None
        )


def prepared(connect: Connect, names: Names) -> None:
    ensure_roles_and_database(connect, PASSWORDS, names)


# --- the pure part ---


def test_unknown_migrations_only_counts_own_apps() -> None:
    known = frozenset({("documents", "0001_initial")})
    own = frozenset({"documents"})
    assert not unknown_migrations([("documents", "0001_initial")], known, own)
    assert unknown_migrations([("documents", "0002_newer")], known, own)
    assert not unknown_migrations([("axes", "0099_third_party")], known, own)
    assert not unknown_migrations([], known, own)


# --- the host name refuses before the database is touched ---


@pytest.mark.parametrize("hostname", ["verander-mij.local", "my nas"])
def test_a_bad_host_name_refuses_before_anything_is_made(
    connect: Connect, scratch: Names, hostname: str
) -> None:
    fakes = Fakes()
    code = prepare.run(make_deps(connect, scratch, fakes, hostname=hostname))
    assert code == 1
    assert "Er is niets veranderd" in fakes.complained[0]
    assert not database_exists(connect, scratch)
    assert fakes.calls == []


def test_a_loopback_name_warns_and_goes_on(connect: Connect, scratch: Names) -> None:
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes, hostname="localhost")) == 0
    assert any("localhost" in line for line in fakes.said)


# --- the outcomes ---


def test_a_fresh_server_migrates_and_records_without_a_back_up(
    connect: Connect, scratch: Names
) -> None:
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 0
    assert fakes.calls == ["auto_init", "migrate", "record", "copy"]
    assert fakes.recorded == [(None, IMAGE, None)]
    assert not fakes.is_frozen()


def test_the_same_version_migrates_without_a_back_up_or_a_freeze(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.5.0")
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 0
    assert fakes.calls == ["auto_init", "migrate", "record", "copy"]
    assert fakes.frozen_during == {"migrate": False, "record": False}


def test_an_update_freezes_backs_up_migrates_records_and_thaws(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 0
    assert fakes.calls == [
        "auto_init",
        "backup:pre-update-0.5.0",
        "verify",
        "migrate",
        "record",
        "copy",
    ]
    assert fakes.frozen_during == {
        "backup": True,
        "verify": True,
        "migrate": True,
        "record": True,
    }
    assert fakes.recorded == [(v("0.4.0"), IMAGE, RUN_ID)]
    assert not fakes.is_frozen()


def test_data_without_a_recorded_version_needs_the_adopt_version(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed=None)
    refused = Fakes()
    assert prepare.run(make_deps(connect, scratch, refused)) == 1
    assert "BRIEVIE_ADOPT_VERSION=0.5.0" in refused.complained[0]
    assert refused.calls == []
    adopted = Fakes()
    assert prepare.run(make_deps(connect, scratch, adopted, adopt=IMAGE)) == 0
    # Taking the data over makes the emergency back-up first, as an update does.
    assert adopted.calls == [
        "auto_init",
        "backup:pre-adopt-0.5.0",
        "verify",
        "migrate",
        "record",
        "copy",
    ]
    assert adopted.frozen_during == {
        "backup": True,
        "verify": True,
        "migrate": True,
        "record": True,
    }
    assert adopted.recorded == [(None, IMAGE, RUN_ID)]
    assert any("pre-adopt-0.5.0" in line for line in adopted.said)
    assert not adopted.is_frozen()


def test_a_wrapper_install_that_was_updated_is_adopted_in_the_two_container_form(
    connect: Connect, scratch: Names
) -> None:
    """Only `./brievie update` wrote its version (the history, no recorded row): the
    two-container image takes it over with `pre-adopt-X.Y.Z`; the nine-service `init` keeps
    reading it as installed (review of PR #74, lifecycle M1)."""
    prepared(connect, scratch)
    seed(connect, scratch, installed=None, updated_to="0.5.0")
    refused = Fakes()
    assert prepare.run(make_deps(connect, scratch, refused, layout="two", compose_revision=2)) == 1
    assert "BRIEVIE_ADOPT_VERSION=0.5.0" in refused.complained[0]
    adopted = Fakes()
    deps = make_deps(connect, scratch, adopted, layout="two", compose_revision=2, adopt=IMAGE)
    assert prepare.run(deps) == 0
    assert adopted.calls[:2] == ["auto_init", "backup:pre-adopt-0.5.0"]
    # Taken over at its own version: recorded, no update in the history.
    assert adopted.recorded == [(IMAGE, IMAGE, RUN_ID)]
    nine = Fakes()
    assert prepare.run(make_deps(connect, scratch, nine)) == 0
    assert nine.calls == ["auto_init", "migrate", "record", "copy"]


def test_an_adoption_whose_back_up_fails_starts_nothing(connect: Connect, scratch: Names) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed=None)
    fakes = Fakes(backup_ok=False)
    assert prepare.run(make_deps(connect, scratch, fakes, adopt=IMAGE)) == 1
    assert "Er is niets veranderd" in fakes.complained[0]
    assert fakes.calls == ["auto_init", "backup:pre-adopt-0.5.0"]
    assert fakes.recorded == []
    assert not fakes.is_frozen()


def test_an_adoption_without_the_space_for_its_back_up_refuses(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed=None)
    fakes = Fakes()
    deps = make_deps(connect, scratch, fakes, adopt=IMAGE, free=9, needed=10)
    assert prepare.run(deps) == 1
    assert "te weinig vrije ruimte" in fakes.complained[0]
    assert fakes.calls == []
    assert not fakes.is_frozen()


def test_an_adoption_that_died_while_migrating_resumes_on_its_own_back_up(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed=None)
    first = Fakes(migrate_error=MigrateError(applied_any=True))
    assert prepare.run(make_deps(connect, scratch, first, adopt=IMAGE)) == 1
    assert "pre-adopt-0.5.0" in first.complained[0]
    assert first.is_frozen()
    fakes = Fakes(earlier=RUN_ID)
    assert prepare.run(make_deps(connect, scratch, fakes, adopt=IMAGE)) == 0
    assert fakes.calls == ["auto_init", "earlier:pre-adopt-0.5.0", "migrate", "record", "copy"]
    assert fakes.recorded == [(None, IMAGE, RUN_ID)]
    assert not fakes.is_frozen()


def test_the_old_file_on_the_two_container_image_names_the_new_file(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes, layout="two", compose_revision=1)) == 1
    assert fakes.complained == [
        "Dit bestand hoort bij de oude vorm van Brievie. Gebruik het nieuwe bestand van "
        "brievie.com/nl/install. Er is niets veranderd."
    ]
    assert fakes.calls == []
    assert not fakes.is_frozen()


# --- refusals change nothing ---


@pytest.mark.parametrize(
    ("installed", "options", "words"),
    [
        ("0.6.0", {}, "oudere versie"),
        ("0.2.0", {}, "niet in één keer"),
        ("0.4.0", {"compose_revision": 2}, "nieuwer dan versie"),
        ("0.4.0", {"free": 0, "needed": 10}, "te weinig vrije ruimte"),
    ],
)
def test_a_refusal_changes_nothing(
    connect: Connect, scratch: Names, installed: str, options: dict[str, int], words: str
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed=installed)
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes, **options)) == 1  # type: ignore[arg-type]
    assert words in fakes.complained[0]
    assert fakes.complained[0].endswith("Er is niets veranderd.")
    assert fakes.calls == []
    assert not fakes.is_frozen()


def test_migrations_the_image_does_not_know_refuse_even_at_the_same_version(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.5.0")
    with connect(scratch.database) as conn:
        conn.execute("INSERT INTO django_migrations VALUES ('documents', '0099_from_the_future')")
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert "nieuwere gegevens" in fakes.complained[0]
    assert fakes.calls == []


def test_another_postgres_major_refuses(connect: Connect, scratch: Names) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes()
    deps = make_deps(connect, scratch, fakes)
    other = replace(deps, release=Release(IMAGE, Version.parse("0.3.0"), 17))
    assert prepare.run(other) == 1
    assert "PostgreSQL 17" in fakes.complained[0]
    assert fakes.calls == []


def test_a_refusal_prints_no_secret_and_no_connection_string(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.6.0")
    fakes = Fakes()
    prepare.run(make_deps(connect, scratch, fakes))
    text = " ".join(fakes.said + fakes.complained)
    for secret in (PASSWORDS.owner, PASSWORDS.app, PASSWORDS.backup):
        assert secret not in text
    assert "postgres://" not in text


# --- failures after the freeze ---


def test_a_failed_back_up_thaws_and_stops_before_migrating(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(backup_ok=False)
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert "De back-up vóór het bijwerken is mislukt" in fakes.complained[0]
    assert "Er is niets veranderd" in fakes.complained[0]
    assert fakes.calls == ["auto_init", "backup:pre-update-0.5.0"]
    assert not fakes.is_frozen()


def test_a_migration_failing_before_any_applied_thaws(connect: Connect, scratch: Names) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(migrate_error=MigrateError(applied_any=False))
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert "Er is niets veranderd" in fakes.complained[0]
    assert "record" not in fakes.calls
    assert not fakes.is_frozen()


def test_in_one_container_a_migration_failing_before_any_applied_names_the_release(
    connect: Connect, scratch: Names
) -> None:
    """Form one claimed the volume before migrating: "nothing changed" would send the person
    back to a file whose PostgreSQL stops on the claim (Task 9, job one-switch)."""
    from apps.installer.restore_install import COMMAND_TWO, RELEASE_COMMAND

    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(migrate_error=MigrateError(applied_any=False))
    deps = make_deps(connect, scratch, fakes, layout="one", compose_revision=3)
    assert prepare.run(deps) == 1
    assert "Er is niets veranderd" not in fakes.complained[0]
    assert f"  {RELEASE_COMMAND}" in fakes.complained[0]
    assert "  docker compose stop brievie" in fakes.complained[0]
    # 0.4.0 data may have come from the nine-service file: its old owners first (review I5).
    legacy = f"  {COMMAND_TWO} brievie ownership --legacy"
    assert legacy in fakes.complained[0]
    assert fakes.complained[0].index(RELEASE_COMMAND) < fakes.complained[0].index(legacy)
    assert not fakes.is_frozen()


def test_the_not_migrated_way_back_names_the_old_owners_only_before_one_container() -> None:
    legacy = "ownership --legacy"
    assert legacy in prepare.not_migrated_way_back(v("0.6.0"))
    assert legacy not in prepare.not_migrated_way_back(v("0.7.0"))
    assert legacy not in prepare.not_migrated_way_back(None)


def test_a_migration_failing_after_one_applied_stays_frozen_with_the_way_back(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(migrate_error=MigrateError(applied_any=True))
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert "pre-update-0.5.0" in fakes.complained[0]
    assert "alleen-lezen" in fakes.complained[0]
    assert "restore_install pre-update-0.5.0 --replace" in fakes.complained[0]
    assert fakes.is_frozen()
    assert "record" not in fakes.calls


def test_the_way_back_of_the_two_container_form_names_its_own_commands(
    connect: Connect, scratch: Names, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Data of a version that exists in two containers (the first one is lowered here).
    monkeypatch.setattr(gate, "FIRST_TWO_CONTAINER_VERSION", "0.4.0")
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(migrate_error=MigrateError(applied_any=True))
    assert prepare.run(make_deps(connect, scratch, fakes, layout="two", compose_revision=2)) == 1
    assert "docker compose stop brievie" in fakes.complained[0]
    assert "--profile admin" not in fakes.complained[0]
    assert fakes.is_frozen()


def test_a_space_check_that_cannot_read_the_documents_fails_before_anything(
    connect: Connect, scratch: Names
) -> None:
    """Review of PR #74 (lifecycle L7): an unreadable documents root is no reason to count
    it as empty; the check fails and nothing is frozen or backed up."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes()

    def unreadable() -> tuple[int, int]:
        raise PermissionError(13, "Permission denied")

    deps = replace(make_deps(connect, scratch, fakes), preflight=unreadable)
    assert prepare.run(deps) == 1
    assert "niet worden gemeten" in fakes.complained[0]
    assert "Er is niets veranderd" in fakes.complained[0]
    assert fakes.calls == []
    assert not fakes.is_frozen()


def test_an_unreadable_documents_root_names_the_way_out_in_two_containers(
    connect: Connect, scratch: Names
) -> None:
    """Re-review of PR #74, N4: the start fails on every try until the owners are right; the
    sentence names the one-off that sets them (one-offs skip the check), and SELFHOST says
    the same."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes()

    def unreadable() -> tuple[int, int]:
        raise PermissionError(13, "Permission denied")

    deps = replace(
        make_deps(connect, scratch, fakes, layout="two", compose_revision=2), preflight=unreadable
    )
    assert prepare.run(deps) == 1
    assert prepare.OWNERSHIP_COMMAND_TWO == "docker compose run --rm brievie ownership"
    assert prepare.OWNERSHIP_COMMAND_TWO in fakes.complained[0]
    assert "Er is niets veranderd" in fakes.complained[0]
    assert fakes.calls == []
    assert not fakes.is_frozen()
    selfhost = (Path(__file__).resolve().parents[2] / "docs" / "SELFHOST.md").read_text()
    assert f"`{prepare.OWNERSHIP_COMMAND_TWO}`" in selfhost
    assert "niet te lezen" in selfhost


def test_a_first_move_that_fails_halfway_prints_the_old_forms_way_back(
    connect: Connect, scratch: Names
) -> None:
    """Data of a version before the two-container form: there is no image of that version
    in two containers, so the way back is the old file (review of PR #74, lifecycle M2)."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(migrate_error=MigrateError(applied_any=True))
    assert prepare.run(make_deps(connect, scratch, fakes, layout="two", compose_revision=2)) == 1
    said = fakes.complained[0]
    assert "halverwege mislukt" in said
    assert "  docker compose stop brievie\n" in said
    admin = "docker compose --profile admin run --rm admin python manage.py restore_install"
    assert f"  BRIEVIE_BACKUP_DIR=update-backup {admin} pre-update-0.5.0 --replace\n" in said
    assert "  docker compose up -d --remove-orphans\n" in said
    assert "0.4.0" in said
    assert "24a" in said
    assert "docker compose run --rm brievie restore_install" not in said
    assert fakes.is_frozen()


def test_a_second_start_resumes_when_the_first_back_up_exists(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    first = Fakes(migrate_error=MigrateError(applied_any=True))
    prepare.run(make_deps(connect, scratch, first))
    second = Fakes(earlier=RUN_ID)
    assert prepare.run(make_deps(connect, scratch, second)) == 0
    assert second.calls == ["auto_init", "earlier:pre-update-0.5.0", "migrate", "record", "copy"]
    assert second.recorded == [(v("0.4.0"), IMAGE, RUN_ID)]
    assert not second.is_frozen()


def test_a_second_start_without_the_first_back_up_refuses_and_stays_frozen(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    prepare.run(make_deps(connect, scratch, Fakes(migrate_error=MigrateError(applied_any=True))))
    second = Fakes(earlier=None)
    assert prepare.run(make_deps(connect, scratch, second)) == 1
    assert "pre-update-0.5.0" in second.complained[0]
    assert second.calls == ["auto_init", "earlier:pre-update-0.5.0"]
    assert second.is_frozen()


# --- the freeze itself ---


def test_a_frozen_database_stops_writes_of_the_app_role_only(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    existing = connect_as(scratch, scratch.app, PASSWORDS.app)
    existing.execute("INSERT INTO django_migrations VALUES ('documents', 'a_before')")

    freeze.freeze(connect, scratch)

    # The session that existed is ended: the old api reconnects, and then reads only.
    with pytest.raises(psycopg.OperationalError):
        existing.execute("SELECT 1")
    fresh = connect_as(scratch, scratch.app, PASSWORDS.app)
    assert fresh.execute("SELECT 1").fetchone() == (1,)
    with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
        fresh.execute("INSERT INTO django_migrations VALUES ('documents', 'a_frozen')")
    fresh.close()
    assert freeze.is_frozen(connect, scratch)


def test_init_connections_write_while_frozen_and_a_fifth_does_not(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    freeze.freeze(connect, scratch)
    insert = "INSERT INTO django_migrations VALUES ('documents', %s)"
    # The superuser connection of `init`, and the app, owner and back-up roles with the option.
    with connect(scratch.database) as superuser:
        superuser.execute("SET default_transaction_read_only = off")
        superuser.execute(insert, ["by_superuser"])
    for role, password in (
        (scratch.app, PASSWORDS.app),
        (scratch.owner, PASSWORDS.owner),
    ):
        with psycopg.connect(
            dbname=scratch.database,
            user=role,
            password=password,
            host=os.environ.get("PGHOST", "localhost"),
            autocommit=True,
            options="-c default_transaction_read_only=off",
        ) as writable:
            writable.execute(insert, [f"by_{role}"])
    # Every other connection, whatever version of the api opened it, is read-only.
    for role, password in ((scratch.app, PASSWORDS.app), (scratch.owner, PASSWORDS.owner)):
        other = connect_as(scratch, role, password)
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            other.execute(insert, ["by_other"])
        other.close()


def test_thaw_removes_the_setting(connect: Connect, scratch: Names) -> None:
    prepared(connect, scratch)
    freeze.freeze(connect, scratch)
    freeze.thaw(connect, scratch)
    assert not freeze.is_frozen(connect, scratch)
    with connect("postgres") as server:
        rows = server.execute(
            "SELECT count(*) FROM pg_db_role_setting s JOIN pg_database d ON d.oid = s.setdatabase"
            " WHERE d.datname = %s",
            [scratch.database],
        ).fetchone()
    assert rows == (0,)


def test_the_back_up_folder_is_prepared_before_the_back_up_of_an_update(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(auto_init_note="De back-upmap is klaargezet voor de back-ups.")
    assert prepare.run(make_deps(connect, scratch, fakes)) == 0
    assert fakes.calls.index("auto_init") < fakes.calls.index("backup:pre-update-0.5.0")
    assert "De back-upmap is klaargezet voor de back-ups." in fakes.said


def role_hash(connect: Connect, names: Names) -> str:
    with connect("postgres") as server:
        row = server.execute(
            "SELECT rolpassword FROM pg_authid WHERE rolname = %s", [names.app]
        ).fetchone()
    assert row is not None
    return str(row[0])


def test_a_refusal_does_not_touch_the_roles(connect: Connect, scratch: Names) -> None:
    """Review of PR #45, point 7: the gate runs before the passwords are set."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.6.0")
    before = role_hash(connect, scratch)
    fakes = Fakes()
    deps = make_deps(connect, scratch, fakes)
    other = replace(deps, passwords=replace(PASSWORDS, app=secrets.token_hex(12)))
    assert prepare.run(other) == 1
    assert role_hash(connect, scratch) == before


def test_a_refusal_on_a_new_server_creates_nothing(connect: Connect, scratch: Names) -> None:
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes, compose_revision=2)) == 1
    assert "nieuwer dan versie" in fakes.complained[0]
    assert not database_exists(connect, scratch)
    with connect("postgres") as server:
        row = server.execute(
            "SELECT count(*) FROM pg_roles WHERE rolname = ANY(%s)",
            [[scratch.owner, scratch.app, scratch.backup]],
        ).fetchone()
    assert row == (0,)


def test_the_migrating_mark_is_set_before_the_first_migration(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 0
    assert fakes.migrating_during is True
    assert not freeze.is_migrating(connect, scratch)


def test_a_back_up_interrupted_before_any_migration_is_made_again(
    connect: Connect, scratch: Names
) -> None:
    """Review point 3: frozen, no migrating mark, no finished back-up: nothing was changed."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    freeze.freeze(connect, scratch)
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 0
    assert "backup:pre-update-0.5.0" in fakes.calls
    assert "earlier:pre-update-0.5.0" not in fakes.calls
    assert any("opnieuw gemaakt" in line for line in fakes.said)
    assert not fakes.is_frozen()


def test_a_back_up_that_raises_thaws_and_says_nothing_changed(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(backup_raises=True)
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert fakes.complained == ["De back-up vóór het bijwerken is mislukt. Er is niets veranderd."]
    assert "migrate" not in fakes.calls
    assert not fakes.is_frozen()


def test_the_old_number_back_lifts_a_freeze_left_before_any_migration(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.5.0")
    freeze.freeze(connect, scratch)
    fakes = Fakes()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 0
    assert any("alleen-lezen staan" in line for line in fakes.said)
    assert not fakes.is_frozen()


def test_a_start_that_died_while_migrating_without_a_back_up_asks_for_a_restore(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    freeze.freeze(connect, scratch)
    freeze.mark_migrating(connect, scratch)
    fakes = Fakes(earlier=None)
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert "tijdens het migreren" in fakes.complained[0]
    assert fakes.calls == ["auto_init", "earlier:pre-update-0.5.0"]
    assert fakes.is_frozen()


def test_an_unknown_error_while_migrating_stays_read_only_with_the_way_back(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")

    class Exploding(Fakes):
        def migrate(self) -> None:
            self.calls.append("migrate")
            raise RuntimeError("unexpected")

    fakes = Exploding()
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert "restore_install pre-update-0.5.0 --replace" in fakes.complained[0]
    assert fakes.is_frozen()


def test_a_back_up_that_fails_its_check_stops_before_migrating(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    fakes = Fakes(verify_ok=False)
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert "controle erop is mislukt" in fakes.complained[0]
    assert fakes.complained[0].endswith("Er is niets veranderd.")
    assert fakes.calls == ["auto_init", "backup:pre-update-0.5.0", "verify"]
    assert not fakes.is_frozen()


def test_three_starts_never_make_a_second_back_up_over_a_half_migrated_database(
    connect: Connect, scratch: Names
) -> None:
    """Re-review of PR #45: a resume that fails at once must keep the freeze and the mark."""
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    first = Fakes(migrate_error=MigrateError(applied_any=True))
    assert prepare.run(make_deps(connect, scratch, first)) == 1
    assert "backup:pre-update-0.5.0" in first.calls
    assert first.is_frozen()
    assert freeze.is_migrating(connect, scratch)

    # Start 2 resumes and fails on the same migration straight away: nothing applied this time.
    second = Fakes(earlier=RUN_ID, migrate_error=MigrateError(applied_any=False))
    assert prepare.run(make_deps(connect, scratch, second)) == 1
    assert "restore_install pre-update-0.5.0 --replace" in second.complained[0]
    assert "Er is niets veranderd" not in second.complained[0]
    assert second.is_frozen()
    assert freeze.is_migrating(connect, scratch)

    # Start 3 resumes again; it must not make a back-up of the half-migrated database.
    third = Fakes(earlier=RUN_ID)
    assert prepare.run(make_deps(connect, scratch, third)) == 0
    for fakes in (second, third):
        assert not any(call.startswith("backup:") for call in fakes.calls)
    assert third.recorded == [(v("0.4.0"), IMAGE, RUN_ID)]
    assert not third.is_frozen()


def test_a_resume_that_fails_at_once_without_the_first_back_up_still_refuses(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    prepare.run(make_deps(connect, scratch, Fakes(migrate_error=MigrateError(applied_any=True))))
    fakes = Fakes(earlier=None, migrate_error=MigrateError(applied_any=False))
    assert prepare.run(make_deps(connect, scratch, fakes)) == 1
    assert not any(call.startswith("backup:") for call in fakes.calls)
    assert fakes.is_frozen()


def test_a_record_that_fails_leaves_the_database_read_only_and_the_next_start_finishes(
    connect: Connect, scratch: Names
) -> None:
    prepared(connect, scratch)
    seed(connect, scratch, installed="0.4.0")
    failing = Fakes(record_raises=True)
    assert prepare.run(make_deps(connect, scratch, failing)) == 1
    assert "kon niet worden vastgelegd" in failing.complained[0]
    assert failing.is_frozen()
    assert freeze.is_migrating(connect, scratch)
    assert "copy" not in failing.calls

    again = Fakes(earlier=RUN_ID)
    assert prepare.run(make_deps(connect, scratch, again)) == 0
    assert not any(call.startswith("backup:") for call in again.calls)
    assert again.recorded == [(v("0.4.0"), IMAGE, RUN_ID)]
    assert not again.is_frozen()
