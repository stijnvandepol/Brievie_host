"""Who owns Brievie's own volumes in the two-container form (spec S 3.3, S 7.3).

`entry` runs `apply` as root with `CHOWN`, `DAC_OVERRIDE` and `FOWNER`, after the check and
the emergency back-up and before any service starts (S 3.7 step 6). Each rule names one
volume, as the image mounts it; the list is fixed, and a root that is not on it (the back-up
disk `/backup`, the scan share `/scan`, `/run/backup-secrets`: the user's own folders) is
refused before anything changes.

Idempotent and safe to interrupt: a root whose owner, group and mode are already right is
skipped without a walk. Otherwise the tree is walked bottom-up through directory
descriptors (`safepaths.own_tree`: no link followed, nothing removed) and the root directory
is set **last**. A pass that stops halfway (power loss, a full disk, a file the kernel
refuses) raises and leaves the root as it was, so the next start walks the tree again; every
entry already right is then a no-op. `entry` starts no service while a pass has not finished.

`legacy` is the way back (S 7.5): the documents and the authority copy as the old form left
them (10001; the documents' directories `0755`, the authority's `0700`; files `0600`), and
Caddy's data back to root. Run as a one-off: `docker compose run --rm brievie ownership
--legacy` (`apps.installer.oneoff`).

Pure standard library and `apps.backup.safepaths`; never prints a path or a file name.
"""

import contextlib
import os
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from apps.backup import safepaths
from apps.backup.errors import BackupError
from apps.common import ids
from apps.common.layout import supervised

VAULT = Path("/vault")
CADDY_DATA = safepaths.CADDY_DATA
AUTHORITY = safepaths.AUTHORITY_COPY
BACKUP_CONFIG = safepaths.BACKUP_CONFIG
UPDATE_BACKUP = Path("/update-backup")
DOCUMENTS = safepaths.DOCUMENTS
# PostgreSQL's volume (one container S 8.2 step 4): its root only, never the cluster below it,
# whose owner and mode `database_server.judge_volume` judges and refuses rather than changes.
# A volume of the 0.6.0 `postgres` container keeps the official image's root (`1777`), which
# would let any uid make files next to the cluster. Mounted read-only (the two-container
# form) it is skipped like any read-only root.
PGDATA_ROOT = Path("/var/lib/postgresql")
LAYOUT_TWO = "two"


@dataclass(frozen=True)
class Rule:
    root: Path
    uid: int
    gid: int
    dir_mode: int
    file_mode: int | None  # None: keep each file's mode (without setuid, setgid, sticky)
    recursive: bool


@dataclass(frozen=True)
class Report:
    changed: int  # entries whose owner, group or mode changed
    skipped_roots: int  # roots already right, not mounted or read-only
    left: int  # links, special files, hard links, other file systems: never touched


PLAN: tuple[Rule, ...] = (
    Rule(VAULT, 0, 0, 0o700, 0o400, True),
    Rule(CADDY_DATA, ids.CADDY, ids.CADDY, 0o700, None, True),
    Rule(AUTHORITY, ids.CADDY, ids.AUTHORITY_GID, 0o2750, 0o640, True),
    Rule(BACKUP_CONFIG, ids.KEEPER, ids.KEEPER, 0o700, None, True),
    Rule(UPDATE_BACKUP, ids.KEEPER, ids.KEEPER, 0o700, None, True),
    Rule(DOCUMENTS, ids.API, ids.DATA_GID, 0o2770, 0o660, True),
    Rule(PGDATA_ROOT, ids.POSTGRES, ids.POSTGRES, 0o700, None, False),
)
FIXED_ROOTS = tuple(rule.root for rule in PLAN)

# The old form's owner and modes (uid, gid, directories, files), for the roots whose owner
# changes. 0600: the authority copy holds the CA's private key (caddy-publish-root.sh). The
# documents' directories 0755, as the old form made them (storage.py, by the umask): the
# space check of a later move counts the tree as `init` (review of PR #74, lifecycle L7).
# Caddy's data goes back to root, the old Caddy's own: what the old form writes there
# afterwards (its Caddy, a restore of the authority) is root's, and a later move must walk
# the tree again rather than skip a root that still looks like the new form's (review of
# PR #74: a move after the old form's way back found Caddy unable to read its own CA).
# The back-up config is the keeper's (10001) in both forms; the vault is root's in both.
LEGACY: dict[Path, tuple[int, int, int, int | None]] = {
    DOCUMENTS: (ids.KEEPER, ids.KEEPER, 0o755, 0o600),
    AUTHORITY: (ids.KEEPER, ids.KEEPER, 0o700, 0o600),
    CADDY_DATA: (0, 0, 0o700, None),
}


def legacy_plan(plan: Sequence[Rule]) -> tuple[Rule, ...]:
    """`plan` with the old form's owner and modes where they differ."""
    result: list[Rule] = []
    for rule in plan:
        if rule.root in LEGACY:
            uid, gid, dir_mode, file_mode = LEGACY[rule.root]
            rule = replace(rule, uid=uid, gid=gid, dir_mode=dir_mode, file_mode=file_mode)
        result.append(rule)
    return tuple(result)


def rule_for(root: Path) -> Rule:
    """The rule of a fixed root; anything else is refused (`unsafe_path`)."""
    for rule in PLAN:
        if rule.root == root:
            return rule
    raise BackupError("unsafe_path")


def owner_of(root: Path, layout: str) -> tuple[int, int]:
    """Who owns `root` (one of the fixed roots) and what it holds: the rule's owner in the
    two-container form, uid and gid 10001 (the keeper's number) in the old one."""
    rule = rule_for(root)
    if supervised(layout):
        return rule.uid, rule.gid
    return ids.KEEPER, ids.KEEPER


def document_modes(layout: str) -> tuple[int | None, int | None]:
    """The modes of new files and directories in the documents tree: the rule's in the
    two-container form (three writers and a reader share the group `data`), else None (a
    file `0600`, directories by the umask; one uid does everything)."""
    if not supervised(layout):
        return None, None
    rule = rule_for(DOCUMENTS)
    return rule.file_mode, rule.dir_mode


def _is_right(descriptor: int, rule: Rule) -> bool:
    info = os.fstat(descriptor)
    return (info.st_uid, info.st_gid, info.st_mode & 0o7777) == (rule.uid, rule.gid, rule.dir_mode)


def settle_open(
    descriptor: int, rule: Rule, chown: safepaths.Chown = safepaths.fchown
) -> safepaths.Owned:
    """The walk of one root, open as `descriptor` (judged by the caller): its contents
    bottom-up, then the root directory itself, last. As root, with the rule's group among
    this process's groups for the time of the walk: the container has no CAP_FSETID, and
    without it the kernel drops the setgid bit of a directory whose group is not the
    caller's."""
    with _member_of(rule.gid):
        return _walk(descriptor, rule, chown)


@contextlib.contextmanager
def _member_of(gid: int) -> Iterator[None]:
    if os.geteuid() != 0:
        yield
        return
    before = os.getgroups()
    os.setgroups(sorted({*before, gid}))
    try:
        yield
    finally:
        os.setgroups(before)


def _walk(descriptor: int, rule: Rule, chown: safepaths.Chown) -> safepaths.Owned:
    changed = left = 0
    if rule.recursive:
        inner = safepaths.own_tree(
            descriptor,
            uid=rule.uid,
            gid=rule.gid,
            dir_mode=rule.dir_mode,
            file_mode=rule.file_mode,
            chown=chown,
        )
        changed, left = inner.changed, inner.left
    # Last: until here the root still says "not done".
    changed += safepaths.own_entry(descriptor, rule.uid, rule.gid, rule.dir_mode, chown)
    return safepaths.Owned(changed=changed, left=left)


def _settle(rule: Rule, chown: safepaths.Chown, every_tree: bool = False) -> safepaths.Owned | None:
    """One root: None when it is right (unless `every_tree`) or not there."""
    try:
        descriptor = safepaths.open_dir_nofollow(rule.root)
    except FileNotFoundError:
        return None  # not mounted: never made here
    try:
        # Not a volume: a directory of the read-only image (the line is not in the user's
        # file), or a volume mounted read-only. Nothing there can or may change.
        if os.fstatvfs(descriptor).f_flag & os.ST_RDONLY:
            return None
        if not every_tree and _is_right(descriptor, rule):
            return None
        return settle_open(descriptor, rule, chown)
    finally:
        os.close(descriptor)


def apply(
    plan: Sequence[Rule] = PLAN,
    *,
    legacy: bool = False,
    every_tree: bool = False,
    chown: safepaths.Chown = safepaths.fchown,
) -> Report:
    """Give each root of `plan` its owner and modes; see the module text. Every root is
    judged before the first one is changed. `every_tree`: walk a root that already looks
    right too (after a restore as root: what it wrote below a right root is root's)."""
    safepaths.require_container()
    rules = legacy_plan(plan) if legacy else tuple(plan)
    for rule in rules:
        safepaths.require_fixed_root(rule.root, FIXED_ROOTS)
    changed = skipped = left = 0
    for rule in rules:
        result = _settle(rule, chown, every_tree)
        if result is None:
            skipped += 1
            continue
        changed += result.changed
        left += result.left
    return Report(changed=changed, skipped_roots=skipped, left=left)


def main(argv: Sequence[str]) -> int:
    """`ownership` (the step `entry` runs) or `ownership --legacy` (the way back)."""
    if list(argv) not in ([], ["--legacy"]):
        print("usage: ownership [--legacy]", file=sys.stderr)
        return 2
    try:
        report = apply(legacy=bool(argv))
    except BackupError as error:
        print(f"brievie ownership: refused ({error.code})", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"brievie ownership: stopped ({type(error).__name__})", file=sys.stderr)
        return 1
    print(
        f"brievie ownership: {report.changed} changed, {report.skipped_roots} volumes already"
        f" right, {report.left} left alone"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
