# Continuity

What must exist so that security releases can continue when the maintainer's account or the
maintainer is not available.

This file is public. **Never put keys, passwords, recovery codes or where they are kept in it.**
Keep a filled-in copy with such details outside the repository.

## What releases depend on

| What | Needed for | Owner | Second person |
| --- | --- | --- | --- |
| GitHub account that owns the repository | code, issues, private reports, releases, the image on `ghcr.io` | [INVULLEN] | [INVULLEN] |
| GitHub App of the PostgreSQL patch bot ([SELFHOST.md](SELFHOST.md), section 26) | automatic PostgreSQL patch releases; its private key can be made anew | [INVULLEN] | [INVULLEN] |
| Domain brievie.com, its DNS and its hosting | website | [INVULLEN] | [INVULLEN] |
| Mailbox info@brievie.com | security reports | [INVULLEN] | [INVULLEN] |
| Account for the iPhone app, if it is distributed | app updates | [INVULLEN] | [INVULLEN] |
| Docker Hub, only if `DOCKERHUB_REPOSITORY` is set | second name of the image | [INVULLEN] | [INVULLEN] |

The image name (`ghcr.io/stijnvandepol/brievie`) is in every compose file, so moving the
repository to another account means every user has to change it.

## Basics

- [ ] Two hardware keys or passkeys on the GitHub account, kept in two places; no SMS as second
      step.
- [ ] Recovery codes on paper, away from home.
- [ ] The same protection for the mailbox and the domain.
- [ ] Old tokens, SSH keys and connected apps removed.
- [ ] Rulesets for `main` and for `v*` tags are on (SELFHOST section 26).
- [ ] A copy of the repositories outside GitHub, refreshed [INVULLEN: how often].
- [ ] The domain renews by itself and its payment method is valid.

## If the account is taken over

1. Recover access through GitHub Support, from a clean computer.
2. End all sessions; revoke tokens, SSH keys and apps.
3. Switch off Actions.
4. Compare tags, releases and image digests with your own copy.
5. Note the digests of suspect releases, then remove them.
6. Check the compose files on brievie.com.
7. Warn users: security advisory, changelog and website. Name the suspect versions and digests
   and what to do.
8. Replace all secrets. Publish a clean release with a new number.
9. Write down what happened and when, and follow [INCIDENT_RESPONSE.md](INCIDENT_RESPONSE.md).

## If the maintainer is away

| How long | What happens | Who |
| --- | --- | --- |
| Up to [INVULLEN] | Security reports are read | [INVULLEN] |
| Up to [INVULLEN] | Only security releases are made | [INVULLEN] |
| Longer | A notice in the README and on brievie.com about the future | [INVULLEN] |
| For good | Repositories handed over or archived, with how to export and back up | [INVULLEN] |

Installations keep running: they need no service of the maintainer. They then get no security
fixes any more. The licence (AGPL-3.0-or-later) lets others continue the code.

## Practise

- [ ] [INVULLEN: how often]: the second person runs `release.yml` by hand. That run checks,
      builds and scans, and publishes nothing.
- [ ] Once a year: go through the table above.

Last gone through: [INVULLEN]
