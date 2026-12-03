"""Form `one` has the process model of form `two` (all processes under s6 in one image, the
parser its own service); only the database moved inside. Branches about that model ask
`apps.common.layout.supervised`, and no `== "two"` comparison is left except the named ones
that are about the separate PostgreSQL container (Task 5/6/7)."""

import re
from pathlib import Path

import pytest
from django.test import RequestFactory
from pytest_django import Settings

from apps.backup import restore
from apps.backup.errors import BackupError
from apps.common import layout as layouts
from apps.common import net as net_module
from apps.installer import ownership, restore_install, restore_runtime, runtime
from apps.intake import sandbox
from apps.parser import client
from tests.test_common_net import needs_peercred, over_unix_socket

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use no database."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def test_supervised_is_two_and_one_not_the_nine_services() -> None:
    assert layouts.supervised("one")
    assert layouts.supervised("two")
    assert not layouts.supervised("services")
    assert not layouts.supervised("")
    assert not layouts.supervised("unknown")


def test_one_routes_parsing_to_the_parser(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "one")
    asked: list[str] = []

    def ask(header: dict[str, object], data: bytes, **kwargs: object) -> dict[str, object]:
        asked.append(str(header["op"]))
        return {"ok": True}

    def no_child(*args: object, **kwargs: object) -> dict[str, object]:
        raise AssertionError("worker and intake parse in the parser, never in a child of their own")

    monkeypatch.setattr(client, "ask", ask)
    monkeypatch.setattr(sandbox, "execute", no_child)
    assert sandbox.in_two_layout()
    sandbox._run("ocr", b"x", kind="jpeg", max_pages=1, timeout=5)
    assert asked == ["ocr"]


def test_the_nine_services_still_parse_in_a_child(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BRIEVIE_LAYOUT", "services")
    assert not sandbox.in_two_layout()


@needs_peercred
def test_one_recognises_caddy_over_the_apis_socket(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import os

    settings.BRIEVIE_BEHIND_CADDY = True
    settings.BRIEVIE_LAYOUT = "one"
    monkeypatch.setattr(net_module, "CADDY_UID", os.getuid())
    request, peer = over_unix_socket()
    try:
        assert net_module.from_caddy(request)
    finally:
        peer.close()
        request.META["gunicorn.socket"].close()


def test_the_nine_services_never_recognise_caddy_over_a_socket(settings: Settings) -> None:
    settings.BRIEVIE_LAYOUT = "services"
    assert not net_module._caddy_over_the_socket(RequestFactory().get("/"))


def test_one_leaves_the_settings_copy_to_entry(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(text: str) -> None:
        raise AssertionError("written by init")

    monkeypatch.setattr(runtime, "store_env_copy", refuse)
    runtime.settings_copy_store("one", {"BRIEVIE_HOSTNAME": "mijnnas.local"})()


def test_one_owns_the_volumes_by_the_rules_of_the_plan() -> None:
    for layout in ("two", "one"):
        assert ownership.owner_of(ownership.DOCUMENTS, layout) == (
            ownership.rule_for(ownership.DOCUMENTS).uid,
            ownership.rule_for(ownership.DOCUMENTS).gid,
        )
        assert ownership.document_modes(layout) != (None, None)
    assert ownership.document_modes("services") == (None, None)


def test_one_stages_a_restore_and_finds_the_vault_as_two_does(
    settings: Settings,
) -> None:
    assert restore_install.staging("one") == restore_install.staging("two")
    assert restore_install.staging("one") != restore_install.staging("services")
    assert restore_runtime.vault_for("one") == restore_runtime.vault_for("two")
    assert restore_runtime.vault_for("one") != restore_runtime.vault_for("services")


def test_one_uses_the_update_backup_volume_for_a_restore(settings: Settings) -> None:
    settings.BRIEVIE_BACKUP_DIR_SET = False
    settings.BRIEVIE_BACKUP_REPOSITORY = ""
    settings.BRIEVIE_BACKUP_MOUNT = "/backup"
    settings.BRIEVIE_LAYOUT = "one"
    restore_runtime.use_update_backup_without_destination()
    assert settings.BRIEVIE_BACKUP_MOUNT == "/update-backup"


def test_settle_caddy_volume_runs_for_one_and_not_for_the_nine_services(
    settings: Settings, tmp_path: Path
) -> None:
    settings.BRIEVIE_LAYOUT = "services"
    restore.settle_caddy_volume(tmp_path / "nothing")  # returns: not a form with Caddy's uid
    settings.BRIEVIE_LAYOUT = "one"
    with pytest.raises(BackupError):  # it goes on to judge the path, which is not Caddy's
        restore.settle_caddy_volume(tmp_path / "nothing")


# What is left on purpose: branches about the separate PostgreSQL container, the two-container
# file's commands and sentences, or the 0.5 -> 0.6 history. Task 5 (prepare, gate), Task 6/7
# (restore commands). Each name is a count: a new comparison must be added here, on purpose.
LEFT_FOR_LATER_TASKS = {
    "apps/updates/gate.py": 1,  # reason_code: where the new file is (Task 5)
    "apps/installer/prepare.py": 4,  # way back, jump rule, derived adoption (Task 5)
    "apps/installer/restore_install.py": 2,  # restore commands naming the two files (Task 7)
}
_COMPARISON = re.compile(r"[!=]=\s*([\"']two[\"']|[\w.]*LAYOUT_TWO\b)")


def test_no_two_comparison_is_left_outside_the_helper() -> None:
    found: dict[str, int] = {}
    for base in ("apps", "brievie"):
        for path in (ROOT / base).rglob("*.py"):
            relative = path.relative_to(ROOT).as_posix()
            if relative == "apps/common/layout.py":
                continue
            count = len(_COMPARISON.findall(path.read_text()))
            if count:
                found[relative] = count
    assert found == LEFT_FOR_LATER_TASKS
