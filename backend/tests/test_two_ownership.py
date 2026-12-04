"""The ownership step of the two-container form (spec S 7.3), only ever under `tmp_path`.

`chown` is a recording fake (the suite does not run as root); `chmod` is real. Every rule's
root lies inside the test root that `tests/conftest.py` installs; a fixed production path is
never opened.
"""

import dataclasses
import os
import re
import stat
from collections.abc import Callable
from pathlib import Path

import pytest
from pytest_django import Settings

from apps.backup import restore, safepaths
from apps.backup.errors import BackupError
from apps.common import ids
from apps.installer import entry, oneoff, ownership
from apps.installer.ownership import Rule


class Chowns:
    """Records `(inode, uid, gid)` for every call; raises after `fail_after` calls."""

    def __init__(self, fail_after: int | None = None) -> None:
        self.calls: list[tuple[int, int, int]] = []
        self.fail_after = fail_after

    def __call__(self, descriptor: int, uid: int, gid: int) -> None:
        if self.fail_after is not None and len(self.calls) >= self.fail_after:
            raise PermissionError(1, "stopped here")
        self.calls.append((os.fstat(descriptor).st_ino, uid, gid))

    def inodes(self) -> list[int]:
        return [inode for inode, _, _ in self.calls]


def old_tree(root: Path) -> list[Path]:
    """A documents tree as the old form leaves it: 0755 directories, 0600 files."""
    (root / "ws" / "doc").mkdir(parents=True)
    (root / "exports").mkdir()
    files = [root / "ws" / "doc" / "1.page", root / "ws" / "doc" / "original", root / "manifest"]
    for path in files:
        path.write_bytes(b"sealed")
        path.chmod(0o600)
    for directory in (root, root / "ws", root / "ws" / "doc", root / "exports"):
        directory.chmod(0o755)
    return [root / "ws", root / "ws" / "doc", root / "exports", *files]


def documents_rule(root: Path) -> Rule:
    return Rule(root, ids.API, ids.DATA_GID, 0o2770, 0o660, True)


def mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


# --- the plan -------------------------------------------------------------------------------


def test_the_plan_is_the_spec() -> None:
    assert {rule.root: rule for rule in ownership.PLAN} == {
        Path("/vault"): Rule(Path("/vault"), 0, 0, 0o700, 0o400, True),
        Path("/caddy-data"): Rule(Path("/caddy-data"), ids.CADDY, ids.CADDY, 0o700, None, True),
        Path("/data/authority"): Rule(
            Path("/data/authority"), ids.CADDY, ids.AUTHORITY_GID, 0o2750, 0o640, True
        ),
        Path("/data/backup-config"): Rule(
            Path("/data/backup-config"), ids.KEEPER, ids.KEEPER, 0o700, None, True
        ),
        Path("/update-backup"): Rule(
            Path("/update-backup"), ids.KEEPER, ids.KEEPER, 0o700, None, True
        ),
        Path("/data/documents"): Rule(
            Path("/data/documents"), ids.API, ids.DATA_GID, 0o2770, 0o660, True
        ),
        # Task 9 (one container S 8.2): the root of PostgreSQL's volume only, not the tree.
        Path("/var/lib/postgresql"): Rule(
            Path("/var/lib/postgresql"), ids.POSTGRES, ids.POSTGRES, 0o700, None, False
        ),
    }


@pytest.mark.parametrize("path", ["/backup", "/scan", "/run/backup-secrets"])
def test_the_back_up_disk_the_scan_share_and_its_secrets_are_in_no_rule(path: str) -> None:
    other = Path(path)
    for rule in (*ownership.PLAN, *ownership.legacy_plan(ownership.PLAN)):
        assert rule.root != other
        assert rule.root not in other.parents
        assert other not in rule.root.parents


def test_legacy_gives_documents_and_the_authority_back_to_10001_as_they_were() -> None:
    forward = {rule.root: rule for rule in ownership.PLAN}
    back = {rule.root: rule for rule in ownership.legacy_plan(ownership.PLAN)}

    # The old form: everything 10001, files 0600 (the CA key included); the documents'
    # directories 0755, as the old form made them (storage.py, by the umask), so the next
    # move's space check can count the tree (review of PR #74, lifecycle L7).
    assert back[Path("/data/documents")] == Rule(
        Path("/data/documents"), ids.KEEPER, ids.KEEPER, 0o755, 0o600, True
    )
    assert back[Path("/data/authority")] == Rule(
        Path("/data/authority"), ids.KEEPER, ids.KEEPER, 0o700, 0o600, True
    )
    # Caddy's data back to root, the old Caddy's own (review of PR #74): files the old form
    # writes there afterwards (its Caddy, a restore of the authority) are root's, and a
    # later move must then walk the tree again instead of skipping a root that looks right.
    assert back[Path("/caddy-data")] == Rule(Path("/caddy-data"), 0, 0, 0o700, None, True)
    # The rest is the same in both forms (the back-up config is the keeper's, 10001).
    changed = {Path("/data/documents"), Path("/data/authority"), Path("/caddy-data")}
    for root in set(forward) - changed:
        assert back[root] == forward[root]


@pytest.mark.parametrize(
    ("root", "layout", "expected"),
    [
        (Path("/data/documents"), "two", (ids.API, ids.DATA_GID)),
        (Path("/data/authority"), "two", (ids.CADDY, ids.AUTHORITY_GID)),
        (Path("/data/backup-config"), "two", (ids.KEEPER, ids.KEEPER)),
        (Path("/data/documents"), "services", (ids.KEEPER, ids.KEEPER)),
        (Path("/data/authority"), "services", (ids.KEEPER, ids.KEEPER)),
        (Path("/data/documents"), "", (ids.KEEPER, ids.KEEPER)),
    ],
)
def test_the_owner_of_a_root_follows_the_layout(
    root: Path, layout: str, expected: tuple[int, int]
) -> None:
    assert ownership.owner_of(root, layout) == expected


def test_a_root_outside_the_plan_has_no_owner() -> None:
    with pytest.raises(BackupError) as caught:
        ownership.owner_of(Path("/backup"), "two")
    assert caught.value.code == "unsafe_path"


# --- the pass -------------------------------------------------------------------------------


def test_a_tree_of_the_keeper_becomes_the_apis_with_the_modes(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    root.mkdir()
    inside = old_tree(root)
    chowns = Chowns()

    report = ownership.apply([documents_rule(root)], chown=chowns)

    every = {path.stat().st_ino for path in (root, *inside)}
    assert set(chowns.inodes()) == every
    assert {(uid, gid) for _, uid, gid in chowns.calls} == {(ids.API, ids.DATA_GID)}
    assert all(mode(path) == 0o2770 for path in (root, *inside) if path.is_dir())
    assert all(mode(path) == 0o660 for path in inside if path.is_file())
    assert report.changed == len(every)
    assert report.skipped_roots == 0


def test_the_root_directory_is_set_last(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    root.mkdir()
    old_tree(root)
    chowns = Chowns()

    ownership.apply([documents_rule(root)], chown=chowns)

    assert chowns.inodes()[-1] == root.stat().st_ino
    assert chowns.inodes().count(root.stat().st_ino) == 1


def test_a_right_root_is_skipped_without_a_walk(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    root.mkdir()
    old_tree(root)
    root.chmod(0o700)
    chowns = Chowns()

    report = ownership.apply(
        [Rule(root, os.getuid(), os.getgid(), 0o700, 0o640, True)], chown=chowns
    )

    assert chowns.calls == []
    assert mode(root / "manifest") == 0o600  # not walked: nothing inside was looked at
    assert report == ownership.Report(changed=0, skipped_roots=1, left=0)


def test_after_a_restore_a_right_root_is_walked_too(tmp_path: Path) -> None:
    # A restore as root writes below a volume whose root is already right (Caddy's
    # authority chain in /caddy-data): `every_tree` walks it anyway.
    root = tmp_path / "documents"
    root.mkdir()
    old_tree(root)
    root.chmod(0o700)

    report = ownership.apply(
        [Rule(root, os.getuid(), os.getgid(), 0o700, 0o640, True)],
        every_tree=True,
        chown=Chowns(),
    )

    assert mode(root / "manifest") == 0o640
    assert report.skipped_roots == 0
    assert report.changed > 0


def test_a_root_without_the_setgid_bit_is_walked(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    root.mkdir()
    root.chmod(0o770)
    chowns = Chowns()

    ownership.apply([Rule(root, os.getuid(), os.getgid(), 0o2770, 0o660, True)], chown=chowns)

    assert mode(root) == 0o2770


def test_a_pass_that_stopped_halfway_runs_again(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    root.mkdir()
    inside = old_tree(root)
    stopped = Chowns(fail_after=3)

    with pytest.raises(PermissionError):
        ownership.apply([documents_rule(root)], chown=stopped)

    # Three entries changed, the root not: the next start does not take the tree for done.
    assert len(stopped.calls) == 3
    assert root.stat().st_ino not in stopped.inodes()
    assert mode(root) == 0o755

    again = Chowns()
    report = ownership.apply([documents_rule(root)], chown=again)

    assert set(again.inodes()) == {path.stat().st_ino for path in (root, *inside)}
    assert again.inodes()[-1] == root.stat().st_ino
    assert mode(root) == 0o2770
    assert report.skipped_roots == 0


def test_a_link_inside_the_tree_is_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    root.mkdir()
    old_tree(root)
    target_dir = tmp_path / "elsewhere"
    target_dir.mkdir()
    (target_dir / "secret").write_text("keep")
    (target_dir / "secret").chmod(0o600)
    target_dir.chmod(0o700)
    (root / "ws" / "to-file").symlink_to(target_dir / "secret")
    (root / "to-dir").symlink_to(target_dir, target_is_directory=True)
    chowns = Chowns()

    report = ownership.apply([documents_rule(root)], chown=chowns)

    untouched = {target_dir.stat().st_ino, (target_dir / "secret").stat().st_ino}
    assert not untouched & set(chowns.inodes())
    assert mode(target_dir) == 0o700
    assert mode(target_dir / "secret") == 0o600
    assert (root / "ws" / "to-file").is_symlink()
    assert (root / "to-dir").is_symlink()
    assert report.left == 2


def test_hard_links_and_special_files_are_left_alone(tmp_path: Path) -> None:
    root = tmp_path / "documents"
    root.mkdir()
    old_tree(root)
    os.link(root / "manifest", tmp_path / "other-name")
    os.mkfifo(root / "pipe")
    chowns = Chowns()

    report = ownership.apply([documents_rule(root)], chown=chowns)

    assert (tmp_path / "other-name").stat().st_ino not in chowns.inodes()
    assert mode(tmp_path / "other-name") == 0o600
    assert (root / "pipe").stat().st_ino not in chowns.inodes()
    assert report.left == 2


def test_setuid_and_setgid_bits_are_cleared_where_file_modes_are_kept(tmp_path: Path) -> None:
    root = tmp_path / "caddy-data"
    (root / "caddy").mkdir(parents=True)
    plain = root / "caddy" / "autosave.json"
    plain.write_text("{}")
    plain.chmod(0o640)
    marked = root / "caddy" / "tool"
    marked.write_text("#!")
    marked.chmod(0o6755)

    ownership.apply([Rule(root, ids.CADDY, ids.CADDY, 0o700, None, True)], chown=Chowns())

    assert mode(plain) == 0o640
    assert mode(marked) == 0o755
    assert mode(root / "caddy") == 0o700


def test_a_missing_root_is_skipped_and_never_made(tmp_path: Path) -> None:
    root = tmp_path / "update-backup"
    chowns = Chowns()

    report = ownership.apply([Rule(root, ids.KEEPER, ids.KEEPER, 0o700, None, True)], chown=chowns)

    assert not root.exists()
    assert chowns.calls == []
    assert report.skipped_roots == 1


def test_a_root_that_is_a_link_is_refused(tmp_path: Path) -> None:
    target = tmp_path / "real"
    target.mkdir()
    root = tmp_path / "documents"
    root.symlink_to(target, target_is_directory=True)
    chowns = Chowns()

    with pytest.raises(BackupError) as caught:
        ownership.apply([documents_rule(root)], chown=chowns)

    assert caught.value.code == "unsafe_path"
    assert chowns.calls == []


@pytest.mark.parametrize(
    "outside",
    ["/data", "/backup", "/scan", "/run/backup-secrets", "/etc", "/data/documents/../authority"],
)
def test_a_root_outside_the_fixed_list_is_refused_before_anything_changes(
    tmp_path: Path, outside: str
) -> None:
    good = tmp_path / "documents"
    good.mkdir()
    old_tree(good)
    chowns = Chowns()
    plan = [documents_rule(good), Rule(Path(outside), ids.API, ids.API, 0o700, None, True)]

    with pytest.raises(BackupError) as caught:
        ownership.apply(plan, chown=chowns)

    assert caught.value.code == "unsafe_path"
    assert chowns.calls == []
    assert mode(good) == 0o755


def test_legacy_puts_a_moved_tree_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "documents"
    root.mkdir()
    inside = old_tree(root)
    ownership.apply([documents_rule(root)], chown=Chowns())
    monkeypatch.setitem(ownership.LEGACY, root, ownership.LEGACY[ownership.DOCUMENTS])
    chowns = Chowns()

    ownership.apply([documents_rule(root)], legacy=True, chown=chowns)

    assert {(uid, gid) for _, uid, gid in chowns.calls} == {(ids.KEEPER, ids.KEEPER)}
    assert all(mode(path) == 0o755 for path in (root, *inside) if path.is_dir())
    assert all(mode(path) == 0o600 for path in inside if path.is_file())


def test_the_command_takes_only_legacy(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[bool] = []

    def fake_apply(plan: object = None, *, legacy: bool = False, **_: object) -> ownership.Report:
        called.append(legacy)
        return ownership.Report(changed=0, skipped_roots=6, left=0)

    monkeypatch.setattr(ownership, "apply", fake_apply)
    run: Callable[[list[str]], int] = ownership.main

    assert run(["--legacy"]) == 0
    assert run([]) == 0
    assert run(["--other"]) == 2
    assert called == [True, False]


# --- a restore as root ----------------------------------------------------------------------


def restored_as_root(
    settings: Settings, monkeypatch: pytest.MonkeyPatch, layout: str
) -> tuple[Path, list[Path], set[tuple[int, int]]]:
    settings.BRIEVIE_LAYOUT = layout
    documents = Path(settings.BRIEVIE_STORAGE_ROOT)
    documents.mkdir()
    inside = old_tree(documents)
    owners: set[tuple[int, int]] = set()
    monkeypatch.setattr(os, "fchown", lambda _fd, uid, gid: owners.add((uid, gid)))

    restore._clean_restored(documents, safepaths.DOCUMENTS)
    return documents, inside, owners


def test_a_restore_in_the_two_container_form_gives_the_rules_owner_and_modes(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    documents, inside, owners = restored_as_root(settings, monkeypatch, "two")

    # The back-up's 0600 pages would not be readable by the worker: the rule's modes, so the
    # next start finds the root right and the tree with it.
    assert owners == {(ids.API, ids.DATA_GID)}
    assert all(mode(path) == 0o2770 for path in (documents, *inside) if path.is_dir())
    assert all(mode(path) == 0o660 for path in inside if path.is_file())


def test_a_restore_in_the_old_form_gives_everything_to_10001(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, inside, owners = restored_as_root(settings, monkeypatch, "services")

    assert owners == {(ids.KEEPER, ids.KEEPER)}
    assert all(mode(path) == 0o600 for path in inside if path.is_file())


def caddy_volume_after_restore(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch, layout: str
) -> tuple[Path, set[tuple[int, int]]]:
    """Caddy's volume as `_place_authority` leaves it: the chain made by root, 0700/0600."""
    settings.BRIEVIE_LAYOUT = layout
    volume = tmp_path / "caddy-data"
    target = volume / "caddy" / "pki" / "authorities" / "local"
    target.mkdir(parents=True)
    (target / "root.crt").write_text("certificate")
    (target / "root.crt").chmod(0o600)
    volume.chmod(0o700)
    owners: set[tuple[int, int]] = set()
    monkeypatch.setattr(os, "fchown", lambda _fd, uid, gid: owners.add((uid, gid)))
    restore.settle_caddy_volume(target)
    return volume, owners


def test_a_restore_gives_caddys_volume_to_caddy_before_it_says_it_succeeded(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Caddy's volume root already looks right, so the ownership step of the next start would
    # skip it: the restore itself hands the chain it made as root to Caddy.
    volume, owners = caddy_volume_after_restore(tmp_path, settings, monkeypatch, "two")

    assert owners == {(ids.CADDY, ids.CADDY)}
    assert mode(volume / "caddy" / "pki") == 0o700
    assert mode(volume / "caddy" / "pki" / "authorities" / "local" / "root.crt") == 0o600


def test_in_the_old_form_caddys_volume_stays_roots(
    tmp_path: Path, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, owners = caddy_volume_after_restore(tmp_path, settings, monkeypatch, "services")

    assert owners == set()


# --- entry: nothing changes before the gate (S 3.7) -----------------------------------------


class Spies:
    """Every step of `entry.main` that would change something, recorded in call order."""

    def __init__(self, *, check: str = entry.CHECK_START, backup: bool = True) -> None:
        self.calls: list[str] = []
        self.states: list[str] = []
        self.check_result = check
        self.backup_result = backup
        self.ownership_result = True

    def steps(self) -> entry.Steps:
        def record(name: str, result: object = None) -> Callable[..., object]:
            def step(*_: object) -> object:
                self.calls.append(name)
                return result

            return step

        def write_state(text: str) -> None:
            self.calls.append("write_state")
            self.states.append(text)

        def ownership_step() -> bool:
            self.calls.append("ownership")
            return self.ownership_result

        return entry.Steps(
            revision_refusal=lambda *_: "",
            key_step=lambda _: entry.KEY_STEP_OK,
            check=record("check", self.check_result),  # type: ignore[arg-type]
            backup=record("backup", self.backup_result),  # type: ignore[arg-type]
            ownership=ownership_step,
            wipe_legacy_keys=record("wipe"),  # type: ignore[arg-type]
            write_environments=record("write_environments", 0),  # type: ignore[arg-type]
            socket_directories=record("socket_directories"),  # type: ignore[arg-type]
            addresses_flag=lambda: None,
            settings_copy=record("settings_copy"),  # type: ignore[arg-type]
            write_state=write_state,
            say=record("say"),  # type: ignore[arg-type]
            no_new_privs=lambda: None,
            idle=record("idle"),  # type: ignore[arg-type]
            drop_capabilities=record("drop_capabilities"),  # type: ignore[arg-type]
            execve=record("execve"),  # type: ignore[arg-type]
            execvpe=record("execvpe"),  # type: ignore[arg-type]
            # PostgreSQL's start step (test_one_entry.py); none changes an owner.
            brievie_data=lambda: False,
            judge_volume=lambda _: "",
            postgres_directory=lambda: None,
            lock=lambda: None,
            start_server=lambda: None,
            stop_server=lambda: None,
            claim=lambda: None,
            thaw=lambda _: None,
            stop_signals=lambda _: None,
        )


ENVIRON = {"BRIEVIE_COMPOSE_REVISION": "2", "PATH": "/usr/bin"}


def test_entry_changes_nothing_before_the_gate() -> None:
    refused = Spies(check="refused:compose_too_old")

    entry.main([], ENVIRON, refused.steps())

    assert "ownership" not in refused.calls
    assert "wipe" not in refused.calls
    assert "backup" not in refused.calls
    assert refused.states == ["refused:compose_too_old"]

    update = Spies(check=entry.CHECK_UPDATE)

    entry.main([], ENVIRON, update.steps())

    assert update.calls[:4] == ["check", "backup", "ownership", "wipe"]
    # The check's outcome stays the state until `init-migrate` writes `ready` (T7).
    assert update.states == [entry.CHECK_UPDATE]


def test_an_adoption_backs_up_first_and_a_plain_start_does_not() -> None:
    adopt = Spies(check=entry.CHECK_ADOPT)
    entry.main([], ENVIRON, adopt.steps())
    assert adopt.calls[:4] == ["check", "backup", "ownership", "wipe"]

    start = Spies()
    entry.main([], ENVIRON, start.steps())
    assert start.calls[:3] == ["check", "ownership", "wipe"]


def test_a_failed_back_up_changes_no_owner() -> None:
    spies = Spies(check=entry.CHECK_UPDATE, backup=False)

    entry.main([], ENVIRON, spies.steps())

    assert "ownership" not in spies.calls
    assert "wipe" not in spies.calls
    assert spies.states == ["failed:backup"]


def test_no_service_starts_before_the_pass_has_finished() -> None:
    spies = Spies()
    spies.ownership_result = False

    entry.main([], ENVIRON, spies.steps())

    # The services idle on any state but ready (`become`); the old key copies stay until the
    # owners are right, and no environment is written.
    assert spies.states == ["failed:ownership"]
    assert "wipe" not in spies.calls
    assert "write_environments" not in spies.calls


def test_a_one_off_command_does_not_re_own() -> None:
    # `ownership --legacy` is a one-off: the forward pass must not run before or after it.
    spies = Spies()
    ran: list[list[str]] = []

    def run_command(argv: list[str], environment: dict[str, str]) -> int:
        ran.append(argv)
        return 0

    steps = dataclasses.replace(spies.steps(), run_command=run_command)
    assert entry.main(["ownership", "--legacy"], ENVIRON, steps) == 0

    assert "ownership" not in spies.calls
    assert "check" not in spies.calls
    assert ran == [[oneoff.PYTHON, "-I", "-c", oneoff.OWNERSHIP_CODE, "--legacy"]]


def test_the_ownership_step_reports_a_stopped_pass_as_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def stopped(*_: object, **__: object) -> ownership.Report:
        raise PermissionError(1, "immutable")

    monkeypatch.setattr(ownership, "apply", stopped)

    assert entry.ownership_step() is False


def test_the_ownership_step_reports_a_refused_root_as_false(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refused(*_: object, **__: object) -> ownership.Report:
        raise BackupError("unsafe_path")

    monkeypatch.setattr(ownership, "apply", refused)

    assert entry.ownership_step() is False


# --- the CI proof (job two-proof, `two-check.sh owners`) ------------------------------------

REPO = Path(__file__).resolve().parents[2]


def test_the_job_proves_a_stopped_pass_and_cleans_up_after_itself() -> None:
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text()
    check = (REPO / ".github" / "scripts" / "two-check.sh").read_text()
    # The job up to the next one (plan T6 put two-stack, two-oldest and two-scan after it).
    block = re.split(r"\n  [\w-]+:\n", ci.split("\n  two-proof:\n", 1)[1], maxsplit=1)[0]

    assert 'test "$RUNNER_ENVIRONMENT" = github-hosted' in block
    assert ".github/scripts/two-check.sh owners brievie/brievie:ci" in block
    stop = block.rsplit("- name: Stop", 1)[1]
    assert 'sudo chattr -i "$root"' in stop
    for volume in ("documents", "authority", "caddy-data", "update-backup", "backup", "secrets"):
        assert volume in stop
        assert volume in check.split("OWNER_VOLUMES=", 1)[1].split("\n", 1)[0]
    for needle in (
        "chown -R 10001:10001",
        'sudo chattr +i "$(documents_root)"',
        "wait_state two-owners failed:ownership",
        "ownership stopped (EPERM)",
        'owners_expect "$image" stopped',
        'sudo chattr -i "$(documents_root)"',
        'owners_expect "$image" done',
        "0 changed, 6 volumes already right, 0 left alone",
        "/backup/keep",
    ):
        assert needle in check, needle


def test_a_root_on_a_read_only_file_system_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A fixed root that is no volume is a directory of the read-only image (EROFS).
    root = tmp_path / "authority"
    root.mkdir()
    real = os.fstatvfs

    class ReadOnly:
        def __init__(self, descriptor: int) -> None:
            self.f_flag = real(descriptor).f_flag | os.ST_RDONLY

    monkeypatch.setattr(os, "fstatvfs", ReadOnly)
    chowns = Chowns()

    report = ownership.apply(
        [Rule(root, ids.CADDY, ids.AUTHORITY_GID, 0o2750, 0o640, True)], chown=chowns
    )

    assert chowns.calls == []
    assert report.skipped_roots == 1


def test_a_mode_the_kernel_did_not_keep_stops_the_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Measured in two-proof: without CAP_FSETID a setgid bit is dropped silently when root is
    # not in the directory's group. The pass must then stop, not mark the root done.
    root = tmp_path / "documents"
    root.mkdir()
    old_tree(root)
    monkeypatch.setattr(os, "fchmod", lambda _fd, _mode: None)

    with pytest.raises(PermissionError):
        ownership.apply([documents_rule(root)], chown=Chowns())

    assert mode(root) == 0o755


def test_the_count_line_reaches_the_log_before_the_supervisor_is_execd(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        ownership, "apply", lambda: ownership.Report(changed=3, skipped_roots=5, left=1)
    )
    flushed: list[bool] = []
    real_print = print

    def spy(*args: object, **kwargs: object) -> None:
        flushed.append(bool(kwargs.get("flush")))
        real_print(*args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr("builtins.print", spy)

    assert entry.ownership_step() is True
    assert flushed == [True]
    assert "3 changed, 5 volumes already right, 1 left alone" in capsys.readouterr().out


def test_a_moved_0_6_0_pgdata_root_becomes_999_0700_and_the_cluster_is_not_walked(
    tmp_path: Path,
) -> None:
    """Task 9 (Task 6 review, Minor 5): the official image leaves `/var/lib/postgresql` at
    `1777`. The pass gives the root to uid 999 with `0700` and never enters the cluster below
    it (the volume judge refuses a cluster with another owner rather than re-owning it)."""
    root = tmp_path / "postgresql"
    cluster = root / "18" / "docker"
    cluster.mkdir(parents=True)
    (cluster / "PG_VERSION").write_text("18\n")
    os.chmod(root, 0o1777)  # noqa: S103 - the official image's root, as found
    rule = dataclasses.replace(
        {rule.root: rule for rule in ownership.PLAN}[Path("/var/lib/postgresql")], root=root
    )
    chowns = Chowns()

    report = ownership.apply([rule], chown=chowns)

    assert mode(root) == 0o700
    assert report.changed == 1
    # Only the root was given an owner: nothing below it.
    assert [call[1:] for call in chowns.calls] == [(ids.POSTGRES, ids.POSTGRES)]
