"""The release workflow and its version check (.github/workflows/release.yml).

Publishing itself only a real tag can prove. These tests run the version check against
copies of the release files in tmp_path and read the workflow as text: what triggers it,
which job may write what, and that a run by hand publishes nothing.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / ".github" / "scripts" / "release-check.py"
WORKFLOW = (ROOT / ".github" / "workflows" / "release.yml").read_text()
FILES = (
    "backend/pyproject.toml",
    "deploy/release.json",
    "CHANGELOG.md",
    "deploy/compose/docker-compose.yml",
    "deploy/brievie/docker-compose.yml",
    "deploy/brievie/docker-compose.move.yml",
    "deploy/brievie/quickstart.yml",
    "backend/apps/updates/gate.py",
)
CI = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
JOBS = (
    "check",
    "scan",
    "scan-brievie",
    "publish",
    "publish-proxy",
    "publish-brievie",
    "publish-tags",
    "release",
)
PUBLISHERS = ("publish", "publish-proxy", "publish-brievie")
# Review of PR #74 (lifecycle L2): the version tags and the attestations, after all three.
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
    assert "push: false" in job("scan")
    assert "push: true" not in job("scan")
    for name in ("scan", "scan-brievie"):
        assert "if:" not in job(name).split("steps:", 1)[0], name
    # Nothing is pushed until all three images were built and scanned.
    assert "needs: [check, scan, scan-brievie]" in job("publish")
    assert "needs: [check, scan, scan-brievie]" in job("publish-proxy")
    assert "needs: [check, scan, scan-brievie, publish]" in job("publish-brievie")
    assert "needs: [check, publish, publish-proxy, publish-brievie]" in job(TAGS)
    assert "needs: [check, publish, publish-proxy, publish-brievie, publish-tags]" in job("release")


def test_no_checkout_keeps_credentials() -> None:
    checkouts = WORKFLOW.count("uses: actions/checkout@")
    assert checkouts == len(JOBS)
    assert WORKFLOW.count("persist-credentials: false") == checkouts


def test_a_version_is_a_fixed_tag_never_latest() -> None:
    assert ":latest" not in WORKFLOW
    publish = job("publish")
    assert 'imagetools create --tag "$image:$VERSION" "$image@$digest"' in job(TAGS)
    assert "linux/amd64,linux/arm64" in publish
    assert "push-by-digest=true" in publish


def test_what_gets_the_version_is_what_was_scanned() -> None:
    publish = job("publish")
    for platform in ("linux/amd64", "linux/arm64"):
        assert f"TRIVY_PLATFORM: {platform}" in publish, platform
    assert publish.count("image-ref: ${{ env.IMAGE }}@${{ steps.build.outputs.digest }}") == 2
    # No publish job tags or attests: that waits until all three were pushed and scanned
    # (review of PR #74, lifecycle L2), then each digest the job scanned gets the version.
    for name in PUBLISHERS:
        assert "imagetools create" not in job(name), name
        assert "attest-build-provenance" not in job(name), name
    tags = job(TAGS)
    for image, needed in (
        ("IMAGE", "publish"),
        ("PROXY_IMAGE", "publish-proxy"),
        ("BRIEVIE_IMAGE", "publish-brievie"),
    ):
        digest = f"${{{{ needs.{needed}.outputs.digest }}}}"
        assert f"subject-name: ${{{{ env.{image} }}}}\n          subject-digest: {digest}" in tags
        assert digest in tags.split("run: |", 1)[0], needed
    assert 'tag "$IMAGE" "$BACKEND_DIGEST"' in tags
    assert 'tag "$PROXY_IMAGE" "$PROXY_DIGEST"' in tags
    assert 'tag "$BRIEVIE_IMAGE" "$BRIEVIE_DIGEST"' in tags
    # What :VERSION points at is checked against the digest that gets the attestation.
    assert 'imagetools inspect "$image:$VERSION"' in tags
    assert tags.index('test "$tagged" = "$digest"') < tags.index("attest-build-provenance")


def test_no_expression_reaches_a_shell_directly() -> None:
    # Values from the event go through env:, never into a run: script.
    for block in re.findall(r"run: \|\n((?:\s{10,}.*\n)+)", WORKFLOW):
        assert "${{" not in block


def test_local_builds_have_no_default_attestation_but_releases_keep_theirs() -> None:
    # A local build's provenance holds its build time, which changes the image id of
    # unchanged code under the containerd image store (every start recreated every
    # service). The wrapper turns the default off for its own builds through the
    # environment; compose gets no `provenance:` key, which older Compose refuses.
    wrapper = (ROOT / "brievie").read_text()
    assert re.search(
        r"^BUILDX_NO_DEFAULT_ATTESTATIONS=\$\{BUILDX_NO_DEFAULT_ATTESTATIONS:-1\}\n"
        r"export BUILDX_NO_DEFAULT_ATTESTATIONS$",
        wrapper,
        re.M,
    )
    compose = (ROOT / "deploy" / "docker-compose.yml").read_text()
    assert "provenance:" not in compose
    assert "BUILDX_NO_DEFAULT_ATTESTATIONS" not in WORKFLOW
    assert "actions/attest-build-provenance@" in job(TAGS)


def _above(text: str) -> str:
    """A version one minor above `text`: a min_upgrade_from no release may have."""
    major, minor, _patch = text.split(".")
    return f"{major}.{int(minor) + 1}.0"


GOOD = {"format": 1, "version": version(), "min_upgrade_from": "0.2.0", "postgres_major": 18}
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


# --- the proxy image and the compose file --------------------------------------------


def test_the_proxy_is_built_scanned_tagged_and_attested_like_the_backend() -> None:
    proxy = job("publish-proxy")
    assert "file: deploy/Dockerfile.proxy" in proxy
    assert "linux/amd64,linux/arm64" in proxy
    assert "push-by-digest=true" in proxy
    assert proxy.count("image-ref: ${{ env.PROXY_IMAGE }}@${{ steps.build.outputs.digest }}") == 2
    assert 'tag "$PROXY_IMAGE" "$PROXY_DIGEST"' in job(TAGS)
    assert "subject-name: ${{ env.PROXY_IMAGE }}" in job(TAGS)
    assert "file: deploy/Dockerfile.proxy" in job("scan")


def test_the_release_attaches_the_compose_file_and_its_pinned_copy() -> None:
    release = job("release")
    assert "needs.publish.outputs.digest" in release
    assert "needs.publish-proxy.outputs.digest" in release
    assert "pin-compose.py" in release
    assert '"$RUNNER_TEMP/docker-compose.yml" "$RUNNER_TEMP/docker-compose.pinned.yml"' in release
    assert "outputs:\n      digest: ${{ steps.build.outputs.digest }}" in job("publish")
    assert "outputs:\n      digest: ${{ steps.build.outputs.digest }}" in job("publish-proxy")


def test_the_release_attaches_the_two_container_file_as_brievie_compose() -> None:
    """The owner's ruling of 2026-12-02: a NAS user downloads the one file of the release
    without a checkout. It is the file of the tag, copied after release-check.py has
    confirmed that its image line names exactly this version."""
    release = job("release")
    copy = 'cp deploy/brievie/docker-compose.yml "$RUNNER_TEMP/brievie-compose.yml"'
    assert copy in release
    assert release.index('release-check.py --tag "$REF_NAME"') < release.index(copy)
    create = release[release.index("gh release create") :]
    assert '"$RUNNER_TEMP/docker-compose.pinned.yml" "$RUNNER_TEMP/brievie-compose.yml"' in create
    # The two-container file holds every setting itself: no .env.example goes with it.
    assert ".env" not in create


def test_the_release_attaches_the_quickstart_as_brievie_quickstart() -> None:
    """The compact file without comments (the website's quickstart) goes next to the
    explained one, copied after release-check.py confirmed its version too."""
    release = job("release")
    copy = 'cp deploy/brievie/quickstart.yml "$RUNNER_TEMP/brievie-quickstart.yml"'
    assert copy in release
    assert release.index('release-check.py --tag "$REF_NAME"') < release.index(copy)
    create = release[release.index("gh release create") :]
    assert '"$RUNNER_TEMP/brievie-compose.yml" "$RUNNER_TEMP/brievie-quickstart.yml"' in create


def test_selfhost_names_the_release_asset_of_the_two_container_file() -> None:
    selfhost = (ROOT / "docs" / "SELFHOST.md").read_text()
    install = selfhost.split("\n## 24. ", 1)[1].split("\n## ", 1)[0]
    assert "`brievie-compose.yml`" in install
    assert "`brievie-quickstart.yml`" in install
    assert "deploy/brievie/quickstart.yml" in install


# --- the brievie image (the two-container form) -------------------------------------


def test_the_brievie_job_has_the_rights_of_publish_and_nothing_wider() -> None:
    assert permissions("publish") == {"contents: read", "packages: write"}
    assert permissions("publish-proxy") == permissions("publish")
    assert permissions("publish-brievie") == permissions("publish")
    assert permissions(TAGS) == {
        "contents: read",
        "packages: write",
        "id-token: write",
        "attestations: write",
    }
    assert permissions("scan-brievie") == {"contents: read"}
    for name in JOBS:
        if name != "release":
            assert permissions(name) <= permissions(TAGS), name
    assert permissions("release") == {"contents: write"}


def test_the_brievie_image_is_built_from_the_pushed_backend_digest() -> None:
    brievie = job("publish-brievie")
    assert "file: deploy/Dockerfile.brievie" in brievie
    assert "BACKEND=${{ env.IMAGE }}@${{ needs.publish.outputs.digest }}" in brievie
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
    brievie = job("publish-brievie")
    for platform in ("linux/amd64", "linux/arm64"):
        assert f"TRIVY_PLATFORM: {platform}" in brievie, platform
    pushed = "image-ref: ${{ env.BRIEVIE_IMAGE }}@${{ steps.build.outputs.digest }}"
    assert brievie.count(pushed) == 2
    tags = job(TAGS)
    assert 'tag "$BRIEVIE_IMAGE" "$BRIEVIE_DIGEST"' in tags
    assert "subject-name: ${{ env.BRIEVIE_IMAGE }}" in tags
    assert tags.count("push-to-registry: true") == 3


def test_the_three_images_are_scanned_before_they_are_pushed() -> None:
    scans = {
        "brievie/backend:release-scan": job("scan"),
        "brievie/proxy:release-scan": job("scan"),
        "brievie/brievie:release-scan": job("scan-brievie"),
    }
    for image, block in scans.items():
        assert f"image-ref: {image}" in block, image
    for name in PUBLISHERS:
        block = job(name)
        assert block.count('exit-code: "1"') == 2, name
        assert block.count("trivyignores: .trivyignore.yaml") == 2, name
        assert "imagetools create" not in block, name
        assert "provenance: false" in block, name
    assert job(TAGS).count("actions/attest-build-provenance@") == 3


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


def test_a_compose_file_on_another_version_fails_the_check(release: Path) -> None:
    path = release / "deploy/compose/docker-compose.yml"
    path.write_text(path.read_text().replace(f":-{version()}}}", ":-9.9.9}"))
    done = check(release)
    assert done.returncode == 1
    assert "docker-compose.yml" in done.stderr
    assert "9.9.9" in done.stderr


def test_two_images_on_different_versions_fail_the_check(release: Path) -> None:
    path = release / "deploy/compose/docker-compose.yml"
    text = path.read_text()
    first = text.index(f"brievie-proxy:${{BRIEVIE_VERSION:-{version()}}}")
    path.write_text(text[:first] + text[first:].replace(f":-{version()}}}", ":-9.9.9}", 1))
    done = check(release)
    assert done.returncode == 1
    assert "share one version" in done.stderr


def test_a_revision_that_differs_from_the_image_fails_the_check(release: Path) -> None:
    path = release / "backend/apps/updates/gate.py"
    text = path.read_text()
    assert '"services": frozenset({1})' in text
    path.write_text(text.replace('"services": frozenset({1})', '"services": frozenset({7})'))
    done = check(release)
    assert done.returncode == 1
    assert "BRIEVIE_COMPOSE_REVISION" in done.stderr
    assert "'services'" in done.stderr


def test_a_revision_in_the_set_of_its_layout_passes(release: Path) -> None:
    path = release / "backend/apps/updates/gate.py"
    text = path.read_text()
    path.write_text(text.replace('"services": frozenset({1})', '"services": frozenset({1, 3})'))
    assert check(release).returncode == 0


TWO_FILE = "deploy/brievie/docker-compose.yml"


MOVE_FILE = "deploy/brievie/docker-compose.move.yml"


QUICK_FILE = "deploy/brievie/quickstart.yml"


@pytest.mark.parametrize("name", [TWO_FILE, MOVE_FILE, QUICK_FILE])
@pytest.mark.parametrize(("revision", "returncode"), [("2", 0), ("1", 1), ("3", 1)])
def test_the_two_container_files_are_checked_against_their_own_set(
    release: Path, name: str, revision: str, returncode: int
) -> None:
    two = release / name
    text = two.read_text()
    assert 'BRIEVIE_COMPOSE_REVISION: "2"' in text
    two.write_text(text.replace('REVISION: "2"', f'REVISION: "{revision}"'))
    done = check(release)
    assert done.returncode == returncode, done.stderr
    if returncode:
        assert name in done.stderr
        assert "'two'" in done.stderr


@pytest.mark.parametrize("name", [TWO_FILE, MOVE_FILE, QUICK_FILE])
def test_the_two_container_files_must_name_their_revision(release: Path, name: str) -> None:
    two = release / name
    two.write_text(re.sub(r"^.*BRIEVIE_COMPOSE_REVISION.*\n", "", two.read_text(), flags=re.M))
    done = check(release)
    assert done.returncode == 1
    assert name in done.stderr


@pytest.mark.parametrize("name", [TWO_FILE, MOVE_FILE, QUICK_FILE])
def test_both_two_container_files_name_the_release_version(release: Path, name: str) -> None:
    """`./brievie move` refuses a moving variant on another version, and a user's file names
    the image it starts: both follow pyproject.toml."""
    # The explained files carry a comment after the version, the quickstart none.
    line = re.compile(rf"/brievie:{re.escape(version())}(?=[ \n])")
    assert line.search((ROOT / name).read_text())
    two = release / name
    two.write_text(line.sub("/brievie:9.9.9", two.read_text(), count=1))
    done = check(release)
    assert done.returncode == 1
    assert name in done.stderr
    assert "9.9.9" in done.stderr


@pytest.mark.parametrize("name", [TWO_FILE, MOVE_FILE, QUICK_FILE])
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


@pytest.mark.parametrize("name", [TWO_FILE, MOVE_FILE, QUICK_FILE])
def test_a_missing_two_container_file_fails_the_check(release: Path, name: str) -> None:
    (release / name).unlink()
    done = check(release)
    assert done.returncode == 1
    assert name in done.stderr


def test_the_accepted_revisions_must_stay_a_literal(release: Path) -> None:
    path = release / "backend/apps/updates/gate.py"
    text = path.read_text()
    path.write_text(text.replace('"two": frozenset({2})', '"two": frozenset(range(2, 3))'))
    done = check(release)
    assert done.returncode == 1
    assert "ACCEPTED_REVISIONS" in done.stderr


def test_pin_compose_names_both_images_by_digest(tmp_path: Path) -> None:
    script = ROOT / ".github" / "scripts" / "pin-compose.py"
    out = tmp_path / "pinned.yml"
    backend, proxy = "sha256:" + "a" * 64, "sha256:" + "b" * 64
    done = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-I",
            str(script),
            str(ROOT / "deploy/compose/docker-compose.yml"),
            str(out),
            "--backend",
            backend,
            "--proxy",
            proxy,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert done.returncode == 0, done.stderr
    pinned = out.read_text()
    assert f"brievie-backend@{backend}" in pinned
    assert f"brievie-proxy@{proxy}" in pinned
    assert "brievie-backend:" not in pinned
    assert "brievie-proxy:" not in pinned
    assert "image: postgres:18" in pinned


def test_pin_compose_refuses_a_bad_digest(tmp_path: Path) -> None:
    script = ROOT / ".github" / "scripts" / "pin-compose.py"
    done = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-I",
            str(script),
            str(ROOT / "deploy/compose/docker-compose.yml"),
            str(tmp_path / "out.yml"),
            "--backend",
            "sha256:short",
            "--proxy",
            "sha256:" + "b" * 64,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert done.returncode == 1
    assert not (tmp_path / "out.yml").exists()
