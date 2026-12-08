"""Keys and roles in form `one` (spec S 5.5, S 5.6): no database password anywhere.

Files only under `tmp_path`; no database is used.
"""

import base64
import dataclasses
import os
from pathlib import Path

import environ
import psycopg
import pytest
from psycopg.conninfo import conninfo_to_dict
from pytest_django import Settings

from apps.backup import database
from apps.common import secrets as secret_files
from apps.installer import entry, init_secrets, oneoff, placement
from apps.installer.init_secrets import (
    CONTAINER_LAYOUT_ONE,
    VAULT_NAMES,
    InitSecretsError,
    Layout,
    parse_import,
    run,
)
from apps.updates import gate

OWNER = (os.getuid(), os.getgid())
DATABASE_PASSWORDS = ("postgres_password", "owner_password", "app_password", "backup_db_password")
REQUIRED = ("secret_key", "installation_id", "backup_password", "master_key")


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


@pytest.fixture(autouse=True)
def _volume_is_mounted(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(init_secrets, "_is_mount", lambda path: True)


def make_layout(root: Path) -> Layout:
    for name in ("vault", "backup-config", "documents", "pgdata"):
        (root / name).mkdir()
    return dataclasses.replace(
        CONTAINER_LAYOUT_ONE,
        vault=root / "vault",
        backup_config=root / "backup-config",
        documents=root / "documents",
        pgdata=root / "pgdata",
        owners={"vault": OWNER, "backup_config": OWNER},
    )


def add_database(layout: Layout) -> None:
    assert layout.pgdata is not None
    (layout.pgdata / "18" / "docker").mkdir(parents=True)
    (layout.pgdata / "18" / "docker" / "PG_VERSION").write_text("18\n")


def vault_files(layout: Layout) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in layout.vault.iterdir()}


def import_text() -> str:
    values = {
        "BRIEVIE_MASTER_KEY": "ab" * 32,
        "SECRET_KEY": base64.b64encode(b"s" * 48).decode(),
        "POSTGRES_PASSWORD": "p" * 24,
        "BRIEVIE_OWNER_PASSWORD": "o" * 24,
        "BRIEVIE_APP_PASSWORD": "a" * 24,
        "BRIEVIE_BACKUP_DB_PASSWORD": "b" * 24,
        "BRIEVIE_INSTALLATION_ID": "cd" * 16,
    }
    return "\n".join(f"{key}={value}" for key, value in values.items()) + "\n"


def test_the_layout_of_form_one() -> None:
    assert CONTAINER_LAYOUT_ONE.out == {}
    assert CONTAINER_LAYOUT_ONE.pgdata == Path("/var/lib/postgresql")
    assert CONTAINER_LAYOUT_ONE.pgdata_must_be_mounted
    assert CONTAINER_LAYOUT_ONE.required_names == REQUIRED
    # The nine-service layout (the default of `main`) still requires every name.
    assert init_secrets.CONTAINER_LAYOUT.required_names == VAULT_NAMES


def test_fresh_one_vault_starts_twice(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    first = run(layout, {})
    assert set(first.created) == set(REQUIRED)
    add_database(layout)
    second = run(layout, {})  # no `data_without_keys`: nothing is missing
    assert second.created == ()
    assert set(vault_files(layout)) == set(REQUIRED)
    assert not set(DATABASE_PASSWORDS) & set(vault_files(layout))


def test_one_keeps_dormant_passwords(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    for name in VAULT_NAMES:
        path = layout.vault / name
        text = "cd" * 16 if name == "installation_id" else f"dormant-value-of-{name}"
        path.write_text(f"{text}\n")
        path.chmod(0o400)
    config_id = (layout.vault / "installation_id").read_text()
    (layout.backup_config / "installation-id").write_text(config_id)
    add_database(layout)
    before = {
        name: (path.read_bytes(), path.stat().st_mtime_ns)
        for name in VAULT_NAMES
        for path in [layout.vault / name]
    }

    report = run(layout, {})

    assert report.created == ()
    assert report.removed == 0
    after = {
        name: (path.read_bytes(), path.stat().st_mtime_ns)
        for name in VAULT_NAMES
        for path in [layout.vault / name]
    }
    assert after == before


def test_a_vault_without_the_four_required_names_but_with_data_is_refused(
    tmp_path: Path,
) -> None:
    layout = make_layout(tmp_path)
    add_database(layout)
    with pytest.raises(InitSecretsError) as caught:
        run(layout, {})
    assert caught.value.code == "data_without_keys"
    assert list(layout.vault.iterdir()) == []


def test_import_incomplete_does_not_need_postgres_password_in_one(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    add_database(layout)
    only_keys = "\n".join(
        line
        for line in import_text().splitlines()
        if not line.startswith(("POSTGRES_PASSWORD", "BRIEVIE_OWNER", "BRIEVIE_APP"))
        and not line.startswith("BRIEVIE_BACKUP_DB")
    )
    report = run(layout, {}, import_values=parse_import(only_keys))
    assert report.imported
    assert set(vault_files(layout)) >= {"master_key", "secret_key"}
    assert not set(DATABASE_PASSWORDS) & set(vault_files(layout))


def test_an_import_with_passwords_makes_no_database_password_in_one(tmp_path: Path) -> None:
    layout = make_layout(tmp_path)
    run(layout, {}, import_values=parse_import(import_text()))
    assert not set(DATABASE_PASSWORDS) & set(vault_files(layout))


def test_the_older_layout_still_wants_the_superuser_password_with_a_database(
    tmp_path: Path,
) -> None:
    layout = dataclasses.replace(make_layout(tmp_path), required_names=VAULT_NAMES)
    add_database(layout)
    without = "\n".join(
        line for line in import_text().splitlines() if not line.startswith("POSTGRES_PASSWORD")
    )
    with pytest.raises(InitSecretsError) as caught:
        run(layout, {}, import_values=parse_import(without))
    assert caught.value.code == "import_incomplete"


def test_no_role_has_a_database_password_in_one() -> None:
    assert CONTAINER_LAYOUT_ONE.out == {}
    placed = {name for names in placement.PROCESS_FILES.values() for name in names}
    assert not placed & set(DATABASE_PASSWORDS)
    assert not set(DATABASE_PASSWORDS) & set(placement.FILE_VARIABLES)
    variables = {
        name for process in placement.PROCESS_FILES for name in entry.fixed_environment(process, {})
    } | set(oneoff.FIXED)
    assert not [name for name in variables if name.startswith("DATABASE_") and "PASSWORD" in name]
    assert not [name for name in variables if name.endswith("PASSWORD_FILE") and "DATABASE" in name]


def test_the_image_says_it_is_form_one() -> None:
    assert entry.IMAGE_VALUES["BRIEVIE_LAYOUT"] == "one"
    assert entry.LAYOUT == "one"
    assert oneoff.FIXED["BRIEVIE_LAYOUT"] == "one"
    assert gate.layout_of("one") == "one"


def fixed_urls() -> dict[str, str]:
    found: dict[str, str] = {}
    for process, values in entry.FIXED_VALUES.items():
        for name, value in values.items():
            if name.startswith("DATABASE_") and name.endswith("_URL"):
                found[f"{process}:{name}"] = value
    for name, value in oneoff.FIXED.items():
        if name.startswith("DATABASE_") and name.endswith("_URL"):
            found[f"oneoff:{name}"] = value
    return found


def test_the_database_urls_are_socket_urls_without_a_password() -> None:
    urls = fixed_urls()
    names = {key.split(":")[1] for key in urls}
    assert names == {
        "DATABASE_URL",
        "DATABASE_OWNER_URL",
        "DATABASE_BACKUP_URL",
        "DATABASE_SUPERUSER_URL",
    }
    roles = {
        "DATABASE_URL": "brievie_app",
        "DATABASE_OWNER_URL": "brievie_owner",
        "DATABASE_BACKUP_URL": "brievie_backup",
        "DATABASE_SUPERUSER_URL": "postgres",
    }
    for key, url in urls.items():
        name = key.split(":")[1]
        assert url.startswith(f"postgres://{roles[name]}@//run/postgresql/"), key


def test_socket_urls_parse() -> None:
    env = environ.Env()
    for key, url in fixed_urls().items():
        config = env.db_url_config(url)
        assert config["HOST"] == "/run/postgresql", key
        # The builders that read the settings dict get the directory as the host.
        info = conninfo_to_dict(database._conninfo(config, "missing", None))
        assert info["host"] == "/run/postgresql", key
        assert not config["PASSWORD"], key
        assert not config.get("PORT"), key
        # No password variable is read for it, so the URL stays as written.
        name = key.split(":")[1]
        strict = {name: url, "BRIEVIE_STRICT_SECRET_FILES": "true"}
        assert secret_files.database_url(name, strict) == url, key


def test_the_runtime_superuser_connection_gets_the_directory_as_host(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    from apps.installer import runtime

    seen: dict[str, object] = {}
    monkeypatch.setattr(psycopg, "connect", lambda **kwargs: seen.update(kwargs))
    for url in fixed_urls().values():
        settings.DATABASE_SUPERUSER = environ.Env().db_url_config(url)
        runtime._superuser_connect()("postgres")
        assert seen["host"] == "/run/postgresql", url
