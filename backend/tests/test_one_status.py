"""The admin checks of the one-container form (spec S 8.2, S 9.3, owner decisions E1 and E6):
entry's flags and the settings copy in, the codes of the status page out."""

import os
from collections.abc import Mapping
from pathlib import Path

import pytest
from django.http import HttpRequest
from django.test import RequestFactory
from pytest_django import Settings

from apps.access import observed, status
from apps.access.status import external_access_status
from apps.installer import admin_flags, entry, legacy_keys, settings_copy

ONE_CONTAINER_PORT = "8443"


@pytest.fixture(autouse=True)
def _caddy_at(monkeypatch: pytest.MonkeyPatch) -> None:
    from apps.common import net

    monkeypatch.setattr(net, "caddy_addresses", lambda **_kwargs: frozenset({"127.0.0.1"}))


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: devices and flags are injected."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


@pytest.fixture(autouse=True)
def home(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Settings:
    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_HOSTNAME = "192.168.1.20"
    settings.BRIEVIE_VPN_HOSTNAME = ""
    settings.BRIEVIE_PUBLIC_HOSTNAME = ""
    settings.BRIEVIE_PUBLIC_URLS = ["https://192.168.1.20:443"]
    settings.BRIEVIE_PUBLIC_CERTIFICATE_URLS = []
    settings.ALLOWED_HOSTS = ["192.168.1.20"]
    settings.BRIEVIE_TRUSTED_PROXIES = []
    settings.BRIEVIE_PUBLIC_WEB = False
    settings.BRIEVIE_SECOND_FACTOR_AVAILABLE = False
    monkeypatch.setattr(observed, "last_seen", lambda _kind: None)
    monkeypatch.setattr(observed, "last_peer", lambda _kind: "")
    monkeypatch.setenv("BRIEVIE_LAYOUT", "one")
    return settings


@pytest.fixture
def flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / "flags"
    monkeypatch.setattr(status, "FLAGS_DIR", directory)
    return directory


def request() -> HttpRequest:
    made = RequestFactory().get("/", secure=True, HTTP_HOST="192.168.1.20")
    made.META.update(
        {
            "HTTP_X_BRIEVIE_ROUTE": "private",
            "HTTP_X_BRIEVIE_CLIENT_IP": "192.168.1.30",
            "HTTP_X_BRIEVIE_PEER_IP": "192.168.1.30",
        }
    )
    return made


def found(
    *,
    devices: int = 0,
    parser: str = "ready",
    external: str = "",
    history: list[str] | None = None,
) -> list[status.Check]:
    return external_access_status(
        request(),
        app_versions=lambda: ["1.0"] * devices,
        admin_without_factor=lambda: False,
        parser_state=lambda: parser,
        external_parser_state=lambda: external,
        legacy_wiped=lambda: True,
        update_history=lambda: history or [],
        addresses_unknown=lambda: False,
    ).checks


def codes(**kwargs: object) -> list[str]:
    return [check.code for check in found(**kwargs)]  # type: ignore[arg-type]


# --- the settings copy and what changed since the last start --------------------------------


def test_the_settings_copy_records_whether_a_backup_folder_was_mounted() -> None:
    assert "BRIEVIE_BACKUP_DIR_SET" in settings_copy.SETTINGS_COPY_KEYS
    text = settings_copy.settings_copy_text({"BRIEVIE_BACKUP_DIR_SET": "1"})
    assert "BRIEVIE_BACKUP_DIR_SET=1" in text


def old_copy(tmp_path: Path, text: str) -> Path:
    directory = tmp_path / "backup-config"
    directory.mkdir(exist_ok=True)
    (directory / "env").write_text(text)
    return directory


def no_chown(descriptor: int, uid: int, gid: int) -> None:
    return None


def start_step(
    tmp_path: Path, directory: Path, environ: Mapping[str, str], *, mounted: bool
) -> Path:
    flags_dir = tmp_path / "flags"
    entry.settings_copy_step(
        environ,
        directory=directory,
        flags=flags_dir,
        is_mount=lambda _path: mounted,
        chown=no_chown,
    )
    return flags_dir


def test_port_change_with_paired_devices_warns(
    tmp_path: Path, flags: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = old_copy(tmp_path, "BRIEVIE_HTTPS_PORT=443\nBRIEVIE_BACKUP_DIR_SET=1\n")
    start_step(tmp_path, directory, {"BRIEVIE_HTTPS_PORT": ONE_CONTAINER_PORT}, mounted=True)
    # The start was not refused: the step returned, and the copy now holds the new port.
    assert f"BRIEVIE_HTTPS_PORT={ONE_CONTAINER_PORT}" in (directory / "env").read_text()
    assert legacy_keys.flag_is_set(flags / admin_flags.HTTPS_PORT_CHANGED)
    assert "https_port_changed" in codes(devices=1)
    assert status.CHECK_LEVELS["https_port_changed"] == "warning"
    # Said once in the log, in Dutch, and nothing refused.
    logged = capsys.readouterr()
    assert "poort" in logged.out + logged.err


def test_port_change_without_devices_is_silent(tmp_path: Path, flags: Path) -> None:
    directory = old_copy(tmp_path, "BRIEVIE_HTTPS_PORT=443\n")
    start_step(tmp_path, directory, {"BRIEVIE_HTTPS_PORT": ONE_CONTAINER_PORT}, mounted=False)
    assert legacy_keys.flag_is_set(flags / admin_flags.HTTPS_PORT_CHANGED)
    assert "https_port_changed" not in codes(devices=0)


def test_the_same_port_and_a_first_start_say_nothing(tmp_path: Path, flags: Path) -> None:
    directory = old_copy(tmp_path, "BRIEVIE_HTTPS_PORT=8443\n")
    start_step(tmp_path, directory, {"BRIEVIE_HTTPS_PORT": "8443"}, mounted=False)
    assert not (flags / admin_flags.HTTPS_PORT_CHANGED).exists()
    empty = tmp_path / "empty"
    empty.mkdir()
    start_step(tmp_path, empty, {"BRIEVIE_HTTPS_PORT": "8443"}, mounted=False)
    assert not (flags / admin_flags.HTTPS_PORT_CHANGED).exists()
    assert codes(devices=1) == []


def test_the_flag_goes_at_the_next_start_when_the_port_stays(tmp_path: Path, flags: Path) -> None:
    directory = old_copy(tmp_path, "BRIEVIE_HTTPS_PORT=443\n")
    start_step(tmp_path, directory, {"BRIEVIE_HTTPS_PORT": "8443"}, mounted=False)
    assert (flags / admin_flags.HTTPS_PORT_CHANGED).exists()
    start_step(tmp_path, directory, {"BRIEVIE_HTTPS_PORT": "8443"}, mounted=False)
    assert not (flags / admin_flags.HTTPS_PORT_CHANGED).exists()


def test_backup_folder_gone_warns(
    tmp_path: Path, flags: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    directory = old_copy(tmp_path, "BRIEVIE_HTTPS_PORT=443\nBRIEVIE_BACKUP_DIR_SET=1\n")
    start_step(tmp_path, directory, {"BRIEVIE_HTTPS_PORT": "443"}, mounted=False)
    assert "BRIEVIE_BACKUP_DIR_SET=0" in (directory / "env").read_text()
    assert legacy_keys.flag_is_set(flags / admin_flags.BACKUP_FOLDER_GONE)
    assert "backup_folder_gone" in codes()
    assert status.CHECK_LEVELS["backup_folder_gone"] == "warning"
    assert "back-upmap" in capsys.readouterr().err


def test_a_backup_folder_that_stays_or_never_was_says_nothing(tmp_path: Path, flags: Path) -> None:
    directory = old_copy(tmp_path, "BRIEVIE_BACKUP_DIR_SET=1\n")
    start_step(tmp_path, directory, {}, mounted=True)
    assert not (flags / admin_flags.BACKUP_FOLDER_GONE).exists()
    # The copy of 0.6.0 has no such line: nothing is known, nothing is said.
    older = old_copy(tmp_path, "BRIEVIE_HTTPS_PORT=443\n")
    start_step(tmp_path, older, {}, mounted=False)
    assert not (flags / admin_flags.BACKUP_FOLDER_GONE).exists()
    assert "BRIEVIE_BACKUP_DIR_SET=0" in (older / "env").read_text()


def test_a_value_in_the_environment_cannot_fake_the_mount(tmp_path: Path, flags: Path) -> None:
    directory = old_copy(tmp_path, "BRIEVIE_BACKUP_DIR_SET=1\n")
    start_step(tmp_path, directory, {"BRIEVIE_BACKUP_DIR_SET": "1"}, mounted=False)
    assert "BRIEVIE_BACKUP_DIR_SET=0" in (directory / "env").read_text()
    assert legacy_keys.flag_is_set(flags / admin_flags.BACKUP_FOLDER_GONE)


STANDARD_START = {"BRIEVIE_HOSTNAME": "localhost", "BRIEVIE_HTTPS_PORT": "8443"}
# A NAS's own file: an address as the name, a public name, `/backup` mounted, empty values.
OWN_FILE = {
    "BRIEVIE_HOSTNAME": "192.168.1.2",
    "BRIEVIE_PUBLIC_HOSTNAME": "brievie.example.org",
    "BRIEVIE_COMPOSE_REVISION": "3",
    "BRIEVIE_HTTPS_PORT": "",
    "BRIEVIE_SESSION_IDLE_DAYS": "",
}


@pytest.mark.parametrize(
    ("first", "first_mounted", "second", "second_mounted"),
    [
        (STANDARD_START, False, OWN_FILE, True),
        (OWN_FILE, True, STANDARD_START, False),
        (OWN_FILE, True, OWN_FILE, True),
    ],
)
def test_a_second_start_with_other_settings_goes_on(
    tmp_path: Path,
    flags: Path,
    first: Mapping[str, str],
    first_mounted: bool,
    second: Mapping[str, str],
    second_mounted: bool,
) -> None:
    """A restart on the same volumes with another file (a Synology: first the standard file,
    then its own) writes the new copy and refuses nothing."""
    directory = tmp_path / "backup-config"
    directory.mkdir()
    start_step(tmp_path, directory, first, mounted=first_mounted)
    start_step(tmp_path, directory, second, mounted=second_mounted)
    text = (directory / "env").read_text()
    assert f"BRIEVIE_HOSTNAME={second['BRIEVIE_HOSTNAME']}" in text
    assert f"BRIEVIE_BACKUP_DIR_SET={int(second_mounted)}" in text
    # The default port where the file leaves it empty: no change of port is seen.
    assert "BRIEVIE_HTTPS_PORT=8443" in text
    assert not (flags / admin_flags.HTTPS_PORT_CHANGED).exists()
    gone = first_mounted and not second_mounted
    assert (flags / admin_flags.BACKUP_FOLDER_GONE).exists() == gone


@pytest.mark.parametrize(
    "old",
    [
        "",
        "BRIEVIE_HOSTNAME=localhost\n",
        "BRIEVIE_HTTPS_PORT=\nBRIEVIE_BACKUP_DIR_SET=\n",
        "BRIEVIE_UNKNOWN_KEY=1\nnot a line\n=\nBRIEVIE_BACKUP_DIR_SET=maybe\n",
        "\x00\xff garbage",
    ],
)
def test_an_old_copy_with_missing_or_unknown_keys_never_stops_the_start(
    tmp_path: Path, flags: Path, old: str
) -> None:
    directory = old_copy(tmp_path, old)
    start_step(tmp_path, directory, OWN_FILE, mounted=True)
    assert "BRIEVIE_PUBLIC_HOSTNAME" not in (directory / "env").read_text()
    assert not (flags / admin_flags.HTTPS_PORT_CHANGED).exists()
    assert not (flags / admin_flags.BACKUP_FOLDER_GONE).exists()


def test_the_comparison_is_pure() -> None:
    old = settings_copy.parse_settings_copy("# comment\nBRIEVIE_HTTPS_PORT=443\nbad line\n")
    assert old == {"BRIEVIE_HTTPS_PORT": "443"}
    changes = settings_copy.changes_since(old, {"BRIEVIE_HTTPS_PORT": "8443"}, backup_mounted=False)
    assert changes == settings_copy.Changes(https_port=True, backup_folder=False)


# --- facts of the running server (spec S 9.3) ----------------------------------------------


def test_the_check_phase_facts_reach_the_status_page_as_flags(tmp_path: Path, flags: Path) -> None:
    path = tmp_path / "facts"
    path.write_text("")
    admin_flags.write_facts(path, admin_flags.ServerFacts(version_num=180004, collations=2))
    facts = admin_flags.read_facts(path)
    assert facts == admin_flags.ServerFacts(version_num=180004, collations=2)
    assert facts.version == "18.4"
    admin_flags.publish_facts(facts, flags)
    assert admin_flags.read_text_flag(flags / admin_flags.POSTGRES_VERSION) == "18.4"
    assert legacy_keys.flag_is_set(flags / admin_flags.COLLATION_DIFFERS)
    found_checks = {check.code: check for check in found()}
    assert found_checks["collation_differs"].level == "warning"
    assert found_checks["postgres_version"].level == "ok"
    assert found_checks["postgres_version"].value == "18.4"
    # A start without a difference removes the flag again.
    admin_flags.publish_facts(admin_flags.ServerFacts(version_num=180004), flags)
    assert "collation_differs" not in codes()


def test_the_facts_say_whether_anyone_has_set_brievie_up(tmp_path: Path) -> None:
    """0.9.7, for the start block; a facts file of an older check (no `accounts`) still reads."""
    path = tmp_path / "facts"
    path.write_text("")
    for accounts in (0, 1):
        facts = admin_flags.ServerFacts(version_num=180004, collations=0, accounts=accounts)
        admin_flags.write_facts(path, facts)
        assert admin_flags.read_facts(path) == facts
    admin_flags.write_facts(path, admin_flags.ServerFacts(version_num=180004))
    assert "accounts" not in path.read_text()
    assert admin_flags.read_facts(path).accounts == -1
    path.write_text("postgres=180004\ncollation=0\n")
    assert admin_flags.read_facts(path) == admin_flags.ServerFacts(version_num=180004)


def test_facts_that_are_not_facts_are_nothing(tmp_path: Path, flags: Path) -> None:
    path = tmp_path / "facts"
    for text in ("", "postgres=18.4.1\n", "postgres=abc\ncollation=x\n", "x" * 5000):
        path.write_text(text)
        assert admin_flags.read_facts(path) == admin_flags.ServerFacts()
    assert admin_flags.read_facts(tmp_path / "missing") == admin_flags.ServerFacts()
    link = tmp_path / "link"
    path.write_text("postgres=18.4\n")
    os.symlink(path, link)
    assert admin_flags.read_facts(link) == admin_flags.ServerFacts()
    admin_flags.publish_facts(admin_flags.ServerFacts(), flags)
    assert "postgres_version" not in codes()


def test_the_facts_are_for_the_one_container_form_only(
    tmp_path: Path, flags: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    admin_flags.publish_facts(admin_flags.ServerFacts(version_num=180004, collations=1), flags)
    monkeypatch.setenv("BRIEVIE_LAYOUT", "two")
    assert "postgres_version" not in codes()
    assert "collation_differs" not in codes()


# --- the old secrets-postgres volume ------------------------------------------------------


def test_the_old_postgres_secret_volume_may_exist_after_a_move_from_0_6(flags: Path) -> None:
    assert "secrets_postgres_may_exist" in codes(history=["0.6.2"])
    assert "secrets_postgres_may_exist" not in codes(history=[])
    assert "secrets_postgres_may_exist" not in codes(history=["0.7.0", "0.7.1"])
    assert status.CHECK_LEVELS["secrets_postgres_may_exist"] == "info"


# --- reading is unavailable (owner decision E1) --------------------------------------------


def test_parser_refusing_shows_reading_unavailable(flags: Path) -> None:
    assert codes(parser="unavailable") == ["reading_unavailable"]
    assert status.CHECK_LEVELS["reading_unavailable"] == "problem"
    assert codes(parser="ready") == []
    assert codes(parser="unfiltered") == ["parser_unfiltered"]


def test_the_parser_container_reading_instead_is_said(flags: Path) -> None:
    """Design 2026-12-15: where the built-in parser refuses and the parser container serves,
    reading works; the status page says which one reads."""
    assert codes(parser="unavailable", external="ready") == ["reading_external"]
    assert status.CHECK_LEVELS["reading_external"] == "ok"
    # The built-in one serves: it reads, and nothing is said.
    assert codes(parser="ready", external="ready") == []
    # The parser container stopped or hangs (a stale word reads as unavailable).
    assert codes(parser="unavailable", external="unavailable") == ["reading_unavailable"]
    assert codes(parser="unavailable", external="") == ["reading_unavailable"]


def test_the_two_container_form_keeps_its_parser_code(
    flags: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "two")
    assert codes(parser="unavailable") == ["parser_unavailable"]


def test_every_new_code_is_in_the_closed_list() -> None:
    for code in (
        "https_port_changed",
        "backup_folder_gone",
        "collation_differs",
        "postgres_version",
        "secrets_postgres_may_exist",
        "reading_unavailable",
        "reading_external",
    ):
        assert code in status.CHECK_CODES


def test_nothing_changed_says_nothing_and_loads_no_translation() -> None:
    assert entry.changes_sentences(settings_copy.Changes()) == []


def test_the_nine_service_word_for_a_mounted_folder_counts_too() -> None:
    old = settings_copy.parse_settings_copy("BRIEVIE_BACKUP_DIR_SET=true\n")
    assert settings_copy.changes_since(old, {}, backup_mounted=False).backup_folder is True
    assert settings_copy.changes_since(old, {}, backup_mounted=True).backup_folder is False
