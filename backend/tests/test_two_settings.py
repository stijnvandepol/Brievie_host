"""Settings of the two-container form (plan T6): a folder is there when it is a mount.

The user's file has no `BRIEVIE_BACKUP_DIR`/`BRIEVIE_SCAN_DIR`: the back-up and scan folders
are mounts at /backup and /scan (spec S 8), so under `BRIEVIE_LAYOUT=two` the settings ask
the kernel, never a variable.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from apps.common.mountpoint import is_mount_point

BACKEND = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests use files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def test_a_mount_is_a_mount_and_a_directory_is_not(tmp_path: Path) -> None:
    # /dev is its own file system on Linux and macOS alike.
    assert is_mount_point("/dev")
    assert not is_mount_point(str(tmp_path))
    assert not is_mount_point(str(tmp_path / "missing"))
    (tmp_path / "link").symlink_to("/dev")
    assert not is_mount_point(str(tmp_path / "link"))


def test_it_needs_no_permission_inside_the_folder(tmp_path: Path) -> None:
    # The scan share is closed to every uid but intake's group; the api still asks.
    closed = tmp_path / "closed"
    closed.mkdir(mode=0o000)
    try:
        assert not is_mount_point(str(closed))
    finally:
        closed.chmod(0o700)


def _settings(environ: dict[str, str]) -> list[str]:
    done = subprocess.run(
        [
            sys.executable,
            "-c",
            "from django.conf import settings; "
            "print(settings.BRIEVIE_BACKUP_DIR_SET, settings.BRIEVIE_SCAN_DIR_SET)",
        ],
        cwd=BACKEND,
        env={
            "PATH": os.environ.get("PATH", ""),
            "DJANGO_SETTINGS_MODULE": "brievie.settings",
            "SECRET_KEY": "k" * 60,
            "DATABASE_URL": "postgres://u:p@h:5432/d",
            **environ,
        },
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.split()


def test_the_nine_service_form_still_reads_its_variables() -> None:
    assert _settings({}) == ["False", "False"]
    flags = {"BRIEVIE_BACKUP_DIR_SET": "true", "BRIEVIE_SCAN_DIR_SET": "true"}
    assert _settings(flags) == ["True", "True"]


def test_the_two_container_form_asks_the_kernel_not_a_variable(tmp_path: Path) -> None:
    flags = {"BRIEVIE_BACKUP_DIR_SET": "true", "BRIEVIE_SCAN_DIR_SET": "true"}
    layout = {"BRIEVIE_LAYOUT": "two", **flags}
    # Folders that are no mount: the variables are not believed.
    folders = {"BRIEVIE_BACKUP_MOUNT": str(tmp_path), "BRIEVIE_SCAN_ROOT": str(tmp_path)}
    assert _settings({**layout, **folders}) == ["False", "False"]
    mounts = {"BRIEVIE_BACKUP_MOUNT": "/dev", "BRIEVIE_SCAN_ROOT": "/dev"}
    assert _settings({"BRIEVIE_LAYOUT": "two", **mounts}) == ["True", "True"]
