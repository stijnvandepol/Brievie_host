# Security

Brievie keeps people's letters: tax, health, debts. A security problem here can hurt
someone, so reports are welcome and taken seriously.

## Reporting a vulnerability

Please do not open a public issue for a security problem.

- Mail **info@brievie.com**, or
- use GitHub's private report form: *Security* → *Report a vulnerability* on this
  repository (if the form is available).

Tell us what you found, how to reproduce it and which version or commit you looked at.
Never send real letters, passwords, tokens or a real `BRIEVIE_MASTER_KEY`; made-up data is
enough.

Brievie is a small project. You get an answer as soon as possible, and you are told when
a fix is released. There is no bug bounty.

## Supported versions

| Version | Security fixes |
| --- | --- |
| The latest release | Yes |
| Any older release | No: update |

Brievie is at 0.x. There are no fixes for older versions and no long-term support branch: a
fix arrives as a new release with a new version number, for example 0.10.2. Update by changing
the version in the `image:` line of your compose file
([docs/SELFHOST.md](docs/SELFHOST.md), section 21). An installation older than the release's
`min_upgrade_from` (`deploy/release.json`) first updates to that version.

Releases are git tags `vX.Y.Z`, listed in `CHANGELOG.md`; a release that fixes a
vulnerability says so under **Beveiliging**. Brievie does not look for new versions itself: watch
the repository's releases on GitHub (**Watch > Custom > Releases**).

## How you hear of a fix

Brievie does not update itself, does not check for new versions and sends you no message about
one. Follow the releases yourself:

- on GitHub: **Watch**, then **Custom**, then **Releases** on this repository, or
- with a feed reader: <https://github.com/stijnvandepol/Brievie_host/releases.atom>.

## Verifying an image

Not needed to run Brievie. The release workflow attests each published image: its build
provenance and its SBOM. With the [GitHub CLI](https://cli.github.com/), signed in
(`gh auth login`), and the version you use in place of `X.Y.Z`:

```sh
gh attestation verify oci://ghcr.io/stijnvandepol/brievie:X.Y.Z --owner stijnvandepol
gh attestation verify oci://ghcr.io/stijnvandepol/brievie:X.Y.Z --owner stijnvandepol \
  --predicate-type https://spdx.dev/Document/v2.3
```

The command exits with an error when it cannot verify; then do not install that image, and
report it as described above.

A version tag names an image; a digest is the image. Each
[GitHub release](https://github.com/stijnvandepol/Brievie_host/releases) attaches
`brievie-compose.digest.yml` and `brievie-compose-parser.digest.yml` (the compose files with the
image pinned by digest) and `brievie-X.Y.Z.spdx.json`, the SBOM of the amd64 image.

A successful check says that the image has an attestation signed by a GitHub Actions workflow
of a repository of the account `stijnvandepol`; these two commands do not narrow it to one
repository or workflow. It does not say that the software has no faults, or that no account
involved was ever taken over.

## Scope

In scope: the server and web interface in `Brievie_host`, the iOS app in `Brievie_ios`, and
the compose files that the releases and brievie.com publish.

Out of scope: problems that need an attacker who already is administrator of the server
or has the master key, and the AI service or other third parties a user chose to
connect.

## How this repository is checked

Every pull request and every push to `main` runs these checks in GitHub Actions
(`.github/workflows/`). They find known classes of problems; they do not prove the
absence of others, and no external audit has been done.

New vulnerabilities appear without a change of code, so the checks that can find one
also run **on a schedule**, on `main`, every Monday, Wednesday and Friday in the early
morning (UTC): pip-audit and `pnpm audit` on the locked packages, gitleaks over the whole
history, Trivy on a freshly built image (the base image and Debian packages change under
us), zizmor, the ZAP scans, and CodeQL. The checks that only judge the code (tests,
linters, the stack and the restore proof) run on changes only. A failed scheduled run
opens a GitHub issue titled "Scheduled security audit failed" (label `security-audit`), or
comments on the one that is still open. The issue names the run and the failed jobs;
it holds no log lines, because a log can contain a finding that is not yet fixed. Findings
of CodeQL appear under *Security* → *Code scanning*; the ZAP reports are artifacts of the
run. The list below says which check does what.

- **Static analysis:** CodeQL (`security-extended` queries) on the Python, TypeScript and
  workflow code, also weekly; ruff with the flake8-bandit (`S`) rules; `mypy --strict`.
- **Dependencies:** pip-audit on every package in `backend/uv.lock`, `pnpm audit` on the
  web interface's production packages (high and critical), Dependabot for updates.
- **Secrets:** gitleaks on the commits of every push and pull request.
- **The image:** hadolint on `deploy/Dockerfile`; Trivy on the built image, failing on
  high and critical vulnerabilities that have a fix.
- **The running server:** OWASP ZAP against the stack as a user installs it: a passive
  scan of the web interface and an active scan of every API operation in the OpenAPI
  contract, without logging in. Pages behind a login are not scanned yet.
- **The workflows:** zizmor; every third-party action is pinned to a commit.
- **Behaviour:** the test suite runs as a database role that row-level security applies
  to, and a CI job restores a back-up onto an empty machine on every change.

## What Brievie promises

`docs/PRIVACY.md` in `Brievie_host` describes what is stored, how it is protected and
what leaves the server. If the software does something else than that document says,
that is a security problem: please report it.

## Where the secrets live

An install is one container. All secrets (the master key, the database passwords and the
other keys) are files in one volume, mounted at `/vault`. Inside it the processes are kept
apart by user ids and file modes (`deploy/brievie/ids`, `run-as`), and each process gets
only its own files in memory. That separation is not a second wall: a container escape, or a
bug in `run-as` or in the start-up (`entry`) that runs as root, releases every secret at
once. Treat access to the volume like access to the master key.
