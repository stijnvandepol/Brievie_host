# Brievie host

[![CI](https://github.com/stijnvandepol/Brievie_host/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/stijnvandepol/Brievie_host/actions/workflows/ci.yml)
[![CodeQL](https://github.com/stijnvandepol/Brievie_host/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/stijnvandepol/Brievie_host/actions/workflows/codeql.yml)
[![Licence: AGPL-3.0-or-later](https://img.shields.io/badge/licence-AGPL--3.0--or--later-blue)](LICENSE)

Brievie keeps, explains and tracks paper post. You scan a letter with the iPhone app;
this server stores it encrypted, works out what it says and what you have to do, and
gives you a task with a deadline once you have confirmed it. It runs on your own machine
(a Mac, a Linux box or a NAS), so your letters stay with you.

It is made for **households** (and the people who help them with their post) and for
**small offices**. Everything happens on a server you run yourself; an AI service is
only used when you switch it on and agree to what leaves the server.

This repository is the server and its web interface. The iOS app is
[`Brievie_ios`](https://github.com/stijnvandepol/Brievie_ios). More at
[brievie.com](https://brievie.com).

**Status:** 0.x; the latest release is 0.10.3. Released versions are tags `vX.Y.Z` with a
published image; see [CHANGELOG.md](CHANGELOG.md) (in Dutch). This README describes `main`,
which can be ahead of the latest release: the changelog lists that under **Onuitgebracht**. See
[Project status](#project-status-and-roadmap) for what is not there yet.

## Install in short

You need Docker with Compose v2, on Linux, macOS or a NAS, about 4 GB of free space and a
fixed name or IP address for the server. Brievie is **one container**: the Brievie image holds
PostgreSQL 18 as well. Take the file `deploy/brievie/docker-compose.yml` of a release
(each release attaches it as `brievie-compose.yml`), fill in the top of its `brievie` service
(the name your iPhone uses, `BRIEVIE_HOSTNAME`, the port and, advised, a back-up folder) and
start it. The optional settings, each with its default, are a table in SELFHOST section 24
("Optional settings"); you need none of them to start:

```sh
docker compose up -d
```

Open `https://<your name>:8443`, accept the certificate warning once (see
[The private certificate](#pairing-the-iphone)) and scan the QR code. Or paste the file into
Portainer or Synology Container Manager (**Niet getest**). The first start makes the keys
itself; the installation code is in `docker compose logs brievie`. A Synology on DSM 7 needs
the file with the parser container, `brievie-compose-parser.yml` (**Niet getest**,
SELFHOST section 24b). The one quickstart, every step, the back-up folder, the scan folder,
updating and restoring are in [docs/SELFHOST.md](docs/SELFHOST.md) section 24. An installation of 0.6.0 moves over with section 24a. An older one goes to 0.6.0
first (`min_upgrade_from` of 0.10.3 is 0.6.0).

## What it does today

- **Post in, from the phone.** The app scans the pages and recognises the text on the
  phone; the server stores the page images sealed and processes the text in the
  background.
- **Explanation and tasks.** With AI on, the server asks the AI service what the letter is
  about, checks every answer against the letter text (a deadline must be quoted from
  it), and offers the result for review. Nothing becomes a task until a person confirms
  it. With AI off the server still proposes the letter's date and a sender you confirmed
  before; you fill in the rest of the review yourself.
- **Ordering.** Post is addressed to persons (with name variants), carries labels and
  can be ordered by rules. A new workspace starts with a set of labels and rules for
  *Thuis* (home) or *Organisatie* (business). A rule builder with a test run, suggestions you
  accept or dismiss, a history per document with undo.
- **Finding and keeping.** Search, a trash, a warning for letters that may be double, export.
- **Other ways in and out.** Add PDF or photo files from a browser, or let a scanner put them in
  a scan folder; send post on with a webhook or to Paperless-ngx (**Koppelingen**).
- **Several people, several workspaces.** One server holds separate workspaces. Members
  are invited by link and have a role: admin, member or read-only (*alleen lezen*). Who
  sees which letter follows the workspace's settings (*Wie ziet wat*): at home everyone
  sees all post; in an organisation everyone sees their own post and that of their
  departments; any letter can be made private. Two-step verification with an authenticator app
  (required for a server admin). Sessions and
  paired phones are listed and can be ended or revoked. An audit log per workspace and
  per server, with CSV export. A member can download their own export where the
  workspace allows it (on by default for *Thuis*).
- **Web interface** (Dutch and English) for set-up, the inbox, persons, labels, rules
  (*Automatisering*), tasks, members, AI and privacy, the log and pairing a phone.
- **Back-up and restore** to an external disk, a NAS share, a restic REST server or
  S3-compatible storage, encrypted, with a printed recovery sheet.

## Architecture

```mermaid
flowchart LR
  subgraph brievie["container brievie (each part its own Linux user)"]
    db[("postgres<br/>PostgreSQL 18, row-level security<br/>job queue<br/>unix socket only")]
    caddy["Caddy<br/>TLS with its own CA<br/>the only part with a port"] -->|unix socket| api
    api["api<br/>Django + Ninja, gunicorn<br/>serves the web build"]
    worker["worker<br/>document pipeline"]
    keeper["keeper<br/>back-ups (restic, pg_dump)"]
    parser["parser<br/>reads strangers' files<br/>no key, no network"]
    api --> parser
    worker --> parser
    api --> db
    worker --> db
    keeper --> db
  end
  phone["iPhone app<br/>(pins the server's CA)"] -->|HTTPS| caddy
  browser[Browser] -->|HTTPS| caddy
  api --- files[("documents volume<br/>sealed page files")]
  worker --- files
  keeper -.->|no master key| files
  keeper -->|encrypted| dest[("back-up destination")]
  worker -.->|only when AI is on,<br/>masked text| ai["AI service<br/>(local or external)"]
```

One container (`deploy/brievie/docker-compose.yml`, about 80 lines, mostly comments). The image
`ghcr.io/stijnvandepol/brievie` (`deploy/Dockerfile.brievie`) runs every part of Brievie,
PostgreSQL included, as its own Linux user under a small supervisor (s6-overlay): `postgres`
(PostgreSQL 18, a unix socket only, no network port, peer authentication per user), `api`
serves the API under `/api/v1` and the built web app on a unix socket only Caddy can open,
`worker` runs the background jobs, `keeper` makes back-ups, `intake` reads the scan folder,
`parser` reads every file a stranger sends (no key, no network), and Caddy is the only part
that listens on a port (8443). Before any of them starts, a first step as root (`entry`)
checks the version and the data, makes the keys on the first start, makes the emergency
back-up before an update and gives the volumes their owners. Each process gets only its own
keys, in memory. Background jobs use [Procrastinate](https://procrastinate.readthedocs.io/)
on PostgreSQL; there is no Redis or Celery. The web interface (`web/`, React and
TypeScript) is built into the image; no Node runs in the stack. The API contract with
the app is `docs/api/openapi.json`. The full design is in `docs/SPEC.md` (Dutch) and
the choices in `docs/DECISIONS.md`; the one-container design is
`docs/superpowers/specs/2026-12-03-een-container-design.md`.

## Security and privacy

What is stored where and what leaves the server is described in
[docs/PRIVACY.md](docs/PRIVACY.md). In short:

- **Workspaces are separated in the database.** Every workspace table has row-level
  security, enabled and forced. The application connects as a role that cannot bypass
  it; a separate owner role runs migrations, and the `api` process cannot connect
  as it. The test suite runs as a role that row-level security applies to.
- **Document files are sealed.** Page images are encrypted (AES-256-GCM) with a key per
  workspace, which is itself wrapped with `BRIEVIE_MASTER_KEY`. An AI API key is
  encrypted with the workspace key and never returned by the API.
- **BSNs are masked** (`[BSN]`) before text is stored, logged or sent to an AI service.
- **AI is off by default.** Switching on an external service asks an admin to agree to a
  notice that says what leaves the server and where to; the decision is recorded (who,
  when, which address) and every member sees that AI is on. The letter's text goes with at least
  every recognized BSN masked, never page images. Choosing what the AI does, pausing it and
  seeing per letter when it was sent are on `main` and not yet released.
- **Accounts:** passwords, tokens and links are stored as hashes; sign-in is locked
  after five failures for fifteen minutes; web sessions and phones expire when unused.
- **Transport:** Caddy serves HTTPS with its own certificate authority. The pairing QR
  code carries that authority's fingerprint, and the app trusts only that authority.
- **Back-ups** are encrypted by restic. The master key is never in a back-up; keep the
  recovery sheet safe, and with a REST or S3 destination also its user name and password
  (they are not on the sheet).
- **Honest limits:** recognised text, summaries and names in the database are not
  encrypted (put the database volume on an encrypted disk); whoever runs the server can
  read the database and the log. See "Honest limits" in `docs/PRIVACY.md`.

Found a vulnerability? See [SECURITY.md](SECURITY.md); please do not open a public issue.
Something wrong on your own server, such as a suspected leak or a lost phone or key? See
[docs/ADMIN_INCIDENTS.md](docs/ADMIN_INCIDENTS.md).

## Installation

**With only a compose file** (no checkout, no script; `docker compose up -d`, or Portainer
or Synology Container Manager, **Niet getest**): see [docs/SELFHOST.md](docs/SELFHOST.md)
section 24. The file is `deploy/brievie/docker-compose.yml`. Moving 0.6.0 to it: section 24a.

**Away from home** (a VPN, a tunnel or a reverse proxy of your own, set up outside Brievie): see
[docs/SELFHOST.md](docs/SELFHOST.md) section 25, "Van buiten bereikbaar".

### First set-up

Open `https://<BRIEVIE_HOSTNAME>:8443`. The browser warns about the certificate: that is
expected, see below. The first person to set up the server becomes its administrator, so
set-up asks for an installation code. Brievie prints it in its log, a new one at every start
until someone has set it up (only the newest works):

```sh
docker compose logs brievie | grep 'Setup code' | tail -n 1
```

Or fill in your own code in the line `BRIEVIE_SETUP_TOKEN` of the compose file before the
first start: 16 characters or more, for example from `openssl rand -hex 12`. Empty means a code
in the log; an example value is not used. The code does nothing after set-up.

### Pairing the iPhone

The phone must reach the server, so `BRIEVIE_HOSTNAME` in the compose file must be a name or
IP address on your network, not `localhost`. For example the fixed address of the
computer (`BRIEVIE_HOSTNAME: 192.168.1.20`) or a local name (`brievie.local`). Give the
computer a fixed address in your router, then start the file again (`docker compose up -d`).

With the phone on the same Wi-Fi, open **Apparaten** in the web interface, choose
**Koppelcode maken** and scan the QR code with the app. Pairing from a link is in
[docs/SELFHOST.md](docs/SELFHOST.md) section 13.

**The private certificate.** A home server has no public name a public certificate
authority could vouch for, so Caddy makes its own authority and signs the server
certificate with it. Your browser warns about it. The QR code carries the authority's
fingerprint and the app only talks to a server whose certificate chains to exactly that
authority. Nothing has to be installed on the phone.

### AI

A new workspace has AI **off**. An administrator switches it on under **AI** in the web
interface (on `main`, not yet released, the page is called **AI en privacy**): choose a service, paste the API key and agree to the notice. From a terminal:

```sh
docker compose exec brievie brievie-manage configure_ai \
  --workspace <workspace-id> --mode external [--supplier mistral|openai|claude]
```

It asks for the API key. A script passes the key in the variable `BRIEVIE_AI_API_KEY` and names
only the variable, so the key is on no command line and in no shell history. Leave
`--preserve-env` and `sudo` out where Docker needs no `sudo`:

```sh
read -rs BRIEVIE_AI_API_KEY && export BRIEVIE_AI_API_KEY
sudo --preserve-env=BRIEVIE_AI_API_KEY docker compose exec -T -e BRIEVIE_AI_API_KEY brievie \
  brievie-manage configure_ai --workspace <workspace-id> --mode external --accept-external-ai
unset BRIEVIE_AI_API_KEY
```

`--accept-external-ai` agrees to the notice.

The default supplier is Mistral (Paris). Any OpenAI-compatible service works with
`--base-url` and `--model`; `--mode local --base-url http://<host>:11434/v1 --model <name>`
uses a model on your own network (for example Ollama), and `--mode off` switches AI off.
`--privacy masked|strict|full` sets how much of a letter an external service gets: `masked`
(the default) replaces the names of your persons, addresses, contact details and numbers
that Brievie recognizes with codes, `strict` does so too with a name after a title and a known
sender and keeps the label names back by default, and `full` masks only a recognized BSN;
sending more than now asks for agreement first. Every change of decision is recorded.

On `main`, not yet released, an administrator also switches off what the AI need not do (summary, tasks, payment
details, labels, persons) and pauses the AI: nothing goes to it then, new letters are read
without it, and every setting stays.

## Back-up and restore

```sh
# compose file: remove the # of the /backup line under volumes: and put your folder on
# another disk on the left (BRIEVIE_BACKUP_AUTO_INIT is already "true": the start prepares
# the first empty folder), then start it again
docker compose exec brievie brievie-manage backup_init     # by hand: AUTO_INIT off, or a later disk
docker compose exec brievie brievie-manage backup_status   # how the back-ups are doing
# restoring (on a new machine put the key of your recovery sheet in the vault first,
# docs/SELFHOST.md section 24, "Restoring"):
docker compose stop brievie
docker compose run --rm brievie restore_install --replace
docker compose up -d
```

A back-up holds the database, the sealed document files, the server's certificate
authority (so phones stay paired) and an encrypted copy of the server's settings. It does not
hold the master key: without the recovery sheet nobody can open it, including the makers
of Brievie. With a destination set, the keeper makes a back-up every night, and a server
admin makes one at once with "Nu back-uppen" under Account, Back-up. Destinations, restoring
over a running server, what has not been verified yet and advice for organisations are in
[docs/SELFHOST.md](docs/SELFHOST.md).

## Updating

Change the version in the `image:` line of the compose file and start it again
(`docker compose up -d`). Brievie checks the jump, backs up (`pre-update-<version>`), then
migrates; a refused update changes nothing and keeps the container up without services,
with the reason in `docker compose logs brievie`. Versions are tags `vX.Y.Z`; what changed
is in [CHANGELOG.md](CHANGELOG.md), with **Voor je bijwerkt** first when a release asks
something of you. If an update fails after a migration began, the log prints the way back
(a restore of that back-up with the old version number). Nothing updates by itself, and Brievie
does not look for new versions: watch this repository's releases (**Watch > Custom > Releases**)
to hear of one. Details:
[docs/SELFHOST.md](docs/SELFHOST.md), sections 21 and 24.

## Development

Requirements: Docker with Compose v2, [uv](https://docs.astral.sh/uv/) (installs Python
3.13), Node 24+ and pnpm for the web interface.

```sh
make dev           # deploy/.env with random secrets (tools/dev), PostgreSQL 18 on 127.0.0.1:5432
make migrate       # apply migrations as the owner role
make test          # pytest
make lint          # ruff check + ruff format --check
make typecheck     # mypy --strict
make openapi       # write docs/api/openapi.json
make web-install   # then: cd web && pnpm dev (proxies /api to the running stack)
make web-test web-lint web-build
make web-api       # regenerate the web's API types after make openapi
make web-i18n      # update the web's text catalogues (nl, en) after changing visible text
make messages      # the same for the backend's English catalogue
```

[CONTRIBUTING.md](CONTRIBUTING.md) has the rules a change is reviewed against and how to
open a pull request.

## Testing and CI

Every pull request and every push to `main` runs `.github/workflows/ci.yml`:

- **backend:** ruff (with the flake8-bandit security rules), `mypy --strict`, migration
  and OpenAPI drift checks, pytest with coverage against PostgreSQL 18, pip-audit.
- **web:** Biome, `tsc`, API-type and text-catalogue drift checks, Vitest with
  coverage, production build, `pnpm audit`.
- **secrets:** gitleaks on the pushed commits.
- **workflows:** zizmor on the GitHub Actions workflows.
- **image:** hadolint on the Dockerfiles, then Trivy on the built image `brievie` (amd64 and
  arm64), its size budget and its PostgreSQL pin.
- **one-*:** the `one-*` jobs start the image from the compose file alone and prove the
  process table and the sockets, a restart and a kill, a stop, a move from 0.6.0 (the
  two-container and the nine-service form), an update, a restore, the scan folder and every
  refusal of the start.
- **dast:** OWASP ZAP against that stack: a baseline scan of the web interface and an
  active scan of the API from the OpenAPI contract.

`.github/workflows/codeql.yml` runs CodeQL on Python, TypeScript and the workflows. The
dependency audits, gitleaks, zizmor, the image scan, ZAP and CodeQL also run every
Monday, Wednesday and Friday on `main`; a failure opens an issue (see `SECURITY.md`). Dependabot proposes updates for actions, Python, npm and Docker images weekly.
Every third-party action is pinned to a commit.

## Project status and roadmap

Built (phases 1a to 1d part A in `docs/SPEC.md`): the foundation (workspaces, row-level
security, sign-in, pairing, the private CA), the document pipeline with optional AI and
recorded consent, ordering (persons, labels, rules, tasks), members, roles, devices and
the audit log, and back-up and restore; since then also search, the trash, duplicate letters,
two-step verification, adding files from a browser and a scan folder, a webhook and
Paperless-ngx, and an English interface.

Not there yet:

- single sign-on (SSO);
- post that comes in by e-mail; Brievie sends no e-mail;
- the business features of phase 2 (invoice fields, UBL, VAT overview).

The stack and a full back-up and restore run in CI on GitHub's Linux runners; restore was
also tested by hand on a Mac with Docker Desktop (before 0.7.0). Not yet tested on a Synology or other
NAS (**Niet getest**). The roadmap is section 16 of `docs/SPEC.md`.

## Help and community

- [SUPPORT.md](SUPPORT.md): where to get help and report a bug.
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md): how we treat each other.
- [docs/INCIDENT_RESPONSE.md](docs/INCIDENT_RESPONSE.md) and
  [docs/CONTINUITY.md](docs/CONTINUITY.md): how the maintainer handles a flaw, and what releases
  depend on.
- [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md): software of others in the image.

## Licence

Brievie host is free software: you can redistribute it and/or modify it under the terms of
the GNU Affero General Public License as published by the Free Software Foundation, either
version 3 of the License, or (at your option) any later version. It comes without any
warranty. The full text is in `LICENSE`.

If you run a modified version as a service for others, the AGPL requires you to offer
those users the source of your version.

## Contact

Security reports: [SECURITY.md](SECURITY.md) (info@brievie.com). Everything else:
[SUPPORT.md](SUPPORT.md), or [brievie.com](https://brievie.com).
