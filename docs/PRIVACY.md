# Privacy: where your data is and what leaves the server

This describes the server as built (phase 1d part A: members, roles and devices, with
recorded consent for AI). It is updated with every phase.

## What is stored, and how

| Data | Where | Protection |
|---|---|---|
| Page images of a document | Files in the `documents` volume | Encrypted (AES-256-GCM) with a key per workspace; that key is stored wrapped with `BRIEVIE_MASTER_KEY` |
| The original of an uploaded file ("Brief toevoegen" in the web: PDF, JPEG or PNG) | Files in the `documents` volume, next to its pages | Encrypted like the pages, bound to its place. Kept so you can download it ("Origineel downloaden"); an upload therefore takes about twice the space of a scan. Its file name is kept without folders and with BSNs masked; it is never logged or sent to an AI service |
| API key of an external AI service | Database | Encrypted with the workspace key |
| Recognised text (OCR), proposals, summaries, tasks, persons (names and name variants), labels, rules, the history of changes | Database | **Not encrypted**: needed for review and (later) search. Protected by row-level security per workspace and by masking BSNs before anything is stored. Put the database volume on an encrypted disk |
| The decisions about AI (see "Consent for AI") | Database | Not encrypted; row-level security per workspace. No API key, no full address, no document text |
| The list "Nooit naar AI": which persons, senders and subjects, and whether the scan folder (see "Letters no AI reads") | Database | Not encrypted; row-level security per workspace. Only administrators get it from Brievie; it can tell something about a person |
| Passwords, pairing codes, device tokens, invitation and reset links | Database | Only as hashes (the pairing code also as a key derived from it, sealed with the master key, for the ten minutes it lives) |
| Accounts: name, e-mail address, whether the account is switched on, whether it is a server admin | Database | Not encrypted; the account belongs to the whole server, not to one workspace |
| The secret of an authenticator app (two-step verification) | Database | Sealed (AES-256-GCM) under a key derived from the master key, bound to its account; a database dump without the master key gives no secret. In the back-up in its sealed form |
| Payment details of a payment task (payee, IBAN, payment reference), confirmed by a person | Database | The IBAN is sealed (AES-256-GCM) with the workspace key, bound to its task, with an HMAC-SHA256 digest under a key derived from the master key per workspace, to compare it with earlier letters of the same sender. Payee and reference are plain columns (not encrypted). Unsealed copies remain: the AI's proposal rows hold the IBAN, payee and reference in clear, and the letter's own text holds them as printed; a database dump without the master key shows those. Only the confirmed IBAN is sealed. Never logged or in the audit log; a change leaves a history line that names the changed fields, never their values. A Belastingdienst payment reference holds digits of the BSN; it is kept whole because it must be copied |
| Recovery codes of two-step verification | Database | Only as HMAC-SHA256 under another key derived from the master key: a leaked dump cannot be tried against them without that key |
| Web sessions: client address, a short description of the browser ("Firefox op Windows"), start and last use | Database | Not encrypted; removed when the session ends or runs out |
| Devices: name, app version, when paired and last used | Database | Not encrypted |
| The audit log (see "The log") | Database | Not encrypted; row-level security per workspace; the application cannot change or delete rows |
| A member's export (see "The export") | Files in the `documents` volume, under `exports/` | Sealed (AES-256-GCM) while it is stored; not in the back-up |
| Back-ups | Only the destination you chose (a disk, a NAS share, a REST server or S3-compatible storage) | Encrypted by restic with the back-up password. The database dump is streamed into the back-up and never stored unencrypted outside the database. The master key is not in a back-up. See `docs/SELFHOST.md` |

A BSN (citizen service number) is replaced by `[BSN]` before text is stored, logged or
sent to an AI service. The page image itself still shows it; that file is encrypted. A valid IBAN, or a 16-digit payment reference with a valid check digit that a word
before it names ("Betalingskenmerk", "onder vermelding van"), is left whole, also right
after the word "BSN"; their digits are not a BSN. A BSN written into such a number by a
sender would stay readable there: an accepted, bounded trade-off.

Logs never contain document text, names of persons or labels, rule names or values,
tokens or passwords.

Who sees which letter follows the workspace's settings (**Instellingen → Wie ziet wat**),
not the workspace alone. In *Thuis* everyone sees all post, except private letters. In an
*Organisatie* everyone sees the post on their own name and that of their departments;
whoever sorts post ("Verdeelt post", or the admins while nobody does) sees post that
carries no name anybody reads; admins read all post only while "Beheerders lezen alle
post" is on. A private letter is seen only by its readers (see "Privé-post" below). The
database enforces this (row-level security), not only the screens, and every change that
lets somebody see more is previewed and confirmed by an admin. Every member reads who can
see their own post under **Wie kan mijn post zien?**, and on a letter who can see it.

### The scan folder

A letter on the scan folder's share is **not encrypted** from the moment the scanner writes
it until Brievie has taken it in and removed it: normally one to two minutes, longer while
the `intake` service is down, and indefinitely for a file in `mislukt/` (Brievie never
touches those) or in a folder Brievie does not read. Advice: give rights on the folder to
the scanner's account and the group `users` only, not to every staff member; switch SMB
encryption on in DSM; the Scanmap page warns when files wait longer than an hour and lists
what is in `mislukt/`. One folder serves every workspace on the server, so whoever can write
to it can put a letter in any of them, and on anyone's name through a person's folder.

What Brievie keeps about a file on the share: its path (exact, to find it again), size,
time and file number, and the reason a file was refused; rows of imported files are removed
after 30 days. Names of files and folders are BSN-masked before the Scanmap page shows them
and never appear in a log or an audit row; the audit log records who switched the scan
folder on or off, not the folder's name. The original is sealed before it is written to the
`documents` volume, and its text is BSN-masked like any other letter.

## What leaves the server

| AI setting of the workspace | What is sent, and where |
|---|---|
| `off` (default) | Nothing |
| `local` | The text without codes, only a BSN that Brievie recognises masked, with the names of the workspace's labels and the names and name variants of its persons, to an address inside your own network only (for example Ollama). Brievie looks the name in the address up at every request and connects only to a private address (or the machine itself); a name that leads to the internet gets nothing, the letter fails (`ai_address_refused`) and the send log says `address_refused`. Tailscale's range (100.64.0.0/10) does not count as your own network. With "Labels voorstellen" or "Personen herkennen" off (below) that list stays home here too. A model with the tag `cloud` or `...-cloud` is refused: Ollama runs those on its own servers. Brievie sees only the name, so a copy of such a model under another name is not recognised; `OLLAMA_NO_CLOUD=1` on Ollama itself switches them off. The privacy preset does not apply. Never ids, rules or the page images |
| `external` | The letter as the workspace's privacy preset says (below; `masked` by default), to the AI service you configured (default: Mistral, Paris). Never ids, rules or the page images |

The lists go along so the AI can choose labels and addressees from the workspace's own
lists; it answers with short numbers that the server translates back, and only the
workspace's own labels and persons can be chosen. At most 50 persons and 100 labels
are offered per letter. Rules are never sent. With `off`,
names are still recognised in the letter and rules still run, on the server itself.
Of the letter's text at most the first 30,000 characters go, whole pages while they fit;
the AI does not read what comes after that.

### What the AI does, and the pause

An administrator switches each of these on or off (page "AI en privacy", `updateAiChoices`),
for a service on the internet and for one on your own network. The sender, the type and the
date of a letter belong to reading it and have no switch.

| Switch | Off means | Does less go along? |
|---|---|---|
| Samenvatting | The AI is not asked for a summary | No, the same text goes |
| Taken en termijnen | The AI is not asked for tasks | No, the same text goes |
| Betaalgegevens | No payment block. A summary or a task can still name an amount | No, the same text goes |
| Labels voorstellen | The AI suggests no labels; your rules still do | Yes: no label names |
| Personen herkennen | The AI chooses no person and names no new one; Brievie still recognises known names itself | Yes: no list of persons. The text stays the same, so a name in it goes as the preset says |

Brievie leaves out of the answer what was not asked. Without tasks, payment details or persons
the autopilot confirms no letter (see "Automated processing").

**The pause** (`pauseAi`, administrators) stops the AI and keeps the service, the key, the
agreement and every choice. While it lasts nothing goes to the AI, on your own network neither,
and new letters are read as with `off`. A request that is already under way cannot be stopped;
a usable answer is kept as proposals for a person to check. The autopilot does nothing during a
pause. A letter that was read without AI because of the pause says so on its page, and **the AI
cannot read it later any more**: not by itself, and there is no button for it (`retryProcessing`
is for a letter whose reading failed). A letter that would not have gone without the pause either
(private, "niet naar AI", a choice "Nooit naar AI") does not name the pause. Going on asks for no new agreement. Switching AI off
ends the pause; another service or model keeps it.

### Privacy presets (external services only)

An administrator chooses per workspace how much of a letter an external service gets
(page "AI en privacy", `updateAiPrivacy`, or `configure_ai --privacy`). Every change is a row in the
workspace's log (`ai_privacy_changed`). A BSN that Brievie recognises is always masked. The table
shows the lists with "Labels voorstellen" and "Personen herkennen" on.

| Preset | What goes to the external service |
|---|---|
| `masked` ("Gemaskeerd", the default, also for every workspace that existed before) | The letter's text with every name of the workspace's persons, address, postcode, phone number, e-mail address and number (IBAN, customer, policy or invoice number, licence plate) and birth date that Brievie recognises replaced by a code such as `[PERSOON_1]` or `[IBAN_1]`. Dates, amounts and the sender stay. Only the persons the letter names go in the person list, as their code (a name that several persons share puts none of them in it); the label names go along, except of a label whose name holds something that must be a code, or an address, number or contact detail that is a code in this very letter ("Klant 88412907") |
| `strict` ("Streng") | As `masked`; also a sender of a letter confirmed before becomes `[AFZENDER]`, the addressee `[ONTVANGER]`, and a name after a title ("dhr.", "mevrouw", "t.a.v.") a code. No label names, unless an administrator switches them on; then still not of a label in which Brievie recognises such a name or sender, one word of the name of any person of the workspace (also when the letter does not name them: "zorg piet"), or the street of an address in the letter |
| `full` ("Volledig") | The text with only a BSN that Brievie recognises masked, the label names, and the names and name variants of the persons Brievie recognises in the letter (everybody who shares such a name included), no longer of all persons. Needs a separate agreement to the current notice; `full` agreed to under notice version 1 runs as `masked` until agreed again |

`masked` and `strict` always mask names; addresses, contact details (phone, e-mail) and
numbers an administrator can switch off one by one. Choosing another preset sets the label names
to the standard of that preset: off under `strict`, on under `masked` and `full`. An
administrator can change that afterwards. Who wants names to go along chooses
`full`, with its own agreement. Every person of the workspace is masked, also an archived one,
and a label marked "nooit naar AI" is never in the label list, under any preset.

**Sending more asks again.** Any choice that lets more go than what is in force needs an
administrator's agreement to the notice: `full`, `masked` after `strict`, a category switched
off, label names or the list of persons switched on. One agreement covers the whole stored
choice, also a part that was chosen before and waited for a newer notice; the notice names all
of it. It is a row of the consent history (`notice_agreed`) with the
preset and what it lets through. Sending less never asks. The notice says since version 3
that a category can stay readable; one switched off under an older notice (before 0.10.1) is
masked all the same until an administrator agrees again. Since version 4 it says that label names
can go along under `strict` too; under an older notice they stay back there. On your own network
nothing is asked: moving to a service on the internet asks for everything that is on then.

**Health, money and debts go along under every preset**, `strict` too: only names, addresses,
contact details and numbers become codes, not what a letter is about. A letter that should not
go is marked "niet naar AI", or gets a label marked "nooit naar AI". An administrator can also keep
letters home by person, sender, subject and scan folder ("Letters no AI reads", below).

**Masked is not anonymous.** Brievie masks what it recognises: a name the workspace does
not know (a third person, a doctor) stays under `masked`, and the rest of a letter can still
tell who it is about. The codes and what they stand for are kept in memory for one request
only; the answer's codes are turned back into the letter's own words before anything checks
or stores them, so a proposal, a quote, an IBAN and a summary hold real text, as before. A
code the answer makes up is dropped (that value or that pick goes).

**A last check before anything leaves.** After masking, a separate check with its own,
looser rules reads the whole outgoing message (the letter and both lists). When it still
finds a known name, an IBAN, a postcode, an e-mail address, a phone number, a long number or
a BSN of a category that should be masked, nothing is sent: the letter is read as with `off`
and the send log says `blocked_by_guard`, with counts only.

**Checked again right before sending.** Masking takes a moment. Directly before each request
Brievie reads everything again it was made from: whether the letter may go (private, "niet naar
AI", its labels, the rules, the choices "Nooit naar AI"), the pause, the service and its key, the preset, the tasks, the
persons, the label names and, under `strict`, the senders. When something changed, the request is
made anew from what holds then; when it changes a second time, the letter waits and is tried again
later. What is left is the moment of sending itself: a change made while the request is being sent
does not stop it.

**What the AI would see.** Every member who may read a letter can ask what the AI service
would get for it now (`previewAiRequest`, web session only): the exact text and lists, the
counts and the check's verdict, or why nothing would go (the pause too). Under `strict` the
server can turn more senders into a code when it really sends: it knows senders from letters
this member may not see. An administrator can try each preset
on a made-up sample letter before saving it (`previewAiPrivacySample`); it uses no data of the
workspace except the names of its persons and labels. Both are computed on request, never
stored or logged, and answered with `Cache-Control: no-store`.

Some letters are never sent, whatever the setting; they are read as with `off`:

- a private letter, to an `external` service (a `local` one may read it);
- a letter marked "niet naar AI", to no service at all;
- a letter with a label marked "nooit naar AI" when its reading starts, to no service at
  all. In a new home workspace the label Zorg is marked; existing labels are not changed.
- a new letter that would get such a label, or become private, from what is settled without
  AI: before the AI call the server runs the workspace's rules on the letter's text and
  its settled facts (`first_reading`). A rule that would add a "nooit naar AI" label (also
  as a proposal) keeps it from every service; one that would make it private (an automatic
  rule, or Zorg where care is private) keeps it from an external one. A person the letter
  names clearly (as name matching would propose them) counts as its addressee here. Private wins: such a
  letter is logged `excluded_private`. A rule that needs the AI's own reading (the type of
  letter) cannot be foreseen; it holds back the next reading;
- a letter that meets a choice "Nooit naar AI" of the workspace, to no service at all ("Letters no
  AI reads", below).

"Niet naar AI" and "nooit naar AI" go on by anyone who may change the letter or edit the
label. Off lets text go out again: a letter's only by whoever switched it on or an admin, a
label's only by an admin, both only in the web interface. The letter's history says which
way it went; a label's change is in the workspace's log. It holds from the next reading on: text
that was sent before is not taken back. The same holds for a letter that becomes private after an
AI service on the internet read it: its text has already gone. The letter's page names the
service on the internet whose proposals it holds.

**What was sent, per letter.** Everyone who may read a letter can open "Wat is er van deze brief
naar de AI gestuurd?" on its page (`listDocumentAiRequests`, web session only): the newest 20
requests of the last 180 days that left, also one without a usable answer. For each: when, the
service's host, the preset, how many values were a code, and which kinds could go along readable
(the API answers the model too). Never text or names. That a letter was kept from the AI, and why, is not in this
list: the reason could tell of a label the reader may not see. (A choice "Nooit naar AI" is named on
the letter's page itself, by its kind only.) Under `strict` it gives **no
counts**. There a known sender is a code too, so a count could tell that the sender is known from
a letter this reader may not see.

Each request to the AI service leaves one row in the send log, and so does each letter kept from
it; a letter that a pause kept home leaves none. Administrators read the log
(`listAiRequestLog`, web session only), but since 0.10.3 not every row: that a letter was **not** sent (kept home
for any reason, or stopped by the last check) is shown only to an administrator who may read that
letter, and to nobody once it is in the trash or purged. Rows of a request that left (`sent`,
`failed`) are shown to every administrator, also about a letter they may not read. When an answer is of no use Brievie
asks once more: that is a second row. A row holds: when, the letter's id, the service's host (`local` for your own
network), the model, the privacy preset, whether it was sent, failed, kept back and why, or
stopped by the last check, per category how many values were masked (or what the last check
found), which kinds could go along readable, and the version of the notice the consent was given
under. Never text, names or the key. When a first try left and a second may not go any more, there is one row, `failed`: text did
leave. A private letter kept back is always logged as private, never with its flag, label or choice.
A letter kept by a choice "Nooit naar AI" is logged as that, never which choice. Rows are
removed after 180 days.

One thing can still be guessed: when the workspace's log names a letter (it was made private,
for example) and the send log has no row of it, it may have been kept home. It can also be a letter
that is not read yet, that was read while the AI was off or paused, that failed before the AI step, that is an
own document (no AI reads those), or whose rows were older than 180 days.

### Integrations (Koppelingen: Paperless-ngx and webhook)

This is separate from the AI setting: with AI `off`, a letter can still leave through an
integration. There is none until an administrator adds one (**Instellingen → Koppelingen**) and
agrees to its exact address; another address asks again. The address can be on your own network or
on the internet: Brievie sends to what the administrator typed (`http://` only to a private
address, after a tick).

| Integration | What is sent to that address |
|---|---|
| Paperless-ngx | **The whole file of the letter**: the original, or a PDF of its pages as they are stored. So everything on the page goes, **a readable BSN too**. An original goes unchanged: a photo with its EXIF data, which can hold the place it was taken. With it: a title (sender and date, or the title of an own document), the letter's date, the sender, the type, the names of its labels and a tag (`brievie`), and a file name with the letter's id. A BSN is masked in the title and the sender only. Not the recognised text, the summary, the tasks or the persons |
| Webhook | A signed message with ids (of the delivery, the workspace and the letter), the time and a link to the letter, which holds your server's address. No sender, type or content. The link opens only for somebody who signs in and may read the letter |

- **When a letter goes.** To Paperless when a member presses "Naar Paperless" on a letter; to either
  one when a rule with "Versturen naar" applies to a letter that is confirmed. A rule never sends a
  private letter, and does not send one that the autopilot confirmed unless somebody runs the rule by
  hand. A member can send a private letter to Paperless, after an extra confirmation.
- **Other calls.** Before a file goes, Brievie asks Paperless whether it has that file (by its
  SHA-256) and looks up the names of the sender, the type and the labels, which it adds when they are
  missing. After it, Brievie asks whether the file was processed. "Test" sends a webhook a signed
  message with the id of the workspace, an id of the message and the time, nothing about a letter;
  it asks Paperless one question without a letter.
- **Stopping.** Remove the integration: the agreement ends and letters that still wait are not sent.
  **What was sent stays there.** Deleting a letter in Brievie, also for good, does not delete the copy
  in Paperless: remove it there. Whoever may look in Paperless sees it, whatever Brievie's own
  settings say.
- **What Brievie keeps.** The address (not encrypted) and the key or secret (sealed with the
  workspace key). A history of agreements: who, when, the host, the port and a hash of the address. The
  workspace's log says that an integration was added, changed, agreed to or removed, and that a member
  sent a letter, with ids and the kind only. For a change it says which setting (the address or the
  secret, for example), never its value. The letter's own history says where it was sent, also
  by a rule. A row per delivery (when, whether it went, an error code) is removed 30 days after it
  is done. The server's log holds ids and codes, never an address, a name, a key or a letter.

Reading an uploaded file happens on the server itself: its pages are drawn with PDFium
and its text read with Tesseract from those pictures, both inside the Brievie image. A
PDF's own hidden text is not used: only what the page shows is read, and a letter from a
PDF is never confirmed by the autopilot on its own. Nothing of the file leaves the server
for that; only the text, BSN-masked, goes to an AI service, and only
with recorded consent, exactly as for a scan from the app. (Paperless gets the file itself, above.) A photo's EXIF data (such as
the place it was taken) is not kept in the pages; the original keeps it, as you sent it.

### Letters no AI reads ("Nooit naar AI")

An administrator can keep letters from every AI service, also one on your own network, by four
choices (page "AI en privacy", `setAiExclusion`, web session only). The list starts empty, also
after an update. Brievie judges a letter on the server itself, on the text as it was read from the
scan.

| Choice | A letter stays home when |
|---|---|
| A person or department | It names them (below), or they are already on the letter as addressee. Archived persons count too |
| A sender | The name stands in the first 1,000 characters, whole and without its legal form ("Vattenfall" and "Vattenfall N.V." are one). A sender that a person confirmed or filled in does not count by itself. A name of three characters or fewer ("ING") counts only as typed or in capitals. A name that a hyphen breaks over two lines counts. A letter that names the sender there for another reason stays home too |
| A subject: health, debts, or police and justice | It holds words of that subject. The page shows the words. Dutch letters only |
| The scan folder | It came in through the scan folder |

Such a letter is read as with `off`, and the autopilot does nothing with it.

**Choices hold for new letters.** They hold from the next reading on, and are read again right before
each request. What was sent before cannot be called back. Putting something on the list asks nothing;
taking it off asks for a short yes, as new letters then go again. A letter that was read without AI
is not sent later by itself, and there is no button for it.

**Brievie misses letters.** Subjects are found by lists of words, not by understanding the letter.
Measured once, on 72 invented letters that nobody tuned the lists on:

| Letters | Result |
|---|---|
| About health | 15 of 16 found |
| About debts | 15 of 16 found |
| About police and justice | 12 of 16 found |
| About none of these | 6 of 24 kept home by mistake; 16 of those 24 were made to be hard |

Of the 48 letters about a subject, 5 also got another subject. These are small numbers and invented
letters: your own post can do worse. A letter that must not go is safer with "niet naar AI" when you
add it.

**When a name counts.** A full name or a written name variant counts anywhere in the letter, and so
does a surname or first name that nobody else in the workspace has. Somebody who
is in Brievie by one word ("Roos") counts only with a capital, or right after a salutation or title; one of
two characters ("HR") only as it stands in Brievie or in capitals. A surname that several
persons share counts only with an initial or first name that fits: with Jan and Eva de Vries in the
workspace, "J. de Vries" and "De Vries, Jan" count for Jan, and so does "Johannes de Vries" as long as
nobody known is called that. Any other word with a capital and the same first letter near that surname
counts too, so with Jan on the list "Jaarafrekening Eva de Vries" stays home; "Familie de Vries" and
"Geachte heer De Vries" count for nobody, so **that letter goes**. A first name that several persons share does not
count by itself either. With a shared surname some forms are still missed, such as "(J.) de Vries",
"DE VRIES (J.P.)" and "Naam de Vries Voorletters J.P.", and so is a name that was read wrongly from the
scan. In a letter that holds surnames of the workspace thousands of times, everybody with a
surname that is not read any more counts.

**A namesake makes a name count for less.** When a second Bakker comes into the workspace, "Geachte heer
Bakker" no longer counts for the first one, and **such letters go to the AI again**; a second Jan does
the same to "Beste Jan". Any member can add a person, and so can somebody who accepts an invitation.
Archived persons are namesakes too. The log tells administrators (below).

**Changing a person changes what counts.** The choice follows the person, not the name. After a rename,
or when name variants are cleared, letters that hold only the old name go to the AI again, without a
question. Administrators can do that, and members too for a person without an account (not for a
department). Keep the old name as a name variant. Deleting a person removes the choice, with a row in
the log.

**The log says when names changed.** Administrators read a row (`ai_exclusion_names_changed`) when a person
on the list got another name or other variants, or when somebody new or renamed has a first name or
surname of a person on the list. It says which of the two and who did it, never whose name it is.
Whoever made the change is told nothing.

**Going back brings back an older list.** After restoring a back-up, also to go back to an older version,
the list is as it was in that back-up. Choices made since are gone, and new letters they kept home go to
the AI again. A version from before the list has none at all. Look at the list after every restore.

**The names themselves can still go along.** The list of persons that goes along with other letters
does not change. An AI on your own network still gets the names of persons on "Nooit naar AI" in that
list. A service on the internet gets such a name only under `full`, with a letter that holds a surname
or first name they share with somebody else ("Familie de Vries").

**Who sees the list.** Only administrators see which persons, senders and subjects are on it. A
member sees only that there are exceptions. The workspace's log says that a choice changed: its
kind, on or off, and for a subject or the scan folder which one; never the name of a person or
sender. The letter's page says to whoever may read the letter what kind of choice kept it home
("een persoon in deze brief staat op Nooit naar AI"), never the name.

**What can still be worked out.**

- By an administrator, about a letter they may not read: a row `sent` or `failed` tells that none of
  the choices held for it at that moment. A letter that the workspace's log names and that has no
  row may have been kept home (see "One thing can still be guessed" above). The workspace's log also
  says when the AI was off or paused, so an administrator can sometimes conclude that it was, and
  with few choices on the list guess which.
- By a member: whoever adds a letter of their own with a name in it reads on its page whether that name
  is on the list. A summary that is missing would tell the same. It goes faster without new letters:
  put another person on a letter of your own and open "Wat ziet de AI?" each time, and it says whether a person
  on the letter is on the list. A member can go through everybody in the workspace that way. So the list
  is not secret from members who want to know; it is only not shown.

**When "Gelezen zonder AI" is wrong.** The page of a letter says that a choice kept it home, unless
the send log knows that its text left before. In two rare cases the log does not know, and the page
can name a choice although the text did leave earlier: when the server's worker was killed during the
request, before the row was written, and when a letter is processed again after its rows were removed
(180 days). Nothing extra is sent then; only the reason is wrong.

## Consent for AI

AI is off until an administrator of the workspace switches it on: on the page "AI en privacy" of
the web interface, or with `manage.py configure_ai`. Both go through the same rules.

- **Asked first.** Before a workspace is switched to `external`, the command says in
  Dutch (notice version 4): that a known service is a processor under its terms for its API,
  and that whether this holds for the administrator's plan (a free key, for example) is in
  those terms (for another address: that Brievie does not know); what each privacy preset sends
  and which one is chosen ("gemaskeerd", never "anoniem"); what never goes; the service,
  host, country and where it processes the text (Mistral: in the EU; OpenAI and Claude: the
  United States or elsewhere, Claude without an EU-only option; another address: unknown,
  look it up yourself); that the known services keep the text up to about 30 days unless a
  zero-data-retention agreement exists, which Brievie cannot arrange or check, and that
  whether they train on it is in their terms, to check there (read on 21 December 2026); that
  the administrator decides for everyone whose post is in the workspace; that switching off
  does not take back what was sent; and that another address asks again. A consent under version 1 stays valid for
  `masked` and `strict` with everything masked; `full` needs version 2 or later, a category
  left readable version 3, label names under `strict` version 4. Agreeing to it is a row of its own in the
  consent history (`notice_agreed`, with the notice version and the preset). It goes on
  only after the word `akkoord` is typed, or with `--accept-external-ai` in a script,
  which states the same. Without either, nothing changes. The web interface shows the
  same text, written by the server, in a dialog with a tick box "Ik heb dit gelezen en
  ga akkoord, ook voor iedereen van wie post in deze werkruimte staat"; the browser then
  sends back the address the text was about and a fingerprint of what it described (the
  address, the notice version, the preset, what is masked, the label names and the tasks).
  The server refuses a yes without that fingerprint, or when it does not fit what would be
  stored now. An agreement for one service or choice can therefore not switch on another.
- **Recorded.** Every decision is a row the application only adds, never changes: who
  (the administrator's account from the web interface or the app, `command line` from
  the command), when, the
  mode, the supplier, the host of the address and the model. Switching AI off, moving to
  another service and moving to the own network are rows too. The application's
  database role can add and read these rows but not change or delete them (a database
  privilege, tested). The owner of the database still can, so this protects against a
  bug or a hacked application, not against whoever runs the server.
- **Asked again for another address.** A consent covers one address (host, port and
  path). Another model or a new key at the same address is recorded without a new
  question; any other address needs a new `akkoord`. `local` is recorded without a question: nothing leaves the network.
- **Enforced.** The server sends text to an external service only while there is a
  consent for exactly the configured address, and it follows no redirect to another
  one. A workspace that was set to `external` before consent was recorded reads no
  letters with AI until `configure_ai` is run once more; letters scanned in between
  fail and are started again by hand.
- **Visible.** Every member sees on the Inbox, Post and "AI en privacy" pages whether AI is on or paused, which
  service and country the text goes to and since when. Somebody who is invited sees
  the same line on the invitation page before accepting, and so does anyone who holds the
  invitation link, with a yes or no whether a key is stored (never the key). Only an administrator can change
  it; a member or viewer gets no buttons and the server refuses them. The API gives the same
  (`GET /api/v1/workspaces/{id}/ai`: mode, supplier, host, since, and whether a key is
  stored; the model for an administrator only), never the full address or the key.
- **The API key only goes in.** It is typed in the form or asked by the command, stored
  encrypted with the workspace key, and never sent back to a browser or an app, not
  shown again and not logged. Changing the model keeps the stored key; a key never
  moves along to another address, there it must be typed again. Changing the AI
  settings is limited to 10 attempts per 10 minutes per administrator and workspace.
- **Limits.** Consent is the administrator's, for the whole workspace: there is no
  consent per member or per letter. Switching off stops sending; it does not take back
  what a service already received. The people who write to you are not asked.

The iPhone app recognises the text on the phone itself and uploads the pages and that
text to your server only.

## Automated processing (the autopilot)

Normally a person checks every letter before it is final. An administrator can let
Brievie skip that, per workspace: put letters under persons and labels by itself, and
confirm them by itself. That is automated processing without a person in between, so:

- **Opt-in, off by default.** Only an administrator can switch it on, from a web session
  (not with a phone's token), only while AI is on, and only after reading the notice the
  server shows and agreeing to it. The notice says nobody checks first; the AI believes
  what the letter says, so a wrong or misleading letter gives a wrong sender, date or
  task; what the guard rails check; that Brievie can still miss something, so read the
  letters that matter yourself; and that everything automatic is marked and can be undone.
- **Logged.** Every switch that changes is a row in the log: who, when, which switch
  (`ai_auto_organise` or `ai_auto_confirm`) and whether it went on or off.
- **Marked.** What Brievie did by itself has no person behind it and says so: the list
  and the letter show "Automatisch door AI", so does a task the AI made (also in the task
  list of the API, `created_by_ai`), the history says it was automatic, and the list can be
  filtered on it. No user is recorded for what nobody did.
- **Reversible.** A member can undo an automatic label or person, and reopen a letter
  Brievie confirmed ("Zelf controleren"): its fields are emptied and the tasks Brievie
  made that are still open are removed. A change somebody undid is not made again.
- **Nothing extra leaves the server.** It uses the answer the AI already gave; no more
  text goes to the service than without it. Switching AI off, changing the mode
  (external or local), or agreeing to another address switches both off. Confirming needs
  the AI's tasks, payment details and persons: switching one of them off switches confirming
  off, and it stays off when they come back. An answer that does not say who the letter is
  for, or whether that is somebody Brievie does not know, is never confirmed either; it stays as
  proposals. During a pause the autopilot does nothing. A
  server owner can forbid it for the whole server
  (`BRIEVIE_AI_AUTOPILOT_ALLOWED=false`, see SELFHOST).
- **What the guard rails check.** A letter is confirmed only when the sender, the date
  and every deadline the AI gives are literally in the letter (with enough certainty), and
  at least one task has a date: a letter that asks nothing, or whose tasks have no date,
  always waits for a person. A letter that names a term also waits unless that term is the
  date of a task and every task has a date; one with an invoice due date unless every
  payment has a date. A rule's proposal to put a person on a letter is
  never applied. A rule's label only when the rule holds on what is settled (its words
  in the letterhead, a sender or type a person confirmed, labels and persons already on
  the letter), or when the AI picked the same label with a confidence of 0.800 or more;
  not when the rules disagree on the letter, when more than three rule labels qualify,
  or when the administrator agreed only to the notice from before this rule (they are
  asked to agree again). An AI pick of a person only when the letter's quote names that
  person.
- **Limits.** It reduces checking; it does not make the AI right. The rails check that a
  value is in the letter, not that the letter is true: whoever writes a letter decides what
  is in it, so a wrong or misleading letter can still be confirmed with a wrong sender,
  date or task. A wrong name match, a needless task or a term the rails do not recognise
  can be applied or confirmed without anyone looking.

## Members, sessions and devices

- **Who can do what to an account.** A workspace admin can invite, change roles, remove
  a member and, for a member whose only workspace this is (and who is no server admin),
  make a reset link, end the sessions and revoke the phones. A server admin can do the
  same for every account. Nobody can read another person's password. Nobody can make a
  reset link for their own account.
- **What a reset does.** The person who holds an admin's reset link chooses the new
  password; the account's sessions end and its phones are unpaired. The member gets a
  notice. **An admin who made a reset link and used it can sign in as that member.**
  That is what a reset is; Brievie cannot prevent it, and records it: the log shows the
  link's creation, who made it, and the revoked phones. The first session after a reset
  cannot dismiss the member's notice, but a later one by the same admin can, so the
  notice is not proof.
- **Sessions and phones.** A member sees their own sessions (address, browser) and
  phones (name, app version). An admin sees a member's phones, not their sessions. A web
  session ends after 14 days unused or 90 days at most; a phone after 180 days unused.
- **Two-step verification.** A code from an authenticator app after the password, or a
  recovery code for a lost phone. The secret and the recovery codes are shown once, when
  they are made (answers that are not cached), and are never in a log, a log row, a notice
  or a later answer. A wrong code is logged as a failed sign-in (no code in it); after
  five wrong codes within 15 minutes the second step of the account locks, for 15 minutes,
  doubling each time up to a day, and the member gets a notice that somebody had the
  password but not the code. An admin who clears a member's lost factor is logged, the
  member is told and every session of the member ends; the admin types their own password
  for it. A reset link does not skip the code: whoever holds the link still needs it.
- **The e-mail on an invitation is not verified.** An admin may fix an address on an
  invitation, so that only that address can accept. Brievie sends no mail, so it only
  compares what is typed with what the admin entered. Anyone who has the link and knows
  the address can accept it. Do not rely on it to keep a link from the wrong person:
  send the link to the right person only.
- **Removing a member.** The member's account is switched off when it was their last
  workspace; their name stays in the log. Their post stays in the workspace.

## The log

Brievie records who did what, so an owner can see what happened. A row holds: when, the
actor (a person, a phone, the system), the actor's name as it was then, the client
address, what was done (one of a fixed list), what it was done to, and a few small
values (a role, a count, "yes" or "no"). Names are kept only for people, phones,
invitations (the admin's note or the address) and workspaces. A label, a rule, a letter,
an export or a session is an id only. Never a letter's content, a token or a password.

- **What is logged**: sign-ins and failed sign-ins (a failure for a known account is a row about that account;
  for an unknown e-mail address the row names nobody and the typed address is not
  stored), password
  changes and resets, sessions ended, phones paired, revoked and expired, server admins
  appointed, invitations made, withdrawn and accepted, roles, removals and leaving,
  workspace settings (AI settings, what the AI does, the pause and the choices "Nooit naar AI" too), rules made and changed, labels and persons
  deleted, exports made and
  downloaded, integrations added, changed, agreed to and removed, and letters a member sent to one.
- **Who reads it.** Admins read their workspace's log; server admins read the server's.
  Members and viewers cannot, and a phone cannot (only a web session can). The CSV file
  holds what the screen holds: the address too.
- **For how long.** 365 days by default; set `BRIEVIE_AUDIT_RETENTION_DAYS` (at least
  90). The database refuses to remove anything younger than 90 days.
- **Limits.** Every row holds the client address (for a phone or a browser behind a proxy, as far
  as the proxy reports it); it is personal data of whoever acted. The rows of a workspace that is deleted are not purged
  automatically (no workspace deletion exists yet). A back-up holds the log; a restore
  brings it back.

## The export

Every member can download their own post and own documents as a ZIP ("Mijn archief
exporteren"): a photo of every page and a PDF of every letter or document addressed to
them, a data file with sender or title, summary, the recognised text, labels, persons,
tasks, end and retention dates and what happened to it (kinds and dates, no names), and a
readme. In the text and the data file the BSN is replaced by `[BSN]`; **on the photos and
in the PDFs it is readable**, because they are the pages. The file is sealed while it is
on the server and removed after 24 hours; it is not in the back-up. Once downloaded it is
an ordinary unencrypted file: the member decides where it goes. An admin can switch
exports off for the members of a workspace (off by default in Zakelijk).

An admin can also export everything they may read ("Alles exporteren"), whatever that
switch says: the same files for every letter and document the admin can open in Brievie
at that moment. Private letters the admin may not read are not in it, nor what the admin
reads only through an hour of emergency access. It is not a back-up.

Making and downloading are in the log, with the number of documents and which of the two
exports it was, not their names.

## The trash

A member (not a viewer) can move a letter to the trash ("Verwijderen"). It is then gone
from every list, count, search, task list, export and rule run, and no text of it goes to
an AI service, but nothing is removed yet: it can be put back for 30 days. Only members who
may see the letter see it in the trash.

- **The purge.** After 30 days, or earlier when an admin chooses "Definitief verwijderen" or
  "Prullenbak legen", Brievie removes the letter for good: its sealed page files and, for an
  uploaded file, its sealed original, its rows
  (text, summary, proposals, links to persons and labels, suggestions, history, shares,
  rule runs) and its tasks, also the done ones. Persons and labels stay. What remains is
  the log: who moved it, put it back or purged it, with the letter's id only, never its
  sender, summary or text.
- **Back-ups keep it longer.** A back-up made before the purge still holds the letter until
  that back-up expires: with the current retention, monthly snapshots up to a year
  (`docs/SELFHOST.md`). Restoring such a back-up brings the letter back. The web says this
  in the question before "Definitief verwijderen" and "Prullenbak legen".
- **An export made before stays.** A member's export made before the purge stays on the
  server until its 24 hours are over; a downloaded one is the member's own file.
- **The retention term ("Bewaren tot").** A letter with a term that has not passed stays in
  the trash and is not purged. A workspace may have a default (home 5 years, organisation 7;
  an admin changes or removes it), and a label may have its own; Brievie sets "Bewaren tot"
  to 31 December of the letter's year plus the longest of them when a person confirms the
  letter or adds such a label, never earlier than a date already there. The autopilot does
  this only for an admin who agreed to autopilot notice version 3. This is advice, not law:
  the owner's bookkeeper decides the real terms. The term is a date on the letter; it holds
  no document content. "Ook toepassen op bestaande brieven" runs as the system over every
  letter of the workspace, private ones included, and writes one row in the log with the count.

## Duplicate letters

When a letter arrives, Brievie compares it with the live letters of the same workspace that
arrived in the last 180 days, to notice the same letter scanned twice. This runs in the
server's own database, as the system, over all those letters, private ones included: the
comparison must see both to find a pair. Nothing is sent to an AI service or any other
party, and nothing is compared across workspaces.

- **Shown only to who sees both.** A pair ("Dubbel?") is shown, counted and decided only by
  a member who may see both letters. A member who sees one of them gets no row, no count, no
  mark on that letter and the same "not found" answer as for a pair that does not exist, so
  nobody learns that a letter they may not see exists. A viewer sees no pairs.
- **What is kept.** The pair row holds the two letter ids, two scores and the choice (who,
  when). The history of both letters says that they were merged or called two letters. A
  merge moves the other letter to the trash (30 days, see above), written to the log as
  `document_trashed` with reason `duplicate` and ids only.
- **No content in logs.** Detection and merge log ids, counts and error type names only:
  never a sender, an amount, a reference or a word of the text, and no audit row holds them.

## Search

Searching letters (`searchDocuments`) runs in the server's own database, inside the
workspace of the member who asks and only over the letters that member may see. Nothing is
sent to an AI service or any other party. It reads the same stored data as the rest (the
masked text, sender, summary, label and person names), so the stored text is not encrypted
for it; see the table above.

- **The term is not kept.** It is sent in the request body (never in an address). Brievie does
  not store it, does not write it to its log or the audit log, and does not repeat it in an
  answer or an error. A search leaves no row. The web app keeps it in memory only (not in the
  address or the browser's storage) and forgets it on signing out or switching workspace.
- **PostgreSQL's own log.** Since 0.7.0 PostgreSQL runs inside the Brievie container and
  writes to the same log as Brievie (`docker compose logs brievie`; its lines start with
  `postgres`). It is set not to log a failing statement (`log_min_error_statement = panic`,
  `log_statement = none`) and to drop the `DETAIL`, `CONTEXT` and `QUERY` lines
  (`log_error_verbosity = terse`), so a search term, a letter's text or the key of a unique
  violation (an e-mail address) is not logged as part of a statement. That is less than "no
  value ever": an error's own message can still quote a value the server could not use, for
  example `invalid input syntax for type uuid: "..."` or `syntax error in tsquery: "..."`.
  Brievie itself never puts a search term in a message it writes, and the `one-stack` check
  plants a term and an address and looks for them in the log, but nothing promises that every
  message of PostgreSQL is free of a value. One line can still appear, rarely: when a periodic
  job is queued while the same job still waits (since 0.9.3 each worker queues only the
  periodic jobs of its own queues, so a server without a scan folder no longer writes it every
  minute), PostgreSQL logs `duplicate key value violates
  unique constraint "procrastinate_jobs_queueing_lock_idx_v1"` (the job queue's own lock, which
  keeps jobs from piling up; the line holds a constraint name and no value). Treat this log like the
  database itself: it is the server owner's, it is not sent anywhere, and Container Manager's
  Log tab shows the same lines.
- **A BSN is taken out.** A BSN in the term, also written with other separators (a slash,
  a comma, a dash, an invisible character), the literal `[BSN]` and the words "bsn" and
  "burgerservicenummer" are removed before anything else; the answer says so. Stored text
  holds no BSN, so none can be found.
- A fragment of the letter (at most 240 characters) comes back with each hit, to the member
  who may read that letter.

## Mijn taken

- "Mijn taken" is a list made on every request from the letters a member may read; no
  copy of anyone's list is stored. A task, its words, its amount, its counts and the names
  "for whom" reach only someone who may read its letter: a task of a letter in the trash or
  of someone else's private post is in no list and no count, also not an admin's.
- A task is handed only to a member who may read the letter, never to a viewer. When that
  member loses sight of the letter (it goes to someone else, the member leaves or becomes a
  viewer, a person is unlinked), Brievie takes the task back itself and says so in the
  letter's history ("Brievie haalde een taak weg bij …"), with no person as actor.
- Ticking off, handing over and filling in a date are history on the letter, under the
  letter's own rights; they are not in the admin log.
- An amount is stored only when someone confirmed it, or when the invoice's amount is
  literally in the letter (the autopilot); the words of a term are stored BSN-masked.
- Reminders on the phone hold no letter text unless the member turned that on (the app's
  rule); no log line holds a task's description, amount or quote.

## Ongelezen and "Blijft liggen" (what you have read)

- Brievie keeps, per member and letter, that the member has read it: opened it on the
  letter page or in the app's reader, scanned or uploaded it, or marked it read. A plain
  look at a list, a refresh in the background or a script does not count. This mark is
  personal data about reading behaviour and is used for exactly two things: the member's
  own "Ongelezen" (bold rows, the number at Mijn post), and, in an organisation, whether
  any addressee has opened a confirmed letter, for the sorters and admins ("Nog niet
  geopend"). Only a member's own opening of the confirmed letter counts there: not a scan
  or upload, not "Alles gelezen", not an opening while the letter is still being checked,
  and not one through emergency access.
- What "Nog niet geopend" tells, exactly: that none of the letter's addressees opened it
  before today. A letter opened today leaves the list at the start of the next day, so a
  sorter can learn on which day the addressees (with one addressee: that person) first
  opened a letter, never the hour, nor which of several addressees did. Nobody else ever
  sees a member's own marks: the database lets each member read only their own rows. At
  home "Blijft liggen" does not exist.
- In het Nederlands: "Nog niet geopend" laat de postverdelers en beheerders van een
  organisatie zien dat geen van de geadresseerden een bevestigde brief vóór vandaag heeft
  geopend. Een brief die vandaag is geopend, verdwijnt pas de volgende dag uit de lijst.
  Zo kan een verdeler zien op welke dag de geadresseerden (bij één geadresseerde: die
  persoon) een brief voor het eerst openden, nooit het uur, en nooit wie van meerdere
  geadresseerden. Scannen, "Alles gelezen", openen tijdens het nakijken of met noodtoegang
  telt niet als openen.
- The marks are never in the letter's history, the log, an export or a log line. They go
  with the letter when it is purged, and for one member when they leave the workspace.
  "Blijft liggen" lists and counts only letters the viewer may read: a private letter they
  may not read is in no list and no number.

## Privé-post (private letters)

- A letter can be private: only its readers see it (whoever it is addressed to with an
  account, the members of its departments, whoever it is shared with, and whoever made it
  private or scanned it). A letter labelled Zorg becomes private on its own at home. The
  database itself keeps everybody else out (row-level security), not only the screens.
- What private protects against: the other members of the workspace, admins included.
  Nobody reads it unnoticed: an admin's emergency access, a grant (linking a person,
  adding a department member, an accepted invitation), a reset link or ended sessions
  each leave a history line on the letter or a notice the member sees.
- What it does not protect against: whoever administers the server machine (the database,
  the master key, the back-ups); an external AI service that read a letter before it was
  made private (a letter that is private when it is read never goes to one; a local
  service may read it); page files, which are sealed per workspace, not per reader.
- A workspace admin can learn **that** somebody has private post, never what: from four
  answers (`person_in_use` when deleting a person, `cannot_grant_self`, `email_required`
  on an invitation, `server_admin_only` for an account action on a reader of private
  post). Members cannot (they cannot delete persons).
- An invitation for a person with private post needs an e-mail address, which the server
  does not verify: an admin who controls that address could accept it; the grant then
  shows as a history line on every private letter of that person.
- Once a member reads private post, only the server admin may make a reset link for them,
  end their sessions or manage their devices.
- The log names a private letter by its id only.

## Reaching Brievie from outside

- With a **VPN** (Tailscale, WireGuard) the connection is encrypted from the phone to the
  home server; nobody in between can read it. This is the recommended way.
- With a **Cloudflare Tunnel of your own** (Brievie runs no tunnel; and with a reverse proxy at a hosting party) Cloudflare ends the
  encryption on its own servers: everything that passes through, including scanned pages,
  BSN-masked text and the app's device token, is readable there, and Cloudflare's terms apply.
- Through the public address only the app works by default; the web sign-in stays at home
  (`BRIEVIE_PUBLIC_WEB`, docs/SELFHOST.md section 25). With the web on there, a password
  sign-in through the public address always needs two-step verification: an account
  without it cannot sign in from outside, and the answer is the same as for a wrong
  password, so it never tells whether the password was right.

## Honest limits

- The e-mail address on an invitation is not verified (above).
- An admin can reset a member's password (above): that is a real power, recorded but
  not preventable.
- The log is not secret from whoever runs the server: they own the database.
- Text in the database (recognised text, summaries, names) is not encrypted: put the
  database volume on an encrypted disk.
- A phone that is stolen works until it is revoked or 180 days pass without use. An
  admin or the member can revoke it at once.
- Two-step verification with an authenticator app does not stop a fake sign-in page that
  passes the code on at once (phishing). Passkeys would; they are not built yet.
- Codes depend on the server's clock: on a server without NTP they may fail. A server
  admin sees a warning when the server's clock is more than 30 seconds off.

## The master key

The master key unlocks every document. Without it the files cannot be read: keep a copy in
a safe place, apart from the back-up of the data. It is made on the first start and kept as a
file in the vault, the Docker volume `secrets` of the one container (section 24 of
`docs/SELFHOST.md`; directory 0700 and files 0400 of root, on the same disk as the data). At
every start the api, the worker and `intake` each get a copy in memory
(`/run/brievie/keys/<process>`, only their own files, gone when the container stops); the keeper
(back-ups), Caddy and the `parser` that reads strangers' files get none. It is no variable of the
container, so not in `docker inspect`, `docker compose config`, a log or a process list. Before
0.7.0 it was `BRIEVIE_MASTER_KEY` in `deploy/.env` (the `./brievie` wrapper, gone) or in the
volumes of the two-container and nine-service files; the move copies it into the vault.
A theft of the disk or of a back-up
exposes what `deploy/.env` exposed before: the disk holds the key next to the data, a back-up
does not hold it. The recovery sheet (a server admin downloads it in the web interface after
typing the password again, never cached, recorded in the log) is the other copy; the key goes
over https to the browser of that admin, as the sheet file next to a checkout did before.

The vault of the one container is mounted, as long as Brievie runs, in a container that has a
network and a root process (the supervisor). That root process takes no input and no service
runs as root, but a flaw in the Linux kernel that turns a service into root would give it every
key, where in the nine-service file it gave the keys of one container. This is recorded as an
accepted risk (`docs/DECISIONS.md`, "2026-12: Brievie in one container").
