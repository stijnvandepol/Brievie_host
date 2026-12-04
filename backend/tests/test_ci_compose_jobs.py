"""The CI jobs of the compose-only install, read as text (they run only on a runner)."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
SCRIPT = (ROOT / ".github" / "scripts" / "compose-secrets-check.sh").read_text()
JOBS = (
    "compose-stack",
    "compose-oldest",
    "compose-update",
    "compose-restore",
    "adopt",
    "one-stack",
    "one-oldest",
    "two-scan",
    "one-restore",
    "two-update",
    "two-adopt",
    "two-switch",
    "one-update",
    "one-scan",
    "one-switch",
    "one-orphan",
    "one-adopt",
    "one-restart",
    "one-shutdown",
)
TWO_JOBS = ("two-scan", "two-update")
ONE_JOBS = ("one-stack", "one-oldest", "one-update", "one-scan", "one-restart", "one-shutdown")


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def job(name: str) -> str:
    match = re.search(rf"^  {re.escape(name)}:\n(.*?)(?=^  [\w-]+:\n|^  # |\Z)", CI, re.M | re.S)
    assert match, name
    return match.group(0)


def test_the_jobs_exist_and_the_old_ones_are_still_there() -> None:
    for name in (*JOBS, "stack", "update", "restore", "image", "backend"):
        assert re.search(rf"^  {re.escape(name)}:\n", CI, re.M), name


@pytest.mark.parametrize("name", JOBS)
def test_a_compose_job_runs_only_on_code_and_on_a_github_runner(name: str) -> None:
    block = job(name)
    header = block.split("steps:", 1)[0]
    assert "!= 'schedule'" in header
    assert "timeout-minutes:" in header
    assert "permissions:" not in header  # the workflow's contents: read
    first_step = block.split("steps:", 1)[1]
    assert first_step.index('test "$RUNNER_ENVIRONMENT" = github-hosted') < first_step.index(
        "docker"
    )


@pytest.mark.parametrize("name", JOBS)
def test_a_compose_job_always_removes_its_volumes_at_the_end(name: str) -> None:
    block = job(name)
    stop = block.rsplit("- name: Stop", 1)[1]
    assert "if: always()" in stop
    assert "down --volumes" in stop


@pytest.mark.parametrize(
    "name", ["compose-stack", "compose-oldest", "compose-update", "compose-restore"]
)
def test_the_compose_jobs_start_from_the_compose_file_without_deploy_env(name: str) -> None:
    block = job(name)
    assert "-f deploy/compose/docker-compose.yml -f deploy/compose/ci.override.yml" in block
    assert "init-env.sh" not in block
    assert "./brievie" not in block


@pytest.mark.parametrize("name", TWO_JOBS)
def test_the_two_container_jobs_start_from_the_two_container_file(name: str) -> None:
    block = job(name)
    assert "-f deploy/brievie/docker-compose.yml -f deploy/brievie/ci.override.yml" in block
    assert "deploy/compose/" not in block
    assert "./brievie" not in block
    assert "init-env.sh" not in block
    # PostgreSQL restarts until brievie wrote its password: the job waits for brievie's own
    # health check, never `up --wait`.
    assert ".github/scripts/two-check.sh healthy" in block
    assert "--wait" not in block


@pytest.mark.parametrize("name", ONE_JOBS)
def test_the_one_container_jobs_start_from_the_users_file(name: str) -> None:
    """Task 9: the user's file of S 12.1 under ci.override.yml (the image of this commit, the
    names served); one service, the job waits for brievie's own health check."""
    block = job(name)
    assert "-f deploy/brievie/docker-compose.yml -f deploy/brievie/ci.override.yml" in block
    assert "ci.one.yml" not in block
    assert "deploy/compose/" not in block
    assert ".github/scripts/one-check.sh healthy" in block
    assert "--wait" not in block
    assert "two-check.sh" not in block


def test_one_stack_runs_the_files_own_port_end_to_end() -> None:
    """S 12.1 (review I3): a new install told 8443, asked at https://localhost:8443: the
    sign-in and the sheet with that origin, an origin without the port refused, the QR code,
    the routes. Constraint 8 (review M1): no peer failure for root in the log."""
    block = job("one-stack")
    step = block[block.index("- name: The file's own port 8443") :]
    assert 'BRIEVIE_HTTPS_PORT: "8443"' in step
    assert 'WEB_PORT: "8443"' in step
    assert "down --volumes" in step.split("recovery-sheet-check.sh", 1)[0]
    assert "https://localhost:8443/api/v1/health" in step
    assert "recovery-sheet-check.sh 200" in step
    assert 'test "$(pair https://localhost)" = 403' in step
    assert 'index("https://localhost:8443")' in step
    assert "routes-check.sh listeners" in step
    assert 'routes-check.sh session "$jar"' in step
    assert 'Peer authentication failed for user "root"' in block


def test_the_oldest_compose_runs_the_one_container_file_and_its_stop() -> None:
    block = job("one-oldest")
    assert "OLDEST_COMPOSE: v2.20.2" in block
    assert re.search(r"OLDEST_COMPOSE_SHA256: [0-9a-f]{64}", block)
    assert "sha256sum --check" in block
    assert "{{.Config.StopTimeout}}" in block
    assert 'ps -q brievie)")" = 100' in block
    # Unplanted here: the user reads the installation code from the log, once.
    assert 'grep -c Installatiecode)" = 1' in block
    # The user's file alone, as pasted, before the CI override is put over it.
    assert "docker compose -f deploy/brievie/docker-compose.yml config --quiet" in block


def test_the_adopt_job_imports_from_a_file_never_from_the_environment() -> None:
    block = job("adopt")
    assert '-v "$PWD/deploy/.env:/import/env:ro"' in block
    assert "python -m apps.installer.init_secrets --import /import/env" in block
    assert "--env-file deploy/.env" in block
    assert "BRIEVIE_MASTER_KEY=" not in block.replace("grep '^BRIEVIE_MASTER_KEY='", "")


def test_the_adopt_job_asserts_the_back_up_of_the_adoption() -> None:
    block = job("adopt")
    assert "label = 'pre-adopt-$version'\")\" = succeeded" in block
    assert "select version from updates_installedversion" in block


def test_the_two_adopt_job_moves_with_the_wrappers_own_file_and_imports_from_a_file() -> None:
    """Plan T10: a ./brievie install moves by the file `./brievie move` wrote; the keys come
    in only by `import-keys` from deploy/.env as a file, never from the environment."""
    block = job("two-adopt")
    # The wrapper's own steps: a back-up of today, then move, then stop.
    assert "./brievie backup --init" in block
    assert block.index("./brievie backup\n") < block.index("./brievie move |")
    assert block.index("./brievie move |") < block.index("./brievie stop")
    # Without a back-up move refuses and writes nothing; with one it changes nothing else.
    assert "geen geslaagde back-up" in block
    assert "test ! -e deploy/.move" in block
    assert "sha256sum deploy/.env" in block
    # The new form starts from that file (the CI override only names the image built here).
    assert "-f deploy/.move/docker-compose.yml -f deploy/brievie/ci.override.yml" in block
    assert "config -q" in block
    # Without the keys it refuses next to the data, stays idle and makes no key.
    assert ".github/scripts/two-check.sh idle" in block
    assert "refused:data_without_keys" in block
    assert "ls -A /v" in block
    # The keys: from the file, by the line move printed; never from the environment.
    assert '-v "$PWD/deploy/.env:/import/env:ro" brievie import-keys /import/env' in block
    assert block.index("import-keys") > block.index("refused:data_without_keys")
    assert "--env-file" not in block
    assert "init_secrets --import" not in block
    for name in ("BRIEVIE_MASTER_KEY", "POSTGRES_PASSWORD", "SECRET_KEY"):
        assert f"-e {name}" not in block, name
        assert f"{name}: " not in block, name
    assert "BRIEVIE_MASTER_KEY=" not in block.replace("s/^BRIEVIE_MASTER_KEY=//p", "")
    # The adoption's back-up, the same server, the imported key, the owners, no leak.
    assert "--remove-orphans" in block
    assert "label = 'pre-adopt-$version'\")\" = succeeded" in block
    assert "select version from updates_installedversion" in block
    assert ".github/scripts/restore-check.sh" in block
    assert "cat /v/master_key | sha256sum" in block
    assert "! -user 10002" in block
    assert ".github/scripts/compose-secrets-check.sh two" in block


def test_the_two_adopt_job_moves_an_install_that_ran_brievie_update() -> None:
    """Review of PR #74 (lifecycle M1): SELFHOST has every wrapper user run `./brievie
    update` before `move`; that leaves an update history and no recorded version. The move
    must still be an adoption: `pre-adopt-X.Y.Z` and the old key copies' warning gone."""
    block = job("two-adopt")
    assert "update-releases.py" in block
    assert 'BRIEVIE_UPDATE_CONFIRM=BIJWERKEN ./brievie update "$GOOD"' in block
    assert block.index('./brievie update "$GOOD"') < block.index("./brievie move |")
    assert "from_version || '>' || to_version from updates_serverupdate" in block
    assert "_legacy_codes(None, None)" in block
    assert '= "checks: []"' in block


def test_the_switch_job_takes_the_old_forms_way_back_after_a_failed_first_move() -> None:
    """Review of PR #74 (lifecycle M2): a move from the nine-service form whose migration
    fails halfway prints the old file's way back (no two-container image of the old
    version exists), and the job types exactly those lines."""
    from apps.installer.prepare import old_form_way_back

    block = job("two-switch")
    failed = block[block.index("A first move that fails halfway") :]
    assert "steps.releases.outputs.broken" in failed
    assert "failed:migrate" in failed
    now, then = old_form_way_back("pre-update-$BROKEN")
    for line in (*now, *then):
        assert f'"  {line}"' in failed, line
    back = failed[failed.index("Take that way back") :]
    assert "$MOVE stop brievie" in back
    assert "$MOVE run --rm brievie ownership --legacy" in back
    assert (
        "BRIEVIE_BACKUP_DIR=update-backup $OLD --profile admin run --rm admin python manage.py"
        ' restore_install "pre-update-$BROKEN" --replace'
    ) in back
    assert "$OLD up -d --remove-orphans" in back
    assert ".github/scripts/restore-check.sh" in back


def test_no_job_writes_a_literal_secret() -> None:
    for name in JOBS:
        # An action pinned by commit and the checksum of the Compose binary are public.
        block = "\n".join(
            line
            for line in job(name).splitlines()
            if "uses:" not in line and "OLDEST_COMPOSE_SHA256" not in line
        )
        assert not re.search(r"[0-9a-f]{40,}", block), name
        assert not re.search(r"(PASSWORD|SECRET_KEY|MASTER_KEY)=[A-Za-z0-9+/]{12,}", block), name


def test_the_one_restore_job_restores_both_forms_of_0_6_0_with_the_printed_lines() -> None:
    """Plan Task 7: a 0.6.0 two-container back-up (the published image and its file) and a
    nine-service one (built from the tag) restore onto the one-container form."""
    from apps.installer.restore_install import RELEASE_COMMAND, restore_commands

    block = job("one-restore")
    assert "made-by: [nine-service, two-0.6.0]" in block
    # Constraint 8 (review M1): the `manage backup_status` one-off's output is read.
    assert 'manage backup_status > "$RUNNER_TEMP/backup-status.log" 2>&1' in block
    assert 'Peer authentication failed for user "root"' in block
    assert 'git worktree add -q "$source" v0.6.0' in block
    assert "/deploy/compose/docker-compose.yml" in block
    assert "--profile admin run --rm admin python manage.py backup" in block
    assert "docker pull ghcr.io/stijnvandepol/brievie:0.6.0" in block
    assert "git show v0.6.0:deploy/brievie/docker-compose.yml" in block
    assert "run-as keeper python manage.py backup_init --allow-same-disk" in block
    # The one-container form, from its own file; the sheet's key is imported first, and no
    # PostgreSQL is started by hand: the restore runs its own server (initdb on a new volume).
    assert "COMPOSE_FILE=deploy/brievie/docker-compose.yml:deploy/brievie/ci.override.yml" in block
    assert "brievie import-keys /import/env" in block
    assert block.index("import-keys") < block.index("restore_install")
    assert "up -d postgres" not in block
    assert "a new database cluster is made" in block
    assert "database-initialised" in block
    # The lines SELFHOST prints, as typed (COMPOSE_FILE names the files).
    for line in restore_commands("", "", layout="one"):
        assert line in block, line
    assert RELEASE_COMMAND in block
    # Same pages, devices and authority after every restore; owners inside every tree.
    assert block.count(".github/scripts/restore-check.sh") >= 4
    assert "! -user 10002" in block
    assert "! -user 10005" in block
    assert "wrong pgdata" in block
    # The keeper backs up again by itself; a restore over a running brievie is refused.
    assert "run-as keeper python manage.py backup" in block
    assert "brievie-manage backup_status" in block
    # The `manage` one-off with its own server, Brievie stopped (SELFHOST's way for it).
    stopped = block[block.index("Restore over the data with the three lines") :]
    manage = stopped.index("docker compose run --rm brievie manage backup_status")
    assert stopped.index("docker compose stop brievie") < manage < stopped.index("up -d")
    assert "draait nog" in block
    assert ".github/scripts/one-check.sh healthy" in block
    assert "two-check.sh" not in block


def test_the_two_update_job_takes_the_printed_way_back_from_the_update_backup_volume() -> None:
    # The failing migration's way back, as brievie prints it, with the old number back: the
    # restore finds the emergency back-up in /update-backup by itself (no folder in this job).
    block = job("two-update")
    way_back = block[block.index("Take the printed way back") :]
    assert "$COMPOSE stop brievie" in way_back
    assert '$COMPOSE run --rm brievie restore_install "pre-update-$BAD" --replace' in way_back
    assert "BRIEVIE_CI_TAG: ${{ steps.releases.outputs.slow }}" in way_back
    assert ".github/scripts/restore-check.sh" in way_back
    assert "pg_db_role_setting" in way_back  # the freeze is gone with the old database


def test_the_compose_update_job_proves_the_refusals_and_the_freeze() -> None:
    block = job("compose-update")
    # A refusal: init exits 1, nothing is changed, and the old number brings the server back.
    assert block.count('test "$rc" != 0') >= 4
    assert "niet in één keer" in block
    assert "oudere versie" in block
    # The freeze: another session's write fails with the server's own sentence.
    assert "read-only transaction" in block
    assert "pg_db_role_setting" in block


def test_the_oldest_compose_is_installed_by_its_checksum() -> None:
    block = job("compose-oldest")
    assert "OLDEST_COMPOSE: v2.20.2" in block
    assert re.search(r"OLDEST_COMPOSE_SHA256: [0-9a-f]{64}", block)
    assert "sha256sum --check" in block


# --- the secrets check ---


def test_the_secrets_check_has_its_own_selftest_and_never_prints_a_value() -> None:
    assert "selftest" in SCRIPT
    assert 'echo "::add-mask::$value"' in SCRIPT
    assert re.search(r"selftest\) selftest", SCRIPT)
    # Values go into a file of this run and are removed; no `echo "$value"` anywhere.
    assert 'echo "$value"' not in SCRIPT
    assert "trap 'rm -rf" in SCRIPT


def test_the_secrets_check_looks_where_a_secret_could_leak() -> None:
    for place in ("config.txt", "inspect.txt", "processes.txt", "logs-$service.txt"):
        assert place in SCRIPT
    for command in ("$COMPOSE config", "docker inspect", "docker top", "$COMPOSE logs"):
        assert command in SCRIPT
    assert "'{{.Internal}}'" in SCRIPT


def test_the_two_container_update_job_proves_refusals_an_interruption_and_the_freeze() -> None:
    """Plan T7: compose-update's steps on the two-container file, asserted on the state
    file, the health check and the log instead of `init`'s exit code."""
    block = job("two-update")
    assert "update-releases.py --layout two" in block
    assert "deploy/Dockerfile.brievie" in block
    for state in (
        "refused:jump_too_large",
        "refused:downgrade",
        "refused:no_space",
        "failed:migrate",
    ):
        assert state in block, state
    # The container stays up and idle on a refusal: no restart loop, unhealthy, a quick stop.
    assert ".github/scripts/two-check.sh idle" in block
    # The update's back-up, in the volume update-backup when no folder is mounted.
    assert "label = 'pre-update-$GOOD'" in block
    assert "/update-backup/brievie-backup.json" in block
    # No space for the back-up: refused before the freeze (a small disk for the documents).
    assert "fallocate" in block
    assert "mkfs.ext4" in block
    # An update interrupted while it migrates resumes on its first back-up, never a second.
    assert "docker kill" in block
    assert "opnieuw gemaakt" in block
    assert "afgemaakt" in block
    # The freeze, and the way back printed.
    assert "read-only transaction" in block
    assert "halverwege mislukt" in block
    assert block.count(".github/scripts/restore-check.sh") >= 3
    stop = block.rsplit("- name: Stop", 1)[1]
    assert "sudo umount" in stop


def _base(block: str) -> tuple[int, ...]:
    found = re.search(r"update-releases\.py --layout two --base (\d+\.\d+\.\d+) ", block)
    assert found, "the job sets the installed version explicitly"
    return tuple(int(part) for part in found.group(1).split("."))


def test_the_update_and_switch_jobs_sit_on_either_side_of_the_border() -> None:
    """Re-review of PR #74, N3: which way back is printed depends on the data's version
    against FIRST_TWO_CONTAINER_VERSION, so each job sets it, whatever the repository's
    version is: two-switch below (a first move: the old file's way back), two-update at or
    above (two containers already: the two-container lines, typed as printed)."""
    from apps.updates import gate

    first = tuple(int(part) for part in gate.FIRST_TWO_CONTAINER_VERSION.split("."))
    switch, update = job("two-switch"), job("two-update")
    # The releases count up from the base by at most four: all stay on their side.
    assert (*_base(switch)[:2], _base(switch)[2] + 4) < first
    assert _base(update) >= first
    for line in (
        '"  docker compose stop brievie"',
        '"  docker compose run --rm brievie restore_install pre-update-$BAD --replace"',
        '"  docker compose up -d"',
        "'ownership --legacy'",
    ):
        assert line in update, line


def test_the_owners_proof_runs_with_a_postgresql_since_the_check_needs_one() -> None:
    """Plan T7: the check (as `init`) runs before the ownership pass and waits for
    PostgreSQL; the owners proof therefore starts one beside the image."""
    check = (ROOT / ".github" / "scripts" / "two-check.sh").read_text()
    owners = check.split("\nowners_start() {", 1)[1].split("\n}", 1)[0]
    assert "--network two-owners" in owners
    assert "two-owners-pg" in check
    assert "--network-alias postgres" in check
    stop = job("two-proof").rsplit("- name: Stop", 1)[1]
    assert "two-owners-pg" in stop
    assert "docker network rm two-owners" in stop


def test_the_switch_job_moves_a_nine_service_install_in_three_scenarios() -> None:
    """Plan T9 (spec S 7.1, 7.5): the nine-service form of this commit, then the moving
    variant: refused by the gate and back, stopped after the re-own and back, and through."""
    block = job("two-switch")
    old = "-f deploy/compose/docker-compose.yml -f deploy/compose/ci.override.yml"
    move = "-f deploy/brievie/docker-compose.move.yml -f deploy/brievie/ci.override.yml"
    plain = "-f deploy/brievie/docker-compose.yml -f deploy/brievie/ci.override.yml"
    for files in (old, move, plain):
        assert files in block
    assert "update-releases.py --layout two" in block
    assert "Dockerfile.proxy" in block
    assert "Dockerfile.brievie" in block
    # Never `-v` while moving: only the last step removes volumes.
    moving = block.rsplit("- name: Stop", 1)[0]
    assert "--volumes" not in moving
    assert not re.search(r"\bdown -v\b", moving)
    assert "--remove-orphans" in moving
    # The three scenarios and the way back of each.
    assert "refused:jump_too_large" in block
    assert "brievie.migrating" in block
    assert "docker kill" in block
    assert "run --rm brievie ownership --legacy" in block
    assert block.count(".github/scripts/restore-check.sh") >= 4
    # What must hold: no key made, the back-up first, the copies gone, the admin told.
    assert "vault_digest" in block
    assert "pre-update-$GOOD" in block
    assert "kind = 'check'" in block
    assert "key_copies" in block
    assert "old_key_copies" in block
    # The Stop step removes the volumes of both forms, the old role volumes included.
    stop = block.rsplit("- name: Stop", 1)[1]
    assert "$MOVE down --volumes" in stop
    assert "$OLD down --volumes" in stop


def _services(text: str) -> dict[str, str]:
    """The services of a compose file, each with its block (two-space keys under services:)."""
    body = text.split("\nservices:\n", 1)[1]
    body = re.split(r"\n(?=\S)", body, maxsplit=1)[0]
    parts = re.split(r"^  ([\w-]+):\n", body, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2], strict=True))


def test_the_ci_override_names_a_local_image_for_every_service_of_brievie() -> None:
    """On the release commit the version's images are not on ghcr yet: a service the CI
    override forgets pulls `brievie-backend:<version>` and fails (or, on any other commit,
    silently runs the released image instead of this commit's). The scan service `intake`
    was missing until 0.6.0."""
    compose = (ROOT / "deploy" / "compose" / "docker-compose.yml").read_text()
    override = _services((ROOT / "deploy" / "compose" / "ci.override.yml").read_text())
    ours = {
        name
        for name, block in _services(compose).items()
        if "<<: *backend" in block or "ghcr.io/" in block
    }
    assert "intake" in ours
    assert ours == set(override)
    for name in ours:
        assert re.search(r"image: brievie/(backend|proxy):\$\{BRIEVIE_CI_TAG:-ci\}", override[name])


# --- one container S 13.1 (plan Task 9) ---


def test_the_switch_job_moves_both_0_6_0_forms_and_takes_the_printed_way_back() -> None:
    block = job("one-switch")
    assert "from: [two-0.6.0, nine-service]" in block
    assert "docker pull ghcr.io/stijnvandepol/brievie:0.6.0" in block
    # Both legs start from the published 0.6.0 images, never a rebuild of the tag (review I1).
    assert "docker pull ghcr.io/stijnvandepol/brievie-backend:0.6.0" in block
    assert "docker pull ghcr.io/stijnvandepol/brievie-proxy:0.6.0" in block
    assert "Dockerfile.proxy" not in block
    setup = block.split("- name: The 0.6.0 form", 1)[1].split("- name:", 1)[0]
    assert "ci.override.yml" not in setup
    assert "as-version.py 0.7.0" in block
    assert "refused:jump_too_large" in block
    assert "failed:migrate" in block
    moving = block.rsplit("- name: Stop", 1)[0]
    assert "--volumes" not in moving
    back = block[block.index("Take that way back") :]
    assert back.index("database --release") < back.index("$OLD up -d postgres")
    assert back.index("$OLD up -d postgres") < back.index("restore_install pre-update-0.7.0")
    assert "ownership --legacy" in back
    assert "BRIEVIE_BACKUP_DIR=update-backup $OLD --profile admin run --rm admin" in back
    for needle in (
        "no-database-process",
        "brievie: one container",
        "secrets-(postgres|api|keeper|init|intake)",
        '"999:999 700"',
        'Peer authentication failed for user "root"',
        ".github/scripts/restore-check.sh",
        "Was je vorige bestand het bestand met negen diensten",
    ):
        assert needle in block, needle


def test_the_orphan_job_refuses_beside_the_old_postgres_which_then_stops_on_the_claim() -> None:
    block = job("one-orphan")
    assert "refused:old_database_running" in block
    assert "no-database-process" in block
    assert block.index("refused:old_database_running") < block.index("$OLD stop postgres")
    assert 'docker start "$OLDPG"' in block
    assert "FATAL" in block
    assert "/etc/brievie/postgres/claimed" in block


def test_the_adopt_job_refuses_without_keys_and_without_the_version() -> None:
    block = job("one-adopt")
    assert block.index("refused:data_without_keys") < block.index("import-keys /import/env")
    assert block.index("import-keys /import/env") < block.index("refused:adopt_needed")
    assert 'BRIEVIE_ADOPT_VERSION: "0.7.0"' in block
    assert "pre-adopt-0.7.0" in block
    assert "--branch v0.6.0" in block


def test_the_restart_and_shutdown_jobs_cover_their_rows() -> None:
    restart = job("one-restart")
    for needle in ("docker kill", "kill -9", "one-check.sh pollers", "RestartCount", "ci_killed"):
        assert needle in restart, needle
    shutdown = job("one-shutdown")
    for needle in (
        "received fast shutdown request",
        "pre-update-0.7.0",
        "docker.initdb-",
        "Het herstel is onderbroken",
        "{{.State.ExitCode}}",
        # Review I4: the job is seen `doing` at the stop and `succeeded` after; the thaw is
        # read offline between the stop and the next start.
        'test "$status" = doing',
        'test "$status" = succeeded',
        "one-check.sh offline-sql brievie/brievie:ci brievie_pgdata",
        'test "$frozen" = 0',
        'test "$took" -lt 20',
    ):
        assert needle in shutdown, needle


def test_dast_runs_on_the_one_container_stack() -> None:
    block = CI.split("\n  dast:\n", 1)[1].split("\n  # ", 1)[0]
    assert "-f deploy/brievie/docker-compose.yml -f deploy/brievie/ci.override.yml" in block
    assert "init-env.sh" not in block
    assert "deploy/docker-compose.yml" not in block.replace("deploy/brievie/docker-compose.yml", "")


def test_the_moving_jobs_compare_contents_and_loosen_only_the_vault() -> None:
    """Review M2: every file's sha256 is compared in every leg; from the nine-service form only
    the vault's owner and mode (the key step, DECISIONS) and update-backup's root may change."""
    lib = (ROOT / ".github" / "scripts" / "one-move-lib.sh").read_text()
    body = lib[lib.index("volumes_list() {") :].split("\n}\n", 1)[0]
    assert "xargs -0 -r sha256sum" in body
    assert "brievie_secrets) loose=vault" in body
    assert "brievie_update-backup) loose=root" in body
    assert "%P %s" not in body
    decisions = (ROOT / "docs" / "DECISIONS.md").read_text()
    assert "The key step re-owns a nine-service vault before the gate" in decisions


def test_one_gate_digests_every_volume_and_proves_it_sees_a_change() -> None:
    """Review C1: no unquoted glob, no pipe hiding `find`'s failure, a digest that hashed no
    file outside PGDATA fails, and a self-test sees an added document and a changed mode."""
    gate = (ROOT / ".github" / "scripts" / "one-gate.py").read_text()
    assert "-path ./pgdata/18/docker/* " not in gate
    assert "-path './pgdata/18/docker/*'" in gate
    assert "| sort\n" not in gate.split("def files_digest", 1)[1].split("\ndef ", 1)[0]
    assert "the digest hashed no file outside PGDATA" in gate
    assert "digest_self_test(image)" in gate
