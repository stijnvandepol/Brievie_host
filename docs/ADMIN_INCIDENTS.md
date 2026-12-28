# When something goes wrong (for the admin of an installation)

A suspected leak, a lost phone, a lost master key or a restore. Commands are typed in the folder
of your compose file; the background is in [SELFHOST.md](SELFHOST.md), section numbers below.
The words in **bold** are those of the Dutch interface (the page **AI en privacy** is
called **AI** up to and including 0.10.2). A start that is refused or a container
that seems stuck is not handled here: SELFHOST sections 21, 22 and 24.

Brievie cannot be reached by its maker: nobody else knows whether your installation is affected,
and reporting to an authority is your task.

Two rules for every case:

- **Never type `docker compose down -v`.** It removes your letters, the database and the keys.
- **Write down what you noticed and did, with the time.**

## A suspected leak

Think of: an unknown sign-in, a stolen device, somebody who saw post that was not theirs, or a
flaw in Brievie.

### 1. Close the door

| What happened | Do this |
| --- | --- |
| A phone is lost or stolen | Revoke it (below, "A lost phone") |
| Somebody knows a password | Change it, end the sessions and revoke unknown phones. Switch on two-step verification (**Account**, **Beveiliging**) |
| You do not trust an account at all | `docker compose exec brievie brievie-manage reset_password --email <address>`: a new password, every session ended, every phone and open reset link revoked (section 17) |
| Somebody set up two-step verification on an admin account | SELFHOST section 18, "Somebody set up two-step verification on an admin account?" |
| An attack from outside | Close the way in from outside (your VPN, tunnel, proxy or port forwarding; section 25) |
| Letters go to the wrong AI service, or the AI key leaked | Switch AI off on **AI en privacy**, or `docker compose exec brievie brievie-manage configure_ai --workspace <id> --mode off`. Revoke the key at the AI service itself. What was sent cannot be taken back |
| Somebody had access to the server itself | Take it off the network. Assume everything on it was read, the master key included |

**Changing your own password and "Alle sessies beëindigen" do not unpair phones.** Revoke them
separately. A reset link and `reset_password` do unpair them.

### 2. Keep the evidence before you restore or update

1. A server admin: open the **Serverlogboek** and choose **Download als CSV**. It has sign-ins,
   sessions and devices.
2. In each workspace: **Logboek**, **Download als CSV**. A file has the newest 10,000 rows at
   most (section 19).
3. The container log: `docker compose logs --timestamps brievie > brievie-log.txt`. It rotates,
   so old lines disappear by themselves.

These hold names and IP addresses: keep them off the server and share them with care. A restore
brings the log back to the moment of the back-up, so do this first.

### 3. Find out what happened

| Question | Where to look |
| --- | --- |
| Wrong passwords, lockouts, successful sign-ins | **Serverlogboek**: "Inloggen mislukt", "Inloggen tijdelijk geblokkeerd", "Ingelogd" |
| A new phone | "Apparaat gekoppeld" |
| Was post exported | "Export gemaakt", "Export gedownload" |
| Emergency access used | "Noodtoegang gebruikt" |
| Changed roles, settings, rules | **Logboek** of the workspace |
| Letters removed | "Brief naar de prullenbak", "Brief definitief verwijderd" |
| Somebody saw the master key | "Herstelblad bekeken" |
| Which letters went to an AI service | **AI en privacy**, **Verzendlogboek AI** (kept 180 days) |

The log does **not** record which letters somebody opened. If you do not know, assume that
everything the account could see was read. Somebody with access to the server itself can copy the
database without leaving a trace in Brievie.

Then check members and roles, open invitations, devices, who may see whose post, the rules (they
can change who a letter is for, and so who sees it), **Koppelingen** and **AI en privacy**.

### A server, NAS or disk was stolen

Assume everything on it can be read, unless the whole disk was encrypted and the machine was off.
Page files are sealed, but the key is on the same disk, and recognised text, summaries and names
in the database are not encrypted ([PRIVACY.md](PRIVACY.md), "Honest limits" and "The master
key"). A back-up alone does not hold the master key.

Restore onto another machine (below), then revoke every phone, give everyone a new password and
revoke the keys of your AI service and of connections to other programs. Report the theft to the
police.

## A lost phone

1. In the web interface open **Apparaten** and revoke the phone. It stops working at once.
2. For somebody else's phone: **Mensen**, the person, **Apparaten en sessies**.
3. Was the authenticator app on that phone? Sign in with a recovery code, then **Beveiliging**,
   **Nieuwe telefoon**. Without a code an admin clears the second step, or, for a locked-out
   server admin, on the server (SELFHOST section 18, "A lost phone"):

```sh
docker compose stop brievie
docker compose run --rm brievie manage clear_second_factor --email <address>
docker compose up -d
```

## A lost or leaked master key

**The recovery sheet is lost, Brievie still runs.** Make a new one under **Account**,
**Herstelblad** (section 3). Your two-step verification must be at least a day old.

**The sheet is lost and Brievie does not start.** The key is in the Docker volume `secrets`
(`brievie_secrets` in a default install). Do not remove that volume.

**The sheet and the volume are both gone.** The sealed documents and the back-ups cannot be
opened, by anyone. Scan again what you still have on paper.

**Somebody else may have the key.** The key alone opens nothing: they also need your files or a
back-up. Find out who could reach the server and the back-ups, remove that access and change the
passwords of the NAS, the server and the back-up destination. **Brievie has no command to replace
the master key.** Copies made earlier stay readable for whoever has it.

## Restoring

The commands, what to do on a new machine and what a restore brings back are in SELFHOST
sections 7, 8 and 24 ("Restoring"). Restoring replaces everything and makes no back-up of what is
there now.

```sh
docker compose exec brievie brievie-manage backup_status --list   # while Brievie runs
docker compose stop brievie
docker compose run --rm brievie restore_install --replace
docker compose up -d
```

For a leak, restore only when data was lost or changed, and take a back-up from before it.
Afterwards follow section 8 ("After a restore"): phones that were revoked and sessions that were
ended work again, and AI settings are those of the back-up.

## Is it a data breach?

> **Not legal advice; have it checked.** Under the GDPR (in Dutch: AVG) an organisation that
> uses Brievie is responsible for the data in it. It records every personal data breach, and
> reports it to the supervisory authority (in the Netherlands the Autoriteit Persoonsgegevens)
> without undue delay and where feasible within 72 hours after it became aware of it, unless a
> risk to people is unlikely ([article 33](https://gdpr-info.eu/art-33-gdpr/)). When the risk is
> high, the people concerned are told too ([article 34](https://gdpr-info.eu/art-34-gdpr/)),
> also those who wrote a letter or are named in one. Processing post for somebody else? Tell
> them at once. A purely personal or household use falls outside the GDPR
> ([article 2](https://gdpr-info.eu/art-2-gdpr/)); in doubt, for example with a business at
> home, ask.

A breach is more than a break-in: a colleague who saw the wrong letter, a lost phone or letters
that are gone for good can be one.

For your register, fill in: discovered when and by whom; when it happened; what happened; the
Brievie version; which data (names, money, health, BSN); about how many people and letters;
possible consequences; what you did to stop it and to limit harm; contact person; reported to the
authority (when, or why not); people told (when, or why not); where the evidence is kept.

## A flaw in Brievie itself

Do not report it in public: see [SECURITY.md](../SECURITY.md).
