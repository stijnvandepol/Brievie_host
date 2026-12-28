# Incident response (for the maintainer)

For a security flaw in the server, the web interface, the iPhone app, the published image or
brievie.com, also one you find yourself. The admin of an installation reads
[ADMIN_INCIDENTS.md](ADMIN_INCIDENTS.md). Reporters read [SECURITY.md](../SECURITY.md).

This file is public. Do not commit a filled-in copy with telephone numbers or other private
details, and keep the log of reports and their findings outside the repository until the fix is
released.

## Who

| Role | Who |
| --- | --- |
| Decides and repairs | [INVULLEN] |
| Stands in during illness or holiday | [INVULLEN] |
| Legal help | [INVULLEN] |
| Where reports arrive | info@brievie.com and GitHub's private report form |
| How often these are read | [INVULLEN] |

Who can do what when the maintainer is away is in [CONTINUITY.md](CONTINUITY.md).

## Severity and deadlines

| Severity | When | First answer | Fix released |
| --- | --- | --- | --- |
| Critical | Access without an account, secrets or letters exposed, or already abused | [INVULLEN] | [INVULLEN] |
| High | A user can see post they may not see | [INVULLEN] | [INVULLEN] |
| Medium | A small leak, or only an administrator can use it | [INVULLEN] | [INVULLEN] |
| Low | An improvement without direct danger | [INVULLEN] | [INVULLEN] |

In doubt, take the higher one.

## 1. A report arrives

- [ ] Write down date, time, reporter, version and what was reported.
- [ ] Answer the reporter: received, who looks at it, when they hear again.
- [ ] Never ask for real letters, passwords or keys. Received them anyway? Do not use them;
      delete them.
- [ ] Open a private security advisory on GitHub (*Security*, *Advisories*). No public issue,
      no public branch.

## 2. Assess

- [ ] Reproduce it with made-up data.
- [ ] Which versions have it? Find with `git log` where it began.
- [ ] Who is affected: households, organisations, only with AI on, only when reachable from
      outside?
- [ ] What can someone see, change or break?
- [ ] Is there any sign it is being abused?
- [ ] Can an admin tell afterwards whether it happened to them? If not, say so in the
      announcement.
- [ ] Is there a workaround, such as a setting to switch off?
- [ ] Choose the severity and write down why.

**Did secrets of the project leak** (a GitHub token, the patch bot's private key, the Docker Hub
token, access to the website)? Revoke them first. Then check whether an image or a release file
was replaced ([SECURITY.md](../SECURITY.md), "Verifying an image").

**Did the maintainer leak personal data** (for example from the mailbox)? Then the maintainer is
responsible for it. See the note on law below.

> **Not legal advice; have it checked.** The GDPR (article 33) asks a controller to report a
> personal data breach to the supervisory authority without undue delay and where feasible
> within 72 hours, unless it is unlikely to be a risk to people. Whether the EU Cyber Resilience
> Act and its reporting duties apply to Brievie: [INVULLEN: outcome of legal advice].

## 3. Fix

- [ ] Work in the advisory's private fork, from the last released tag. Take no other changes
      along.
- [ ] Write a test that shows the flaw first, then repair it.
- [ ] Look for the same mistake elsewhere.
- [ ] Have someone else, or a separate review, look at it.
- [ ] Tests run in GitHub Actions. Check beforehand that they will run for a private fork; if
      they do not, decide how the fix is tested before it becomes public.

## 4. Release

- [ ] Raise only the last number of the version, in `backend/pyproject.toml`,
      `backend/uv.lock`, `deploy/release.json`, both files
      `deploy/brievie/docker-compose*.yml` and the copies in [SELFHOST.md](SELFHOST.md) (sections
      24 and 24b). `.github/scripts/release-check.py` and the tests in CI check most of these
      against each other.
- [ ] Add the version with its date to `CHANGELOG.md`, the flaw under **Beveiliging** (block
      below). Never describe a flaw under "Onuitgebracht" while no release closes it.
- [ ] The release refuses a PostgreSQL pin that is not the newest minor: move the pin in this
      release if needed (SELFHOST section 26).
- [ ] Make the code public only when the release is ready, and keep the time between public and
      released as short as possible.
- [ ] Run `release.yml` by hand first: it checks, builds and scans, and publishes nothing.
- [ ] Push the tag `vX.Y.Z`. The workflow publishes the image and the GitHub release.
- [ ] Verify the published image (SECURITY.md), start it, check the version and try the flaw
      once more.
- [ ] Update brievie.com: version, changelog and compose files.

## 5. Announce

Within [INVULLEN: how soon after the release], in this order: the GitHub release, the advisory made public, brievie.com, the
reporter. Anyone else who is told directly: [INVULLEN: who and by which channel].

Fixed block for the changelog and the advisory (Dutch, as the changelog is):

```
### Beveiliging

- **[Wat er mis was, in één zin].**
  - Ernst: [kritiek / hoog / midden / laag].
  - Getroffen: versie [van] tot en met [tot]. Opgelost in [versie].
  - Wie heeft er last van: [situatie]. Wie niet: [situatie].
  - Wat kon er gebeuren: [wat iemand kon zien of doen].
  - Wat moet je doen: werk bij naar [versie]. Kan dat niet meteen? [tijdelijke oplossing, of
    "er is geen andere oplossing"].
  - Kun je zien of het jou overkwam: [ja, zo / nee, Brievie legt dit niet vast].
  - Gebruik je Brievie voor een organisatie? Beoordeel of dit bij jullie een datalek is.
  - Gemeld door: [naam, alleen met toestemming / zelf gevonden]. Nummer: [GHSA of CVE].
```

## 6. Reporter and disclosure

- Keep the reporter informed: [INVULLEN: how often].
- Agree on a date together. Publish as soon as the release is out, and at the latest
  [INVULLEN: number] days after the report.
- Name the reporter only with their consent.

## 7. Look back

- [ ] Timeline: introduced, found, fixed, released, announced.
- [ ] Why did tests and checks miss it?
- [ ] Which test or rule prevents a repeat? Put it in `CLAUDE.md` or
      [DECISIONS.md](DECISIONS.md).
- [ ] Should the log record something, so that an admin can see it next time?
- [ ] Update this plan.

Within [INVULLEN: number] weeks after the release.

## Once a year

Practise with a made-up flaw. Check that `security.txt` on brievie.com has not expired, that mail
to info@brievie.com arrives and that the private report form works.
