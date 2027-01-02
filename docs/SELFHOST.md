# Self-hosting: back-up, restore, people and updates

For a home user with Brievie on a NAS or a Mac, and for the admin of a small company.
Simple things come first, advanced things last. Brievie is **one container**: the Brievie
image holds PostgreSQL as well. You install it with one compose file (section 24); there
is no checkout, no script and no `./brievie`. Commands are typed in the folder of that file
(`docker compose ...`), or in your Docker tool. Sections 1 to 12 are about back-ups, 13 about
pairing a phone from a link, 14 to 19 about people: inviting, roles, removing, sessions, the
log and the export. Section 20 is about the AI autopilot, 21 about updating Brievie, 22 about
a container that is slow or seems stuck, 23 about the trash and what "definitief verwijderen"
means for back-ups, 24 about installing with the compose file (paste it into your Docker tool
or type `docker compose up -d`), 24a about moving a 0.6.0 installation to it, and 25 about
reaching Brievie from outside the house with a VPN, tunnel or proxy of your own. Section 26 is
for the maintainer of the repository.

Management commands (an e-mail address, a back-up folder, the AI settings) run **inside the
running container**: `docker compose exec brievie brievie-manage <command> ...`. The list is in
section 24, "Commands on a running server". In Container Manager that is the container's
Terminal tab (**Niet getest**).

## 1. In one minute

1. Start the compose file (section 24). The first start makes the keys. In the web interface,
   as a server admin, a day after setting up two-step verification: **Account, Herstelblad**.
   Download the recovery sheet, print it, keep it off this machine, and remove the file
   (section 3).
2. Plug in an external disk (or mount a NAS share) and mount it in the file at `/backup`:
   remove the `#` of the `/backup` line in `volumes:` and put the disk's folder on the left
   (`BRIEVIE_BACKUP_AUTO_INIT: "true"` is already in the file), then start the file again
   (`docker compose up -d`). Read section 4 first if the disk is new.
3. Without `BRIEVIE_BACKUP_AUTO_INIT` you prepare the disk once yourself:
   `docker compose exec brievie brievie-manage backup_init`.
4. Done. A server admin asks for a back-up at once under **Account, Back-up** ("Nu back-uppen").

Once a destination is set, the keeper also makes a back-up every night (at 02:30 server
time; `BRIEVIE_BACKUP_HOUR` changes the hour, and at most one is made in 20 hours, also
after one you made yourself). A server admin sees the state under Account, Back-up in the web
interface; `docker compose exec brievie brievie-manage backup_status` shows it in a terminal.

## 2. What a back-up holds, and what it does not

A back-up holds:

- the database, as a dump made by a role that can only read;
- the document files (still sealed, as on disk);
- the server's own certificate authority, so phones stay paired after a restore;
- a copy of the server's settings. That copy **does** hold secrets: the application's secret
  key and the credentials of a remote destination. Like everything in the back-up it is
  encrypted with the back-up password.

It does **not** hold the master key (`BRIEVIE_MASTER_KEY`). Without the master key the
documents cannot be read, so it must live somewhere else: on the recovery sheet.

restic encrypts the back-up with the back-up password. By default that password is
derived from the master key. So keep the recovery sheet, which shows the master key; with
a REST server or S3 storage as the destination, also keep its user name and password
(or access keys), which are not on the sheet (section 3).

## 3. The recovery sheet

The sheet is one page. It shows the server's name, the date, the master key in groups
of four characters, the fingerprint of the server's certificate authority, where the
back-ups go, and the steps of a restore. With a separate back-up password (section 5)
it also shows that second secret. Brievie does not know which folder of the machine you mounted at
`/backup`, so the sheet has a line to write it on; `BRIEVIE_BACKUP_DIR_HOST: "<the folder>"` under
`environment:` prints it there instead.

A server admin makes it in the web interface: **Account, Herstelblad**. It needs two-step
verification on the admin's own account, set up at least a day ago, and a sign-in with the
code (section 18): a password alone never gets the master key. Print it, or
keep it where this machine is not: a password manager, a safe, a relative. Then remove
the file you downloaded: the master key is on it. You can make a new sheet whenever you
need it.

Without the sheet nobody can open the back-up. That includes the makers of Brievie: we
do not have your key and cannot get it.

The sheet does not hold the user name and password of a remote destination (section 4).
Keep those off this machine as well, or a restore cannot reach the back-up.

## 4. Choosing a destination

Set exactly one of the two. Setting both is refused.

### An external disk or a NAS share

Mount the folder at `/backup`: one more item in the `volumes:` list of the file, for example
`"/volumeUSB1/usbshare/brievie:/backup"` (the folder on the left is yours). The disk must be mounted
before Brievie starts, and the back-up process (user id 10001) must be able to write to it.

- A Linux disk (ext4): `sudo chown 10001:10001 /path/to/the/disk`
- An exFAT or FAT disk cannot be given an owner. Mount it as that user instead:
  `sudo mount -o uid=10001,gid=10001 /dev/sdX1 /path/to/the/disk` (use your own
  device name).
- On a Synology: use a shared folder and give user id 10001 write permission.
  **Niet getest** on a Synology.

The name of the folder may not contain a quote or a line break. The folder must never
lie inside Brievie's own data (its Docker volumes): a restore over an installation
empties those first. **Keep the line when you update:** without it back-ups go to the
disk of Brievie itself, and the admin checks warn about that.

### A restic REST server or S3-compatible storage

`BRIEVIE_BACKUP_REPOSITORY` under `environment:`, in restic's notation, **without credentials
in it**:

- `rest:https://host:8000/brievie`
- `s3:https://host/bucket/brievie`

A value with a user name or password in the address is refused. Credentials go in their
own variables:

- REST: `BRIEVIE_BACKUP_REST_USERNAME`, `BRIEVIE_BACKUP_REST_PASSWORD`
- S3: `BRIEVIE_BACKUP_S3_ACCESS_KEY_ID`, `BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY`

The two secrets can also be files (section 24, "Ports, volumes, variables").

SFTP is not supported yet. A NAS share as a folder, or a REST server, does the same job.

Two servers must never make back-ups to the same place. Their old back-ups would be
cleaned up as if they were one server's.

### The 3-2-1 advice in plain words

Keep one copy off the machine, and one out of the house. A disk next to the server
protects you against a broken disk, not against a fire or a burglar. A second disk
that you swap and take elsewhere, or a remote destination, covers that.

Brievie's back-up is **not enough on its own**. Also make a copy that Brievie does not
make: a snapshot or copy of the whole machine or NAS volume (with the system's own tool),
and keep the printed recovery sheet somewhere else than that machine and that disk. Then
try a restore at least once a year, on a spare machine or after a clean install (section
7), so you know it works before you need it.

## 5. First set-up

`docker compose exec brievie brievie-manage backup_init`

This prepares the destination once. With `BRIEVIE_BACKUP_AUTO_INIT: "true"` the start does it
for you, for an empty folder only (never one that holds anything, never one on the same disk),
and only while no back-up destination was ever prepared on this installation (0.9.8). An empty
folder after an earlier one is refused with a line in the log: the back-up disk may not be
connected. Connect it and restart Brievie (`docker compose restart brievie`): the container
keeps the empty folder it was given at its start, so connecting the disk alone is not enough.
Since 0.9.9 an installation whose database is older than 0.9.8 and whose last start saw a folder
at `/backup` also counts (seen in the settings copy of that start: 0.9.7 prepared folders without
a record), and `backup_init` too refuses an empty or unprepared folder after an earlier one
(`destination_prepared_before`). That stays so until you prepare a folder with `--new-disk`:
for a really new, empty disk, or a folder Brievie never prepared,
`docker compose exec brievie brievie-manage backup_init --new-disk` (add `--allow-same-disk` for
a folder on the disk of the data). The web interface (Account, Back-up) and `backup_status` say
from the start that the folder is not ready; after a `backup_init` that succeeds they no longer
do, and they no longer show the error of a night the folder was not ready. Any other error
stays until a back-up succeeds (`backup_status` keeps showing the last one). A restore of an older back-up brings its settings
copy back, so a new, empty disk after a restore needs `--new-disk` too.
For a folder it also leaves a marker file there, and every later back-up refuses a folder
without it. That is on purpose: a disk that is not plugged in would otherwise leave an empty
folder on the system disk, and the "back-up" would sit next to the data it should protect.

- "The backup is on the same disk as the data" (the same-disk refusal; the web interface
  says "De back-up staat op dezelfde schijf als de gegevens"): the
  folder is on the same disk as the documents. Choose another disk. Only if you know what you
  are doing, for a test for example: `brievie-manage backup_init --allow-same-disk`. The check
  is best effort; it can miss some setups, such as Docker Desktop.
- **A separate back-up password**, so the master key alone no longer opens the back-ups: put
  `BRIEVIE_BACKUP_PASSWORD: "<your password>"` under `environment:` (or as a file,
  `BRIEVIE_BACKUP_PASSWORD_FILE`) **before the very first start** of the server: the first
  start puts it in the vault, and a server that already started keeps the password it has.
  Then make the recovery sheet (**Account, Herstelblad**, a day after setting up two-step
  verification): it shows both secrets. Print it and remove the file. A password with a quote or a line break is refused. This route is
  not covered by a CI job in this form.
- A half-finished set-up can simply be run again.

## 6. Day to day

- A server admin makes a back-up at once with "Nu back-uppen" under **Account, Back-up**, and
  sees the last back-up, its size, the last error and the destination (no credentials).
- Every other page of the web interface warns a server admin when no back-up destination is set,
  when the settings contradict each other or hold an address Brievie cannot use, when the folder is
  not ready (a disk that was not connected at the start), when the last good back-up is more than 36
  hours old, when the last attempt failed, or when none has succeeded yet. On a new installation
  it says, without alarm, when the first back-up comes. That and "no destination" can be hidden,
  until you sign out or close the tab. Somebody who never signs in sees no warning.
- `docker compose exec brievie brievie-manage backup_status` shows the same in a terminal, and
  `brievie-manage backup_status --list` lists the back-ups on the destination with their
  number, date and whether each is complete, and the label of a safety back-up made by an
  update (such as `pre-update-0.9.8`, 0.9.9).

If a back-up says "gemaakt, maar niet compleet" (made, but not complete), one or more
document files could not be read. The back-up is kept and the database in it is whole,
but those files are missing from it, so a restore from it lacks them too. Look for the
cause (a file with the wrong permissions, a disk error) and run it again.

Old back-ups are removed automatically after each back-up: everything of the last two
days, then one a day for a week, one a week for a month and one a month for a year. A
safety back-up made by an update (section 21) is kept 30 days. If a back-up is dated more
than a day in the future (the server's clock was wrong when it was made), nothing is
removed and the status says so. A clock that runs behind is not noticed. On
a destination that only accepts new data nothing is removed by Brievie (section 10).

If a back-up stops with "The back-up folder /backup is not ready" (in the web interface
"De back-upmap /backup is niet klaar"), check first that the
disk is plugged in and mounted, then restart Brievie (`docker compose restart brievie`); only a
destination that was never set up needs `backup_init` (a new disk after an earlier one:
`backup_init --new-disk`).

**Disks that sleep.** Brievie's own periodic jobs (the health check every 15 seconds, the
scan-folder round, the worker's heartbeat and the nightly back-up) read the data disk, so a NAS
whose Brievie data sits on a sleeping disk keeps that disk awake. The back-up disk is only read at
the back-up and at a start. Put the Brievie data on a disk that may stay awake (an SSD, or the
system volume) if disk sleep matters to you. (On a Synology: **Niet getest** whether DSM
hibernation works with Brievie on another volume.)

## 7. Restoring

Restoring needs a terminal on the machine. On a Synology that means SSH, or the task
scheduler running the command (**Niet getest**). The three commands, and what to do on a new
machine (the key of your recovery sheet first), are in section 24, "Restoring". In short:

```sh
docker compose stop brievie
docker compose run --rm brievie restore_install --replace
docker compose up -d
```

The restore runs as a one-off in the same image, with its own PostgreSQL, and refuses while
`brievie` still runs. `restore_install` takes the newest back-up; give a run id (see
`brievie-manage backup_status --list`) or `pre-update-X.Y.Z` before `--replace` for another one.
Without `--replace` it refuses an installation that already holds data. It makes **no safety
back-up** of what it replaces: make a back-up first if the data is worth anything.

A wrong key or password stops at the start, and nothing is written. A back-up from a
newer Brievie than the one installed is refused: update first. A back-up of every older form
(the nine-service form of 0.5.0, the two containers of 0.6.0) restores onto the one container.
The `pre-update-0.7.0` back-up of the move restores the other way round, onto the 0.6.0 file,
because 0.7.0 changed no migration; a back-up from a newer Brievie is refused, so this does not
hold for later versions. A back-up never holds database files, only a dump.

The new machine is a new installation: it gets its own installation number, so it is
never mistaken for the original server.

**Another host name.** The certificate is valid for the new name, but phones know only
the old one, so they pair again. Keep `BRIEVIE_HOSTNAME` and the https port of the old
server to avoid that.

**Passwords.** The roles of the database have no password in the one container (a unix socket
and the process's user decide who connects as which role). There is nothing to edit.

**What is checked at the end.** The counts of documents and pages against the back-up's
list, one page per workspace opened with the master key, and the fingerprint of the
certificate authority.

**If a restore stops halfway** (a power cut), the data may be half replaced. Do not start
Brievie: run the same restore again, with the same back-up (give its run id). This case is
not proven (section 12). A restore that stopped after the database was loaded leaves a mark
on it, and Brievie refuses to start until the restore has run again to the end ("A
restore of a back-up did not finish"): until then the access to post it brought back
is not paused yet.

## 8. After a restore

The database is copied first, the files after. A letter scanned between those two
moments can have a file in the back-up without a letter in the database (a page, or the
original of an uploaded file). Those are harmless loose files.
`docker compose exec brievie brievie-manage sweep_storage` lists them;
`sweep_storage --delete` removes them (section 9).

A restore also brings back **who was signed in and which phones worked** at the moment
of the back-up. A phone revoked after that back-up works again, and so does a web session
that was ended, a reset link or an invitation that was used or revoked since (as long as
it has not expired). So after a restore:

- Open **Apparaten** and, as an admin, **Leden → Account → Apparaten en sessies** for
  each member, and revoke again every phone that should not work (a lost or stolen one).
- When in doubt, end the sessions: a member does that on **Waar je bent ingelogd**, an
  admin with **Leden → Account → Apparaten en sessies → Alle sessies beëindigen**.
- For an account you do not trust any more, run
  `docker compose exec brievie brievie-manage reset_password --email <address>`: it
  sets a new password, ends every session and revokes every phone and open reset link
  of that account.
- Check the open invitations on **Leden** and revoke the ones nobody needs.
- **Toegang tot post staat op pauze; laat elke persoon of een beheerder hem opnieuw
  bevestigen.** Every access to post ("toegang tot je post") that was open in the back-up is
  paused by the restore, also one that was stopped after that back-up was made: nobody sees
  post through it until it is confirmed again. Each person does that on **Wie kan mijn post
  zien?** (**Gepauzeerd na herstel**, then **Opnieuw bevestigen**), or stops it there. Today
  only the person can confirm it again; a grant an admin gives comes later.
- **Controleer de hulpen in Mensen.** A member removed after the back-up is a member again:
  remove again everyone who should no longer help with someone's post.
- **Controleer de pagina AI en privacy.** A restore brings back the AI settings of the back-up: what
  you changed after it (a pause, AI switched off, a stricter choice, an agreement that ended) is
  undone, and new letters may go to the AI at once. When in doubt, run
  `docker compose exec brievie brievie-manage configure_ai --workspace <id> --mode off` right
  after the start, and choose again on that page.

## 9. Cleaning up loose files

- `docker compose exec brievie brievie-manage sweep_storage` only lists: a count and a total size.
- `docker compose exec brievie brievie-manage sweep_storage --delete` removes them.

Files younger than 24 hours are never touched: a letter may just be arriving. It
refuses, and deletes nothing, when it is in doubt: when it cannot read the list of
known pages and originals as the back-up role, when no file on disk matches the database
at all, or
when a path has a form it does not know. It never follows a link. An error then means
"nothing was deleted".

## 10. For organisations

- **Back-ups that cannot be overwritten.** If the server is hacked, the back-ups
  should survive. Use a restic REST server started with `rest-server --append-only` on
  another machine, or S3-compatible storage with object lock, and set
  `BRIEVIE_BACKUP_APPEND_ONLY: "true"`. Brievie then never removes anything there. Old
  back-ups are pruned from another machine, with credentials the server does not have.
- **A separate back-up password** (section 5), so one stolen key is not enough.
- **The master key with two people.** Keep it in the company's secret store, known to
  two people. A sheet in one drawer is a single point of failure.

Planned for a later version: retention as a setting, a scheduled check and restore test, and a
warning outside the web interface.

## 11. Where the document files live

For now in a Docker volume on the machine (`documents`). A setting to place them on a NAS
share comes later. Until then a NAS's own back-up covers the volume only if it reaches it; the
database is in the volume `pgdata`, which a file copy of a running server does not make
usable, so Brievie's own back-up is still needed.

## 11a. Adding letters from a browser

"Brief toevoegen" on the Archief page takes PDFs, JPEGs and PNGs (at most 32 MB and 30
pages each). The worker draws the pages and reads the text with Tesseract (Dutch and
English), both in the image: it is about 60-80 MB larger than before. Every page is read
from its picture, also a PDF page that has its own text. On a small NAS a page takes a few
seconds to read, up to a minute at most; one file gets at most 10 minutes in all
(`BRIEVIE_FILE_PROCESSING_SECONDS`, 600), after which it shows as failed. A member may add
50 files per 10 minutes and a workspace 200 per hour (`BRIEVIE_FILE_UPLOADS_PER_MEMBER`,
`BRIEVIE_FILE_UPLOADS_PER_WORKSPACE`). The original is kept next to the pages, so an
upload takes roughly twice the space of a scan; an upload is refused while less than 1 GB
would stay free on the documents' disk (`BRIEVIE_UPLOAD_FREE_RESERVE_BYTES`).

## 11b. The scan folder ("Scanmap")

An office scanner can put its PDFs in a folder on the NAS; Brievie takes each file in and
removes it from the folder. Off by default. Only the `intake` service sees the folder: it
checks every file, keeps it sealed like an upload and hands it to the worker. It has no
capabilities and its disk is read-only. In the compose file (section 24) `intake` is a process
with its own user (uid 10004) that shares the container's network, but it reads no file itself:
every file a stranger sends is read by the `parser` process, which has no key and cannot open a
network connection.

1. Pick one folder for the whole server, for example `/volume1/scans/brievie`. All
   workspaces that use the scan folder get a folder inside it, so everyone with rights on
   it can put a letter in every workspace: **one folder means one level of trust**. Use a
   separate server, or do not use the scan folder, for workspaces that must stay apart.
2. Give the group `users` (gid 100) read and write on that folder, deleting included. The
   `intake` process runs as uid 10004 with that group added (`BRIEVIE_SCAN_GID` when you used
   another group).
   - **Synology, without SSH** (**Niet getest**): DSM → Configuratiescherm → Gedeelde map: make a shared folder
     (e.g. `scans`) and a folder `brievie` in it. Make a DSM user `scanner` with read/write on
     `scans` only. File Station → `brievie` → Eigenschappen → Machtiging: the group `users`
     read and write, including "Verwijderen" for subfolders and files. In Container Manager →
     Project → Brievie: add `"/volume1/scans/brievie:/scan"` to the `volumes:` list of the
     file. Then build the project again.
   - **Linux:** `sudo chgrp users /srv/scans/brievie && sudo chmod g+rwxs /srv/scans/brievie`
     (the `s` makes new files keep the group).
3. Mount the folder at `/scan` (one more item in the `volumes:` list of the file, the folder on
   the left is yours; add `BRIEVIE_SCAN_GID` under `environment:` when your group is not 100),
   and start Brievie again (`docker compose up -d`).
4. In Brievie, as a workspace admin: **Instellingen → Scanmap**, switch it on and keep or
   change the folder name (lower case, digits and `-`, unique on the server). The page shows
   what the `intake` service sees: "De scanmap werkt.", or which owner and group the folder
   has when it cannot read or write it.
5. In the scanner: "scan naar map" over SMB to `\\<nas>\scans\brievie\<folder name>`, as
   the user `scanner`, **one file per letter**, PDF.

What happens to a file: it is taken once its size and time did not change for a minute;
it becomes a letter on nobody's name (as an upload, but nobody "scanned" it); Brievie reads
the sealed copy back and only then removes the file from the share. A removed file is **not**
in Synology's `#recycle`: the recycle bin only covers deletions through SMB, AFP or File
Station (**Niet getest** on a Synology). The letter is in Brievie, with its original downloadable. A file Brievie cannot
read goes to `mislukt/` in the workspace folder, with `<name>.reden.txt` beside it that
says why; Brievie never moves or removes anything in `mislukt/`: put a file back to try
again, or remove it yourself. At most 20 files per workspace per minute.

Brievie uses as a workspace's folder only a folder it makes itself or one that is empty:
an existing folder with files or folders in it is never taken in, whatever name an admin
types (the page says so). The first workspace that reads a folder writes
`.brievie-werkruimte` in it; a folder that
another workspace claimed is never read (the page says so), also after that workspace chose
another name, so its old letters never land elsewhere. Remove that file by hand to give the
folder to another workspace.

**Folders per person and department** ("Mappen per persoon en afdeling", off by default):
Brievie makes a folder for every person with an account and for every department while
departments are on. A letter in such a folder gets that person or department as its
addressee directly (automatic, undoable in its history); who else sees it follows the
workspace's "Wie ziet wat". A person without an account gets a folder only when an admin
makes one on the page. A folder Brievie does not know (made by hand with another name) is
never read and nothing in it is moved: the page lists it with its number of files and lets
an admin link it to a person or department. Brievie never renames or removes a folder.

**SMB1:** many older scanners only speak SMB1. Do not switch SMB1 on in DSM (it is
insecure); such a scanner can often send by FTP(S) to DSM instead, into the same folder. **Niet getest.**

**Not verified yet (Niet getest):** that a DSM ACL granting `users` read and write is honoured for the
container (supplementary gid 100), and that files the scanner makes can be removed by that
group. When the page says it cannot read or write, note the owner and group it shows and
the Machtiging screen; the fix is the folder's rights or `BRIEVIE_SCAN_GID`. When the
workspace's folder could not be made, the owner shown is that of the folder above it (0.9.9):
to tell, the check makes and removes an empty file `.brievie-check` there for a moment, as it
does in the workspace's own folder (only its own file is removed).

## 11c. Koppelingen: a webhook for a rule

A rule with the action "Versturen naar" can pass a letter on to another system, such as a
ticket system or an n8n workflow. An administrator adds the webhook under Instellingen →
Koppelingen; nothing is sent before the administrator agrees to the address on that page.

What goes and when:

- A rule sends only when it works automatically, and only when a person confirms the letter
  or an administrator applies the rule to existing post. A letter the AI autopilot confirmed is
  never sent by a rule, and a private letter never.
- The message holds no content: ids, the time and a link to the letter. The link opens only
  for someone who signs in to Brievie and may read that letter.
- Sending happens in the `courier` process, never during the page's request. A receiver that
  is down gets the message again later (after 1, 5, 15, 60 and 240 minutes and 12 hours). The
  page shows the last success, the last error and how many letters wait.
- The address is checked at every call: no loopback, link-local, Brievie's own addresses, no
  redirect followed. `http://` only with the tick "Zonder https" and only to a private address.

The message is a `POST` with `Content-Type: application/json`:

```json
{"version":1,"event":"letter","delivery":"<id>","workspace":"<id>","letter":"<id>","link":"https://brievie.example.lan/w/<workspace>/post/<letter>","sent_at":"2026-12-09T09:15:00+00:00"}
```

"Test" on the page sends `"event":"test"` without `letter` and `link`. Two headers come with it:

- `Brievie-Delivery: <id>`: the same for every attempt of one delivery, also in the body as
  `delivery`. A receiver that sees an id again drops it (an attempt can be cut off after the
  receiver already took it). Drop repeats on the body's `delivery`: the header is not signed,
  so someone who saw one request could replay it with another header value.
- `Brievie-Signature: t=<unix time>,v1=<hex>`, where `<hex>` is HMAC-SHA256 with the secret
  (the text shown once, as UTF-8) over `<t>.<body>`: the time, a dot and the exact bytes of
  the body. Check it before using anything, with a constant-time compare, and refuse a `t`
  more than 5 minutes from your clock.

The secret is shown once when the webhook is made, when the address changes and with "Nieuw
geheim". Brievie keeps it sealed and never shows or logs it again. Any 2xx answer counts as
received; a 3xx is not followed.

### Example: n8n

1. A **Webhook** node, HTTP method `POST`. Under **Add Option** switch on **Raw Body**, so
   the next node gets the body as the exact bytes Brievie signed (as a binary field; look at
   the node's output in a test run for its name, `data` in the example below).
2. A **Code** node (JavaScript). n8n allows `require('crypto')` only with the environment
   variable `NODE_FUNCTION_ALLOW_BUILTIN=crypto` on n8n (with external task runners: in the
   runners' configuration). Keep the secret out of the workflow where you can: n8n blocks
   `$env` in the Code node by default (`N8N_BLOCK_ENV_ACCESS_IN_NODE`).

```js
const crypto = require('crypto');
const secret = '<the secret shown once>'; // better: from a credential (see step 2)
const item = $input.first();
const raw = await this.helpers.getBinaryDataBuffer(0, 'data');
const header = item.json.headers['brievie-signature'] || '';
const parts = Object.fromEntries(header.split(',').map((p) => p.split('=', 2)));
const t = Number(parts.t);
if (!Number.isInteger(t) || Math.abs(Date.now() / 1000 - t) > 300) {
  throw new Error('signature too old or missing');
}
const expected = crypto.createHmac('sha256', secret).update(`${t}.`).update(raw).digest();
const given = Buffer.from(parts.v1 || '', 'hex');
if (given.length !== expected.length || !crypto.timingSafeEqual(given, expected)) {
  throw new Error('signature does not match');
}
const message = JSON.parse(raw.toString('utf8'));
return [{ json: message }]; // `delivery` comes from the signed body, never from a header
```

3. Drop a repeat on the body's `delivery` (for example with n8n's **Remove Duplicates** node across
   executions, or a lookup in your ticket system) before making a ticket.
4. Make the ticket with the `link`; it opens the letter in Brievie for whoever may read it.

## 11d. Koppelingen: Paperless-ngx

Brievie can hand letters to a Paperless-ngx you run yourself, as an archive next to Brievie.
An administrator adds it under Instellingen → Koppelingen with a name, the address and an API
key, and agrees to the address; nothing goes before that.

1. In Paperless, make a user for Brievie (for example `brievie`) with these rights: view and
   add documents; view and add correspondents, document types and tags; view tasks
   (`PaperlessTask`, so Brievie sees when Paperless finished). Without them a send fails with
   "Paperless staat Brievie dit niet toe". CI proves exactly this list.
2. Sign in to Paperless as that user, open **My profile** and make an **API auth token**.
3. In Brievie: Koppelingen → Paperless toevoegen. Brievie keeps the key sealed and never
   shows or logs it again. A new address needs the key again.

What goes: the file of the letter (the original, or a PDF of its pages), a title "<afzender>
– <datum>", the letter's date, the sender (as correspondent), the type, the labels and the
tag `brievie` (as tags). Not the text, the summary, the tasks or the persons. Paperless reads
the file itself (its own OCR), so what is on the page, a BSN included, is in Paperless. Who
may look in Paperless sees these letters: a private letter goes only when the member who
sends it says yes to that, never by a rule.

How it goes: a member chooses "Naar Paperless" on the letter page (or a rule with "Versturen
naar" does, for a confirmed letter). The `courier` process looks up or makes the names in
Paperless (made names match nothing automatically in Paperless), checks right before it
hands the file over that the letter may still go, and skips a file Paperless already has
(by its checksum). The letter page then shows "Wordt verwerkt in Paperless" until Paperless
finished, "In Paperless" (an administrator gets a link) or why it failed.

Tested against Paperless-ngx 3.5.1 (API version 10) in CI; another version may answer
differently. Paperless itself keeps a second copy of the same file when it is posted twice;
Brievie's checksum look-up prevents that for its own sends once Paperless has finished the
first copy (a retry while Paperless is still busy with it can still make a second one).

## 12. Not verified yet

Tested on GitHub's Linux runners (the `one-*` jobs, section 24, "Not verified yet") and, before
0.7.0, on a Mac with Docker Desktop: a restore on an empty machine, a restore with `--replace`,
retention with the real restic over one minute. Not yet proven on real hardware or over time:

- a remote destination (REST server or S3), for back-up and restore;
- a folder on a real external disk or NAS (exFAT, NTFS, Synology, btrfs), including the
  permissions of section 4 and `backup_init` (**Niet getest**);
- a large archive, and a restore that takes hours;
- a restore that is interrupted (a power cut) after the database was emptied,
  and a real database or file restore that fails at that point;
- retention over days and weeks, and a wrong clock;
- two installations on one destination, and `--replace` with another installation's
  back-up;
- `sweep_storage --delete` with real loose files, and a back-up that is "gemaakt,
  maar niet compleet";
- S3 with object lock, and a REST server in append-only mode in daily use.
- the n8n example of section 11c against a live n8n (whether n8n lower-cases header names,
  and the name of the raw body's binary field in your version).

## 13. Koppelen via een link

The page in the web interface where you pair the app gives a pairing code and a QR code,
and a link that opens the app (`brievie://server#…`). The link holds the
server's addresses and the fingerprint of its certificate authority, never the code.

What the app does with a link:

1. It asks first. Nothing is contacted until you tap "Server zoeken".
2. It then shows the address it found and asks for the eight-character code, which you
   type from the web page.
3. It proves it knows the code without sending it. The proof is bound to the
   certificate authority in the link or, when the link has no fingerprint, to the host
   name of a certificate that a public authority vouches for.

Without a fingerprint in the link the app keeps only the one address it just proved, not
the others in the link. Pairing by QR code works as before and is not affected by any of
this.

A phone that reaches the server through an address that is not in `BRIEVIE_PUBLIC_URLS`
and is not covered by the server's own certificate authority cannot pair from a link
("Open de Brievie-app"); five failed attempts make that code useless and a new one must
be made. A `.local` name, a `.lan` name or a private address binds only through the
server's own certificate authority: no public authority can vouch for those names.

## 14. Inviting someone

An admin opens **Leden** in the web interface and chooses **Iemand uitnodigen**. Nothing
needs configuring: no mail server, no settings. Brievie makes a link and a QR code. Send
the link yourself (a message, a mail you write) or show the QR code. The person opens it,
chooses a name, an e-mail address and a password, and is in. Someone who already has an
account on this server signs in with it instead.

- The link works once, for 7 days by default (1 or 30 days can be chosen), and only
  while the admin who made it is still an admin. **Open uitnodigingen** lists them; an
  admin can withdraw or renew one. Every link that does not work gives the same sentence
  ("Deze uitnodiging werkt niet meer. Vraag een nieuwe."): it never tells why.
- Brievie only stores a fingerprint of the link, so it cannot show it again: renewing
  makes a new link and the old one stops.
- An admin can fill in an e-mail address on an invitation. Then the link only works for
  that address. Brievie sends no mail and does not check that the person owns that
  mailbox: it only checks that the address typed equals the one on the invitation. Treat
  it as a typing check, not as proof of who somebody is.
- The page the person opens also says where their letters go, in one line: whether AI is
  off, on this network or on an outside service (and which, in which country). It also
  says whether an API key is stored there, never the key.

## 15. Roles, in three sentences

An **admin** (beheerder) does everything: invites and removes people, changes roles, sets
AI and exports, writes the rules and reads the log. A **member** (lid) scans, checks and
orders post and manages labels and persons. A **viewer** (meekijker) can only read. A
workspace always keeps at least one admin.

Until private post arrives (a later version), every member and viewer sees all post of
the workspace.

## 16. Removing someone, and what happens to their account and phone

An admin removes a member on **Leden**, or the member leaves a workspace (**Werkruimte
verlaten**). The post stays in the workspace for the others; their person is no longer
linked to an account. The member can export their own post first (section 19); after
leaving they can no longer.

If it was their last workspace, the account is switched off: their web sessions end,
their phones stop working, open pairing codes and reset links are removed, and the account
is no longer a server admin. Somebody who is invited again and
chooses "Ik heb al een account" with the account's own password gets it back, with the
role of the new invitation. A server admin must be appointed again (section 17).
When an account lives in more than one workspace, a removal only affects that workspace;
the phone keeps working for the others.

An admin who loses the admin role also loses what they made: their open invitations and
reset links stop.

**Reset link for a member.** On **Leden**, **Apparaten en sessies** an admin can make a
reset link for a member who forgot the password. The link works once, for 24 hours. It
ends every session of that account and unpairs their phones: they pair again. The member
sees a notice about it. Nobody makes a reset link for their own account. An admin can do
this only for an account that exists in no other workspace and is no server admin; for
those, a server admin does it.

## 17. The server admin

The server admin may read the server's log, and act on accounts that live in more than
one workspace. The person who sets up the server is the first one. The server always
keeps at least one active server admin: removing the last one is refused.

Appoint or remove one on the server (the account must exist and be active):

```sh
docker compose exec brievie brievie-manage set_server_admin --email naam@voorbeeld.nl
docker compose exec brievie brievie-manage set_server_admin --email naam@voorbeeld.nl --remove
```

If a server admin forgot their password and nobody else can reset it, choose a new one on
the server. It asks twice and never takes the password as an argument:

```sh
docker compose exec brievie brievie-manage reset_password --email naam@voorbeeld.nl
```

This ends every session and unpairs every phone of that account, and leaves a notice.
Both commands write the log (the actor is "Brievie").

A second workspace (another household, an organisation next to your own) is made only on
the server. `--kind` is `home` (Thuis: everyone sees all post) or `business`
(Organisatie: everyone sees their own post and that of their departments); the workspace
starts with that kind's values, as at installation:

```sh
docker compose stop brievie
docker compose run --rm brievie manage create_workspace --name "Bakkerij Jansen" \
  --kind business --admin-email naam@voorbeeld.nl
docker compose up -d
```

This is a one-off with its own database server, so Brievie is stopped for the moment it takes
(`brievie-manage` has no `create_workspace`: its list is closed, section 24).

When that address has an account, it becomes the workspace's admin. When it has none,
the command prints an invitation link for that address, once: send it to the person, who
becomes the first admin (the link works 7 days, and only while the workspace has no admin).
The server log gets `workspace_created`.

## 18. Sessions, devices and how long they last

- A web session ends after **14 days without use**, and after **90 days** whatever
  happens. Change that with lines `BRIEVIE_SESSION_IDLE_DAYS` and
  `BRIEVIE_SESSION_MAX_DAYS` under `environment:` of the compose file (whole days, at least 1;
  the first may not be larger than the second), then start it again (`docker compose up -d`). The new limits apply to a session
  from its next use.
- A paired phone stops working **180 days after it was last used** and answers like a
  revoked one: the app asks to pair again. Nobody loses a phone on the day of the update:
  the 180 days start then.
- **Waar je bent ingelogd** shows a member their sessions (browser, address, last use)
  and phones (with the app version) and lets them end any. An admin sees the phones of a
  member (to revoke one) and can end all their sessions, not read them.
- Changing your own password ends your other sessions and keeps your phone paired.

### Two-step verification

Everyone can switch it on under **Account → Beveiliging**: after the password Brievie asks
a code from an authenticator app (Microsoft Authenticator, Google Authenticator, the
Passwords app on an iPhone). Setting it up gives ten recovery codes, shown once: keep them
on paper or in a password manager. Paired phones keep working; pairing a new phone then
needs a sign-in with the code.

- **A server admin always needs it**, whatever the lines below say: a server admin's password
  alone must never reach the master key (the recovery sheet) or another account (a reset link,
  clearing a factor). The first admin sets it up as a step of the setup. Any other server admin
  has **14 days** from the later of the update that brought this rule and the day the account
  became a server admin (`brievie-manage set_server_admin`). In those days the admin gets a
  notice with the last day and a banner on every page, and a sign-in without the code can only
  set it up (and sign out); everything else answers "Zet eerst tweestapsverificatie aan". After
  the last day, signing in leads straight to setting it up, and the admin's paired phones stop
  until it is on. A server admin cannot switch their own two-step verification off (only move
  it to a new phone); when another admin clears it, the 14 days start again. Clearing it on the
  server (below) gives no new days: the next sign-in sets it up.
  **A new factor waits a day** before the recovery sheet, a reset link for someone else,
  clearing someone else's two-step verification, pairing a phone, and anything done to another
  server admin (ending their sessions, revoking their devices, changing their role, removing
  them from a workspace): for 24 hours after a server admin sets it up or moves it to a new
  phone, those answer "Je tweestapsverificatie is nog geen dag oud" with the moment it can.
  After that, sign in again with the code (or type the password and code again where the page
  asks). Revoking one of your own devices from the web waits the same way; a phone can always
  sign itself off. One exception: right after a fresh install, the setup's own session pairs
  the first phone and prints the recovery sheet at once. This holds while it is the only server
  admin and its two-step verification was set up during the setup. A new sign-in waits the day
  as usual.

  **Somebody set up two-step verification on an admin account?** Every other server admin gets
  a notice, and the account itself gets one that cannot be dismissed for 7 days. The
  account's paired phones get the same sentence in `getMe` (`security_alert`), once the app
  shows it. Then do both: **clear the factor** (another server admin, under Mensen, or on the
  server with `clear_second_factor`) **and set a new password** (a reset link from another
  server admin, or `reset_password` on the server). Clearing a server admin's factor stops
  its password already, so whoever had the password cannot simply set up a factor again. It
  also revokes the open invitations and reset links that account made since the factor was set
  up. Check **Mensen** for members who joined in those days.

  **With one server admin** the only notice goes to that account, where the person who set the
  factor up is signed in. The signal you get is that you were signed out and that signing in
  now asks a code you do not have. Do not wait: on the server, run `clear_second_factor` and
  then `reset_password` for your address. Brievie has no mail or other channel to warn you
  outside the server; with two server admins, the other one is warned.
- **Require it** for the server admins or for everyone with two lines under `environment:` of
  the compose file, then start it again (`docker compose up -d`):

  ```yaml
  BRIEVIE_REQUIRE_SECOND_FACTOR: "server_admins"   # none (default), server_admins, everyone
  BRIEVIE_SECOND_FACTOR_GRACE_DAYS: "7"            # 0-30 days to switch it on
  ```

  From then on whoever must have it gets a notice with the last day; after that day,
  signing in leads straight to setting it up, and sessions without the code end within an
  hour. The server's start warns (`brievie.W004`) while no server admin has it on.
- **The server's clock must be right**: codes are checked against it (half a minute either
  side). Synology and most NAS boxes keep it right with NTP by default (**Niet getest**); check it on a
  plain Linux server (`timedatectl`). A server admin sees a warning in the web interface
  when the clocks differ more than 30 seconds.
- **A lost phone.** With a recovery code: sign in with it, then **Beveiliging → Nieuwe
  telefoon**. Without one: an admin clears it under **Mensen → the member → Apparaten en
  sessies → Tweestapsverificatie wissen** (the same rule as a reset link: a server admin
  for anyone, a workspace admin only for a member of that workspace alone who reads no
  private post there). That ends the member's sessions, by default unpairs their phones,
  and leaves a notice. A server admin who is locked out clears it on the server, with Brievie
  stopped (a one-off with its own database server; `brievie-manage` has no
  `clear_second_factor`, section 24):

  ```sh
  docker compose stop brievie
  docker compose run --rm brievie manage clear_second_factor --email naam@voorbeeld.nl
  docker compose up -d
  ```

  Add `--keep-devices` only when the lost phone had no paired app. The log records it
  with "Brievie" as the actor.
- **What it does not stop.** Someone who knows your password can keep your second step
  locked by typing wrong codes (from 15 minutes up to a day at a time). You see a notice
  after you sign in ("Iemand heeft ... met jouw wachtwoord geprobeerd in te loggen"):
  change your password then; until the lock ends a recovery code does not help either,
  so an admin can clear the factor for you. And after a grace period, signing in with
  only the password leads to setting a factor up: whoever has the password could enrol
  their own phone before you do. So keep the grace short, and tell people to switch it
  on during it.
- **A paired phone after the grace.** While the rule asks it and the account has no
  factor after the grace period, the account's phones answer "Stel eerst
  tweestapsverificatie in op de webinterface." (they are not unpaired: once it is set up
  on the web they work again), and no new phone can be paired.
- **From outside it is required.** With `BRIEVIE_PUBLIC_WEB=true` (section 25), signing in
  to the web interface through the public address always needs the code. An account
  without two-step verification cannot sign in there: it gets the same answer as a wrong
  password ("... of tweestapsverificatie staat nog niet aan ..."), counted the same, so the
  answer never tells whether the password was right. Switch it on at home or through the
  VPN first. The same holds for setting up the server, accepting an invitation and a reset
  link: for an account without two-step verification they work only at home or through the
  VPN (the link stays usable), and a web session that began at home without the code does
  not count outside. Home and VPN are unchanged. So an invitation or reset link always
  carries the home address (or the server's own VPN name), also with `BRIEVIE_PUBLIC_WEB`
  on (0.9.6); the invitation window then says the link works only on the home network.

## 19. The log and the member export

**The log (Logboek).** Brievie records who did what: sign-ins and failures, password
changes, devices paired, revoked and expired, invitations, roles, removals, settings,
exports. It holds names of people and devices and the address a request came from, never
the content of a letter, a label or rule name, a token or a password. Admins read their
workspace's log under **Logboek** (with filters and a CSV file); server admins read the
server's. The rows cannot be changed or deleted by Brievie itself. They are removed
at night once older than `BRIEVIE_AUDIT_RETENTION_DAYS` (default 365, at least 90; a lower
number stops Brievie from starting). A back-up holds the log like the rest of the database.
The CSV file has the newest 10,000 rows at most and says so when it is cut short.

**The container log is English (0.9.7).** What Brievie writes to the container log
(`docker compose logs brievie`, the log in your Docker tool) is English, whatever language you
use Brievie in: the start block, refusals (`refused:*`) and their sentence, the health check,
the back-up and parser lines, the setup code (`Setup code: ...`) and the output of
`brievie-manage` and `docker compose run --rm brievie ...` commands, `reset_password` and
`prepare_setup_token` included. One language is easier to search for and to ask about. The web
interface, the app, e-mail and the recovery sheet stay in your language. Older versions wrote
these lines in Dutch; a quote from before 0.9.7 (such as `Installatiecode: ...`) is the same
line in English now. The log (Logboek) above is a page in Brievie, not this log.

**The export (Mijn post exporteren).** A member can download a ZIP with their own post:
a photo of every page, a data file and a short readme. It is made on request, kept for 24
hours, one per member and workspace. It is sealed on the server and not in the back-up;
once downloaded it is an ordinary unencrypted file, and the BSN is visible on the page
photos. An admin can switch exporting off for the whole workspace (**Instellingen**; off
by default in a business workspace). The export needs the document volume at
`/data/documents`, which is the default; an install with another storage folder cannot
export.

## 20. The AI autopilot

An administrator of a workspace can let the AI put letters under persons and labels, and
confirm them, without a person checking first (the page **AI en privacy**, "Automatisch
verwerken"). It is off by default in every workspace. Confirming also needs "Taken en termijnen",
"Betaalgegevens" and "Personen herkennen" on that page to be on, and during a pause of the AI the
autopilot does nothing. A letter without a task that has a date is never confirmed by itself.
`BRIEVIE_AI_AUTOPILOT_ALLOWED` (a line under `environment:`)
is the server's permission; its default is `true`. Set it to `false` to forbid the autopilot on this
server: no workspace can switch it on (the API answers 409 `ai_autopilot_forbidden`), and
the pipeline applies nothing automatically, also where a switch is stored as on. Letters
then wait for a person, as before. Start the file again (`docker compose up -d`) after changing it.
It is a setting for the whole server: a single workspace cannot be forbidden yet.

While it is `false`, an administrator still sees a switch that is stored as on and can
switch it off (not on). When you set it back to `true`, switches that were stored as on
work again at once, without a new agreement. If that is not what you want, switch them off
in each workspace first (page **AI en privacy**), while the server still forbids the autopilot.

## 21. Updating

Brievie is published as one image per release, `ghcr.io/stijnvandepol/brievie:X.Y.Z`
(amd64 and arm64). There is no `latest`: the compose file names the version, and **you update by
changing that number**. There is no `./brievie` any more (it ended with 0.6.0; 0.7.0 refuses a
jump from before 0.6.0, below).

### Versions

Brievie has version numbers (`0.6.0`, `0.7.0`, …), one git tag `vX.Y.Z` per release. What
changed is in `CHANGELOG.md`, in Dutch. Read it before you update, and the part **Voor je
bijwerkt** first when a version has one: that is where a release asks something of you.
`/api/v1/health` shows the version that runs (`server_version`). Nothing updates by itself: an
update only happens when you type it (or when your Docker tool is told to update the stack).
Brievie never contacts anyone to look for a new version, so it does not tell you either. To hear
of one, watch the repository on GitHub (**Watch > Custom > Releases**) or follow the feed
`https://github.com/stijnvandepol/Brievie_host/releases.atom`. Security fixes are under
**Beveiliging** in the release notes. A new PostgreSQL 18
minor (a security or bug fix) reaches you only as a new Brievie version, because PostgreSQL is
in the image; the release notes say "PostgreSQL 18.N: security and bug fixes".

### How an update goes

Change the version in the `image:` line and start again (`docker compose up -d`, or update the
stack in your Docker tool). Before anything changes, Brievie checks: no **step back** and no
data of a newer version, no jump past `min_upgrade_from` ("Werk eerst bij naar ..."), the same
PostgreSQL major version, a compose file this image accepts, and enough free space. Then it
makes the database read-only for every other session, the keeper makes the back-up
`pre-update-<version>` (to your folder at `/backup`, or without one to the volume
`update-backup`), restic reads part of it back, and only then the migrations run, the version
is recorded and the database is writable again. Brievie is away from the freeze until the
migrations are done: for as long as the back-up and the migration take. On a NAS with a large
archive that can be many minutes; the container shows "starting" meanwhile (section 22).

- **With a back-up destination** (section 4), the safety back-up is made there, named
  `pre-update-<version>`, kept 30 days.
- **Without one**, it makes an **emergency copy** (noodback-up) in the Docker volume
  `<project>_update-backup` (`brievie_update-backup` for a default install). It holds only
  the newest one (each update replaces it), takes about as much space as one compressed
  copy of your data, and **lies on the same machine**: it is a way back from a failed
  update, not a back-up. To free the space, remove it when no update is unfinished:
  `docker volume rm brievie_update-backup`. `docker compose down -v` (or `--volumes`)
  removes it too, together with all your data.

### A refusal changes nothing

**A refused update changes nothing, and the container stays up without services.** It does not
restart again and again: it stays up, idle and *unhealthy*, nothing answers (the iPhone sees
that the server cannot be reached), and `docker compose logs brievie` has the reason as one
Dutch sentence. Put the old version number back and start again: the same server comes back.
A refusal never leaves a PostgreSQL process running. The refusals, by the word that the health
check and the status file show (`refused:<word>`):

| Word | What it means | What to do |
| --- | --- | --- |
| `jump_too_large` | the version you came from is older than `min_upgrade_from` (0.7.0: 0.6.0) | the sentence names the version to go to first; update to that one, then again |
| `compose_too_old_one` | the file is one this image does not accept: the 0.6.0 file with only the number raised, or the nine-service file | take the file of section 24 and carry your values over (section 24a) |
| `data_without_keys` | there are data but no keys in the vault (a `./brievie` install, or a lost `secrets` volume) | section 24a, "From a `./brievie` install", or `import-keys` with the key of your recovery sheet |
| `adopt_needed` | data without a recorded version | add `BRIEVIE_ADOPT_VERSION: "<the version that ran>"` (below) |
| `pgdata_read_only` | `pgdata` is mounted read-only (a kept `:ro` of the 0.6.0 file) | remove the `:ro` |
| `pgdata_layout_unknown`, `postgres_major_differs` | the database is not at `18/docker`, or is another major version | not supported by 0.7.0; restore a back-up onto a new installation |
| `pgdata_owner_differs` | `pgdata` does not belong to uid 999 with mode `0700` | Brievie never takes over a directory that is someone else's; look at who changed it |
| `database_missing` | `pgdata` is empty but Brievie's data exist: letters in `documents`, or the marker `database-initialised` in `backup-config` (written by the `initdb` of a start, or by the first start that claims a database it found, after the checks and the back-up; never by a refused start). Another project name or a removed `pgdata` volume looks like this | find the right volume; only `restore_install` may make a new database next to existing data |
| `database_in_use` | another Brievie server (or a one-off) uses the data | stop it first |
| `old_database_running` | the `postgres` container of the 0.6.0 file still runs | `docker compose up -d --remove-orphans`, or remove that container in your Docker tool |
| `external_database_unsupported` | `BRIEVIE_DATABASE_URL` is set | remove it: an external database is not supported in 0.7.0 |
| `locale_missing` | a database was made with a locale the image lacks | restore a back-up onto a new installation |

Every refusal comes with its own Dutch sentence in the log; the word is the same.

**An update that was interrupted** (a power cut, `docker compose stop`): if it stopped during
the back-up, no migration ran: start again, or put the old version number back (that also makes
the database writable again). If it stopped while migrating, the next start finishes the update
on its own back-up `pre-update-<version>`.

### When an update fails: the way back

**A failure after a migration began** leaves the database read-only and prints the way back in
the log. Put the old version number in the file, then type, one by one (these are the commands
`brievie` prints; a test keeps them equal):

```
docker compose stop brievie
docker compose run --rm brievie restore_install pre-update-<version> --replace
docker compose up -d
```

`up -d`, not `start`. Without a back-up folder or a remote address of your own the restore reads
the emergency back-up in the volume `update-backup` by itself. Migrations are never reversed:
the way back is always the back-up from before the update. Anything that arrived after it is
not in it, which is why the update freezes the database before it backs up. The first
update from 0.6.0 has a longer way back (section 24a, "The way back").

**A first start that was stopped while it migrated** leaves data without a recorded version. The
next start refuses: "There is data, but it is not recorded which version it belongs to." As that
sentence says: when the version in the image line is the one that ran, add
`BRIEVIE_ADOPT_VERSION: "<that version>"` under `environment:` and start again. As with every
adoption, Brievie makes the back-up `pre-adopt-<version>` before it changes anything. The line
may go after the first good start. This case is not proven in CI.

### Not (yet) done by an update

- **A new PostgreSQL major version.** A release that moves to one says so in "Voor je bijwerkt";
  until the upgrade path exists (a later release) the start refuses it (`postgres_major_differs`).
- **Your own image:** update by hand.
- **From before 0.6.0.** 0.5.x in any form first goes to 0.6.0 (its documented move, in the
  0.6.0 release), then to 0.7.0.

### On a NAS

- PostgreSQL is not published on the machine at all: it has no network port, only a unix socket
  inside the container.
- The https port is 8443 in the file; a NAS that uses 443 itself needs no change. There is no
  http port in the file. **Niet getest** on a Synology.
- The documents live in Docker volumes (section 11); an update does not move them.

### Not verified yet

Proven on GitHub's Linux runners by the `one-*` jobs (section 24, "Not verified yet"): an update
to a next version, refusals that change nothing and come back with the old number, a failing
migration and the printed way back typed literally. Not yet proven: an update on a real NAS or
Raspberry Pi (a large archive makes the back-up long), an update interrupted by a power cut on
real hardware, an update with a remote destination, and two releases in a row over months.

## 22. A container that is slow or seems stuck

- **"starting" for a long time.** The health check says "starting" while the start works
  (at most the first nine minutes) and "healthy" when Brievie is ready: the api answers and PostgreSQL, Caddy, the worker, the
  keeper and intake all run, Caddy completes a TLS handshake on its own port, and the worker
  has written its heartbeat in the last five minutes (a service that is down or keeps
  restarting, a Caddy that does not answer, or a worker that has been up for more than five
  minutes without a recent heartbeat makes it "unhealthy"; the heartbeat is a file the worker
  touches every 30 seconds, also while it works on a long letter).
  A first start, or an update with the emergency back-up of a large archive on a NAS disk,
  takes minutes. While the check, the back-up or the migrations still work, the container
  stays out of "unhealthy" after those ten minutes too (up to six hours), so that a tool that
  restarts unhealthy containers does not kill an update halfway; it then says "healthy" before
  Brievie answers, so judge by the log. When nothing works on the start any more (a failed
  migration) it is "unhealthy" again. Read `docker compose logs brievie`: it says what the
  container does. A start that was refused or failed, or an api that keeps restarting (a
  setting it refuses), is "unhealthy" within about half a minute (0.9.4; before, it stayed
  "starting" for those ten minutes).
- **"unhealthy", nothing answers.** A refusal (section 21): the log has the reason as one Dutch
  sentence, the container is idle and changes nothing. Fix the cause or put the old version back.
- **`docker compose stop` takes a minute and more.** On purpose: the worker and the keeper
  get 60 seconds to finish their job, and PostgreSQL gets a clean (fast) shutdown, which writes
  a checkpoint on a slow disk. A job that is still busy after 60 seconds is cut off, a long
  back-up too: the next start picks it up again, but the back-up starts over (restic keeps
  what it already uploaded). The file says `stop_grace_period: 100s`; keep that line. A stop
  that Docker cuts short is a crash for PostgreSQL: the next start recovers, and no committed
  letter is lost.
- **Letters fail with `ai_address_refused` in the log.** You use an AI on your own network, and
  its address leads to the internet (or to nothing at home that Brievie may use). Nothing was
  sent. The letter and the send log on the page **AI en privacy** say so too. Give the AI service a
  private address in your DNS, or type its IP address (`http://192.168.1.20:11434/v1`) on that page.
  A Tailscale address (`100.64.0.0/10`) and a name with only a public IPv6 address are refused too,
  also when the device stands in your home. Then press **Opnieuw proberen** on each letter.
- **An upload stops halfway on a very slow connection.** Two limits. Caddy ends an upload that,
  after its first minute, brings in less than 8 KiB a second on average (64 kbit/s), and any other
  request body after 30 seconds under the same rate; a header must arrive within 15 seconds. And an
  upload that takes longer than 15 minutes fails in the database: the largest one (32 MiB) needs about
  36 KB a second, a smaller one less. Send fewer pages at a time, or use a faster connection.
- **A limit on the container's memory (advice).** The compose file sets none, so when Brievie uses
  all memory, the whole machine suffers. On a machine that does more than Brievie, add
  `mem_limit: 2g` under the service `brievie`. Not less: reading one PDF may take up to 1.5 GB, and
  the files in `/run` and `/tmp` count too. Above the limit Docker stops a process or the container,
  and it starts again. **Niet getest** on a NAS. Some Synology kernels do not support the limit;
  Docker then says so when it starts.
- **The pull is stuck.** Docker, not Brievie: `docker pull ghcr.io/stijnvandepol/brievie:<version>`
  shows whether Docker itself answers (on a Mac, restart Docker Desktop).

## 23. The trash, and what "definitief verwijderen" means for back-ups

A member moves a letter to the trash with **Verwijderen** on the letter. It stays in the
**Prullenbak** for 30 days and can be put back (**Terugzetten**); after that Brievie removes
it for good, within the hour (a job at 41 minutes past each hour). An admin can do it
earlier: **Definitief verwijderen** for one letter or **Prullenbak legen** for all letters
in the trash that the admin can see. A private letter the admin may not read stays until
its 30 days are over. Purging only works in the web, not with the app.

"Definitief verwijderen" removes the letter from Brievie for good: its scanned pages, its
text and its tasks. **A back-up made earlier still holds it** until that back-up expires.
With the current retention (section 6) that is up to a year, for the monthly snapshots.
Restoring such a back-up brings the letter back. If a letter must really be gone from
every copy, that is only certain once the last back-up that holds it has expired.

Brievie does not watch a retention term yet, for example the fiscal duty to keep invoices
for seven years. Mind that yourself before you purge a letter early. The check for it will
hook in at one place (`apps.documents.retention.check_removal`).

The purge waits while a back-up or restore runs and goes on at the next hour. A letter
whose files cannot be removed (for example a permissions problem on the document volume)
stays hidden and is tried again every hour; the worker's log names its id.

## 24. Installing with only a compose file

From 0.7.0 Brievie is **one container**: the `brievie` image runs the api, the worker, the
back-ups, the scan folder, Caddy **and PostgreSQL 18**, each as its own Linux user. One file, no
git checkout, no script: paste it into your Docker tool, or save it as `docker-compose.yml` and
type `docker compose up -d`. The file is `deploy/brievie/docker-compose.yml` at the tag of the
release, shown in full below. It pulls one image of Brievie, `ghcr.io/stijnvandepol/brievie`,
for `amd64` and `arm64`, published with every release as `brievie:X.Y.Z`. There is no `latest`
tag: the file always names the version.

Every release also attaches this file as `brievie-compose.yml`: one download from the release
page on GitHub, already on that release's version, without a checkout. Save it as
`docker-compose.yml` (or start it with `docker compose -f brievie-compose.yml up -d`).

Needs: Docker with Compose v2 (the file is tested on 2.20.2 and on the version of a GitHub
runner), about 4 GB free, and a fixed name or IP address for the server. One server per Docker
host: the project is called `brievie`; never start two Brievie files on the same volumes.

Portainer (Stacks, Add stack, Web editor), Synology Container Manager (Project, Create, paste
the file) and Unraid's Compose plugin should take the file as it is. **Niet getest:** nobody
has tried them yet ("Not verified yet" below).

An installation of 0.6.0 moves to this file in section 24a. The nine-service file of 0.5.0, the
`./brievie` wrapper and the two containers of 0.6.0 are gone from 0.7.0; their data move over
(section 24a), the old files do not run with this image.

### The file

```yaml
name: brievie

# Explained in docs/SELFHOST.md, section 24; a Synology (DSM 7) uses brievie-compose-parser.yml.

x-hardening: &hardening
  restart: unless-stopped
  read_only: true
  cap_drop:
    - ALL
  security_opt:
    - no-new-privileges:true
  logging:
    driver: json-file
    options:
      max-size: "10m"
      max-file: "3"

services:
  brievie:
    image: ghcr.io/stijnvandepol/brievie:0.10.4
    ports:
      - "${BRIEVIE_PORT:-8443}:8443"
    environment:
      # A fixed IP address or a name your network knows; the example name is refused.
      BRIEVIE_HOSTNAME: "${BRIEVIE_HOSTNAME:-verander-mij.local}"
      BRIEVIE_HTTPS_PORT: "${BRIEVIE_PORT:-8443}"
      # Empty = not set: code in the log, home only.
      BRIEVIE_SETUP_TOKEN: "${BRIEVIE_SETUP_TOKEN:-}"
      BRIEVIE_PUBLIC_HOSTNAME: "${BRIEVIE_PUBLIC_HOSTNAME:-}"
      BRIEVIE_PUBLIC_WEB: "${BRIEVIE_PUBLIC_WEB:-false}"
      # "true" only on Docker Desktop or rootless Docker, never with a public name or open port.
      BRIEVIE_TRUST_DOCKER_GATEWAY: "${BRIEVIE_TRUST_DOCKER_GATEWAY:-false}"
      BRIEVIE_BACKUP_AUTO_INIT: "true"
      BRIEVIE_COMPOSE_REVISION: "3"
    volumes:
      - secrets:/vault
      - pgdata:/var/lib/postgresql
      - documents:/data/documents
      - backup-config:/data/backup-config
      - caddy-data:/caddy-data
      - caddy-authority:/data/authority
      - update-backup:/update-backup
      # Back-ups on another disk: remove the #.
      # - ${BRIEVIE_BACKUP_DIR:-/volumeUSB1/usbshare/brievie}:/backup
      # - /volume1/brievie-scan:/scan
    <<: *hardening
    stop_grace_period: 100s
    tmpfs:
      - /run:exec,mode=0755,size=2g
      - /tmp:mode=1777,size=512m
    cap_add:
      - CHOWN
      - DAC_OVERRIDE
      - FOWNER
      - SETUID
      - SETGID
      - KILL
      - SETPCAP

volumes:
  secrets:
  pgdata:
  documents:
  backup-config:
  caddy-data:
  caddy-authority:
  update-backup:
```

The file holds only what runs (0.9.5): at the top of the `brievie` service what you fill in
(0.9.7: the settings almost everyone changes, the table "What you fill in" below), then the
volumes with a prepared back-up line, then the hardening of the container: one shared block
`x-hardening` that the service takes over with `<<: *hardening`, and the few lines of its own
(section "Why each hardening line is there" below). The other settings are not in the file:
they are the table "Optional settings" below, each a line you add under `environment:`. The
fill-in values are variables with a default, such as `${BRIEVIE_HOSTNAME:-verander-mij.local}`
and `${BRIEVIE_PORT:-8443}`. A pasted stack has no `.env` next to it, so the default after `:-`
is what runs: change it in the line itself. **An empty value is not set**: `"${BRIEVIE_SETUP_TOKEN:-}"`
means no own code, `"${BRIEVIE_PUBLIC_HOSTNAME:-}"` no public name. With `docker compose` you
can also put the same names (`BRIEVIE_HOSTNAME=...`, `BRIEVIE_PORT=...` and the others of the
table) in a file `.env` next to the compose file (`deploy/brievie/.env.example` shows it);
Portainer takes the same names as the stack's environment variables (**Niet getest**; a
Synology's Container Manager takes a `.env` too, **Niet getest**). The `.env` is not attached to
the release: the file works without it. The port variable is `BRIEVIE_PORT` (the machine's
side); `BRIEVIE_HTTPS_PORT` of section 25 is set from it, so do not put that one in the `.env`. Everything below explains its lines.

### When it does not start

`docker compose logs brievie` says why (in Container Manager: the container's log,
**Niet getest**). Once the
start has passed its checks it writes one block (0.9.3): the address, how to get an
installation code, whether this machine reads letters in the container (a kernel without
seccomp filters, often a Synology, needs the file of section 24b; **Niet getest**; since 0.9.6
the start tries the parser's filter itself, as the parser does, and then also writes the English
line `no socket filter on this kernel; letters are not read with this compose file`) and the state of the back-up
folder. While the start is refused or failed, the health check (built into the image, no line
in the file) says the state and where the reason is.

An empty back-up folder is given to Brievie's uid 10001 at the start (the folder itself, never
what is in it, one line in the log with the uid it had): one that Docker made (owned by root)
always, and since 0.9.6 one a user of the machine made (a shared folder of a NAS, say uid 1026;
**Niet getest** on a Synology) when it is not on the disk of Brievie's data, the same check as the
back-up's own. A folder that holds anything is left as it is; when Brievie cannot write in it,
the start says the uid and the command (`sudo chown -R 10001:10001 <your back-up folder>`).

**A fixed network** (for a firewall rule that names the container's addresses, **Niet getest**
on a NAS): add this at the end of the file. Brievie reads its gateway from the network itself,
so any private range works; pick one no other network on the machine uses.

```yaml
networks:
  default:
    ipam:
      config:
        - subnet: 172.30.50.0/24
```

### What you change

You fill in the lines at the top of the `brievie` service; everything else has a safe default,
and the hardening you leave alone. Brievie starts with the name filled in alone.

### What you fill in

Each line is in the file (0.9.7), with its default; change the value in the line itself or set
the name in a `.env` next to the file. An empty value is not set.

| Line | Default | What it is | When you change it |
|---|---|---|---|
| `BRIEVIE_HOSTNAME` | `verander-mij.local` (refused) | The name or IP address your iPhone uses for the server: a fixed IP address or a name your network knows. | Always, before the first start. |
| `BRIEVIE_PORT` | `8443` | The port of your machine (the left number of `ports`); it also sets `BRIEVIE_HTTPS_PORT`, so the two cannot differ, and it is part of the address in the QR code. There is no http port: use `https://<name>:8443`. | When 8443 is taken. A Synology keeps 80 and 443 for itself; 8443 is free there (**Niet getest**). |
| `BRIEVIE_SETUP_TOKEN` | empty (a code in the log) | Your own installation code, 16 characters or more; make one with `openssl rand -hex 12` (24 characters). An example value (`verander-mij...`, `changeme`, too few different characters) is not used: the code is then in the log and the log says why. After the setup the code does nothing. | When you want to choose the code before the first start instead of reading it from the log. |
| `BRIEVIE_PUBLIC_HOSTNAME` | empty (home network only) | The public name of your own tunnel or reverse proxy, only the name, no `https://` (section 25). | When you want to use the app away from home without a VPN. |
| `BRIEVIE_PUBLIC_WEB` | `false` (the app only) | `"true"`: the web interface on the public name too, sign-in with two-step verification only. | Only with a public name, when you want the web interface from outside. |
| `BRIEVIE_TRUST_DOCKER_GATEWAY` | `false` | `"true"`: Docker's own gateway address counts as home. Docker Desktop (Mac, Windows) and rootless Docker hide every visitor behind that address, so without it the web interface answers "Alleen de app" even at home. | Only on Docker Desktop or rootless Docker, when no port of the computer is forwarded from the internet; **never** together with `BRIEVIE_PUBLIC_HOSTNAME` (every visitor would count as home). |
| `BRIEVIE_BACKUP_AUTO_INIT` | `true` | The start prepares an empty back-up folder once, when it is on another disk than the data and no back-up destination was ever prepared here (0.9.8: an empty folder after an earlier one, such as an unplugged disk, is refused); never a folder that holds anything. Without a folder at `/backup` it does nothing. | `"false"` when you prepare the folder yourself (`brievie-manage backup_init`). |
| `BRIEVIE_BACKUP_DIR` | empty (the line has a `#`; `/volumeUSB1/usbshare/brievie` in it) | The back-up folder on another disk, mounted at `/backup` once you remove the `#` of the prepared line in `volumes`. | Advised, once you have a folder on another disk (a USB disk, another volume); see below. |

**The back-up folder** stays off until you remove its `#` (DECISIONS 2026-12-18): a folder that
is mounted is the destination of every back-up, also the one before an update. A default folder
next to the compose file (or a Docker volume) is on the disk of the data: Brievie refuses to
prepare it there, and a mounted folder that is not prepared stops every update. Without the
line the back-up before an update goes to the volume `update-backup` and keeps working. So:
remove the `#`, put your folder on the left (`- /volumeUSB1/usbshare/brievie:/backup`, or set
`BRIEVIE_BACKUP_DIR`), and the start prepares it (`BRIEVIE_BACKUP_AUTO_INIT`). Its owner becomes
uid 10001 (section 4); a folder that holds anything is left as it is
(`docker compose exec brievie brievie-manage backup_init`, section "Back-ups without a
terminal"). Brievie writes nothing into a folder it did not prepare itself. On a Synology it is a
shared folder with write permission for uid 10001 (**Niet getest**). A relative path (`./backup`)
is relative to the compose file for `docker compose`; Portainer resolves it inside its own data
folder (**Niet getest**), so give a full path.

The settings most people never need are the table "Optional settings" below, grouped: away
from home (`BRIEVIE_TRUSTED_PROXIES`, `BRIEVIE_VPN_HOSTNAME`; section 25), the upload limit, back-ups (`BRIEVIE_BACKUP_HOUR`, `BRIEVIE_BACKUP_REPOSITORY`),
two-step sign-in, the AI autopilot, the audit log and the scan folder's group. Add the line
under `environment:` to use it (up to 0.9.4 they were lines with a `#` in the file itself).
**Never put Docker's own gateway address in `BRIEVIE_TRUSTED_PROXIES`** (section 25, "Own
reverse proxy"); a tunnel on the same machine may leave it out. `BRIEVIE_TRUST_DOCKER_GATEWAY`
is in the file, off (0.9.9): with a public name it would count every visitor as home, so it is
for Docker Desktop alone.

- **A scan folder** (optional, section 11b): remove the `#` of the prepared line
  `- /volume1/brievie-scan:/scan` in the `volumes` list. The group that may use it is `100`
  (`users`); another group goes in a line `BRIEVIE_SCAN_GID: "<gid>"` under `environment:`.
  Only the `intake` process gets that group;
  the api, the worker and Caddy cannot read the folder unless it is open to everyone. On a
  Synology it is a shared folder for the group `users` (**Niet getest**).
- **The version** in the `image:` line. Change it only to update (section 21).
- Do not change `BRIEVIE_COMPOSE_REVISION`: it says which form of the file this is, and Brievie
  refuses a file of another form (section 21).

Every other setting (section 4, section 25 and its table of variables, such as the user name
and password of a remote back-up) works as a line under `environment:`, for example
`BRIEVIE_BACKUP_HOUR: "3"`. A `.env` file next to the compose file sets only the variables of
the table "What you fill in"; everything else is a line in the file itself, so one file says
all of it.

### Optional settings

Each is a line under `environment:` of the `brievie` service, for example
`BRIEVIE_BACKUP_HOUR: "3"`; without the line the default holds. Every variable, with the
process that reads it: section 25, "Every variable of `deploy/.env.example`". A value that
cannot work (an hour of 25, a word where a number goes, "ja" for `true`) stops the start at
once (0.9.6): the health check says `refused:setting` and the log has one line per setting with
what it may be (never the value). Nothing has changed then; fix or remove the line.

| Setting | Default | What it does |
|---|---|---|
| `BRIEVIE_TRUSTED_PROXIES` | none | The address(es) your reverse proxy or tunnel connects from, CIDRs separated by spaces, for example `"192.168.1.5/32"`. **Never Docker's own address** (often 172.x.0.1). A tunnel on this same machine may leave it out. |
| `BRIEVIE_VPN_HOSTNAME` | none | The server's own VPN name, when the VPN runs on this server (Tailscale on a NAS), for example `"nas.tail1234.ts.net"`. |
| `BRIEVIE_MAX_UPLOAD_BYTES` | `33554432` (32 MB) | The largest scan upload in bytes; behind Cloudflare at most 100 MB (`"100000000"`). |
| `BRIEVIE_BACKUP_HOUR` | `2` | The hour of the nightly back-up, for example `"3"`. |
| `BRIEVIE_BACKUP_REPOSITORY` | none (the folder `/backup`) | A restic REST server or S3 instead of a folder, for example `"rest:https://backup.example.nl/brievie"`; its user name and password: section 4 and the table of section 25. |
| `BRIEVIE_REQUIRE_SECOND_FACTOR` | `none` | Who must use two-step sign-in: `none`, `server_admins` or `everyone`; a server admin always needs it. |
| `BRIEVIE_AI_AUTOPILOT_ALLOWED` | `true` | `"false"`: no workspace may switch the AI autopilot on. |
| `BRIEVIE_AUDIT_RETENTION_DAYS` | `365` | Days the log of who did what keeps its rows, at least 90. |
| `BRIEVIE_SCAN_GID` | `100` (`users`) | The group that may use the scan folder, when you mount one at `/scan`. |

### Why each hardening line is there

The block `x-hardening` and the service's own lines below `<<: *hardening` keep a letter that
was crafted to attack Brievie, or a fault in it, inside the container. Leave them as they are:
each removed line gives a process more than it needs, and Docker's own defaults give more than
Brievie uses.

- **`restart: unless-stopped`**: Brievie comes back after a reboot or a crash of the container,
  not after you stopped it yourself. A start that was refused does not loop: the container stays
  up, idle, and says why (section 21).
- **`read_only: true`**: nothing in the container can change its own programs. Brievie writes
  only into its volumes and the two `tmpfs` folders.
- **`cap_drop: ALL`**: the container starts without any of Docker's default capabilities (such as
  raw network sockets or changing file owners anywhere).
- **`cap_add`** (the `brievie` service: `CHOWN`, `DAC_OVERRIDE`, `FOWNER`, `SETUID`, `SETGID`,
  `KILL`, `SETPCAP`): only what the start needs to set the owners of its volumes and run each
  process as its own user; the start gives them up before any service runs (`SETPCAP` is the
  second wall that lets it drop them for good). The `parser` service has only `SETUID`, `SETGID`
  and `KILL` (section 24b).
- **`security_opt: no-new-privileges:true`**: no process can gain rights later through a
  set-uid program.
- **`logging`** (`json-file`, `max-size: "10m"`, `max-file: "3"`): the log rotates, so it never
  fills the disk (at most 30 MB per container).
- **`stop_grace_period: 100s`**: Docker waits long enough for every process and PostgreSQL to stop
  cleanly (at most 88 s) before it kills them.
- **`tmpfs`** (`/run` 2 GB, `/tmp` 512 MB, both bounded): the only writable folders outside the
  volumes, in memory and gone after a restart; bounded so that a file taken over cannot fill the
  host's memory.

Docker Compose reads the anchor (`&hardening`) and `<<:` itself; `docker compose config` shows the
same services as the files of 0.9.4, which wrote every line out (CI compares them). A Synology's
Container Manager reads them too (the owner's NAS runs the compact form of section 24b);
Portainer: **Niet getest**.

### First start

1. Paste or save the file, change what you need, start it (Deploy, Create or
   `docker compose up -d`).
2. Wait a minute. The first start makes the keys and the database.
3. Open `https://<your name>:8443`. The certificate warning is expected (README, "The private
   certificate"). **Docker Desktop on a Mac or Windows**: the page "Alleen de app" (only the
   app) means Brievie sees only Docker's own address and counts you as outside. Set
   `BRIEVIE_TRUST_DOCKER_GATEWAY: "true"` in its line and start again, only when no port of the
   computer is forwarded from the internet and never with a public name; the page and the log
   say the same. `BRIEVIE_PUBLIC_WEB` does not help there: the setup works only at home or
   through a VPN. The installation code is in the log: `docker compose logs brievie` (in your
   Docker tool: the log of the container `brievie`; in Synology Container Manager **Container**,
   `brievie`, **Log**, **Niet getest**), the line `Setup code: ...` (`docker compose logs brievie
   | grep 'Setup code'`). The setup page and the start block in the log say the same; the start
   block says where the code is only while nobody has set Brievie up and no own
   `BRIEVIE_SETUP_TOKEN` is set. Until
   someone has set Brievie up, **every start makes a new code** and only the newest one works,
   so a recreated container (`docker compose up -d --force-recreate`, or a new project in your
   Docker tool) shows one again. Or fill in your own `BRIEVIE_SETUP_TOKEN` (16 characters or
   more; `openssl rand -hex 12` makes one of 24) in its line and start again, before anyone has
   set Brievie up; it wins over the made one and is never printed. An example value is not used
   (the log says so and prints a code), and after the setup the code does nothing. There is no setup without a code.
   Lost the code? Start Brievie again, or make a new one on the running server:
   `docker compose exec brievie brievie-manage prepare_setup_token --new`. Once an account
   exists, no code is made or printed any more.
4. Set up the account and its two-step verification (the setup asks for it: have an
   authenticator app on your phone ready). A day later, signed in with the code, **Account,
   Herstelblad**: download the recovery sheet, print it, keep it off the server (section 3). On the first start Brievie made the master key itself
   and keeps it in the Docker volume `secrets`; the sheet is the only other copy.
5. Pair the iPhone (Apparaten), and set up a back-up (below).

What happens at every start, before any service runs. A first step as root (`entry`) checks
that the file is one this image accepts (`BRIEVIE_COMPOSE_REVISION`), judges the database
volume without starting PostgreSQL (a refusal here changes nothing), makes the keys on the
first start (in a step that cannot open a network connection) and gives each process a copy of
only its own keys, in memory (`/run/brievie/keys/<process>`, gone when the container stops).
The vault, the volume `secrets`, can be read by root only. Then it starts PostgreSQL for the
checks of an update (section 21), the back-up and the owners of the volumes, stops it again, and
only then the supervisor starts the services. Each service runs as its own Linux user without
capabilities, on a read-only root file system. PostgreSQL has no network port: only a unix
socket that the processes with a database role can open, each connecting as its own role. The
keeper (back-ups) has no master key; the api has no owner role; the `parser`, which reads every
file a stranger sends (an upload, a scan), has no key at all and cannot open a network
connection. No secret is in the compose file, in `docker compose config`, in `docker inspect`,
in a log or in a process list (the CI job `one-stack` checks it).

### Ports, volumes, variables

| Port inside the container | What |
| --- | --- |
| 8443 | the app, the web interface and the iPhone; Caddy's http listener (8080 inside) only redirects and is not published |

Volumes: `secrets` (the vault with the keys; keep the master key on the recovery sheet too),
`pgdata` (the database, written by PostgreSQL only, owner uid 999), `documents` (sealed pages),
`backup-config` (back-up settings and the installation id), `caddy-data` (the certificate
authority the iPhone trusts: **never remove it**), `caddy-authority` (a copy of its public part)
and `update-backup` (the back-up before an update when you have no back-up folder).
`docker compose down` keeps them; **`down -v` removes all of it**. A volume `secrets-postgres` of
0.6.0 is not used any more (section 24a, step 5).

The two secrets of a remote back-up, `BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY` and
`BRIEVIE_BACKUP_REST_PASSWORD`, work as lines under `environment:`. Only the keeper process gets
them, but anyone who may use your Docker tool or `docker inspect` can read them. As files: put
each in a folder on the host (mode 0400, owner uid 10001), mount that folder read-only, for
example `"/volume1/brievie-secrets:/run/backup-secrets:ro"`, and set
`BRIEVIE_BACKUP_REST_PASSWORD_FILE: /run/backup-secrets/<file name>` (or
`BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY_FILE`). This form is not yet proven in CI with this
file. The access key id and the REST user name are no secrets.

### Back-ups without a terminal

Mount a back-up folder at `/backup` (owner uid 10001, on another disk than the data) and add
`BRIEVIE_BACKUP_AUTO_INIT: "true"` under `environment:` (the 0.9.7 file has it): the next start
prepares an empty folder once (never one that holds anything, never one on the same disk, and
only the first destination of this installation: a later empty folder is refused, 0.9.8). For a remote place set
`BRIEVIE_BACKUP_REPOSITORY` (and its user name and password) and run once
`docker compose exec brievie brievie-manage backup_init`. From then on the keeper backs up every
night, and a server admin sees the state and asks for a back-up under Account, Back-up.

**A back-up folder Brievie did not prepare.** Brievie writes only into a folder that holds its
marker `brievie-backup.json` (written when it prepared the folder). A folder mounted at
`/backup` without it (empty, never prepared, or another folder than before) is refused with
`destination_not_ready`: the nightly back-up fails with a sentence that names `/backup`, and an
update stops before it changes anything (`brievie: failed:backup` in the health check, the
reason in `docker compose logs brievie`). Nothing is prepared or changed by itself. Check that
that the back-up disk is connected first: an unplugged disk is the usual cause. Connect it and
restart Brievie (`docker compose restart brievie`); the back-ups then go on. Check that the folder on the left of the `/backup` line is
the right one. Only for a new folder, prepare it once (after an earlier destination add
`--new-disk`, 0.9.9):

- Brievie running: `docker compose exec brievie brievie-manage backup_init` (add
  `--allow-same-disk` when the folder is on the same disk as the data, which a back-up should
  not be).
- An update that stopped: `docker compose stop brievie`, then
  `docker compose run --rm brievie manage backup_init` (same options), then `docker compose up -d`.
  This one-off gives an empty folder to uid 10001 as the start does (0.9.9), so the next start
  no longer says it cannot write.
- Or, for the first back-up folder of this installation (empty, on another disk),
  `BRIEVIE_BACKUP_AUTO_INIT: "true"` and start again. After an earlier destination the start
  never prepares an empty folder by itself: an unplugged disk leaves exactly that.

`backup_init` never overwrites a back-up: a folder that already holds Brievie's back-up is
`already_initialised`, and a restic repository without the marker is taken over only with the
right password (`wrong_password` otherwise). The wrong folder? Put the right one on the left of
the `/backup` line and start again.

### Commands on a running server

`docker compose exec brievie brievie-manage <command> ...` runs a management command inside the
running container, as the process whose rights it needs and with no capability. It refuses
before the server is `ready` (`brievie_not_ready`) and refuses every command that is not on this
closed list (`command_not_listed`). The container's log gets one line per call (the command, the
process and the exit code, never an argument). In Container Manager use the container's Terminal
tab with the command `brievie-manage ...` (**Niet getest**).

| Command | Runs as | What it does |
| --- | --- | --- |
| `brievie-manage reset_password --email <address>` | `api` | a new password for an account (asks twice), ends every session and unpairs every phone |
| `brievie-manage prepare_setup_token --new` | `api` | a new installation code before the first set-up (the old one stops working); prints nothing once an account exists |
| `brievie-manage set_server_admin --email <address> [--remove]` | `api` | appoints or removes a server admin |
| `brievie-manage configure_ai --workspace <id> --mode off\|external\|local [--privacy masked\|strict\|full]` | `api` | the AI of a workspace (README, "AI"); `--privacy` sets how much of a letter an AI service on the internet gets (sending more than now asks to type `akkoord` too). What the AI does and the pause are set on the page **AI en privacy** only; `--mode off` ends a pause. It asks for the API key; a script passes it with `docker compose exec -T -e BRIEVIE_AI_API_KEY brievie ...` (the name only, never the value; with `sudo`: `sudo --preserve-env=BRIEVIE_AI_API_KEY docker ...`, see README, "AI") |
| `brievie-manage backup_init [--allow-same-disk] [--new-disk]` | `keeper` | prepares the back-up destination once (`--new-disk`: a new, empty disk after an earlier destination) |
| `brievie-manage backup_status [--list]` | `keeper` | the back-up state; the back-ups on the destination |
| `brievie-manage sweep_storage [--delete]` | `keeper` | lists or removes loose document files (section 9) |

Whatever else you need runs as a one-off with Brievie stopped (below).

### Updating

Change the version in the `image:` line and start again; the checks, the back-up before the
update, the refusals and the way back are in section 21.

### Restoring

Restoring needs a terminal on the machine. The restore runs as a one-off in the same image, with
its own PostgreSQL, and refuses while `brievie` still runs (it takes the same lock as the
service). It opens the back-up with the master key in the vault. Back-up folder mounted at
`/backup`, one by one:

```
docker compose stop brievie
docker compose run --rm brievie restore_install --replace
docker compose up -d
```

`up -d`, not `start`: on a new machine there is no container to start yet. `restore_install`
takes the newest back-up; give a run id or `pre-update-X.Y.Z` before `--replace` for another
one. It makes no safety back-up of what it replaces: make a back-up first if the data is worth
anything.

**On a new machine** put the key of your recovery sheet in the vault first. Write a file
`key.env` with the line `BRIEVIE_MASTER_KEY=<the 64 characters, without spaces>`. **Does your
sheet also show a separate back-up password** (section 5)? Add the line
`BRIEVIE_BACKUP_PASSWORD=<that password>` to the same `key.env` **now**, before the import: the
import fills every secret that is missing in the vault, and without that line it derives the
back-up password from the master key. A password put in place afterwards (in the compose file
too) is ignored, because the vault already holds one, and the restore then stops at the start
with a wrong password and writes nothing. Then, before the first `up`:

```
docker compose run --rm --no-deps -v "$PWD/key.env:/import/env:ro" brievie import-keys /import/env
```

Then the three lines above (on an empty `pgdata` the restore makes the database itself), and
remove `key.env`. **If you started the stack before importing the key** (the first `up` made new
keys and an empty database; the import then stops with "niet gelijk aan de sleutel in de
kluis"), start over. This is safe only while this machine holds nothing you want to keep:
nobody has set up Brievie here and the back-up folder is not one of these volumes. Then
`docker compose down`, and remove the volumes `brievie_secrets`, `brievie_pgdata`,
`brievie_documents` and `brievie_backup-config` with `docker volume rm` (check the names with
`docker volume ls`). Never remove `brievie_caddy-data` once phones are paired.

**Other one-off commands.** `docker compose run --rm brievie <command>` knows five commands and
refuses every other one: `restore_install`, `import-keys <file>`, `manage <command>` (any
management command, for example `manage create_workspace ...` or `manage clear_second_factor
...`, section 17 and 18), `database --release` (section 24a, "The way back") and `ownership
[--legacy]` (section 24a). They run as root, start no service, and give the volumes their owners
again afterwards. Those that need the database start their own server for the moment they run,
and refuse (`database_in_use`) while `brievie` runs.

**A start that cannot read the documents.** Before an update the start measures the space
the back-up needs, which reads the documents tree. When it cannot (for example a NAS folder
mounted with `0700`, or a tree whose owners were changed by hand), the start stops with the
state `failed:check` and "de map met de documenten is niet te lezen", and nothing is changed.
Give the volumes their owners back, then start again:

```sh
docker compose stop brievie
docker compose run --rm brievie ownership
docker compose up -d
```

`docker compose run --rm brievie ownership` skips the check, so it runs on such a tree.

**Home devices are treated as outside.** At every start Brievie reads the container's own
addresses from `/proc/net/fib_trie` and `/proc/net/if_inet6`. Where it cannot (a sandboxed
runtime such as gVisor, or a hardened `/proc`), it treats every source as public: pairing at
home is refused, and with `BRIEVIE_PUBLIC_WEB` off the web interface is closed at home too.
The container log says "the container's own addresses could not be read" with an error name,
and the page "Van buiten bereikbaar" says "Brievie kon bij het starten de eigen
netwerkadressen niet lezen". This holds at every start until the container can read
`/proc/net` again: run it where it can (Docker's default runtime can), then start it again.
Until then the web interface works only through the public address, when
`BRIEVIE_PUBLIC_WEB` is on and with the second step.

**The log.** Everything, PostgreSQL included, is in `docker compose logs brievie` (and in
Container Manager's Log tab, **Niet getest**). PostgreSQL's lines start with `postgres`. A
failing statement is not logged, but an error's own message can still quote a value (a malformed
id, a duplicate key); `docs/PRIVACY.md` says which. Do not post the log in public without
reading it.

### What still needs a terminal

| What | Why | How |
| --- | --- | --- |
| Restoring (`restore_install`) | stops nothing itself, replaces data | `docker compose run --rm brievie restore_install ...` |
| A repository check with a sample read-back | no command for it in this form: `manage backup --check` waits for the back-up service, which does not run while Brievie is stopped | Brievie does it itself after the back-up before an update; to be sure of a back-up, restore it on a spare machine (section 7) |
| A new workspace, a cleared second step | not on the list of `brievie-manage` | `docker compose run --rm brievie manage create_workspace ...` with Brievie stopped (sections 17 and 18) |
| Installing Docker, the first `up`, a fixed IP or `.local` name | outside Brievie | your Docker tool and router |

On a Synology a terminal means SSH, or the task scheduler (Taakplanner) running the command as
root. **Niet getest.**

### Not verified yet

Proven on GitHub's Linux runners (CI jobs `one-proof`, `one-stack`, `one-oldest` on Compose
2.20.2, `one-restart`, `one-shutdown`, `one-switch`, `one-adopt`, `one-orphan`, `one-gate`,
`one-update`, `one-restore`, `one-scan`, and `one-filter-arm64` for the network filter on arm64):
a fresh start from the file alone, every process as its own user with only its own keys, no
secret anywhere and no network listener but Caddy's, a restart and a kill that keep every key
and every committed row, a stop that shuts PostgreSQL down cleanly, an update, refused updates
that change no data and come back with the old number, a failing migration and the printed way
back, a restore onto an empty machine and over a running one (also of a back-up made by the
two-container form of 0.6.0 and the nine-service form of 0.5.0), the move from 0.6.0 (both
forms and a `./brievie` install) and the way back, `brievie-manage` and the scan folder.

**Niet getest:** Synology Container Manager (including whether it shows the log and what it does
with the old `postgres` container of 0.6.0 as an orphan), Unraid, Portainer, Dockge, a Raspberry
Pi, Docker Desktop on Windows, Podman (not supported), the whole stack on arm64, a database
volume on a network share (NFS or SMB: Brievie warns at the start, it is not supported), and the
secret files of a remote back-up in this form. Treat every platform step above as untested until
someone has run it. The release is not called "works on Synology" before the owner has tested it
there. A NAS whose kernel has no seccomp filters cannot run the built-in `parser` safely; with this
file Brievie then stores new letters sealed but reads none, and says so ("Brieven lezen is op deze
server niet beschikbaar") in the web interface and on the page Van buiten bereikbaar. A Synology on
DSM 7 is such a NAS (its kernel 4.4 has no seccomp filters, seen on the owner's NAS); use the file
with the parser container there (section 24b). That file on a real Synology is **Niet getest**.

## 24a. Moving to one container

0.7.0 moves an installation of **0.6.0** (two containers, `brievie` and `postgres`) to the one
container. Every form keeps the project name `brievie` and its volumes, so moving is: back up,
stop, replace the file, start. Nothing is copied between volumes. Paired iPhones stay paired
(the certificate authority in `caddy-data` stays), and so does the back-up destination. Your own
VPN, tunnel or reverse proxy (section 25) is not part of Brievie and does not change: it keeps
forwarding to the https port of the machine, which is now **8443** unless you carried over your
own.

| Data from | With the 0.7.0 file |
| --- | --- |
| 0.5.x, any form | refused (`jump_too_large`, "Werk eerst bij naar 0.6.0"): go to 0.6.0 first, by the move of its release |
| 0.6.0, two containers | the move below ("From 0.6.0"); the version is recorded, so it is an update |
| 0.6.x, nine-service file | an update on the same volumes ("From the nine-service file") |
| 0.6.x, `./brievie` wrapper | the keys are in `deploy/.env` and the vault is empty: `data_without_keys` first, then `import-keys` and `BRIEVIE_ADOPT_VERSION` ("From a `./brievie` install") |

### From 0.6.0 (two containers)

1. In the web interface: **Account, Back-up**, "Nu back-uppen", and print the recovery sheet
   (**Account, Herstelblad**) if you have not done so.
2. Stop the project: `docker compose down`, or Stop in your Docker tool. **never `-v`**:
   `down -v` removes all your data. **Edit the existing project; do not make a new one.** A new
   project with another name gets new, empty volumes: a fresh install next to the old one, and
   your letters stay behind in the old volumes.
3. Replace the file by the one of section 24, version 0.7.0, and **carry over your own values**:
   your port (set `BRIEVIE_PORT`, or change its default in the two lines that name it; 0.6.0's
   default was `"443:8443"` with `"443"`, so `443`; a Synology had `8443`, **Niet getest**), the
   `/backup` and `/scan` lines and every `environment` line you added. Paired iPhones reach the server at the
   address and port of their pairing; a changed port cuts them off until they are paired again.
   Start it: `docker compose up -d --remove-orphans` (the old `postgres` container is an orphan
   of the new file and must go).
4. At this start Brievie accepts the file, finds the keys in the vault and makes none, judges
   the database volume, starts its own PostgreSQL on it, finds data of 0.6.x, freezes the
   database, makes the back-up `pre-update-0.7.0` and checks it, gives the volume to PostgreSQL's
   user (`/var/lib/postgresql` to uid 999, mode `0700`), claims it (one line in the volume's
   `postgresql.conf`, so a stock `postgres:18` cannot start on it by accident), writes the marker
   `database-initialised` in `backup-config` (from now on an empty `pgdata` next to it is
   refused as `database_missing`) and migrates.
   `docker compose logs brievie` shows each step.
5. Afterwards the volume `secrets-postgres` may be removed
   (`docker volume rm brievie_secrets-postgres`, or the Volume tab): Brievie does not mount it,
   so it cannot remove it itself. It holds only the old superuser password, which no longer opens
   anything.

The admin checks on the page Van buiten bereikbaar warn, from the second start on, when the
https port differs from the last start while devices are paired, or when `/backup` is no longer
a mount ("De back-upmap is niet meer gekoppeld; back-ups gaan nu naar de schijf van Brievie
zelf"). It does not refuse: a deliberate change is allowed. A first move that **forgot the
`/backup` line** is not noticed at that start (0.6.0 did not record the folder): keep that
line.

**The way back.**

- **After a refusal** (the container is up but idle; `docker compose logs brievie` says why):
  put the 0.6.0 file back and start it (`docker compose up -d --remove-orphans`). No Brievie
  table, role, owner or key changed: the claim, the ownership and the migrations come after the
  check and the back-up, and the passwords of the old database are untouched.
- **After the claim** (the container was stopped before or while it migrated): start the new
  file again (it resumes), or go back. First, with the new file in place, stop it and release the
  claim (it removes the one line, matched exactly; the official `postgres:18` of the 0.6.0 file
  would stop on it):

  ```
  docker compose stop brievie
  docker compose run --rm brievie database --release
  ```

  Then put the 0.6.0 file back (with its version). If no migration ran, start it
  (`docker compose up -d --remove-orphans`). If the move failed halfway (the log says "The
  update failed halfway." and prints the way back with your version), restore the
  back-up of the move with the 0.6.0 file, one by one. For data of 0.6.x the 0.7.0 image always
  prints both ways in one text, nine lines in all: the first two (stop, release) and these
  three are the way of a two-container file (this one); then, labelled, the line
  `ownership --legacy` and three more for an old nine-service file (next leg, that is not yours
  if you came from two containers):

  ```
  docker compose up -d postgres
  docker compose run --rm brievie restore_install pre-update-0.7.0 --replace
  docker compose up -d
  ```

  The restore reads the dump of 0.7.0's `pg_dump` with the older `pg_restore` of the 0.6.0 image
  (same PostgreSQL major, custom format); CI proves it with the published 0.6.0 image. Only what
  arrived after the back-up is lost. `update-backup` is the volume of that back-up; a back-up
  folder of your own at `/backup` is used first.

### From the nine-service file

This is the 0.6.x nine-service file (`brievie-backend` and `brievie-proxy`; 0.5.x goes to 0.6.0
first). The moving variant of 0.6.0 is gone: the file of section 24 is the new file.

1. In the web interface: **Account, Back-up**, "Nu back-uppen", and print the recovery sheet.
2. Stop the old stack: `docker compose down`, or Stop in your Docker tool. **never `-v`**:
   `down -v` removes all your data.
3. Replace the file by the one of section 24 and carry over your values: `BRIEVIE_BACKUP_DIR`
   becomes the `/backup` line, `BRIEVIE_SCAN_DIR` the `/scan` line, `BRIEVIE_HTTP_PORT` and
   `BRIEVIE_HTTPS_PORT` the `ports` line (and `BRIEVIE_HTTPS_PORT` itself), and every other
   variable you set (`BRIEVIE_PUBLIC_HOSTNAME`, a remote back-up, ...) a line under
   `environment:`.
4. Start it from a terminal with `docker compose up -d --remove-orphans`: the old containers
   are orphans under the same project name and hold the ports. Portainer and Container Manager
   should remove them when you update the stack in place. **Niet getest.**
5. Brievie makes the back-up `pre-update-0.7.0`, gives the volumes to the new users and migrates
   (as above). The four old key volumes hold copies of the master key and the passwords and are
   not mounted any more, so Brievie cannot empty them; the status page says they may exist. Remove
   them after the first good start:

   ```
   docker volume rm brievie_secrets-api brievie_secrets-keeper brievie_secrets-init brievie_secrets-intake
   ```

   `brievie_caddy-ca`, `brievie_caddy-config`, `brievie_backup-unset`, `brievie_scan-unset`,
   `brievie_backup-secrets-unset` are not used any more and hold no secret; remove them when you
   like. `brievie_secrets-postgres` holds only the old superuser password, which opens nothing
   any more; remove it too. Never remove another volume.

**The way back.**

- **After a refusal:** put the old file with the old version back and start it with
  `docker compose up -d --remove-orphans`. Nothing else: only the owner of the vault changed,
  and the old file reads it.
- **After the claim** (the container was stopped before or while it migrated, or the move failed
  halfway): start the new file again (it resumes), or go back. First, with the new file in place,
  stop it, release the claim (the nine-service `postgres` is the official image and would stop on
  it) and give the documents back to the old form's owner:

  ```
  docker compose stop brievie
  docker compose run --rm brievie database --release
  docker compose run --rm brievie ownership --legacy
  ```

  Then put the old file with the old version back. If no migration ran, start it with
  `docker compose up -d --remove-orphans`. If the migrations began, restore the back-up the move
  made first (`update-backup` is the volume of that back-up; use your own back-up folder instead
  if you set `BRIEVIE_BACKUP_DIR`), one by one:

  ```
  docker compose up -d postgres
  BRIEVIE_BACKUP_DIR=update-backup docker compose --profile admin run --rm admin python manage.py restore_install pre-update-<version> --replace
  docker compose up -d --remove-orphans
  ```

  The old file fills the four key volumes again. The log prints these lines too: they are the labelled second
  part of its text.

A restore with the old nine-service file alone (an update of that old form that failed, the
file in place and Brievie of this release not involved) is these three lines:

```
docker compose stop api worker intake keeper caddy
BRIEVIE_BACKUP_DIR=update-backup docker compose --profile admin run --rm admin python manage.py restore_install pre-update-<version> --replace
docker compose up -d
```

### From a `./brievie` install

`./brievie` ended with 0.6.0: 0.7.0 has no wrapper, and its start refuses a `./brievie` install
(`data_without_keys`: it never makes a new master key over data). The way is the move of
0.6.0 with the new file:

1. Update to 0.6.0 first (`./brievie update 0.6.0`; it is the last release with `./brievie`)
   and make a back-up: `./brievie backup`.
2. `./brievie move`. It changes nothing. It refuses without a good back-up of the last 24 hours
   and writes the ready file `deploy/.move/docker-compose.yml` of 0.6.0: this installation's name,
   host name, ports, back-up and scan folders, and a line `BRIEVIE_ADOPT_VERSION`. No key and no
   password is in it. It prints the next steps with your own paths.
3. Make the file of 0.7.0 from it: copy `deploy/.move/docker-compose.yml` to a safe place (it
   holds your values), save the file of section 24 as `deploy/.move/docker-compose.yml`, carry
   the values over (name, `ports` and `BRIEVIE_HTTPS_PORT`, the `/backup` and `/scan` lines) and
   add `BRIEVIE_ADOPT_VERSION: "0.7.0"` under `environment:`. Add the settings that `move` does
   not copy (below).
4. `./brievie stop`: stops the containers, keeps every volume.
5. Put the keys of `deploy/.env` in the vault of the new file (from the file, never from the
   environment):

   ```
   docker compose -f deploy/.move/docker-compose.yml run --rm --no-deps -v "$PWD/deploy/.env:/import/env:ro" brievie import-keys /import/env
   ```

6. Start the new file: `docker compose -f deploy/.move/docker-compose.yml up -d --remove-orphans`.
   Brievie first makes the back-up `pre-adopt-0.7.0`, then takes the data over. Without the
   variable it refuses (`adopt_needed`). **Never type `-v`** after `docker compose down`: then
   your data are gone.
7. Print the recovery sheet again (**Account, Herstelblad**). Keep `deploy/.env` as long as you may
   still go back: the way back below starts `./brievie` of the 0.6.0 checkout, which reads its
   keys there. Do not delete it until you are sure you will not go back: the recovery
   sheet holds the master key, not the other keys in that file. The line
   `BRIEVIE_ADOPT_VERSION` may go after the first good start.

**The way back.** Before the first start of the new file nothing changed but the vault (which
`./brievie` does not use): `./brievie start` as before. After it, the documents belong to the
new users, so first give them back to the old one, then take the new containers down (**never
`-v`**) and start the old way, from this folder (the checkout of 0.6.0):

```
docker compose -f deploy/.move/docker-compose.yml stop brievie
docker compose -f deploy/.move/docker-compose.yml run --rm brievie database --release
docker compose -f deploy/.move/docker-compose.yml run --rm brievie ownership --legacy
docker compose -f deploy/.move/docker-compose.yml down
./brievie start
```

`database --release` removes the one claim line from the database's `postgresql.conf`: the
PostgreSQL of the 0.6.0 checkout would otherwise stop on it. If the migrations of 0.7.0 already
ran, restore the back-up `pre-adopt-0.7.0` with the 0.6.0 checkout before the last line
(`./brievie restore pre-adopt-0.7.0 --replace`; it asks for the master key of your recovery
sheet). That restore is not covered by a CI job; what arrived after the back-up is lost.

After the move `./brievie start` and `./brievie stop` refuse in this folder: the containers
belong to the new file. Use `docker compose -f deploy/.move/docker-compose.yml ...`, or move the
file to a folder of its own (the name `brievie` in it keeps the same volumes).

**Settings `move` does not copy.** It names them after "Deze instellingen uit deploy/.env staan
niet in het nieuwe bestand:", never their values. Add those you need under `environment:` in
`deploy/.move/docker-compose.yml`, before step 4, each as `NAME: "value"`:

- **A remote back-up:** `BRIEVIE_BACKUP_REPOSITORY` (its address can hold a password, so `move`
  never copies it), with `BRIEVIE_BACKUP_REST_USERNAME` and `BRIEVIE_BACKUP_REST_PASSWORD`, or
  `BRIEVIE_BACKUP_S3_ACCESS_KEY_ID` and `BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY`. Better, put the
  password or secret key in a file (section 24, "Ports, volumes, variables").
- **Access from outside** (section 25): `BRIEVIE_PUBLIC_HOSTNAME`, `BRIEVIE_VPN_HOSTNAME`,
  `BRIEVIE_TRUSTED_PROXIES` and `BRIEVIE_PUBLIC_WEB`. Your VPN, tunnel or proxy itself stays as
  it is, outside Brievie; check that it forwards to the https port of the new file.
- Any other variable it names (limits, `BRIEVIE_BACKUP_HOUR`, ...), as it was in `deploy/.env`.

## 24b. A kernel without seccomp filters (Synology DSM 7, Niet getest): the parser container

Brievie reads every PDF and scan in its `parser`, a process of its own that reads a stranger's
file. In the standard file that process only runs under a seccomp filter that takes its network
away. Some kernels have no seccomp filters at all, such as the Linux 4.4 kernel of a Synology on
DSM 7 (`/proc/self/status` has no `Seccomp` line). There the built-in parser refuses and the
web interface says "Brieven lezen is op deze server niet beschikbaar". A PDF is refused at upload
with `reading_unavailable` (its pages are counted by the parser; nothing is kept, 0.9.9), scans
from the app are kept but not read. That code comes only from the built-in parser's own refusal
with no parser container there; while the parser container starts or is stopped, or the parser
hangs, an upload says `parser_unavailable` ("try again later"). With the parser container the log line of the built-in
parser ("not serving here; the parser container reads the letters instead") is expected. (On a Synology: **Niet getest**, see the end of this section.)

On such a machine, use the **file with the parser container** instead of the standard file:
`deploy/brievie/docker-compose.parser.yml` at the tag of the release, attached to every release
as `brievie-compose-parser.yml` (and `brievie-compose-parser.digest.yml`, the same with the image
pinned by digest). It is the standard file of section 24 with one more service:

- `parser`: the **same image** with another start command (`parser-external`),
  `network_mode: none` (no network at all), a read-only root, `no-new-privileges`, no
  environment and no secret. It gets none of Brievie's volumes: no documents, no keys, no
  database. Its server runs as root of that container with group `parse` (10012) and only the
  capabilities `SETUID`, `SETGID` and `KILL`: it makes every reader of a letter another user
  (uid 10006), who can then not touch the socket, the state or the server. Do not change
  `user`, `cap_add` or the shared hardening (`<<: *hardening`): in another shape it reads
  nothing.
- one volume, `parser-io`: a tmpfs of 1 MiB (in memory) that holds only the parser's socket and
  its state, owned by the server; the readers cannot even look inside. The `brievie` container mounts it read-only and asks the parser over that socket,
  the same requests and limits as the built-in parser (one letter at a time, a time limit per
  letter, a size limit on every answer).

Brievie finds the parser container by itself: when its built-in parser works it uses that one;
when it does not and the parser container says it is ready, it uses the parser container;
otherwise reading is unavailable, as before. There is nothing to set. The page Van buiten
bereikbaar says "Brieven worden gelezen in de aparte parsercontainer, die geen netwerk heeft."
Brievie only sends a letter to that socket when the process at the other end is the parser
container's server (the kernel says which user it runs as). The parser container refuses to read
(and says so in its log) when it runs as another user or with other capabilities, or when it
has a network and the kernel has no filter: remove `network_mode: none` and nothing is
read, rather than read with a network.

What to do on a Synology (DSM 7, Container Manager; **Niet getest**):

1. Download `brievie-compose-parser.yml` of the release you run (or of the next one, to update).
2. In Container Manager, open the project `brievie`, stop it, and replace the file by this one in
   the project's editor, with your own name and port in it as before (**Niet getest**).
   The volumes stay the same; the new volume `parser-io` is made on the first start.
3. Start the project. Two containers run: `brievie` and `parser`. After a minute both are healthy
   and the page Van buiten bereikbaar shows the line about the parser container.

Updating: the version is in one line, the `image:` line of `brievie` (the `parser` service takes
the same image through `*brievie-image`). Going back to the standard file is the same in reverse;
the volume `parser-io` is then unused and empty. A back-up and a restore do not touch the parser
container: it has no data.

On a kernel with seccomp filters the file works too (the built-in parser reads, the parser
container waits), but there is no reason to use it.

**Niet getest:** the file on a real Synology (DSM 7, kernel 4.4, Container Manager and its tmpfs
volume). It is proven in CI (job `one-parser`) on a Linux kernel under a seccomp profile that
refuses every new filter, which is how a kernel without filters looks to Brievie; the real kernel
may still differ.

### Compact form (only when your Docker tool allows it)

The same two services fit in fewer lines with the lists written on one line (flow style):
`&hardening` holds what both containers share, `<<: *hardening` takes it over, and `*image`
makes the `parser` use the image of `brievie`. The result is **exactly** the
file of this section: the same services and volumes (`.github/scripts/compact-parity.py` compares
them in CI, job `one-parser`, after Docker has processed both). It is **only documentation**: it
is not a release asset, and it has no digest form. Use the long file when you want the digest pin.

Docker Compose itself (`docker compose up -d`) reads anchors and `<<`. **Niet getest** on
Container Manager (Synology): whether its project editor accepts them is not confirmed. If it
refuses the file, use `brievie-compose-parser.yml`. Change `BRIEVIE_HOSTNAME` (and the port) in
the lines; the version is in the `image:` line (the anchor `&image`). Do not change
`BRIEVIE_COMPOSE_REVISION` or the hardening.

```yaml
# The compact form of docker-compose.parser.yml (docs/SELFHOST.md, section 24b)
name: brievie

x-hardening: &hardening
  restart: unless-stopped
  read_only: true
  cap_drop: [ALL]
  security_opt: [no-new-privileges:true]
  logging: {driver: json-file, options: {max-size: 10m, max-file: "3"}}

services:
  brievie:
    <<: *hardening
    image: &image ghcr.io/stijnvandepol/brievie:0.10.4
    ports: ["8443:8443"]
    environment:
      BRIEVIE_HOSTNAME: "192.168.1.2"
      BRIEVIE_HTTPS_PORT: "8443"
      BRIEVIE_SETUP_TOKEN: ""
      BRIEVIE_PUBLIC_HOSTNAME: ""
      BRIEVIE_PUBLIC_WEB: "false"
      BRIEVIE_TRUST_DOCKER_GATEWAY: "false"
      BRIEVIE_BACKUP_AUTO_INIT: "true"
      BRIEVIE_COMPOSE_REVISION: "3"
    volumes:
      - secrets:/vault
      - pgdata:/var/lib/postgresql
      - documents:/data/documents
      - backup-config:/data/backup-config
      - caddy-data:/caddy-data
      - caddy-authority:/data/authority
      - update-backup:/update-backup
      - parser-io:/parser-io:ro
      # Back-ups on another disk: remove the #.
      # - ${BRIEVIE_BACKUP_DIR:-/volumeUSB1/usbshare/brievie}:/backup
    stop_grace_period: 100s
    tmpfs: ["/run:exec,mode=0755,size=2g", "/tmp:mode=1777,size=512m"]
    cap_add: [CHOWN, DAC_OVERRIDE, FOWNER, SETUID, SETGID, KILL, SETPCAP]

  parser:
    <<: *hardening
    image: *image
    entrypoint: ["/app/deploy/brievie/parser-external"]
    user: "0:10012"
    network_mode: none
    volumes: [parser-io:/parser-io]
    tmpfs: ["/tmp:mode=1777,size=512m"]
    cap_add: [SETUID, SETGID, KILL]
    healthcheck:
      test: ["CMD", "/app/deploy/brievie/parser-external", "--health"]
      interval: 30s
      timeout: 10s
      retries: 3
      start_period: 1m

volumes:
  secrets:
  pgdata:
  documents:
  backup-config:
  caddy-data:
  caddy-authority:
  update-backup:
  parser-io:
    driver_opts: {type: tmpfs, device: tmpfs, o: "size=1m,nr_inodes=64,uid=0,gid=10012,mode=0750"}
```

## 25. Van buiten bereikbaar (your own VPN, tunnel or proxy)

At home the phone reaches Brievie at `BRIEVIE_HOSTNAME` and trusts Caddy's own certificate
authority. **Away from home, you set up the way yourself, outside Brievie:** a VPN, a tunnel
of your own (a `cloudflared` container, Tailscale Funnel) or your own reverse proxy. Brievie
ships and manages none of them (owner decision of 26-11, see `docs/DECISIONS.md`): it only
keeps four hooks so it can tell outside traffic from home traffic. A server admin sees what
is set, and what does not work, under **Account, Van buiten bereikbaar** in the web
interface. That page only shows: nothing there changes a setting.

| Way | Privacy | Ease | What is public | Cost |
| --- | --- | --- | --- | --- |
| **VPN** (Tailscale, WireGuard): **recommended** | encrypted from the phone to this server; nobody in between can read it | a VPN app on every phone | nothing | free for a household |
| **A tunnel of your own** (for example Cloudflare Tunnel) | **Cloudflare ends the encryption on its own servers: everything that passes (scanned pages, texts, the device token) can be read there**, and Cloudflare's terms apply | easiest: no port on the router | one name, through the provider | free |
| **Own reverse proxy** (Nginx Proxy Manager, Traefik, Synology: **Niet getest**) | as safe as your proxy and its certificate; a proxy at a hosting party can read along | you already run one | port 443 of your proxy | your proxy |
| **Home network only** | nothing leaves the house | nothing to do | nothing | free |

The four hooks are lines under `environment:` of the compose file (section 24):

| Hook | What it does |
| --- | --- |
| `BRIEVIE_VPN_HOSTNAME` | the server's own VPN name; Caddy serves it with the private CA (private route) |
| `BRIEVIE_PUBLIC_HOSTNAME` | the public name of your tunnel or proxy; a request for it is **always** the public route |
| `BRIEVIE_TRUSTED_PROXIES` | the address(es) your tunnel or proxy connects from; only then is its `X-Forwarded-For` believed |
| `BRIEVIE_PUBLIC_WEB` | the web interface on the public route (off: only the app works) |

**Never forward a router port, or a plain TCP forwarder, to Brievie.** Use a VPN, a tunnel, or a
reverse proxy that adds its headers, with `BRIEVIE_PUBLIC_HOSTNAME` set.

**Home is decided by the source address.** Only a request from an address of the home network
or a VPN is the private route (web sign-in without the second step, pairing): `10.0.0.0/8`,
`172.16.0.0/12`, `192.168.0.0/16`, `169.254.0.0/16` and the IPv6 ranges `fc00::/7` and
`fe80::/10`. Tailscale's IPv4 addresses (`100.64.0.0/10`) are also what internet providers use
for carrier-grade NAT, so they are home **only for the name in `BRIEVIE_VPN_HOSTNAME`** (see
"Tailscale on the NAS"); without that name they are the public route. Every other address is
the public route (app only), also
without any proxy header: a forwarded router port, a server with a public IP address (a VPS) or
a NAS in a DMZ shows the visitor's internet address, and that is never home. The list is fixed;
loopback (`127.0.0.1`, `::1`) is not home either. Two consequences:

- A device on your home network that reaches Brievie from a public IPv6 address (some home
  networks give every device one) gets the public route. Use the IPv4 address or name in
  `BRIEVIE_HOSTNAME`.
- Brievie sees the address Docker hands it. Where Docker hides the visitor behind its own
  network's gateway (Docker Desktop, rootless Docker, Docker's userland proxy, for example for
  IPv6 when the container network has no IPv6), every visitor looks like that gateway, a
  `172.x` address, and a visitor from a forwarded port would look like a device at home. So
  **Docker's own gateway does not count as home** (`BRIEVIE_TRUST_DOCKER_GATEWAY`, default
  `false`): it gets the public route. On Linux Docker (a NAS, a server) a visitor on your network
  keeps their own address and nothing changes. On Docker Desktop and rootless Docker every
  device looks like the gateway, so pairing at home fails and the page "Van buiten bereikbaar"
  warns that Brievie sees only the address of Docker itself. If **no port of this machine is
  forwarded from the internet** (no router port-forward, no tunnel that connects to this
  machine's own ports), set `BRIEVIE_TRUST_DOCKER_GATEWAY: "true"` (its line is in the compose
  file of 0.9.9; in an older file add it under `environment`); the gateway then counts as home,
  as it did in 0.7.0. The same list leaves out
  the default networks of Docker Desktop (`192.168.65.0/24`) and rootless Docker
  (`10.0.2.0/24`). The switch is not a guarantee: a hidden visitor that shows another address
  stays home. A browser on the server itself reaches Brievie through Docker's userland proxy and
  arrives as the gateway too. Because the web is closed in this case, Brievie also logs a
  warning (at most once an hour per worker process, so a few lines an hour) and the page
  "Alleen de app" names the switch; read the log with `docker compose logs brievie`. Since
  0.9.9 both also go by Caddy's own word: a home address that Caddy calls outside is on its
  gateway list. The page names Docker Desktop only where the kernel is that of a Docker
  Desktop VM (LinuxKit, WSL 2, OrbStack); on a Linux server it says to open Brievie from
  another device over IPv4 first. When the route tables could not be read, it says that. A
  Tailscale address (`100.64.0.0/10`) is told to use `BRIEVIE_VPN_HOSTNAME`. With
  `BRIEVIE_PUBLIC_HOSTNAME` set as well, every start warns in the log: a tunnel on this
  machine (cloudflared) also arrives as the gateway. Never do that while a
  port is forwarded: every visitor from the internet would be home.

Whatever you use forwards to Caddy's normal **https port** (`BRIEVIE_HTTPS_PORT`). There is no
other listener. Through the public name **only the app works** by default: the web
interface and its password sign-in stay closed there (403 "Op dit adres werkt alleen de
Brievie-app"). `BRIEVIE_PUBLIC_WEB=true` opens them, and then a password sign-in there
always needs two-step verification (section "Two-step verification"): whoever has not
switched it on signs in at home or through the VPN only. The page says so, and warns
while a server admin has not switched it on. The VPN stays the better way.

**Upgrading from a version that started a tunnel itself.** `BRIEVIE_TUNNEL_TOKEN`,
`BRIEVIE_TUNNEL_TOKEN_FILE` and `COMPOSE_PROFILES=tunnel` no longer do anything (since 0.6.0);
Brievie never starts a tunnel. Set up your own tunnel as below, set `BRIEVIE_PUBLIC_HOSTNAME` to
its public name and leave the old lines out of your compose file. An old compose file that still
has a `cloudflared` service is not a file this image accepts (section 21): use the file of
section 24.

### VPN (into the home network)

- **VPN into your home network** (WireGuard on the router, a Tailscale subnet router): set
  nothing. `BRIEVIE_HOSTNAME` must be a fixed IP address (or a name your VPN's DNS knows),
  never a `.local` name: those do not resolve over a VPN (the page warns about it).
- **VPN on the server itself** (the Tailscale package on the NAS): see "Tailscale on the NAS".

### Your own Cloudflare Tunnel (a `cloudflared` container next to Brievie)

Brievie does not start it; you run it, in its own compose project or container, wherever you
like (the same NAS, another machine).

1. In the Cloudflare dashboard (Zero Trust, Networks, Tunnels): create a tunnel of type
   *cloudflared* and copy its token into **your own** cloudflared container (not into
   Brievie's compose file).
2. Add a public hostname to the tunnel (for example `brievie.example.nl`) with these settings:
   - **Service:** `https://<server-ip>:<BRIEVIE_HTTPS_PORT>` (for example `https://192.168.1.20:8443`).
   - **TLS:** *No TLS Verify* (`noTLSVerify: true`), or, better, *Origin Server Name* set to
     your `BRIEVIE_HOSTNAME` and the CA from `GET /api/v1/server/ca-certificate` as the
     origin CA pool.
   - **HTTP Host Header:** keep the original (the public name). Never rewrite it to the
     upstream's address.
3. Set in Brievie:

```
BRIEVIE_HOSTNAME: 192.168.1.20
BRIEVIE_PUBLIC_HOSTNAME: brievie.example.nl
# Optional: the address your cloudflared connects from, as Brievie sees it. Never Docker's
# own gateway address (see "Own reverse proxy"). Leave it out when unsure: the public name
# is public anyway, only the visitors then share cloudflared's address for sign-in limits.
# BRIEVIE_TRUSTED_PROXIES: ""
# Only when you know what it means (see above):
# BRIEVIE_PUBLIC_WEB: "true"
```

As a `config.yml` of your own cloudflared:

```
ingress:
  - hostname: brievie.example.nl
    service: https://192.168.1.20:8443
    originRequest:
      noTLSVerify: true
  - service: http_status:404
```

**Cloudflare ends the encryption on its own servers: everything that passes (scanned pages,
texts, the device token) can be read there**, and Cloudflare's terms apply. Leave these
Cloudflare features **off** for the hostname: Rocket Loader, Email Obfuscation, automatic Web
Analytics (they rewrite pages and break the strict CSP), Bot Fight Mode and "I'm Under Attack"
(their challenges break the app). Cloudflare's free plan accepts uploads up to 100 MB
(Brievie's default is 32 MB: keep `BRIEVIE_MAX_UPLOAD_BYTES` at 100000000 or less) and cuts an
answer after 100 seconds (no Brievie request waits that long). **Cloudflare Access** in front
of the whole hostname blocks the app (an app cannot do Access's browser login); an Access
application that leaves `/api/v1/` out also leaves the web sign-in out, so it is no
replacement for two-step sign-in.

Even before `BRIEVIE_TRUSTED_PROXIES` names your cloudflared, a request for the public name
(or one with Cloudflare's or a proxy's headers) is the public route: app only. The only thing
that differs is the visitor's address for the sign-in limits, which is then cloudflared's own.

### Tailscale on the NAS

Install Tailscale on the NAS itself, switch on MagicDNS in the Tailscale admin console and
set the NAS's MagicDNS name:

```
BRIEVIE_HOSTNAME: 192.168.1.20
BRIEVIE_VPN_HOSTNAME: nas.tail1234.ts.net
```

Caddy serves that name with the same certificate authority, so the paired app needs nothing
new. Prefer the MagicDNS name over the `100.x.y.z` address: an iPhone checks the name in the
certificate. This is the private route (like home); nothing is public.

**`BRIEVIE_VPN_HOSTNAME` is required for this.** A Tailscale address (`100.x.y.z`) is home only
for a request to that name; without the line, or through another name, a Tailscale device gets
the public route (app only, no pairing). If you reach the NAS by its `100.x.y.z` address, put
that address in `BRIEVIE_VPN_HOSTNAME`. A Tailscale subnet router needs nothing: it passes the
request on from its own home network address.

### Own reverse proxy

Your proxy ends TLS with its own public certificate and forwards to
`https://<server>:<BRIEVIE_HTTPS_PORT>` (Caddy's normal port; it may skip verifying Caddy's
certificate, or trust the CA from `GET /api/v1/server/ca-certificate`). It allows uploads of at
least 32 MB; websockets are not needed.

**Two security requirements, before the proxy is reachable from the internet:**

1. **`BRIEVIE_TRUSTED_PROXIES` is set to the proxy's address first.** Until Brievie trusts the
   proxy, it cannot tell the proxy's requests from those of a device in your home. Brievie treats
   a request as public (only the app) when it asks for the public name or carries a proxy's
   headers (`X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Real-IP`,
   `Forwarded`, `Via`) from an address it does not trust, but a proxy that sends none of them and
   rewrites the Host to the home name looks exactly like a home device: the web sign-in would
   then be open to the internet.
2. **The proxy passes the original Host** (`brievie.example.nl`), never the upstream's name or
   address. Nginx Proxy Manager, Traefik and Synology do this by default (**Niet getest**); plain nginx and
   Apache's `proxy_pass` do not: add `proxy_set_header Host $host;` (nginx) or
   `ProxyPreserveHost On` (Apache).

```
BRIEVIE_HOSTNAME: 192.168.1.20
BRIEVIE_PUBLIC_HOSTNAME: brievie.example.nl
BRIEVIE_TRUSTED_PROXIES: 192.168.1.5/32
```

**Finding the proxy's address, from the home network only** (the proxy not yet forwarded to from
the internet, no port open on the router):

1. The address is normally the proxy machine's own address in your network (a NAS at
   `192.168.1.5`: `192.168.1.5/32`), or, for a proxy container on the same Docker host, that
   container's address on the network it shares with Caddy.
2. To check it: set `BRIEVIE_PUBLIC_HOSTNAME`, start Brievie, and from a computer at home send
   one request through the proxy (`curl -k https://<proxy>/api/v1/health` with the public name,
   for example `curl --resolve brievie.example.nl:443:192.168.1.5 https://brievie.example.nl/api/v1/health`).
   Then open **Account, Van buiten bereikbaar** at home: under "Eigen reverse proxy" it names
   the local address that request came from. Use it only when it is your proxy's: any device in
   your network can send such a request.
3. Set `BRIEVIE_TRUSTED_PROXIES`, start Brievie again, and only then let the proxy be reached
   from the internet.

**Never put Docker's own gateway address there** (often `172.x.0.1`, or the `.1` of a custom
network): with Docker's port forwarding every device in your network arrives from that address,
and could then pick its own address for the sign-in limits. The api warns about the gateway of
any of its own networks (`brievie.W006`) and refuses to start with `0.0.0.0/0`, `::/0`, an
invalid entry, or a range wider than a /24 (IPv4) or /64 (IPv6) unless
`BRIEVIE_TRUSTED_PROXIES_WIDE=true` (`brievie.E003`).

A request for the public name is **always** treated as public (only the app works there while
`BRIEVIE_PUBLIC_WEB` is off), whatever address it comes from; so is a request with a proxy's
headers from an untrusted address. After the proxy's address changed, nothing opens; the
visitors then only share the proxy's address for the sign-in limits, and the page says so. A
request that carries Cloudflare's headers (as your own cloudflared forwards them) is public
too, and gets one year of HSTS.

### What the page can know

You open the page at home (a web session never counts on the public address). It shows what is
set, what your own request looks like, and what the server **saw on the public route in the
last seven days**: a request for the public name, or with a proxy's headers, from an address
that is not a trusted proxy (with that address, when it is one of your local network), a
trusted proxy that named no client, and a proxy that did not pass the original Host. Only the kind and the time are kept, never a page or a
person. Before any request came that way, those lines are simply absent. The same mistakes in
the settings themselves are also reported when Brievie starts (the container's log and the
api's log: `brievie.W005` for a public name without a trusted proxy).

### How it works (for the curious)

Caddy is the only door. It writes three headers itself on every request to the api and
overwrites what a client sent: `X-Brievie-Route` (`private` only for a source in the home
ranges above, or a Tailscale address for the VPN name, `public` for every other source, the public name, a proxy's headers and your
trusted proxy; the api checks the source again and treats `private` from any other address as
public), `X-Brievie-Client-IP`
(the client's address after Caddy's own trust rules: `X-Forwarded-For` only from
`BRIEVIE_TRUSTED_PROXIES`; nobody reads `CF-Connecting-IP`) and `X-Brievie-Peer-IP`. The api reads
the address and the route only from those, so the sign-in limits count every visitor by their
own address in every way, and a forged header changes nothing. HSTS is Caddy's: 0 by default
on the home and VPN names (`BRIEVIE_HSTS_SECONDS`), one year on the public routes. The api
derives `ALLOWED_HOSTS` and `BRIEVIE_PUBLIC_URLS` from the names; invitation and reset links
use the public address only while the web interface answers there.

**Pair the app at home or through the VPN**, never through the public address (it answers
403 "Koppel de app thuis of via VPN"): the first pairing, and every change of the app's
addresses, go over a connection pinned to Brievie's own certificate authority, so the party
that ends TLS for the public name (Cloudflare, a proxy) cannot hand the app addresses of its
choosing. The QR code marks which addresses carry a public certificate.

The iPhone app needs a version that trusts each address the way it is served (the private CA
at home, the public certificate of your tunnel or proxy) and learns new addresses from the
server without pairing again. Older apps keep working at home; while a public way is on, the page asks to update every
paired app until the first app version with this support is known.

### Problems

- **400 Bad Request:** the name you used is not one of the three names. Check
  `BRIEVIE_PUBLIC_HOSTNAME`, and leave `ALLOWED_HOSTS` and `BRIEVIE_PUBLIC_URLS` out.
- **The app says "niet geverifieerd" away from home:** the app is too old, or
  `BRIEVIE_PUBLIC_HOSTNAME` is not set.
- **Signing in keeps returning to the sign-in page through your proxy:** the request is not
  seen as https or the Host is not passed on; check `BRIEVIE_TRUSTED_PROXIES` and the proxy's
  Host header. The page shows a proxy that names no client and a Host that is not the
  public name once such a request came through (it keeps what it saw for seven days).
- **413:** a scan above the upload limit; behind Cloudflare at most 100 MB.
- **524 from Cloudflare:** an answer took longer than 100 seconds; try again.
- **Your own cloudflared says "502" or a certificate error:** its service must be `https://`
  with TLS verification off or the CA from `/api/v1/server/ca-certificate`, never `http://`.

### Every variable of `deploy/.env.example`

"Made" = filled in by `tools/dev/dev-env.py` (`make dev`, development only) or by Brievie's first
start (the keys). In an installation every variable is a line under `environment:` of the compose
file (section 24); `deploy/.env.example` is the template of the development stack. Examples per
way: H home,
V VPN, T your own tunnel, P own proxy (empty = default or not used).

| Variable | Meaning | Default | H | V | T | P |
| --- | --- | --- | --- | --- | --- | --- |
| `POSTGRES_PASSWORD` | development only: PostgreSQL superuser of the `make dev` database | made | | | | |
| `BRIEVIE_OWNER_PASSWORD` | development only: schema owner of the `make dev` database | made | | | | |
| `BRIEVIE_APP_PASSWORD` | development only: application role of the `make dev` database | made | | | | |
| `POSTGRES_PORT` | host port for PostgreSQL, development only | `5432` | | | | |
| `BRIEVIE_PUBLISH_POSTGRES` | publish PostgreSQL on 127.0.0.1 (development) | off | | | | |
| `DATABASE_URL`, `DATABASE_OWNER_URL` | development only: host-side URLs for `make test` / `make migrate` | made | | | | |
| `SECRET_KEY` | Django secret, at least 50 characters | made | | | | |
| `DEBUG` | development only (`make dev`): the one-container image never passes it on, a server never runs with debug pages | `false` | | | | |
| `CSRF_TRUSTED_ORIGINS` | extra https origins; normally not needed | empty | | | | |
| `BRIEVIE_HTTP_PORT` | a leftover of the old forms in `deploy/.env.example`: the compose file publishes no http port | `80` | | | | |
| `BRIEVIE_HTTPS_PORT` | host port for https; part of the home address; the same number as the left of `ports` | `8443` | | | | |
| `BRIEVIE_HOSTNAME` | the name or IP the phone uses at home | `verander-mij.local` (refused until you change it) | `192.168.1.20` | `192.168.1.20` | `192.168.1.20` | `192.168.1.20` |
| `BRIEVIE_VPN_HOSTNAME` | the server's own VPN name (VPN on the server) | empty | | `nas.tail1234.ts.net` | | |
| `BRIEVIE_PUBLIC_HOSTNAME` | the public name of your own tunnel or proxy | empty | | | `brievie.example.nl` | `brievie.example.nl` |
| `BRIEVIE_TRUSTED_PROXIES` | the address(es) your own tunnel or reverse proxy connects from, CIDR, space separated | empty (none) | | | `192.168.1.20/32` | `192.168.1.5/32` |
| `BRIEVIE_TRUSTED_PROXIES_WIDE` | allow a trusted range wider than a /24 or /64 (never everything) | `false` | | | | |
| `BRIEVIE_PUBLIC_WEB` | web interface and web sign-in on the public address (sign-in there needs two-step verification) | `false` | | | `false` | `false` |
| `BRIEVIE_TRUST_DOCKER_GATEWAY` | count Docker's own gateway address as home (Docker Desktop, rootless Docker); only when no port is forwarded from the internet | `false` | `true` | | | |
| `BRIEVIE_HSTS_SECONDS` | HSTS for the home and VPN names; keep 0 with the private CA | `0` | | | | |
| `BRIEVIE_MAX_BODY_BYTES` | largest request body when a letter is checked (`confirmDocument`); every other request that is no upload is at most 64 KiB | `2621440` | | | | |
| `BRIEVIE_MAX_UPLOAD_BYTES` | largest scan upload; at most 100 MB behind Cloudflare | `33554432` | | | | |
| `BRIEVIE_MASTER_KEY` | encrypts documents; keep a copy | made | | | | |
| `BRIEVIE_BACKUP_DB_PASSWORD`, `DATABASE_BACKUP_URL` | development only: read-only back-up role of the `make dev` database | made | | | | |
| `BRIEVIE_BACKUP_PASSWORD` | back-up encryption (derived by default) | derived | | | | |
| `BRIEVIE_BACKUP_DIR` / `BRIEVIE_BACKUP_REPOSITORY` | where back-ups go (in the compose file the folder is the `/backup` mount) | empty | | | | |
| `BRIEVIE_BACKUP_S3_ACCESS_KEY_ID`, `BRIEVIE_BACKUP_S3_SECRET_ACCESS_KEY`, `BRIEVIE_BACKUP_REST_USERNAME`, `BRIEVIE_BACKUP_REST_PASSWORD` | credentials of a remote back-up | empty | | | | |
| `BRIEVIE_BACKUP_APPEND_ONLY` | the destination accepts only new data | `false` | | | | |
| `BRIEVIE_BACKUP_AUTO_INIT` | prepare an empty back-up folder once, at the start | `false` | | | | |
| `BRIEVIE_BACKUP_HOUR` | hour of the nightly back-up | `2` | | | | |
| `BRIEVIE_ADOPT_VERSION` | moving from `./brievie`, or data without a recorded version: the version that ran (section 21, 24a) | empty | | | | |
| `BRIEVIE_VERSION` | a leftover of the old forms: in the compose file the version is the `image:` line | the release | | | | |
| `BRIEVIE_SCAN_DIR` | a leftover of the old forms: in the compose file the scan folder is the `/scan` mount (only `intake` sees it) | empty: none | | | | |
| `BRIEVIE_SCAN_GID` | the group that may read and write the scan folder | `100` | | | | |
| `BRIEVIE_AUDIT_RETENTION_DAYS` | days the audit log keeps rows (at least 90) | `365` | | | | |
| `BRIEVIE_DB_LOCK_TIMEOUT` | longest wait for a database lock (`15s`, `500ms`, `1min`; `0` is off) | `15s` | | | | |
| `BRIEVIE_DB_STATEMENT_TIMEOUT` | longest time one database statement may run | `120s` | | | | |
| `BRIEVIE_DB_IDLE_IN_TRANSACTION_TIMEOUT` | longest time a database transaction may sit idle | `15min` | | | | |
| `BRIEVIE_SESSION_IDLE_DAYS` / `BRIEVIE_SESSION_MAX_DAYS` | web session limits | `14` / `90` | | | | |
| `BRIEVIE_AI_AUTOPILOT_ALLOWED` | may workspaces switch on the autopilot | `true` | | | | |
| `BRIEVIE_REQUIRE_SECOND_FACTOR` / `BRIEVIE_SECOND_FACTOR_GRACE_DAYS` | who must use two-step sign-in (`none`, `server_admins`, `everyone`), and the days (0-30) to switch it on; a server admin needs it always (14 days, section 18) | `none` / `7` | | | | |
| `BRIEVIE_SETUP_TOKEN` | your own installation code for the first setup (16 characters or more; never printed) | empty (a new code in the log at every start until set-up) | | | | |
| `ALLOWED_HOSTS`, `BRIEVIE_PUBLIC_URLS` | overrides; normally derived from the names above | derived | | | | |
| `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE` | only for local http development | `true` | | | | |

Leave alone: `BRIEVIE_INSTALLATION_ID`, `COMPOSE_PROJECT_NAME` and `BRIEVIE_IMAGE`. Internal
values of the compose file (`BRIEVIE_PUBLIC_HOST_MATCH`,
`BRIEVIE_BEHIND_CADDY`, `BRIEVIE_CADDY_CONFIG`) are no settings.

### Not verified yet

Proven in CI on GitHub's Linux runners: the Caddyfile adapts with and without the extra names
and has one listener that reads no `CF-Connecting-IP`; a request as your own cloudflared sends
it (the https port, the public name as Host, an `X-Forwarded-For` from an untrusted address) is
the public route: app only, the web closed unless `BRIEVIE_PUBLIC_WEB`, pairing 403
`pair_at_home`, a forged route header changes nothing, an unknown Host never reaches the api,
the VPN name is served by the private CA and a request without SNI gets a certificate.
**Not tried: a real Cloudflare tunnel, a real reverse proxy, Tailscale and a real VPN.** The
website page (`/nl/install/#publieke-toegang`, `/en/install/#public-access`) follows this
section.

## 26. Maintainer: the PostgreSQL patch bot (the owner's one-time setup)

Brievie's image holds PostgreSQL. A new PostgreSQL 18 minor reaches users only through a
Brievie release (spec S 13.2), so a bot cuts that release itself (owner decision O1). The tag
is pushed only for a merged pull request whose diff is exactly that bump: the pin in both
Dockerfiles (to a newer build of the same major), the next patch version and the bot's own
CHANGELOG entry, plus the files that repeat the version number (the lock file, the compose
files), changed in the version alone (a pending amendment of O1, see DECISIONS, Task 10 fix
round 1). And only when `main` IS the last release: the tree of `main` equals the tree of the
newest tag and the CHANGELOG has nothing under "Onuitgebracht". When other work is waiting, the
bot does not open the pull request and the scheduled run fails (an issue opens): release that
work first, which also brings the pin (`release-check` refuses a tag whose pin is not PGDG's
newest, so move the pin by hand in that release). The workflows create no tag anywhere else.

How it runs: the scheduled `postgres-minor` job of `ci.yml` (Monday, Wednesday, Friday, from
`main`) compares PGDG's signed package index with the pin. On a newer minor it opens the pull
request `release/postgres-patch` as the App, runs the guard on its diff, and switches on
auto-merge when `guard` is a required check of `main` (otherwise it leaves the merge to you
and says so). `postgres-patch.yml` has the `guard` job on the pull request (no token, no
secret) and, on every push to `main`, a `detect` job that recognises the squash of the App's
merged pull request; only then the `tag` job runs in the environment `patch-bot`, checks the
commit again (guard with the parent's code, `main` was the last release, one version
everywhere, PGDG's newest pin) and the App creates the tag `vX.Y.(Z+1)`. `release.yml` waits until
CI passed on that commit, then builds, scans, pushes and attests as for every release. You get GitHub's release notification.
A hotfix of your own waits for the bot's pull request (or a pin moved by hand) when PGDG
published a newer minor; "Re-run all jobs" of a half-failed release after PGDG published fails
at `check` (re-run the failed jobs only); the run by hand of `release.yml` needs PGDG to be
reachable.

A release, yours or the bot's, comes only from a tested commit: it is on `main` or a `release/...`
branch, and `ci.yml` passed on a push of exactly that commit. A scheduled run, a run by hand and a
pull request's run do not count. `release.yml` waits at most 45 minutes for a CI run that still
goes; after a failed one, re-run CI and then the failed jobs of the release.

This is NOT set up by the repository. Do it once, in this order; until then a newer minor makes
the scheduled run fail and open an issue (`audit-failed`), which is the reminder.

1. **Create a GitHub App** (Settings > Developer settings > GitHub Apps > New), owned by your
   account, name for example `brievie-patch-bot`, no webhook (untick Active), "Only on this
   account". Repository permissions, and nothing else:
   - Contents: Read and write
   - Pull requests: Read and write
   - Metadata: Read-only (always on)

   Subscribe to no events. Generate one private key (a `.pem`), and install the App on this
   repository only (Only select repositories > `Brievie_host`).
2. **Repository settings** (Settings > General > Pull Requests): tick *Allow auto-merge* and
   *Allow squash merging* (the bot merges with a squash; one parent, one commit, is what the
   tag job checks).
3. **Environment** (Settings > Environments > New environment): name `patch-bot`.
   - Deployment branches and tags: *Selected branches and tags*, one rule: `main`.
   - Environment secret `PATCH_BOT_PRIVATE_KEY`: the whole `.pem`, then delete the file. It is
     **not** a repository secret: that would let any workflow run of this repository (a push
     to any branch, a pull request's own workflow file) read it. Only the two jobs that run
     from `main` in this environment can.
   - No required reviewers (the bot must run unattended).

   Repository variables (Settings > Secrets and variables > Actions > Variables):
   `PATCH_BOT_CLIENT_ID` (the App's Client ID, App settings > General) and `PATCH_BOT_LOGIN`
   (the App's pull-request author name, `<app-slug>[bot]`, for the name above
   `brievie-patch-bot[bot]`).
4. **Ruleset: tags** (Settings > Rules > Rulesets > New tag ruleset). There is none today, so
   any writer can create or move a `v*` tag. Create one: name `Protect release tags`,
   Enforcement *Active*, target *Tags*, include `refs/tags/v*`, rules *Restrict creations*,
   *Restrict updates*, *Restrict deletions* (this also blocks force pushes). **Bypass list**
   (Bypass mode: Always): the *Repository admin* role and the App `brievie-patch-bot`. Then the
   App may create a `v*` tag, you may, and nobody may move or delete one.
5. **Ruleset: main** ("Protect main"). Add the status check `guard` (job of
   `postgres-patch.yml`) to the required checks next to the others. It is skipped for every
   pull request that is not the bot's, which counts as passed; for the bot's it fails when the
   diff is more than a patch release. The scheduled job switches auto-merge on only when this
   is set, and switches it off again when the open pull request fails the guard.
   Then tick *Require review from Code Owners*, and add the *Repository admin* role to the
   **Bypass list** of this ruleset (Bypass mode: *For pull requests only*). Why both:
   - `.github/CODEOWNERS` names you only for `/.github/` (the workflows and the scripts they
     run, the bot's included) and `/.trivyignore.yaml`. So a change to a workflow, a script
     or a scan exception cannot merge without your review, and that is the boundary around the
     App's key.
   - The bot's own pull request changes none of those paths (the pins, the version, the
     CHANGELOG, the lock file, the compose files), so it needs no review and merges by itself.
   - You cannot approve your own pull request, so your own changes to those paths merge
     through the bypass (you choose "bypass rules and merge" on that pull request).
   Without the code-owner review the boundary does not exist: whoever can merge a workflow
   change into `main` can use the key.
6. **Try it** without waiting for PGDG: run `ci.yml` by hand on `main` (Actions > CI > Run
   workflow). With the pin at the newest minor the job `postgres-minor` ends green and does
   nothing. (On another branch the environment refuses the run, on purpose.)

What the setup gives and what it does not. The App can push the branch `release/postgres-patch`,
open that pull request, merge it when the checks pass and create a new `v*` tag; it cannot move
or delete a tag, push to `main` or change a workflow's rights. Its private key is the one
secret, readable only by runs on `main` in the environment `patch-bot`. Whoever can push to
`main` (you, and anyone you give write access and let bypass the ruleset) can change those
workflows and so use the key: the boundary is the review of `main`, which is why code-owner
review of `/.github/` matters. If the key leaks, delete it in the App's settings and generate a
new one.

Check a release's supply chain after it is out (any machine with the `gh` CLI):

```text
gh attestation verify oci://ghcr.io/stijnvandepol/brievie:X.Y.Z --owner stijnvandepol
gh attestation verify oci://ghcr.io/stijnvandepol/brievie:X.Y.Z --owner stijnvandepol \
  --predicate-type https://spdx.dev/Document/v2.3
```

The SPDX SBOM (`brievie-X.Y.Z.spdx.json`, of the amd64 image) is also an asset of the release.

When the owner also publishes to Docker Hub, the same digest has a second name,
`docker.io/<owner>/brievie:X.Y.Z` (the name is the repository variable `DOCKERHUB_REPOSITORY`;
`ghcr.io` stays the first name and the one this guide uses). It is a copy of the digest that
was scanned and attested, not a rebuild, so both attestations verify for it too:

```text
gh attestation verify oci://docker.io/<owner>/brievie:X.Y.Z --owner stijnvandepol
gh attestation verify oci://docker.io/<owner>/brievie:X.Y.Z --owner stijnvandepol \
  --predicate-type https://spdx.dev/Document/v2.3
```

Neither name has a `latest` tag: always pin the version.
