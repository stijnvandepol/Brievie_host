# From letter to done: deadlines, explanation, payment, objection, retention, notes, search and storage checks

Date: 2026-12-09. Branch `docs/design-a` (host), base `feat/one-container` (0.7.0, `3bc2da2`).
Design only; nothing here is built. Plan: `docs/superpowers/plans/2026-12-09-termijnen-uitleg-betalen.md`.

**Sources.** The research report `.superpowers/onderzoek/reports/Wat Paperless mist voor
Brievie.md` (cited "R #1" for its priority table, rows 1, 6, 8 and 9) and its notes; the wish
list `.superpowers/wensen.md` (8-12: "uitleg + termijn + taak + betalen (QR/IBAN) + bezwaar +
bewaartermijn ... in één stroom"; the Paperless comparison of 21-11: "Herinnering relatief aan
de termijn", "Integriteitscontrole van opgeslagen bestanden").

**Neighbours.** Mijn taken (`2026-11-21-mijn-taken-design.md`, cited "MT S 10", rulings "MT13");
letter status (`2026-11-21-briefstatus-design.md`, owner decisions B1 to B3); the archive
(`2026-11-24-archief-design.md`, cited "AR S 7.2", owner decision "archive B4"); search
(`2026-11-20-search-design.md`); trash and duplicates; back-up B1 (`apps.backup.verify`).

**What I verified and what not.** Every module, model, field and function named below was read
on `3bc2da2`. The iOS facts (`ReminderPlanner`, `CalendarSync`) come from MT S 2 and a grep of
the local `Brievie_ios` checkout, which is at `35e0021` (PR #18, 19-11) while the wish list
cites iOS PRs up to #25: the iOS details may be stale. Nothing was run: no test, no
measurement, no calendar client, no bank app. Every number about speed or client behaviour
below is marked as a thing to measure or validate.

## 1. Intent

The research ends on one line: Brievie is "een ander product voor een ander moment, namelijk
de dag dat de brief binnenkomt". On that day a person wants one answer in one place: *what is
this, what do I have to do, by when, how do I pay or object, and how long do I keep it*. Today
the parts exist in different corners (summary on the letter, tasks in Mijn taken, reminders
only on the iPhone, "Bewaren tot" only by hand, nothing for paying or objecting) or not at all.

This design joins them into one flow, **from letter to done**, and adds the four small things
the research names next to it: a heads-up some days before a deadline (and a private calendar
link), retention terms with sensible defaults, notes on a letter, compound words in search, and
a check that the stored files are still whole.

The value is the work process, not the AI: Lees Simpel explains letters for free (R, "De uitleg
zelf is geen onderscheid"). So the explanation is only the top of the card; what makes the card
worth something is the deadline people can trust, the payment details they can copy without
retyping, and the objection term they would otherwise miss (six weeks, Awb 6:7).

## 2. What exists (verified on `3bc2da2`)

- **Letter facts.** `Document.summary` (+ `summary_by_ai`), `sender`, `document_type` (types
  include `decision`, `assessment`, `invoice`, `demand`), `letter_date`, `ocr_text`
  (BSN-masked). `Extraction` proposals with `quote` and `confidence`; fields today:
  `sender`, `document_type`, `letter_date`, `summary`, `action_*`, `invoice_number`,
  `invoice_due_date`, `invoice_amount_incl`. No IBAN, payee or payment reference
  (`pipeline/schema.py` `InvoiceOut`). The prompt (`pipeline/prompts/extract_nl.txt`) asks for
  a summary of at most three short sentences; nothing about consequences.
- **Tasks.** `Task` with `type` (`pay`, `respond`, `object`, ...; `expiry` for own documents),
  `deadline`, `deadline_source` (`in_document`, `calculated`, `manual`), `deadline_quote`,
  `amount` (Decimal), `term_quote` ("Datum nodig"), `waiting_until` (shared), `TaskSnooze`
  (personal). DECISIONS (phase 1b): "calculated deadlines (NL rules) are not built: a client
  may only send `in_document` or `manual`". `apps.tasks.services.my_tasks(membership, part=...)`
  runs as the member under the task policy.
- **Reminders today.** (a) The iPhone plans local notifications (`ReminderPlanner`, 09:00, lead
  0/1/2/3/7 days, no letter text on the lock screen unless "toon afzender") and writes the phone
  calendar (`CalendarSync`, title "Brievie: Betalen"), both from `listMyTasks` part `mine` (MT S
  10). The lead is a phone setting, so web and phone do not share it. (b) The server's only
  date-driven writer is `documents.reminders.start_expiry_reminders` (daily 04:10): it makes an
  `expiry` task for an own document whose "Geldig tot" lead started. Nothing else happens when
  a date passes (letter status is derived, `apps.tasks.letter_state`).
- **Notices.** `AccountNotice` (account-level, shown in the web until dismissed;
  `accounts.notices.notify`). The server sends no mail and no push (MT S 10: a digest "needs
  the server to send mail or push, which it does not").
- **Retention.** `Document.retain_until` and the one hook `documents.retention.check_removal`
  (asked by `trash.move_to_trash`, `trash.purge_now`, `trash.empty_trash`,
  `purge.mark_expired`): trash allowed with a warning, purge refused (409 `document_retained`).
  Owner decision archive B4: "No default retention per type in v1"; the module says "Brievie
  does not know the law: there is no default per type". Clearing the date: an admin or the
  person the document belongs to (`trash` `can_clear_retention`, security review PR #54).
  Changes are audited (`RETENTION_CHANGED`) with the date only.
- **Search.** `documents.search`: PostgreSQL `dutch` full text on the persisted generated
  column `Document.search_vector` (sender and title A, summary B, `ocr_text` C), each word a
  prefix lexeme (`'word':*`), label and person names joined per word (`NAME_BOOST`), `pg_trgm`
  fallback on sender and summary. A word end does not match: "dienst" does not find
  "belastingdienst" (SPEC 8, stated as known). SPEC 18 already says the Dutch stemmer does not
  split compounds.
- **Files.** Pages and originals sealed with AES-GCM under the workspace key
  (`common.crypto.seal`, AAD `intake.page_aad(workspace, document, index)`).
  `DocumentPage.sha256` is the hex SHA-256 of the unencrypted page as the client sent it;
  `Document.original_sha256` likewise for an upload. `backup.verify` (after a restore) opens
  **one** page per workspace and checks originals only for presence. `sweep_storage` finds
  files without rows. Nothing checks every stored file on a schedule.
- **Payment details elsewhere.** `documents.duplicates_facts.payment_reference_in` already reads
  a 16-digit payment reference from the stored text (for duplicate detection). The web already
  depends on `qrcode.react` (DECISIONS, pairing).
- **No notes** on a letter. `DocumentEvent.note` is an internal field of history lines.

## 3. Goals, non-goals, anti-goals

**Goals**

1. **One card on every confirmed letter, "Wat moet je doen?"**: explanation, each task with its
   deadline and where the date comes from, payment details ready to copy (and a QR code), the
   objection term, the retention date, and notes. Web and iPhone show the same card.
2. **A heads-up before a deadline** ("Seintje", N days ahead), one setting per person that the
   web, the iPhone and the calendar link all use.
3. **A private calendar link** per member (secret, revocable, neutral titles unless the member
   opts in).
4. **Payment details** (payee, IBAN, amount, reference) proposed by the AI, checked
   deterministically, confirmed by a person, with a warning when the IBAN is new or differs.
5. **The objection term** computed for a decision or assessment that names "bezwaar" without a
   date, as a proposal with its source and its legal basis.
6. **Retention defaults**: home 5 years, organisation 7, property 10 (configurable), on the
   existing hook, never deleting by itself.
7. **Notes** on a letter, shared with whoever sees the letter, searchable.
8. **Compound words** found in search ("toeslag" finds "zorgtoeslag").
9. **A storage check** that opens every page and original over a cycle and reports damage.

**Non-goals (this round)**

- Mail, push or any other message the server sends. A heads-up is shown, planned on the phone,
  or carried by the calendar link; the server sends nothing (section 5.1).
- Paying from Brievie (iDEAL, a bank API, PSD2) or matching bank statements (SPEC "Thuis":
  bankafschrift-import stays later).
- Writing an objection letter (SPEC "Later": "Conceptbrieven").
- Deleting anything because a retention term ended.
- Personal (private) notes; notes with files; mentions.
- A full Dutch dictionary or a new search engine.
- Repairing a damaged file automatically.

**Anti-goals**

- A date passing changes stored state. (The existing `expiry` job is the one exception and
  stays the only one.)
- Letter content on a lock screen or in a calendar feed without the member's opt-in.
- A QR code that makes a forged invoice look trustworthy.
- A legal statement Brievie cannot back ("U moet vóór ... bezwaar maken") without its basis
  and a way to see the letter's own words.
- A search term, a note text, an IBAN or a feed token in a log line, audit row or error message.

## 4. Naming

New Dutch words, checked against `docs/GLOSSARY.md` (to add there in the first slice):

| Dutch (UI) | English (UI) | Code | Why this word |
|---|---|---|---|
| Wat moet je doen? (kaart) | What do you need to do? | `action card` (web `ActionCard`) | The question people ask; already SPEC 10 step 10 ("wat moet je doen"). |
| Seintje (… dagen vooraf) | Heads-up (… days ahead) | `deadline_alert`, `alert_days` | "Herinnering" is taken twice: a letter type (Reminder) and `remind_days` / `reminders.py` (the expiry reminder). "Melding" is `AccountNotice`. |
| Agendalink | Calendar link | `CalendarFeed` | B1 word; "iCal" and "feed" are jargon. |
| Betaalgegevens | Payment details | `payee_name`, `iban`, `payment_reference` | |
| Betalingskenmerk | Payment reference | `payment_reference` | The word on Dutch bills. |
| Bezwaar maken kan tot | Objection possible until | `object` task, `deadline_rule` | Task type exists ("File an objection"). |
| Bewaartermijn (standaard) | Retention period (default) | `Workspace.retention_years`, `Label.retention_years` | GLOSSARY has "bewaartermijn"; "Bewaren tot" stays the date. |
| Notitie | Note | `DocumentNote` | |
| Opslagcontrole | Storage check | `apps.documents.integrity`, `IntegrityRound` | "Integriteit" is not B1. |
| Als je niets doet | If you do nothing | `consequence` (extraction field) | |

## 5. The heads-up ("Seintje") and the calendar link

### 5.1 How a heads-up works without sending anything

The server has no mail, no push and no relay (SPEC 11: push only via Connect, phase 3). So
**a heads-up is derived, never sent**:

- **One setting per person**: `User.alert_days`, a small sorted set from {0, 1, 2, 3, 7, 14}
  (0 = on the day), default **{7, 2, 0}** (SPEC 8 Kern 7 already says "7 dagen, 2 dagen, op de
  dag; instelbaar"). Empty means no heads-ups. Per user, not per workspace: it is about the
  person's habits, and the iPhone shows one person. (`User` has no workspace; no RLS question.)
- **The rule** (pure, `apps.tasks.alerts.alert_due(deadline, today, alert_days) -> bool`, and
  `next_alert(deadline, today, alert_days) -> date | None`): a task is "in its heads-up" from
  `deadline - max(alert_days)` until it is done; overdue tasks stay in it. A task without a
  deadline, a task that waits for a reply (`waiting_until` today or later) and a task the member
  snoozed (`TaskSnooze.until` after today) are not. Only part `mine` (MT13: "Op te pakken" gets
  no reminders until someone picks it up), so a heads-up never names a task of a letter the
  member may not read (the part runs under the task policy).
- **Where it shows**:
  - **Web**: Mijn taken gets a group at the top, "Binnenkort" ("Coming up"), and the start page
    (Mijn post) a single line when the group is not empty: "Je hebt 2 taken met een deadline
    binnen 7 dagen." with a link. Computed per request from `my_tasks`; nothing is stored.
  - **iPhone**: `ReminderPlanner` keeps planning local notifications, but reads the leads from
    the server instead of its own setting. `getMe` gains two defaulted fields:
    `alert_days: list[int] = []` and `has_alert_setting: bool = False`. A new server always
    sends `has_alert_setting = true`, so an empty `alert_days` then means "no heads-ups"; an
    older server (flag false or absent) leaves the phone on its own setting. One empty list
    cannot mean both. The lock-screen rule stays (no letter text unless
    "toon afzender").
  - **Calendar link**: each event carries one alarm per lead (section 5.2).
- **Why this keeps the rule "nothing happens when a date passes"**: no row is written on a
  date. The web computes on read, the phone schedules on sync, a calendar client alarms on its
  own. `start_expiry_reminders` remains the only date-driven writer (it predates this design
  and is not touched).
- **Who is told**: whoever has the task in `mine` (the assignee, or the addressee-derived
  owner per MT S 5). Nobody else. Not the admin, not a viewer. A heads-up never travels to a
  second person; "stand-in during absence" stays a non-goal (MT S 3).
- **Low-confidence dates**: SPEC 10 says a deadline below 0.85 confidence gets no automatic
  reminder. A task's deadline is always confirmed (by a person, or by the autopilot only at
  >= 0.850 and in the letter), so every confirmed deadline qualifies. A calculated objection
  term (section 7) qualifies only after a person confirmed it.
- **If push ever comes** (Connect), it reads the same `alert_due` and carries no content; the
  pure function is the seam. Not designed further here.

### 5.2 The calendar link

**Who it is for, honestly.** iPhone users already get the phone calendar through
`CalendarSync`. The link is for a **computer calendar** (Outlook, Thunderbird, macOS/Windows
Calendar) and for people without the iPhone app. Two limits decide whether it works at all:

1. **Certificates.** On the home network Brievie answers with its own authority
   (`docs/SELFHOST.md`; the app pins it). A calendar client that subscribes to
   `https://brievie.local:8443/...` refuses that certificate unless the person installed and
   trusted the authority on that computer. With an own domain and a public certificate (own
   tunnel or reverse proxy) it just works. **Unverified**: how each client reports the refusal.
2. **Cloud calendars** (Google Calendar, Outlook.com) fetch the link from their own servers,
   so they need the public route (section 5.3) and a public certificate.

So the link is worth building, but not first, and the settings page says these limits in one
sentence each (section 6.2).

**Model** `CalendarFeed(BaseModel)`, a server-level table like `Invitation` (also found by a
token hash before any workspace is known, `workspaces.invitations._usable`): `workspace` (FK),
`user` (FK), `token_hash` (SHA-256 hex, unique, `common.tokens.new_token`), `show_details`
(bool, default false), `allow_public` (bool, default false, section 5.3), `revoked_at` (null),
`last_used_on` (date, null; a day, not a moment, to avoid a request trail). One live feed per
membership (partial unique index on `(workspace, user)` where `revoked_at is null`). It holds
no letter content, so it needs no letter policy; the API only ever reads the caller's own row.
Considered and dropped: a workspace table with forced RLS plus a `SECURITY DEFINER` lookup
(forced RLS binds the owner too, so the function would still need a policy exception).

**The answer** (`GET /api/v1/calendar/{token}.ics`, operation `getCalendarFeed`, `auth=None`):

1. Throttle per peer IP and per token hash (`common.throttling`, e.g. `30/1h` per token; a
   calendar polls every 15 to 60 minutes).
2. Look up the live row by `token_hash(token)` (as `invitations._usable` does), outside any
   workspace context. The token alone finds at most one membership.
3. Refuse (404 `calendar_feed_not_found`, the same answer for unknown, revoked, membership gone,
   account switched off, and route not allowed; no oracle) unless the membership is active and
   the account is active.
4. Enter `workspace_context(workspace_id, actor=user)` and read `my_tasks(membership,
   part="mine", status="open")` with a deadline: exactly what the member sees in Mijn taken.
5. Render text/calendar with a pure function `apps.tasks.ics.render(events, alert_days)` (no
   library: RFC 5545 needs escaping of `,;\` and newlines, 75-octet line folding, CRLF; tested
   against fixtures). Per task one `VEVENT`: `UID` `<task-id>@brievie`, all-day `DTSTART;VALUE=DATE`
   (a deadline is a day), `SUMMARY` "Brievie: Betalen" (the task type, the same rule as
   `CalendarSync`; MT S 8), `URL` to the letter in the web (an id, no content), one `VALARM`
   (`TRIGGER;RELATED=START:-P7D`, display) per lead. With `show_details`: `SUMMARY` "Betalen:
   Belastingdienst" (type and sender) and `DESCRIPTION` the task description. Never the summary,
   the amount, an IBAN or the letter text.
6. Headers: `Content-Type: text/calendar; charset=utf-8`, `Cache-Control: no-store, private`,
   `X-Robots-Tag: noindex`. Update `last_used_on` at most once per day.

**Unverified**: whether subscribed calendars honour `VALARM`. Several clients are known to drop
alarms from subscriptions or to let the user choose; the page says "Of je agenda een seintje
geeft, hangt af van je agenda-app." This must be tried on Outlook (Windows, Mac), Thunderbird,
macOS Calendar and Google Calendar before the text is final.

**The API contract.** The feed is not JSON. It is in the OpenAPI document with `operation_id`
`getCalendarFeed`, `auth=None`, a 200 response declared as `text/calendar` (string) and the
standard `ApiError` for 404/429 (bodies JSON: a calendar client ignores them, a person who opens
the link in a browser reads the sentence). The iOS generator never calls it. **To verify by the
builder**: that the contract test (`openapi_1b.json`, `openapi_1c.json`, no `anyOf`) accepts a
non-JSON 200; if not, leave it out of the schema with a DECISIONS line.

**Managing the link** (session only, `auth=session_auth`; a device token gets 401, as for
`createPairingCode`):

- `getMyCalendarFeed` (state: `exists`, `created_at`, `last_used_on`, `show_details`,
  `allow_public`; never the token).
- `createMyCalendarFeed` (body `show_details: bool = False`, `allow_public: bool = False`):
  needs a session that signed in or called `reauthenticate` within 15 minutes
  (`sessions.recently_authenticated`), and, when the account has a second factor, a session
  that passed it (the same rule as pairing). Revokes a live feed first (rotation). Answers the
  URL **once** with `Cache-Control: no-store`. Writes the audit row `calendar_feed_created` (no
  token, no URL) and an `AccountNotice` `calendar_feed_created` ("Op 9 december is er een
  agendalink gemaakt voor Thuis. Was jij dat niet? Zet hem uit bij Instellingen, Agenda.").
- `updateMyCalendarFeed` (`show_details`, `allow_public`; turning either on needs the same
  recent sign-in; audited `calendar_feed_changed` with the two booleans).
- `revokeMyCalendarFeed`: audited `calendar_feed_revoked`.
- An admin cannot see or make anyone's link. Removing a member, switching an account off,
  `endUserSessions` by an admin, and a password reset **revoke** the member's links (the same
  places that end sessions; a list test like `test_task_release_callers.py` keeps them
  together).

### 5.3 The route

A feed token is a bearer secret without a second factor. CLAUDE.md lets a password sign-in on
the public route happen only with a confirmed factor. So: **the link answers on the private
route only**, unless the member set `allow_public` (which needs a recent sign-in, plus the
factor where the account has one, at the moment it is switched on). A request on the public
route for a feed without `allow_public` gets the same 404. This is a B-decision (B5): it makes
Google Calendar impossible by default, which is the safe default.

What a stolen link exposes: dates and task types of one member's open tasks (and sender plus
description with `show_details`). It cannot read a letter, change anything, or reach another
member. The member's own reverse proxy or Cloudflare may log URLs with the token; Caddy in the
image has no access log (`deploy/Caddyfile`, no `log` directive). **Django does**: the
`django.request` logger writes a warning with the request path for every 4xx answer ("Not
Found: /api/v1/calendar/<token>.ics"), and `LOGGING` sends the root at INFO to the console. So
a revoked link polled by a calendar, or a 429, would put a token in the log. Fix: a logging
filter on the console handler (beside `BsnMaskingFilter`) that replaces the path segment after
`/calendar/` with `[link]` in every record's message and arguments, plus a test that a 404, a
429 and a 500 on the feed leave no token in `caplog`. The member's own reverse proxy or
Cloudflare may still log URLs; the settings page says so.

## 6. The card "Wat moet je doen?"

One component on the letter page (web `routes/document.tsx`, iPhone letter screen), above the
pages, for a confirmed letter (`status = done`, `kind = letter`). For a letter in review the
same blocks show as proposals inside the review screen; for an own document only notes and
retention. Order, each block only when it has content:

1. **Uitleg** (Explanation): the summary, marked "Uitleg door AI" when `summary_by_ai` (AI Act
   art. 50, SPEC 14). Then **"Als je niets doet"** (section 6.1), only with a quote from the letter.
2. **Taken**: each open task as now (type, description, deadline with "nog 5 dagen", "Doet:
   Anne", snooze), plus the line where the date comes from: "Staat in de brief" (with "Waar
   staat dit?" to the quote), "Berekend" (section 7, with the rule's sentence) or "Zelf
   ingevuld".
3. **Betalen** (section 8), under a `pay` task.
4. **Bezwaar** (section 7), under an `object` task.
5. **Bewaren tot** (section 9): "Bewaren tot 31 december 2031 (bewaartermijn van deze
   werkruimte)" with "Wijzigen" for who may.
6. **Notities** (section 10).

The card adds no request: the letter detail (`getDocument`) gains the new fields; tasks already
come with it. Rendering rules: no colour alone (WCAG 2.2 AA), every action a real button,
VoiceOver order equals visual order, the largest text size wraps rather than truncates (the
wish list has two open truncation bugs).

### 6.1 "Als je niets doet"

A new extraction field `consequence` (AI JSON `gevolg`: `{"tekst": "string|null", "bron":
"string|null", "zekerheid": 0.0}`): one short B1 sentence on what the letter says happens if
the reader does nothing ("Dan komt er een aanmaning met € 15 extra kosten."). **Shown only when
`bron` is literally in the text** (the existing validation of sourced values) and the confirm
kept it; generated consequences without a quote are dropped. Reason: a made-up consequence is a
legal-sounding statement Brievie cannot back. Not sent anywhere new: same AI call, no extra
text. Stored on the document as `Document.consequence` (text, BSN-masked) and
`consequence_quote`. **Not on the automatic path** (mijn keuze): the autopilot does not
confirm a consequence, so on a letter it confirmed the line shows as a proposal ("Voorstel")
until a person confirms it, and the autopilot notice promises nothing new for it.

### 6.2 Other screens, in words (web and iPhone)

- **Instellingen, Jouw account, "Seintjes"** (web; iPhone under Instellingen): "Wanneer wil je
  een seintje voor een deadline?" with switches "2 weken", "1 week", "3 dagen", "2 dagen",
  "1 dag", "Op de dag" (at most four on). Under it: "Je ziet het seintje in Mijn taken. Op je
  iPhone krijg je een melding. Brievie stuurt geen e-mail."
- **Instellingen, "Agenda"** (web only; the iPhone keeps its own phone-calendar switch): with no
  link, a button "Agendalink maken" and three lines: "Met deze link zie je je taken in de agenda
  op je computer." / "Thuis werkt de link alleen als je computer het certificaat van Brievie
  vertrouwt. Met een eigen adres van buiten werkt hij overal." / "Of je agenda een seintje
  geeft, hangt af van je agenda-app." After making it: the link once, "Kopieer link", and "Je
  ziet deze link maar één keer. Kwijt? Maak een nieuwe; de oude werkt dan niet meer." With a
  link: made on, last used on, switches "Afzender en omschrijving tonen" (with "Iedereen die je
  agenda ziet, leest dan ook van wie de brief is.") and "Ook van buiten bereikbaar" (after
  signing in again), buttons "Nieuwe link" and "Link uitzetten".
- **Instellingen, Werkruimte, "Bewaartermijn"** (admin): "Hoe lang bewaart Brievie brieven
  minstens?" with a number of years (or "Geen standaard"), the source line "Advies van de
  Rijksoverheid: thuis 5 jaar, voor een bedrijf 7 jaar. Advies, geen wet." (organisation adds
  "Laat dit controleren door je boekhouder."), and the backfill button. Labels page: per label
  "Bewaren: … jaar" (optional).
- **Back-ups page, block "Opslagcontrole"** (server admin) and **Werkruimte, "Beschadigde
  brieven"** (admin): the sentences of section 12.
- **Archive**: a filter chip "Bewaartermijn voorbij" (members), next to the existing filters.
- **iPhone letter screen**: the same card as the web, blocks stacked; the payment rows copy on
  tap with a short "Gekopieerd" confirmation for VoiceOver; the QR opens full-screen with the
  screen brightness up.

## 7. The objection term (bezwaar)

**When.** A letter of type `decision` or `assessment` whose text names bezwaar
(`bezwaar` within a short window of `maken`/`indienen`/`termijn`; a linear-time, bounded regex
like `mentions_term`) and that has **no** `object` action with an in-document deadline.

**What.** The review proposes (or adds to the AI's `object` action without a date) the deadline
`letter_date + 6 weeks`, `deadline_source = calculated`, `deadline_rule = "awb_6_7"`, and the
sentence: "Bezwaar maken kan tot en met 20 januari 2027. Dat is zes weken na de datum van de
brief (9 december 2026). Staat er in de brief een andere datum, dan geldt die." with "Waar staat
dit?" pointing at the letter's bezwaar sentence.

**The rule as data.** SPEC 10.7 and 19 want Dutch rules as data with a version, a source and
tests (`rules/nl/*.yaml`). There is no `rules/nl/` and no YAML parser in `pyproject.toml`; a
parser is a dependency for one rule. Mijn keuze: a typed, frozen table in
`backend/apps/tasks/nl_terms.py` (`TermRule(id="awb_6_7", version=1, weeks=6, applies_to=
("decision", "assessment"), source="Awb art. 6:7 en 6:8", url=..., checked_on=...)`), pure, with
tests; DECISIONS records the deviation from "YAML" and that a second rule moves it to data
files. Validation: no letter date, a date in the future, or a computed end in the past: no
proposal, the task stays "Datum nodig" with its `term_quote`.

**The day it starts.** Awb 6:8: the term starts the day after the decision was made known
(bekendmaking), usually the day it was sent, which is often but not always the letter date.
The rule uses the letter date and says so; a jurist must check the sentence and the edge cases
(sent later than dated, weekends and holidays at the end: Algemene termijnenwet extends a term
that ends on a Saturday, Sunday or holiday; **not applied in v1**, the sentence says "tot en met"
the computed day, which errs early, the safe side). B-decision B9.

**Never automatic.** The autopilot never confirms a calculated deadline:
`autopilot.decide_confirmation` already keeps a letter a proposal when a deadline is not in the
letter, and `mentions_term` keeps blocking ("zes weken na de dagtekening" is in its list).
Neither changes. A person confirms the proposal; from then it is a normal task with a deadline
(and a heads-up).

**API.** The review's task input accepts `deadline_source = "calculated"` only together with
`deadline_rule = "awb_6_7"`; the server recomputes the date and refuses a different one (422
`deadline_rule_mismatch`). This lifts the phase-1b restriction for this one rule only
(DECISIONS line). `TaskItemOut` gains `deadline_rule: str = ""`.

No objection letter, no address where to send it (often in the letter; the card points to "Waar
staat dit?"), no "pro forma" advice.

## 8. Payment details

### 8.1 Reading them

The AI schema's `factuur` gains `iban`, `begunstigde` (payee) and `betalingskenmerk`, each with
its own `bron`. Deterministic checks (pure, `apps.documents.payment`):

- **IBAN**: normalised (spaces out, upper case), ISO 13616 mod-97 valid, country NL or another
  SEPA country, and the quote literally in the stored text. SPEC 10.6 planned mod-97; DECISIONS
  deferred it to business mode; this design needs it now for every workspace.
- **Payment reference**: when 16 digits, the Dutch betalingskenmerk check digit must hold
  (weights 2,4,8,5,10,9,7,3,6,1,2,4,8,5,10, mod 11; **to verify against a published source by
  the builder**); otherwise free text up to 35 characters (the SEPA remittance limit), kept as
  read. `duplicates_facts.payment_reference_in` is reused for the plain 16-digit form.
- **Amount**: the existing `invoice_amount_incl` (Decimal).
- **More than one valid IBAN in the text** (a letter that also prints your own account, or a
  direct-debit notice): no IBAN is proposed unless the AI picked one whose quote sits next to a
  pay instruction; the card says "Deze brief noemt meer rekeningnummers. Kijk goed welk je
  gebruikt." A letter that says the amount is collected (`automatisch afgeschreven`, `incasso`)
  gets no payment block, only the line "Dit bedrag wordt automatisch afgeschreven.".
- **BSN masking**: `mask_bsns` runs before storage. A Dutch IBAN's 10-digit account and a
  16-digit reference should not match its patterns (digit look-arounds), but OCR spacing
  varies; when masking ate digits, mod-97 or the check digit fails and nothing is proposed (the
  safe side). Tests must prove that common printed forms survive (section 15).

### 8.2 Storing and confirming

- Confirmed details live on the `pay` task: `payee_name` (text, 70), `payment_reference` (35),
  `iban_sealed` (bytes, sealed with the workspace key, AAD `task:<workspace>:<task>`, SPEC 10.4
  and 12: "IBAN apart versleuteld"), `iban_digest` (HMAC-SHA256 of the normalised IBAN under a
  key derived from the master key and the workspace id; for comparison only). The api opens
  `iban_sealed` for the answer (it already opens pages).
- Considered and rejected: deriving the IBAN at read time from `ocr_text` (no stored copy, like
  `payment_reference_in`). Simpler, but a person cannot correct a misread IBAN, and a
  comparison across letters would scan text. Cost of the choice: one sealed column and a
  derived key.
- **Only a person confirms payment details.** The review confirm takes them (new defaulted
  fields on the task input). On a letter the autopilot confirmed, the card shows the AI's
  details as a proposal ("Controleer de betaalgegevens") with a button "Klopt" (operation
  `confirmTaskPayment`, session or device, the member must be able to edit the letter); until
  then **no QR code and no copy buttons**. The autopilot never writes these fields, so
  `AUTOPILOT_NOTICE_VERSION` does not change.

### 8.3 The IBAN check against earlier letters

On confirm, and shown on the card: compare `iban_digest` with the confirmed `pay` tasks of
earlier letters of **the same sender** (exact `sender` string, case-folded) in the workspace,
read as the member (so only letters the member may see count):

- Seen before: "Hetzelfde rekeningnummer als bij eerdere brieven van deze afzender." (quiet).
- First time for this sender: "Eerste keer dat we dit rekeningnummer zien bij deze afzender."
- Differs from what was used before: a warning: "Let op: dit rekeningnummer is anders dan bij
  eerdere brieven van deze afzender. Klopt het? Bel de afzender via een nummer dat je zelf
  opzoekt, niet het nummer in deze brief." The QR code then needs one extra tap ("Toch tonen").

This is the main defence against a forged invoice (anti-goal: a QR that lends trust). It is
not a fraud check and the text does not pretend so.

### 8.4 Showing them

- Rows with a copy button each: Naar (payee), IBAN (grouped by four), Bedrag, Betalingskenmerk
  or Omschrijving, Uiterlijk (the deadline). Copy buttons first; they work with every bank.
- **QR code** ("Toon QR-code"): an EPC QR (European Payments Council, EPC069-12, "SEPA credit
  transfer", version 002, UTF-8, BIC empty, `EUR` amount, remittance as unstructured text since
  a Dutch betalingskenmerk is not an RF creditor reference). The payload is built by a pure
  server function (`payment.epc_payload`) and sent as `payment_qr: str = ""`; the web renders it
  with `qrcode.react` (existing dependency), the iPhone with Core Image (`CIQRCodeGenerator`, no
  package). **Unverified, and the whole reason for B7**: which Dutch bank apps scan an EPC QR
  (it is common in Germany and Austria; for ING, Rabobank, ABN AMRO, SNS, ASN, bunq and Knab it
  must be tried). If most do not, the QR is not shown at all and the copy buttons remain.
- On the iPhone: tapping the IBAN copies it; no deep link into a bank app (none is standard).
- Mark as paid = tick off the task (exists). Brievie never pays and never claims a payment
  happened.

## 9. Retention terms

### 9.1 Defaults

- `Workspace.retention_years` (small int, null = off): the default for **letters** confirmed in
  that workspace. Proposed values: home **5** (Rijksoverheid: no legal duty for private persons,
  five years advised because the tax office can assess up to five years back), organisation
  **7** (fiscal bewaarplicht). Both from the research notes; a bookkeeper must check (SPEC
  "Zakelijk").
- `Label.retention_years` (small int, null): a label can carry its own term; the **largest**
  term among the letter's labels and the workspace default wins. "Property 10 years" is not a
  document type, so it is a label: the start set of both kinds gains a label **"Woning"** (home)
  / **"Onroerend goed"** (organisation) with 10 years, and the existing rules and AI label
  picks put it on letters (hypotheek, WOZ, notaris, koopakte). A person can set years on any
  label.
- **The date**: `retain_until = 31 December of (year of letter_date, else confirm date) + N`.
  Fiscal terms count from the end of the year the record belongs to; using the letter's year
  is an approximation (an annual statement of 2026 arrives in 2027). **Unverified; for the
  bookkeeper.** The end of a year is chosen so letters of one year leave together.
- **Which letters**: every type except `information` and `other` (mijn keuze). Reason: a
  default date stops the 30-day expiry purge of the trash (`purge.mark_expired` skips a
  retained letter), so a junk letter thrown away would sit in the trash for years. Information
  letters and "Overig" get no default; a person can still set a date or a label.
- **When it is set**: at confirm (by a person or the autopilot) and when a label with years is
  added later, by the same transaction, only if the computed date is later than the current
  `retain_until` (a default never shortens a date someone set). `Document.retain_until_source`
  (`""`, `manual`, `default`, `label`) says where it came from; the card shows it. A hand change
  makes it `manual` and is audited as today (`RETENTION_CHANGED`). Default-set dates are **not**
  audited per letter (that would be one audit row per confirm); the workspace and label
  settings changes are (`retention_default_changed`, `label_retention_changed`, values: the
  years). History line on the letter: `retention_changed` with origin `system`, no actor
  ("Never record a user for what nobody did").
- **The autopilot**: setting the default at an automatic confirm, and a label with years that
  the autopilot applies, are things the autopilot then does. So `AUTOPILOT_NOTICE_VERSION` is
  raised with one sentence ("Een brief die Brievie zelf bevestigt, krijgt ook de bewaartermijn
  van de werkruimte."); a switch agreed to under the older notice reports `notice_outdated` and
  keeps the older scope: no default date on automatic confirms until the admin agrees again
  (the date is then set at the first person's touch or by the backfill button).
- **Existing letters**: nothing changes by itself when the setting is switched on. An admin gets
  a one-time button "Ook toepassen op bestaande brieven (1.240)", a job in batches, as the
  system, with one audit row for the whole run (counts). B-decision B3.
- **Own documents** keep their own "Bewaren tot" (set by hand at upload); defaults do not apply.

This reopens archive B4 ("No default retention per type in v1"): B-decision B1. The module
sentence "Brievie does not know the law" stays true in spirit: the defaults are a setting with
an explanation and a source, not a legal claim; Settings shows "Advies, geen wet. Laat dit
controleren door je boekhouder." for organisations.

### 9.2 What a term does (unchanged hook, three additions)

`retention.check_removal` is unchanged for trash (warning) and purge (refused before the date).
Additions:

1. **Duplicates**: a letter trashed by `trash.move_to_trash(reason="duplicate")` whose kept twin
   has a `retain_until` at least as late is **allowed** to purge (the twin keeps the record);
   otherwise a merged duplicate would sit in the trash for years. `check_removal` takes the
   trash reason and the twin's date (no new caller).
2. **The trash says why it does not empty**: exists ("Letters the retention hook kept"); the
   text gains the year: "3 brieven blijven in de prullenbak tot hun bewaartermijn voorbij is
   (de eerste tot 31 december 2027)."
3. **After the term**: nothing happens. The archive gets a filter "Bewaartermijn voorbij" (a
   derived condition `retain_until < today`, from `visible_documents`), so a person who wants
   to clean up can, by hand, through the trash.

## 10. Notes on a letter

- **Model** `DocumentNote(WorkspaceModel)`: `document` (FK, cascade), `author` (FK user, set
  null on delete; the name copied as `author_name` so a note outlives its author), `text`
  (2,000 characters, BSN-masked before storage), `search_vector` (generated, `dutch`, from
  `text`). RLS enabled and forced; policy: visible when the letter is visible (`EXISTS` on the
  document under its own policy, as the task policy), insert only by a non-viewer member who sees
  the letter, update only by the author, delete by the author or a workspace admin who sees the
  letter (B11).
- **Shared**: every note is seen by everyone who sees the letter (the household's "Betaald op
  3-12 met de app", the office's "Gebeld met afdeling Debiteuren"). Private notes are a
  non-goal; the composer says "Iedereen die deze brief ziet, leest je notitie."
- **History**: `note_added`, `note_removed` (actor, no text). No audit row (a note is content,
  not administration). Never logged.
- **Trash and purge**: a note is hidden with its letter (its policy follows the letter; reads go
  through `visible_documents`, `models.LIVE`) and goes with the purge (cascade).
- **Duplicate merge**: the notes of the trashed letter move to the kept one (both letters have
  the same readers, which the merge already enforces with 409 `duplicate_visibility_differs`).
- **Export**: the member export and the full export include notes (author name, date, text) in
  the letter's JSON. A note is content the member may read, so it belongs in their export.
- **Search**: each search word also matches a note of the letter (an `EXISTS` on
  `DocumentNote.search_vector` per word, the same join pattern as label and person names), so
  "debiteuren" finds the letter with that note. No leak: the note is visible to exactly the
  people who see the letter, and every hit starts from `visible_documents`.
- **Not sent to the AI**, not used by rules or the autopilot.
- **API**: `getDocument` gains `notes: list[DocumentNoteOut] = []` (`id`, `author_name`,
  `is_mine`, `can_delete`, `text`, `created_at`, `edited`), plus `addDocumentNote`,
  `updateDocumentNote`, `deleteDocumentNote`. Device tokens allowed (writing a note on the phone
  is the point).

## 11. Compound words in search

**Problem.** "toeslag" does not find "zorgtoeslag"; "dienst" does not find "belastingdienst".
Prefix matching only covers the start of a word.

**Options weighed.**

| Option | For | Against |
|---|---|---|
| A. Change the generated `search_vector` expression | One vector | A persisted generated column cannot call Python; changing its expression rewrites the whole `documents_document` table during an update, with the API waiting (time on a NAS unknown) |
| B. PostgreSQL ispell/hunspell dictionary with compound flags (OpenTaal) | Real decompounding | Dictionary files in the image (a dependency, licence BSD/CC-BY to record), a text search configuration per install, slower indexing, and behaviour on Dutch compound rules unmeasured |
| C. Infix trigram over `ocr_text` | Finds any substring | Measured too slow already (search design, DECISIONS 2026-11-20) |
| **D. A second column of parts, written by Brievie** | No rewrite, no new dependency, linear, own list | A curated list misses words |

**Mijn keuze: D.** A pure splitter `apps.documents.compounds.parts(text) -> list[str]`: for each
word of 8 to 40 letters, find tails that are in a curated list of Dutch constituent words
(`compounds_nl.py`, data in the repo, about 300 to 500 words that matter in post: toeslag,
dienst, belasting, premie, verzekering, huur, zorg, gemeente, aanslag, rekening, termijn,
schuld, waterschap ...), with an optional linking `s` or `e(n)`, a head of at least 3 letters;
emit tail and head. Bounded loops, no regex backtracking: linear in the text. The list is ours
(no licence question), grows by pull request, and has tests per word.

- **Storage**: `Document.search_parts` (text, the parts space-separated, from the already masked
  text) and `Document.parts_vector` (tsvector, written by the app, not generated) with its own
  GIN index. Written where `ocr_text`, `summary`, `sender` or `title` are written (the pipeline
  step and the review), and by a backfill job in batches of 500 (`queueing_lock`, short
  transactions) after the update; until a letter is backfilled it simply finds what it found
  before.
- **Query**: the exact step matches `search_vector @@ q OR parts_vector @@ q` per word (weight D
  for a part hit). The term, the BSN removal and the rest of `search.py` are untouched; nothing
  logs the term.
- **No side vocabulary**: the parts sit on the letter's own row, under the same RLS; there is no
  workspace-wide word table that could reveal words of letters a member may not see.
- **Slice 0 is a measurement in CI** (search perf job, 10,000 letters): the exact searches stay
  under the 100 ms aim and the gated lists under 250 ms with the OR. If not: an `UNION` of two
  index scans, or weight the parts into the main column at the next planned table rewrite.

## 12. The storage check ("Opslagcontrole")

**What it proves.** Opening a sealed file with AES-GCM already proves every byte is as written
and that it belongs to that workspace, document and page (the AAD); a flipped bit, a truncated
file, a file moved to another page all fail. Comparing the SHA-256 of the opened bytes with
`DocumentPage.sha256` (and `Document.original_sha256`) adds one thing: that what the server
sealed is what the client sent, so a bug in the intake path is caught too. It is cheap after the
open. What it cannot prove: that the back-up holds good copies (that is `backup.verify` and the
CI restore job), or that the database rows are right.

**How it runs.**

- A job `check_storage` in `apps.documents.jobs`, every night (`cron "20 2 * * *"`,
  `queueing_lock`), with a **budget**: stop after 20 minutes or 2 GB read, whichever comes first
  (constants; to tune on a NAS, unmeasured). Each run takes the pages with the oldest
  `checked_at` first, so every file is checked once per cycle; on 10,000 letters of 2 pages at
  ~400 kB that is about 8 GB, a cycle of about 4 nights at the budget (**estimate**).
- **Process**: the worker (it builds the member export, which opens pages; the builder confirms
  the worker holds the master key in the one-container secret map). The keeper has no master
  key and stays out.
- Per page: `workspace_context(workspace, actor=SYSTEM)`; skip a letter with `purge_started_at`;
  read with the same path guards as `backup.verify._page_file` (inside the root, regular file,
  no links); open; hash; compare. On a failure, read the row again: if the page or letter is
  gone or purging meanwhile, it is not a problem (no false alarm against the purge). It does not
  take `backup_lock` (it only reads; a back-up and the check may run together).
- **Result per file**: `DocumentPage.checked_at` (timestamp) and `check_problem`
  (`""`, `missing`, `not_regular`, `unreadable`, `mismatch`), the same two on `Document` for the
  original. A later good check clears the problem (a restored file).
- **A round record** `StorageCheckRound` (server table, no workspace content; `BaseModel`):
  started, finished, pages checked, problems found. Counts only.

**Report.**

- **Server admin** (Back-ups page, new block "Opslagcontrole"): "Elke nacht controleert Brievie
  een deel van de opgeslagen pagina's. Laatste volledige ronde: klaar op 6 december. Alles in
  orde." or "3 pagina's van 2 brieven zijn beschadigd of ontbreken. Zet een back-up terug van
  vóór 2 december (de laatste keer dat ze goed waren)." Ids only, never titles (an admin may not
  be allowed to read the letter, as in `verify.py`). The date of the last good check is what
  makes the report useful: it says which back-up to restore.
- **Workspace admin** (Instellingen, Werkruimte): the damaged letters **they may see** as links
  (through `visible_documents`), and "en 1 brief die je niet mag zien" as a count.
- **The letter itself**: a damaged page shows "Deze pagina is beschadigd. Een beheerder kan hem
  terugzetten uit een back-up." instead of an error.
- **Log**: counts only ("Storage check: 812 pages, 0 problems").
- Nothing is repaired or deleted. A single-file restore from restic (`restore --include`) is a
  good later step; not here.
- API: `getStorageCheck` (server admin, session only) and the problem list on the workspace
  settings answer (`damaged_document_ids: list[UUID] = []`, `damaged_hidden_count: int = 0`).

## 13. Security and privacy

| Asset | Who sees it | Logged / audited | Abuse case and answer |
|---|---|---|---|
| Heads-up | The task's member (part `mine`) | Nothing | A lock screen shows a task: type only unless "toon afzender" (exists) |
| Calendar link token | Nobody after creation (hash stored) | Audit created, changed, revoked (no token); notice to the owner | Stolen link: dates and types only; private route only by default; rotate; revoked by every path that ends sessions |
| Feed content | The member, via the token | `last_used_on` (day) | Guessing: 43-character token, throttled, uniform 404 |
| IBAN | Who sees the letter | Never; sealed at rest | Forged invoice: new/different-IBAN warning, QR one tap away, payment details need a person's confirm |
| Payment reference, payee | Who sees the letter | Never | |
| Objection term | Who sees the letter | History line on confirm (exists) | Wrong term: the basis and the letter's words are shown; a person confirms; errs early |
| Consequence | Who sees the letter | Never | Invented threat: shown only with a literal quote |
| Retention date | Who sees the letter | Hand changes audited (exists); settings audited | Locking letters in forever: a person allowed to clear can clear (exists) |
| Note text | Who sees the letter | History line without text; never logged or audited | A note leaking a private letter's content: notes follow the letter's policy; a test per leak path (list, search, export, merge) |
| Parts column | Who sees the letter | Never | No cross-letter vocabulary |
| Storage report | Server admin: ids and counts; workspace admin: visible letters | Counts | Report as an oracle of hidden letters: hidden ones are a count |

New audit codes (closed list, values only as listed): `calendar_feed_created`,
`calendar_feed_changed` (`show_details`, `allow_public`), `calendar_feed_revoked`,
`retention_default_changed` (`years`), `label_retention_changed` (`years`; the label by id),
`retention_backfill_run` (`count`). New notice: `calendar_feed_created`.

## 14. Failure modes and error codes

Every non-2xx is an `ApiError` `{"code", "message"}` with a Dutch B1 sentence (and its English).

| Code | Status | When | Sentence (Dutch) |
|---|---|---|---|
| `calendar_feed_not_found` | 404 | Unknown, revoked, membership or account gone, route not allowed | "Deze agendalink werkt niet meer. Maak een nieuwe bij Instellingen, Agenda." |
| `reauthentication_required` (existing) | 403 | Feed created or opened up without a recent sign-in | existing sentence ("Vul eerst je wachtwoord opnieuw in.") |
| `too_many_attempts` (existing) | 429 | Feed polled too often | existing sentence |
| `iban_invalid` | 422 | Confirm with an IBAN that fails mod-97 | "Dit rekeningnummer klopt niet. Kijk het na in de brief." |
| `payment_reference_invalid` | 422 | 16 digits with a wrong check digit | "Dit betalingskenmerk klopt niet. Kijk het na in de brief." |
| `payment_not_on_pay_task` | 422 | Payment details on a task that is not `pay` | "Betaalgegevens horen bij een betaaltaak." |
| `deadline_rule_mismatch` | 422 | Calculated date differs from the rule | "Deze datum past niet bij de berekening. Vul hem zelf in als de brief iets anders zegt." |
| `note_too_long` | 422 | Over 2,000 characters | "Een notitie mag hoogstens 2000 tekens lang zijn." |
| `note_not_found` | 404 | Gone, or the letter not visible (same answer) | "Deze notitie bestaat niet (meer)." |
| `forbidden` (existing) | 403 | Viewer writes a note; someone edits another's note | existing sentence |
| `retention_years_invalid` | 422 | Years not in 1..30 | "Kies een bewaartermijn van 1 tot 30 jaar." |
| `alert_days_invalid` | 422 | A value outside {0,1,2,3,7,14} or more than 4 | "Kies hoogstens vier momenten uit de lijst." |

Other failure modes: the AI returns no payment details (the card shows the amount and the task
only); the calendar client refuses the certificate (the settings page explains; nothing the
server can do); the storage check runs out of budget (it continues tomorrow; the admin block
shows progress "62% van deze ronde"); the parts backfill is interrupted (it resumes; search
works meanwhile).

## 15. Test strategy

Tests first for the pure parts; CI proves the rest (no tests on the owner's Mac).

**Pure (unit, no database):** `alerts.alert_due/next_alert` (each lead, overdue, waiting,
snoozed, no deadline); `ics.render` (escaping, folding at 75 octets incl. multi-byte, CRLF,
all-day dates, one VALARM per lead, no summary/amount ever, fixture files); `payment.iban_valid`
(valid, wrong check, lower case, spaces, foreign SEPA), `reference_valid`, `epc_payload` (byte
fixture, 331-byte limit of EPC); "more than one IBAN" and "incasso" detection; `nl_terms`
(the rule's date, a letter date missing/future, end in the past); `compounds.parts` (each list
word, linking s/e/en, short words untouched, a 10,000-character worst case in linear time);
`mask_bsns` leaves printed IBANs and 16-digit references intact (each printed form as a test,
per CLAUDE.md "add every new missed form as a test").

**Database (pytest, CI `backend-tests`):** the feed answers exactly `my_tasks` part `mine` of
its member and nothing of another workspace or member; revoked/removed/switched-off/public
route all give the same 404; token never in logs (caplog) or audit values; rotation; every
session-ending path revokes (list test); notes RLS as `brievie_app` (a member who cannot see the
letter reads, counts, searches and exports nothing of its notes; viewer cannot insert; merge
moves notes); retention defaults (confirm sets, never shortens, label max, hand change is
`manual`, duplicate purge allowed only with an equal or later twin, no audit per letter);
payment confirm (sealed at rest: the column holds no IBAN text; digest comparison across
senders under the member's sight; autopilot never writes the fields); objection proposal
(decision with bezwaar text and no date gets it; autopilot still refuses the letter); storage
check (a flipped byte, a missing file, a symlink, a hash mismatch, a page purged mid-run is no
problem, budget stop and resume); `search_parts` backfill and the OR query.

**Leak suite**: extend `tests/test_leak_*.py` with notes (list, detail, search, export, merge)
and the feed.

**Contract**: OpenAPI additive only, every new field defaulted, no `anyOf`; the non-JSON feed
response (section 5.2).

**CI jobs**: the search performance job with the parts column (slice 0 and slice 8); the
visibility-perf gate stays green with unchanged limits; a feed check in the e2e job (`curl` the
link on the private route, unfold the lines, compare the UIDs with `listMyTasks`).

**Manual, with people (not CI)**: calendar clients and alarms (section 5.2), bank apps and the
EPC QR (section 8.4), the objection sentence (jurist), the retention defaults (bookkeeper).

## 16. Migration and rollout

All additive. Migrations: `User.alert_days` (default `{7,2,0}`), `CalendarFeed` (new, server-level like `Invitation`), `Task.payee_name`/`payment_reference`/`iban_sealed`/`iban_digest`/`deadline_rule`
(defaults `''`/null), `Document.consequence`/`consequence_quote`/`retain_until_source`/
`search_parts`/`parts_vector`/`check_problem`/`checked_at` (defaults; the GIN index built
`CONCURRENTLY` is not possible inside Django's migration transaction: a separate
non-atomic migration), `DocumentPage.checked_at`/`check_problem`, `Workspace.retention_years`
(null for existing workspaces; the kind's default for new ones, B1), `Label.retention_years`,
`DocumentNote` (new, RLS forced), `StorageCheckRound`. New start-set label "Woning"/"Onroerend
goed" only for new workspaces; existing ones get an Instellingen hint.

Old apps: the iPhone without the new fields keeps its own heads-up leads and shows no card
blocks it does not know; the web ships with the server. The AI schema change (new `factuur`
and `gevolg` properties) needs every provider's strict structured output to accept them
(Mistral, OpenAI, Claude, Ollama): test in the AI trial set before release.

## 17. Build order (small, independently shippable)

| # | Slice | Size | Ships on its own because |
|---|---|---|---|
| 0 | CI measurement: search with a parts column on 10,000 letters | S | Decides slice 8 before code |
| 1 | Heads-up: `alert_days`, `alert_due`, "Binnenkort" in web, setting page; iOS reads the leads | S/M | Uses existing tasks; biggest value per line (R #1) |
| 2 | The card "Wat moet je doen?" with what exists (summary, tasks, date source, retain_until) | M | Pure layout of existing data in web, then iOS |
| 3 | Objection term (`nl_terms`, calculated proposal, card block) | M | Needs only the review path |
| 4 | Payment details: schema, checks, sealed storage, confirm, copy rows, IBAN warning | L | Copy rows without QR already deliver |
| 4b | EPC QR in web and iOS | S | Only after B7's bank test |
| 5 | "Als je niets doet" (sourced consequence) | S | Same AI call as slice 4; can ship with it |
| 6 | Notes (model, RLS, API, card, history, export, merge) | M | Independent |
| 6b | Notes in search | S | After 6 |
| 7 | Retention defaults, label years, duplicate exception, filter, backfill button | M | Hook exists |
| 8 | Compound parts (splitter, list, column, backfill job, query) | M | Slice 0 green |
| 9 | Calendar link (model, lookup, render, management, notices, route) | M | After 1 (shares `alert_days`) |
| 10 | Storage check (job, columns, report blocks) | M | Independent |

iOS work (card, payment rows and QR, notes, heads-up leads) follows each host slice in
`Brievie_ios`, from the regenerated client.

## 18. Validate with 5 to 10 real users before building

- **Before slice 4b**: does the person's own bank app scan an EPC QR? (Five households, five
  banks.) And do they prefer copy buttons anyway?
- **Before slice 9**: who would subscribe a computer calendar at all, given the certificate
  step? If fewer than 2 in 10, park the link and keep the iPhone calendar.
- **Before slice 7 defaults go on**: one bookkeeper reads the defaults, the "count from"
  rule and the Instellingen sentence.
- **Before slice 3 ships**: one jurist reads the objection sentence and the start-day rule.
- **Slice 2**: five people with three real letters each: do they act from the card without
  opening the letter? Time it.
- **Slice 8**: collect 30 real search words from test users that found nothing; check how many
  the list fixes.

## 19. What NOT to build

- No server-sent mail or push, no digest (MT S 10 stays).
- No payment initiation, no bank link, no "betaald" claim, no bank statement matching.
- No objection letter, no legal advice text beyond the rule's sentence.
- No automatic deletion after a retention term, no "clean up now" bulk delete.
- No private notes, no note attachments, no mentions or notifications on notes.
- No dictionary dependency, no search engine, no infix trigram on the text.
- No automatic repair of damaged files.
- No calendar link for an admin to see others' tasks, no team calendar.
- No AI explanation beyond the summary and a sourced consequence (the explanation is free
  elsewhere; R #8).

## Besluiten voor Stijn

Beantwoord met ja of nee. Mijn eigen keuzes staan in de tekst als "mijn keuze" en vragen geen
antwoord, behalve als je ze anders wilt.

- **B1. Standaard bewaartermijn per soort werkruimte (Thuis 5 jaar, Organisatie 7)?** Dit draait
  het archiefbesluit B4 ("geen standaard") om. *Advies: ja, aan voor nieuwe werkruimtes, met de
  zin "Advies, geen wet".* Als het fout is: brieven blijven langer in de prullenbak dan iemand
  verwacht: met een standaarddatum wist de prullenbak een weggegooide brief niet meer na 30
  dagen, maar pas na 5 of 7 jaar (behalve brieven van soort Informatie en Overig). Terug te
  draaien door de instelling uit te zetten; datums die al gezet zijn blijven staan tot iemand
  ze weghaalt. Ook gaat de uitleg van de autopilot een versie omhoog (beheerder opnieuw akkoord).
- **B2. Onroerend goed (10 jaar) via een label "Woning" / "Onroerend goed" met een eigen
  termijn?** *Advies: ja.* Als het fout is: brieven zonder dat label krijgen 5 of 7 jaar; een
  label later toevoegen verlengt de datum.
- **B3. De standaard alleen op nieuwe brieven, met een knop voor bestaande?** *Advies: ja, niet
  vanzelf.* Als het fout is: oude brieven blijven zonder datum tot een beheerder op de knop drukt.
- **B4. Seintje: één instelling per persoon, standaard 7, 2 en 0 dagen vooraf, ook voor de
  iPhone?** *Advies: ja.* Als het fout is: wie op de iPhone andere dagen had, krijgt na de
  update de serverinstelling; één keer opnieuw kiezen.
- **B5. De agendalink werkt standaard alleen thuis (privéroute); "ook van buiten" zet je per
  link aan, na opnieuw inloggen?** *Advies: ja.* Als het fout is: Google Agenda werkt pas na die
  schakelaar; andersom zou een gestolen link overal werken.
- **B6. De agendalink bouwen we pas na het seintje en na een korte test wie hem gebruikt?**
  *Advies: ja (stap 9).* Als het fout is: een paar maanden later een agendalink voor wie geen
  iPhone heeft.
- **B7. Een QR-code pas tonen als blijkt dat de grote Nederlandse bankapps hem lezen;
  kopieerknoppen altijd?** *Advies: ja.* Als het fout is: een QR die in de meeste bankapps niets
  doet, of juist een gemiste gemakswinst.
- **B8. Betaalgegevens alleen na bevestiging door een persoon, nooit door de autopilot?**
  *Advies: ja.* Als het fout is: bij brieven die de AI bevestigde, één tik extra.
- **B9. Bezwaartermijn rekenen vanaf de datum van de brief, als voorstel, en de zin laten
  toetsen door een jurist vóór de release?** *Advies: ja.* Als het fout is: een termijn die een
  paar dagen te vroeg eindigt (veilige kant), of zonder toets een zin die juridisch niet klopt.
- **B10. Notities gedeeld met iedereen die de brief ziet, geen privénotities?** *Advies: ja.*
  Als het fout is: wie iets persoonlijks wil noteren, doet dat niet in Brievie; privénotities
  kunnen later.
- **B11. Mag een beheerder de notitie van een ander verwijderen?** *Advies: ja (alleen bij
  brieven die hij ziet; de geschiedenis zegt wie).* Als het fout is: in een gezin voelt het als
  bemoeien; in een kantoor kan een verkeerde notitie anders niet weg.
- **B12. Samengestelde woorden met een eigen woordenlijst in de repo (geen woordenboek van
  buiten)?** *Advies: ja.* Als het fout is: zeldzame samenstellingen blijven onvindbaar tot we
  het woord toevoegen.
- **B13. "Als je niets doet" alleen tonen als het letterlijk in de brief staat?** *Advies: ja.*
  Als het fout is: minder vaak die regel op de kaart.
- **B14. Opslagcontrole elke nacht een deel (20 minuten), een hele ronde in ongeveer een week?**
  *Advies: ja.* Als het fout is: een beschadigd bestand wordt pas na dagen gezien; of de NAS is
  's nachts merkbaar bezig.
- **B15. Geen e-mail of pushmelding in deze ronde (Mijn taken MT13 en briefstatus B3 blijven)?**
  *Advies: ja.* Als het fout is: wie de app niet opent en geen agenda koppelt, mist een seintje.
