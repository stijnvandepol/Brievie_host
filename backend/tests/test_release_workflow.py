"""The release workflow and its version check (.github/workflows/release.yml).

Publishing itself only a real tag can prove. These tests run the version check against
copies of the release files in tmp_path and read the workflow as text: what triggers it,
which job may write what, and that a run by hand publishes nothing.
"""

import importlib.util
import json
import re
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "release-check.py"
WORKFLOW = (ROOT / ".github" / "workflows" / "release.yml").read_text()
FILES = (
    "backend/pyproject.toml",
    "deploy/release.json",
    "CHANGELOG.md",
    "deploy/brievie/docker-compose.yml",
    "deploy/brievie/docker-compose.parser.yml",
    "backend/apps/updates/gate.py",
)
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
JOBS = ("check", "scan-brievie", "build-proof", "publish", "publish-tags", "release")
PUBLISHERS = ("publish",)
# Review of PR #74 (lifecycle L2): the version tag and the attestations, after the push and
# the scan of the pushed digest.
TAGS = "publish-tags"


@pytest.fixture(autouse=True)
def _database() -> None:
    """Overrides the suite's database fixture: these tests read files only."""


@pytest.fixture(scope="session", autouse=True)
def _test_role_is_subject_to_rls() -> None:
    """Overrides the suite's session check: no database is used here."""


def version() -> str:
    match = re.search(r'^version = "([^"]+)"$', (ROOT / "backend/pyproject.toml").read_text(), re.M)
    assert match
    return match.group(1)


@pytest.fixture
def release(tmp_path: Path) -> Path:
    for name in FILES:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / name, tmp_path / name)
    return tmp_path


def check(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [sys.executable, "-I", str(SCRIPT), "--root", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def job(name: str, text: str = WORKFLOW) -> str:
    match = re.search(rf"^  {name}:\n(.*?)(?=^  [\w-]+:\n|\Z)", text, re.M | re.S)
    assert match, name
    return match.group(0)


def permissions(name: str) -> set[str]:
    block = job(name).split("    permissions:\n", 1)[1]
    lines = re.match(r"((?:      [\w-]+: \w+\n)+)", block)
    assert lines, name
    return {line.strip() for line in lines.group(1).splitlines()}


# --- the version check ------------------------------------------------------------------


def test_the_repository_is_one_version(release: Path) -> None:
    notes = release / "notes.md"
    done = check(release, "--tag", f"v{version()}", "--notes", str(notes))
    assert done.returncode == 0, done.stderr
    assert done.stdout == f"version={version()}\n"
    assert "### " in notes.read_text()
    assert "## [" not in notes.read_text()


def test_a_tag_of_another_version_is_refused(release: Path) -> None:
    done = check(release, "--tag", "v9.9.9")
    assert done.returncode == 1
    assert "v9.9.9" in done.stderr
    assert done.stdout == ""


def test_release_json_must_follow_pyproject(release: Path) -> None:
    path = release / "deploy/release.json"
    path.write_text(path.read_text().replace(f'"version": "{version()}"', '"version": "9.9.9"'))
    done = check(release)
    assert done.returncode == 1
    assert "release.json" in done.stderr


def test_the_changelog_must_have_the_version_on_top(release: Path) -> None:
    path = release / "CHANGELOG.md"
    text = path.read_text().replace(f"## [{version()}]", "## [9.9.9]", 1)
    path.write_text(text)
    assert check(release).returncode == 1


def test_an_undated_changelog_entry_is_refused(release: Path) -> None:
    path = release / "CHANGELOG.md"
    path.write_text(re.sub(rf"(## \[{re.escape(version())}\]) - [\d-]+", r"\1", path.read_text()))
    done = check(release)
    assert done.returncode == 1
    assert "date" in done.stderr


def test_an_unreleased_section_is_skipped(release: Path) -> None:
    path = release / "CHANGELOG.md"
    text = path.read_text()
    first = text.index("## [")
    path.write_text(
        text[:first] + "## [Onuitgebracht]\n\n- regel-van-onuitgebracht\n\n" + text[first:]
    )
    notes = release / "notes.md"
    assert check(release, "--notes", str(notes)).returncode == 0
    assert "regel-van-onuitgebracht" not in notes.read_text()


# --- the workflow -----------------------------------------------------------------------


def test_only_a_version_tag_or_a_run_by_hand_starts_it() -> None:
    trigger = WORKFLOW.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert 'tags: ["v[0-9]+.[0-9]+.[0-9]+"]' in trigger
    assert "workflow_dispatch:" in trigger
    for other in ("pull_request", "branches", "schedule", "workflow_run", "repository_dispatch"):
        assert other not in trigger


def test_no_rights_by_default_and_each_job_names_its_own() -> None:
    assert "\npermissions: {}\n" in WORKFLOW
    for name in JOBS:
        block = job(name)
        assert "    permissions:\n" in block, name
        assert re.search(r"timeout-minutes: \d+", block), name


def test_only_publish_may_write_packages_and_only_release_may_write_contents() -> None:
    for name in JOBS:
        block = job(name)
        assert ("packages: write" in block) == name.startswith("publish"), name
        # Only the job that attests asks for an OIDC token.
        assert ("id-token: write" in block) == (name == TAGS), name
        assert ("attestations: write" in block) == (name == TAGS), name
        assert ("contents: write" in block) == (name == "release"), name


def test_publishing_happens_only_on_a_tag() -> None:
    for name in (*PUBLISHERS, TAGS, "release"):
        assert "if: ${{ github.event_name == 'push' }}" in job(name), name
    # The optional Docker Hub copy is on a push too, and only with the owner's variable.
    assert "if: github.event_name == 'push' && vars.DOCKERHUB_REPOSITORY != ''" in job(
        "publish-dockerhub"
    )
    for name in ("check", "scan-brievie", "build-proof"):
        assert "if:" not in job(name).split("steps:", 1)[0], name
    # Nothing is pushed until the image was built and scanned on both architectures.
    assert "needs: [check, scan-brievie, build-proof]" in job("publish")
    assert "needs: [check, publish]" in job(TAGS)
    assert "needs: [check, publish, publish-tags]" in job("release")


def test_no_checkout_keeps_credentials() -> None:
    checkouts = WORKFLOW.count("uses: actions/checkout@")
    assert checkouts == len(JOBS)
    assert WORKFLOW.count("persist-credentials: false") == checkouts


def test_a_version_is_a_fixed_tag_never_latest() -> None:
    assert ":latest" not in WORKFLOW
    publish = job("publish")
    assert 'imagetools create --tag "$BRIEVIE_IMAGE:$VERSION" "$BRIEVIE_IMAGE@$DIGEST"' in job(TAGS)
    assert "linux/amd64,linux/arm64" in publish
    assert "push-by-digest=true" in publish


def test_what_gets_the_version_is_what_was_scanned() -> None:
    publish = job("publish")
    for platform in ("linux/amd64", "linux/arm64"):
        assert f"TRIVY_PLATFORM: {platform}" in publish, platform
    assert (
        publish.count("image-ref: ${{ env.BRIEVIE_IMAGE }}@${{ steps.build.outputs.digest }}") == 2
    )
    # The publish job tags and attests nothing: that waits until the pushed digest was
    # scanned (review of PR #74, lifecycle L2), then the digest the job scanned gets the version.
    assert "imagetools create" not in publish
    assert "attest-" not in publish
    tags = job(TAGS)
    digest = "${{ needs.publish.outputs.digest }}"
    assert f"subject-name: ${{{{ env.BRIEVIE_IMAGE }}}}\n          subject-digest: {digest}" in tags
    # What :VERSION points at is checked against the digest that gets the attestation.
    assert 'imagetools inspect "$BRIEVIE_IMAGE:$VERSION"' in tags
    assert tags.index('test "$tagged" = "$DIGEST"') < tags.index("attest-build-provenance")


def test_no_expression_reaches_a_shell_directly() -> None:
    # Values from the event go through env:, never into a run: script.
    for block in re.findall(r"run: \|\n((?:\s{10,}.*\n)+)", WORKFLOW):
        assert "${{" not in block


def test_local_builds_have_no_default_attestation_but_releases_keep_theirs() -> None:
    # A local build's provenance holds its build time, which changes the image id of
    # unchanged code under the containerd image store (every start recreated every
    # service). Compose gets no `provenance:` key, which older Compose refuses.
    for name in ("brievie/docker-compose.yml", "docker-compose.dev.yml"):
        assert "provenance:" not in (ROOT / "deploy" / name).read_text()
    assert "BUILDX_NO_DEFAULT_ATTESTATIONS" not in WORKFLOW
    assert "actions/attest-build-provenance@" in job(TAGS)


def _above(text: str) -> str:
    """A version one minor above `text`: a min_upgrade_from no release may have."""
    major, minor, _patch = text.split(".")
    return f"{major}.{int(minor) + 1}.0"


GOOD = {"format": 1, "version": version(), "min_upgrade_from": "0.6.0", "postgres_major": 18}
BAD_RELEASES = [
    {**GOOD, "format": 2},
    {**GOOD, "format": True},
    {**GOOD, "postgres_major": "18"},
    {**GOOD, "postgres_major": 9},
    {**GOOD, "postgres_major": True},
    {**GOOD, "min_upgrade_from": _above(version())},
    {**GOOD, "min_upgrade_from": "0.2"},
    {**GOOD, "extra": 1},
    {k: v for k, v in GOOD.items() if k != "postgres_major"},
]


@pytest.mark.parametrize("data", BAD_RELEASES)
def test_the_check_refuses_what_an_updater_would_refuse(
    release: Path, data: dict[str, object]
) -> None:
    from apps.updates.release import ReleaseError, parse_release

    text = json.dumps({**data, "version": version()} if "version" in data else data)
    with pytest.raises(ReleaseError):
        parse_release(text)
    (release / "deploy/release.json").write_text(text)
    done = check(release)
    assert done.returncode == 1, text
    assert "release.json" in done.stderr


def test_what_the_check_accepts_an_updater_reads(release: Path) -> None:
    from apps.updates.release import parse_release

    text = (release / "deploy/release.json").read_text()
    assert check(release).returncode == 0
    assert str(parse_release(text).version) == version()


# --- only a tested commit -----------------------------------------------------------------

SHA = "a" * 40
OTHER = "b" * 40


def _tested() -> ModuleType:
    path = ROOT / ".github" / "scripts" / "release-tested.py"
    spec = importlib.util.spec_from_file_location("release_tested_under_test", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TESTED = _tested()


def _run(
    status: str = "completed",
    conclusion: str | None = "success",
    *,
    event: str = "push",
    sha: str = SHA,
) -> dict[str, object]:
    return {"head_sha": sha, "event": event, "status": status, "conclusion": conclusion}


@pytest.mark.parametrize(
    ("runs", "expected"),
    [
        ([], "missing"),
        ([_run()], "passed"),
        ([_run(sha=OTHER)], "missing"),
        # Green without having judged the code: a scheduled run, one by hand, and a pull
        # request's (which tests the merge with its base).
        ([_run(event="schedule")], "missing"),
        ([_run(event="workflow_dispatch")], "missing"),
        ([_run(event="pull_request")], "missing"),
        ([_run(event="schedule"), _run(conclusion="failure")], "failed"),
        ([_run(conclusion="failure")], "failed"),
        ([_run(conclusion="cancelled")], "failed"),
        ([_run(conclusion="skipped")], "failed"),
        ([_run("in_progress", None)], "running"),
        ([_run("queued", None), _run(conclusion="failure")], "running"),
        # The same commit pushed to two branches: one complete green run is enough.
        ([_run(conclusion="cancelled"), _run()], "passed"),
    ],
)
def test_only_a_green_push_run_of_the_commit_itself_counts(
    runs: Sequence[dict[str, object]], expected: str
) -> None:
    assert TESTED.verdict(runs, SHA) == expected


@pytest.mark.parametrize(
    ("refs", "expected"),
    [
        ([], False),
        (["refs/remotes/origin/main"], True),
        (["refs/remotes/origin/release/0.10.3"], True),
        (["refs/remotes/origin/feat/x", "refs/remotes/origin/main"], True),
        (["refs/remotes/origin/feat/x"], False),
        (["refs/remotes/origin/feat/main", "refs/remotes/origin/mainline"], False),
        (["refs/heads/main", "refs/tags/release/1"], False),
        (["refs/remotes/origin/release/postgres-patch"], False),
    ],
)
def test_only_main_and_release_branches_are_released_from(refs: list[str], expected: bool) -> None:
    assert TESTED.may_release_from(refs) is expected


def _wait(answers: Sequence[list[dict[str, object]] | OSError], minutes: float) -> int:
    """`wait_for_ci` on a clock that only its own sleeps move; the last answer repeats. How
    often it asked."""
    now = 0.0
    asked = 0

    def ask() -> list[dict[str, object]]:
        nonlocal asked
        answer = answers[min(asked, len(answers) - 1)]
        asked += 1
        if isinstance(answer, OSError):
            raise answer
        return answer

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    TESTED.wait_for_ci(ask, SHA, wait_seconds=minutes * 60, clock=lambda: now, sleep=sleep)
    return asked


def test_a_run_that_still_goes_is_waited_for() -> None:
    going = [_run("in_progress", None)]
    assert _wait([[], OSError("no answer"), going, going, [_run()]], 45) == 5


@pytest.mark.parametrize(
    ("answers", "minutes", "reason"),
    [
        ([[_run("in_progress", None)], [_run(conclusion="failure")]], 45, "did not pass"),
        ([[_run("in_progress", None)]], 45, "is not done"),
        ([[_run("in_progress", None)]], 0, "is not done"),
        ([[]], 45, "no CI run"),
        ([[_run(event="schedule")]], 45, "no CI run"),
        ([OSError("no answer")], 45, "no CI run"),
    ],
)
def test_an_untested_commit_stops_the_release(
    answers: Sequence[list[dict[str, object]] | OSError], minutes: float, reason: str
) -> None:
    with pytest.raises(TESTED.NotTestedError, match=reason):
        _wait(answers, minutes)


def test_the_commit_and_its_branches_come_from_git(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def git(*args: str) -> str:
        identity = ("-c", "user.name=t", "-c", "user.email=t@example.invalid")
        done = subprocess.run(  # noqa: S603
            ["git", "-C", str(tmp_path), *identity, *args],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    git("init", "--quiet")
    git("commit", "--quiet", "--allow-empty", "-m", "released")
    released = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/release/0.10.3", released)
    monkeypatch.setattr(TESTED, "_runs", lambda repo, sha, token: [_run(sha=sha)])
    assert TESTED.check(tmp_path, "o/n", "t", wait_seconds=0) == released

    # One commit further, on no branch of origin.
    git("commit", "--quiet", "--allow-empty", "-m", "stray")
    with pytest.raises(TESTED.NotTestedError, match="not on main"):
        TESTED.check(tmp_path, "o/n", "t", wait_seconds=0)


def test_the_release_asks_before_anything_is_built_and_only_on_a_tag() -> None:
    block = job("check")
    assert "fetch-depth: 0" in block
    step = block.split("      - name: The tagged commit is on main", 1)[1]
    assert "if: ${{ github.event_name == 'push' }}" in step
    assert 'release-tested.py --repo "$REPO" --wait 45' in step
    # The job may take longer than the wait.
    limit = re.search(r"timeout-minutes: (\d+)", block)
    assert limit
    assert int(limit.group(1)) > 45
    # Everything else waits for `check`.
    assert "needs: check\n" in job("scan-brievie")


def test_ci_runs_on_a_push_to_a_release_branch() -> None:
    trigger = CI.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
    assert 'branches: [main, "release/**", "!release/postgres-patch"]' in trigger


# --- the compose file ---------------------------------------------------------------------


def test_the_release_attaches_the_user_file_as_brievie_compose() -> None:
    """The owner's ruling of 2026-12-02: a NAS user downloads the one file of the release
    without a checkout. It is the file of the tag, copied after release-check.py has
    confirmed that its image line names exactly this version."""
    release = job("release")
    copy = 'cp deploy/brievie/docker-compose.yml "$RUNNER_TEMP/brievie-compose.yml"'
    assert copy in release
    assert release.index('release-check.py --tag "$REF_NAME"') < release.index(copy)
    create = release[release.index("gh release create") :]
    assert '"$RUNNER_TEMP/brievie-compose.yml"' in create
    # The file holds every setting itself: no .env.example goes with it.
    assert ".env" not in create


def test_selfhost_names_the_release_asset_of_the_two_container_file() -> None:
    selfhost = (ROOT / "docs" / "SELFHOST.md").read_text()
    install = selfhost.split("\n## 24. ", 1)[1].split("\n## ", 1)[0]
    assert "`brievie-compose.yml`" in install


# --- the brievie image ----------------------------------------------------------------


def test_the_publish_job_has_the_rights_of_publish_and_nothing_wider() -> None:
    assert permissions("publish") == {"contents: read", "packages: write"}
    assert permissions(TAGS) == {
        "contents: read",
        "packages: write",
        "id-token: write",
        "attestations: write",
    }
    assert permissions("scan-brievie") == {"contents: read"}
    assert permissions("build-proof") == {"contents: read"}
    # Only `check` asks whether CI passed on the tagged commit.
    assert permissions("check") == {"contents: read", "actions: read"}
    assert WORKFLOW.count("      actions: ") == 1
    for name in JOBS:
        if name not in ("check", "release"):
            assert permissions(name) <= permissions(TAGS), name
    assert permissions("release") == {"contents: write"}


def test_the_brievie_image_is_built_from_the_backend_digest_of_the_runner() -> None:
    brievie = job("publish")
    assert "file: deploy/Dockerfile.brievie" in brievie
    assert "BACKEND=${{ env.BACKEND_LOCAL }}@${{ steps.backend.outputs.digest }}" in brievie
    assert "VERSION=${{ env.VERSION }}" in brievie
    assert "linux/amd64,linux/arm64" in brievie
    assert "push-by-digest=true" in brievie
    assert "provenance: false" in brievie
    assert "BRIEVIE_IMAGE: ghcr.io/${{ github.repository_owner }}/brievie\n" in WORKFLOW


def test_every_build_of_the_brievie_image_names_its_backend() -> None:
    """Without BACKEND the Dockerfile's default `brievie/backend:ci` would be looked up on
    Docker Hub, a name Brievie does not own."""
    for text in (WORKFLOW, CI):
        for match in re.finditer(r"Dockerfile\.brievie", text):
            # The step that names the file also passes BACKEND (hadolint only lints it).
            step = text[text.rfind("- name:", 0, match.start()) :]
            step = step[: step.find("- name:", 1) if "- name:" in step[1:] else len(step)]
            if "hadolint" in step:
                continue
            assert "BACKEND=" in step, step
    scan = job("scan-brievie")
    assert "setup-buildx-action" not in scan  # the local backend tag must stay visible
    assert scan.count("--build-arg BACKEND=brievie/backend:release-scan ") == 1
    assert scan.count("docker build --file deploy/Dockerfile ") == 1
    assert scan.count("docker build --file deploy/Dockerfile.brievie ") == 1


def test_the_brievie_image_is_scanned_on_both_architectures_before_a_push() -> None:
    scan = job("scan-brievie")
    assert "ubuntu-latest" in scan
    assert "ubuntu-24.04-arm" in scan
    assert "runs-on: ${{ matrix.runner }}" in scan
    assert "image-ref: brievie/brievie:release-scan" in scan
    assert "trivyignores: .trivyignore.yaml" in scan
    assert "docker push" not in scan
    brievie = job("publish")
    for platform in ("linux/amd64", "linux/arm64"):
        assert f"TRIVY_PLATFORM: {platform}" in brievie, platform
    assert brievie.count('exit-code: "1"') == 2
    assert brievie.count("trivyignores: .trivyignore.yaml") == 2
    assert "imagetools create" not in brievie
    tags = job(TAGS)
    assert "subject-name: ${{ env.BRIEVIE_IMAGE }}" in tags
    assert tags.count("push-to-registry: true") == 2


def test_the_ci_image_job_lints_builds_and_scans_the_brievie_image() -> None:
    image = job("image", CI)
    assert "dockerfile: deploy/Dockerfile.brievie" in image
    build = image.index("--file deploy/Dockerfile.brievie --build-arg BACKEND=brievie/backend:scan")
    assert image.index("docker build --file deploy/Dockerfile --tag brievie/backend:scan") < build
    scan = image.index("image-ref: brievie/brievie:scan")
    assert build < scan
    assert image[scan:].split("- name:", 1)[0].count("trivyignores: .trivyignore.yaml") == 1
    assert "setup-buildx-action" not in image


def test_the_compose_file_of_the_repository_is_checked_with_the_release(release: Path) -> None:
    assert check(release, "--tag", f"v{version()}").returncode == 0


def test_a_revision_that_differs_from_the_image_fails_the_check(release: Path) -> None:
    path = release / "backend/apps/updates/gate.py"
    text = path.read_text()
    assert '"one": frozenset({3})' in text
    path.write_text(text.replace('"one": frozenset({3})', '"one": frozenset({7})'))
    done = check(release)
    assert done.returncode == 1
    assert "BRIEVIE_COMPOSE_REVISION" in done.stderr
    assert "'one'" in done.stderr


def test_a_revision_in_the_set_of_its_layout_passes(release: Path) -> None:
    path = release / "backend/apps/updates/gate.py"
    text = path.read_text()
    path.write_text(text.replace('"one": frozenset({3})', '"one": frozenset({3, 4})'))
    assert check(release).returncode == 0


TWO_FILE = "deploy/brievie/docker-compose.yml"
# The same file with the parser container (design 2026-12-15): the image on an anchored line.
PARSER_FILE = "deploy/brievie/docker-compose.parser.yml"


@pytest.mark.parametrize("name", [TWO_FILE, PARSER_FILE])
@pytest.mark.parametrize(("revision", "returncode"), [("3", 0), ("1", 1), ("2", 1)])
def test_the_two_container_files_are_checked_against_their_own_set(
    release: Path, name: str, revision: str, returncode: int
) -> None:
    two = release / name
    text = two.read_text()
    assert 'BRIEVIE_COMPOSE_REVISION: "3"' in text
    two.write_text(text.replace('REVISION: "3"', f'REVISION: "{revision}"'))
    done = check(release)
    assert done.returncode == returncode, done.stderr
    if returncode:
        assert name in done.stderr
        assert "'one'" in done.stderr


@pytest.mark.parametrize("name", [TWO_FILE, PARSER_FILE])
def test_the_two_container_files_must_name_their_revision(release: Path, name: str) -> None:
    two = release / name
    two.write_text(re.sub(r"^.*BRIEVIE_COMPOSE_REVISION.*\n", "", two.read_text(), flags=re.M))
    done = check(release)
    assert done.returncode == 1
    assert name in done.stderr


@pytest.mark.parametrize("name", [TWO_FILE, PARSER_FILE])
def test_both_two_container_files_name_the_release_version(release: Path, name: str) -> None:
    """`./brievie move` refuses a file of another version, and a user's file names the image
    it starts: it follows pyproject.toml (one container S 12.1: no comment after it)."""
    assert f"ghcr.io/stijnvandepol/brievie:{version()}\n" in (ROOT / name).read_text()
    two = release / name
    two.write_text(two.read_text().replace(f"/brievie:{version()}\n", "/brievie:9.9.9\n", 1))
    done = check(release)
    assert done.returncode == 1
    assert name in done.stderr
    assert "9.9.9" in done.stderr


@pytest.mark.parametrize("name", [TWO_FILE, PARSER_FILE])
def test_a_two_container_file_names_the_brievie_image_once(release: Path, name: str) -> None:
    two = release / name
    text = two.read_text()
    line = next(x for x in text.splitlines() if "/brievie:" in x)
    two.write_text(text.replace(line, line + "\n" + line.replace("image:", "# image:"), 1))
    assert check(release).returncode == 0  # a comment is no image line
    other = "    image: ghcr.io/stijnvandepol/brievie-backend:" + version()
    two.write_text(text.replace(line, other))
    done = check(release)
    assert done.returncode == 1
    assert name in done.stderr


@pytest.mark.parametrize("name", [TWO_FILE, PARSER_FILE])
def test_a_missing_two_container_file_fails_the_check(release: Path, name: str) -> None:
    (release / name).unlink()
    done = check(release)
    assert done.returncode == 1
    assert name in done.stderr


def test_the_accepted_revisions_must_stay_a_literal(release: Path) -> None:
    path = release / "backend/apps/updates/gate.py"
    text = path.read_text()
    path.write_text(text.replace('"one": frozenset({3})', '"one": frozenset(range(3, 4))'))
    done = check(release)
    assert done.returncode == 1
    assert "ACCEPTED_REVISIONS" in done.stderr


def _pin(
    tmp_path: Path, digest: str, name: str = "deploy/brievie/docker-compose.yml"
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-I",
            str(ROOT / ".github" / "scripts" / "pin-compose.py"),
            str(ROOT / name),
            str(tmp_path / "pinned.yml"),
            "--brievie",
            digest,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def test_pin_compose_names_the_image_by_digest(tmp_path: Path) -> None:
    digest = "sha256:" + "a" * 64
    done = _pin(tmp_path, digest)
    assert done.returncode == 0, done.stderr
    pinned = (tmp_path / "pinned.yml").read_text()
    assert f"    image: ghcr.io/stijnvandepol/brievie@{digest}\n" in pinned
    assert "/brievie:" not in pinned
    original = (ROOT / "deploy/brievie/docker-compose.yml").read_text().splitlines()
    assert len(pinned.splitlines()) == len(original)
    assert sum(a != b for a, b in zip(pinned.splitlines(), original, strict=True)) == 1


def test_pin_compose_refuses_a_bad_digest(tmp_path: Path) -> None:
    done = _pin(tmp_path, "sha256:short")
    assert done.returncode == 1
    assert not (tmp_path / "pinned.yml").exists()


def test_pin_compose_keeps_the_anchor_the_parser_follows(tmp_path: Path) -> None:
    digest = "sha256:" + "b" * 64
    done = _pin(tmp_path, digest, PARSER_FILE)
    assert done.returncode == 0, done.stderr
    pinned = (tmp_path / "pinned.yml").read_text()
    assert f"    image: &brievie-image ghcr.io/stijnvandepol/brievie@{digest}\n" in pinned
    assert "    image: *brievie-image\n" in pinned
    assert "/brievie:" not in pinned


def test_the_release_attaches_the_file_with_the_parser_container() -> None:
    release = job("release")
    copy = 'cp deploy/brievie/docker-compose.parser.yml "$RUNNER_TEMP/brievie-compose-parser.yml"'
    assert copy in release
    assert release.index('release-check.py --tag "$REF_NAME"') < release.index(copy)
    assert "pin-compose.py deploy/brievie/docker-compose.parser.yml" in release
    create = release[release.index("gh release create") :]
    assert '"$RUNNER_TEMP/brievie-compose-parser.yml"' in create
    assert '"$RUNNER_TEMP/brievie-compose-parser.digest.yml"' in create
