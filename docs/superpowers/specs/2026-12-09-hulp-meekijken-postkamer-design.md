# Helpers, looking along, substitutes and the mailroom: design

Date: 2026-12-09. Covers `Brievie_host` (backend, `web/`) and, as requirements, `Brievie_ios`.
Design only; nothing here is built. No plan yet: the build order (section 15) waits for the
answers in section 16, because B1, B4 and B5 change the data model. A plan follows those
answers, per slice.

**Neighbours.** The rights design `2026-11-19-zichtbaarheid-postkamer-inrichting-design.md`
(cited "S 4.1"), built and merged. `2026-11-21-mensen-en-accounts-design.md` (cited "M"),
built, including slice C "Beheerd door". `2026-11-21-mijn-taken-design.md` (cited "MT"),
built. `2026-11-21-navigatie-en-persoonlijke-inbox-design.md` (cited "N"), built. The
research `.superpowers/onderzoek/reports/Wat Paperless mist voor Brievie.md` (cited "WPM")
and its notes, and the wish list `.superpowers/wensen.md` (items of 21-11 and 8-12).

**What this design changes in earlier rulings.** It brings delegation back, which S 4.20,
S 9 and R43 moved to "later" and M 13 left out. The owner asked for it on 8-12: "delen met
helper/mantelzorger/bewindvoerder", "gezinspost per persoon met meekijken", and "delegeren
in drie lagen (zien, behandelen, namens)" with "vervanger per persoon met einddatum". It
keeps S 4.1's rule of sight and adds **one** concept to it, not four (section 4.1). R43 is
withdrawn when B1 is answered yes.

## 1. Intent

Someone who handles post for another person needs to see, and often handle, that person's
post: a daughter for her mother, a mantelzorger, a bewindvoerder, a colleague during a
holiday. Today Brievie covers this only by accident: at home everyone sees everything that is
not private, "Beheerd door" covers a person without an account, a share covers one letter,
and emergency access covers one hour. None of them has an end date, none of them is
something the person gives, and all of them make the helper a full member who, at home,
sees every letter of the household.

This design adds **toegang tot je post**: the person (or, for a person without an account,
an admin) gives one member sight of the post on their name, at the level *meekijken* (see) or
*helpen* (handle), until a date, and can take it back at any time. The end is enforced by the
database at the moment it passes, not by a job. A helper from outside the household is a
**hulp**: a member who sees nothing by the workspace's switches, only what a person gave them.

The PostNL "Mijn Post" episode (WPM: since August 2026 only post on your own name, then a
consent function after complaints) is the evidence that "post per person" and "seeing
together" need explicit consent per person. That is what this is.

## 2. Goals, non-goals, anti-goals

**Goals**

- G1. A person gives a member sight of the post on their name: meekijken or helpen, with an
  end date, revocable by the person, the receiver and an admin; every step audited.
- G2. The end date holds at the second it passes, on every read path, without a job running.
- G3. A **hulp** (outside helper: bewindvoerder, mantelzorger outside the house) is a member
  who sees only what was given, also in a Thuis workspace where everyone sees all.
- G4. A **vervanger** (substitute) is the same thing with a preset: helpen, an end date, set
  by the person before an absence.
- G5. Every change by someone helping is shown as "Anne namens Mama" in the letter's history.
- G6. The person sees who can see their post, at which level and until when, and when a hulp
  last opened one of their letters.
- G7. The mailroom: a no-code validation step first, then the thinnest registration, the rest
  conditional on what offices say.
- G8. A clear statement of what a workspace already is and what it cannot be.

**Non-goals**

- Sight per label, per sender or per folder (R42: labels never decide sight; an AI-applied
  label would then decide who sees a letter).
- A third permission level "namens" (section 4.4; B3).
- Grants on a department (a department has members; S 4.5).
- Legal advice on volmacht, bewind or mentorschap; legal advice on what an employer may
  open. Brievie does not claim to be "veilig voor bewindvoerders" (WPM: not researched).
- Several servers in the iOS app (S 5.3, unchanged).

**Anti-goals** (failure even if it works)

- A hulp who sees a letter one second after the end date, through any path.
- A grant the person cannot see, or cannot end.
- An admin who gives someone sight of private post of a person with an account.
- A hulp who passes access on: re-sharing, making public, exporting, granting further.
- A helper's copy that outlives the grant on a phone we control (calendar, widget, disk).
- "Namens" recorded as if the person did it: the actor is always the one who acted.

## 3. Facts from the code that shape this

Verified on `feat/one-container` at `3bc2da2` (0.7.0).

- The rule of sight lives once, in SQL: `apps/workspaces/visibility_sql.py`. Four functions
  per user (`brievie_sees_all_post(uid)`, `brievie_my_post_ids(uid)`,
  `brievie_covered_post_ids()`, `brievie_actor_sorts_post(uid)`) and `document_condition`,
  which the document policies (`POLICY_CONDITION`) and `viewer_pairs_sql` /
  `viewer_groups_sql` render. The reader arm already checks
  `r.expires_at IS NULL OR r.expires_at > pg_catalog.now()`.
- "Beheerd door" (M slice C) added an arm to `brievie_my_post_ids` and
  `brievie_covered_post_ids` in place (`workspaces/0009`, `managed_post_functions_sql`), with
  the old text frozen for the earlier migration. That is the pattern a new arm follows.
- `apps.documents.visibility` is the only writer of `DocumentReader` (reasons `addressee`,
  `department`, `share`, `emergency`, `managed`) and `DocumentShare`. `recompute()` builds
  the desired set of `(user, reason)` and creates rows **without** `expires_at`; it deletes
  what is not desired. Emergency rows carry `expires_at` and are written apart.
- `visible_documents(membership)` is the seam of every member-facing read;
  `member_filter()` asks the same SQL functions, so a new arm inside `brievie_my_post_ids`
  reaches the seam, the member filter, `viewers()`, `viewer_reasons()` and the preview's
  `viewer_groups_sql` without another copy.
- `apps.workspaces.visibility_rules` is a pure mirror (`MemberFacts`, `expected_sight`,
  `diff`) that the tests and the preview compare with the SQL.
- Writes are gated by `visibility.can_edit(document, user)` and `require_editable` (role
  member or admin, can read, not only through emergency; the "without emergency" answer is
  a savepoint that deletes the emergency rows and asks `viewers()`).
- `Membership`: `role` (`admin`, `member`, `viewer`), `sorts_post`, `unread_from`. Not under
  RLS. `Invitation` (server table): `role`, `person`, `email`, expiry, one-time token.
- `workspace_member(request, workspace_id, *, min_role)` (`apps/workspaces/deps.py`) is the
  one gate of 108 workspace endpoints.
- `Person.managed_by` gives the manager the person's post **including private letters**
  (reader reason `managed`). Only for a person without an account; activation ends it (M6).
- Audit: `apps.audit.codes` (closed list, `ALLOWED_VALUES` per code, names only for named
  targets). Notices: `AccountNotice.Code` with a `workspace` field (N 8).
- `DocumentReadMark` holds per user and letter `read_at` and `opened_at`.
- Member export (`member_document_ids`) takes letters on the member's linked person plus
  private letters through `addressee`, `department`, `share`, `managed` reader rows.
- Accepting an invitation as a **new account on the public route** answers 403
  `second_factor_needed_outside` (CLAUDE.md, public route).
- `REAUTHENTICATION_WINDOW` is 15 minutes (`apps/accounts/sessions.py`).
- Server tables (`BaseModel`, not workspace content): `User`, `UserSession`, `SecondFactor`,
  `RecoveryCode`, `AccountNotice`, `PasswordReset`, `SignInFailures`, `SetupToken`, `Device`,
  `PairingCode`, `PairingChallenge`, `TokenExpiryStart`, `BackupRun`, `ServerUpdate`,
  `InstalledVersion`, `Workspace`, `Membership`, `Invitation`. Everything else is per
  workspace under forced RLS.

**Not verified.** The iOS app's on-disk cache. The local `Brievie_ios` checkout is behind
(PR #18) and did not answer a search. SPEC 11 and 18 describe a SwiftData cache excluded from
the iCloud back-up; S 10 says "no document cache". Section 8.3 states the requirement so that
it holds either way.

---

## 4. The model

### 4.1 One concept: a grant ("toegang tot je post")

`PostGrant` (workspace table, forced RLS): **person P gives member G sight of the post on
P's name, at a level, from now until an end.** Every case of the brief is a grant with
different values:

| Case (Dutch on screen) | Given by | Receiver | Level | End | Private post |
|---|---|---|---|---|---|
| Meekijken (a daughter looks along with her mother's post) | the person, or an admin for a person without an account | a member | meekijken | optional between full members; required for a hulp | only when the person ticks it (4.5) |
| Helpen (a mantelzorger handles it) | as above | a member or a hulp | helpen | as above | as above |
| Vervanger (a colleague during a holiday) | the person | a full member | helpen | required, at most 90 days | never |
| Bewindvoerder, budgetcoach, taalhuisvrijwilliger | the person, or an admin for a person without an account | a hulp | meekijken or helpen | required, at most 12 months, renewable | never by an admin (4.5) |

Per letter, "Delen met" (`DocumentShare`, R44) stays the way to show **one** letter, and gains
an optional end date (4.6). Nothing else is new: no label scope, no folder scope.

**The rule of sight** (S 4.1) gains one item under arm 2:

> 2. the letter is on the name of a person linked to the member (own post), a person
> without an account the member manages, **or a person who gave the member an active
> grant**.

"Active" means: not ended, not suspended, and `ends_at` is null or after `now()`. A grant
never makes a person "covered" (arm 4): giving someone sight takes nobody else's away, so the
sorters keep a person-without-account's post. (`Beheerd door` does cover; a grant is
additive.)

### 4.2 The hulp: a member who sees nothing by the switches

`Membership.is_helper` (boolean, default false; Dutch "Hulp", English "Helper"). A hulp:

- is never counted by arm 1 ("Iedereen ziet alle post", "Beheerders lezen alle post") or arm 4
  (sorting): `brievie_sees_all_post(uid)` and `brievie_actor_sorts_post(uid)` return false
  for them, in SQL, not in a service;
- has role `member` or `viewer`, never `admin`; is never linked to a person, never manages a
  person, never in a department, never flagged as sorter (each writer refuses 409
  `helper_not_allowed`, and a check constraint plus `save()` guard back it);
- sees: letters on the names of persons who gave them an active grant; letters shared with
  them until the share's end; letters they scanned until done (arm 5, so a mantelzorger can
  scan the mother's post); nothing else;
- reaches only the endpoints that say so (4.7).

A boolean, not a fourth role: the iOS app decodes `role` as an enum and an unknown value in an
older app is a risk this design did not verify; a defaulted boolean is additive.

A full member can receive a grant too (a partner, a colleague): for them it matters only
where the switches do not already show the post (private post at home; everything in an
Organisatie with "Iedereen" off).

### 4.3 Levels

| Level | Dutch | Allows | Never |
|---|---|---|---|
| `see` | Meekijken | read the letter, its pages, history and tasks; "Gelezen" for themselves | any change |
| `handle` | Helpen | as `see`, plus: confirm the review fields (sender, type, date, summary), labels, tasks (complete, reopen, wait, date, assign to themselves or to the person's account), scanning for the person | change addressees, make private or public, "Delen met", trash or purge, retry the AI, rules, export, give a grant |

The level counts **only on the letters the grant opens**. A full member who also sees the
letter by the switches keeps their own rights on it; a hulp with `see` cannot change a letter
they scanned themselves once it is done. The role still caps: a `viewer` with a `handle`
grant can only read (the role was the admin's choice).

**Enforcement: two questions, both in SQL.** The savepoint trick that
`_sees_without_emergency` uses (delete the rows, ask, roll back) does not work for a live SQL
arm, so each question is the policy's own `document_condition` rendered with other
fragments, in one query, failing closed (an error answers "no"):

1. **May edit** (`visibility.can_edit`, `require_editable`): the condition with `my_ids` :=
   `brievie_handle_post_ids(uid)` (own, managed, departments and `handle` grants; no `see`
   grants) and the reader arm without reasons `grant_see` and `emergency`. A `see` grant
   that includes private post gives `grant_see` reader rows, so it never makes a private
   letter editable. 403 `grant_read_only` ("Je mag deze brief alleen bekijken.").
2. **Sees it only through someone's grant** (`visibility.only_through_grant`, like
   `only_through_emergency`): true when the full condition holds but the condition with
   `my_ids` := `brievie_own_post_ids(uid)` (no grants at all) and the reader arm without
   `grant_see`, `grant_handle` and `emergency` does not. Every never-action of the table
   checks it: "Delen met" (also with oneself), private or public, addressees, trash and
   purge, AI retry, and the export's choice of letters. 403 `grant_not_allowed` ("Dit mag je
   niet doen met toegang van een ander."). This is what stops a **full member** with a
   `handle` grant (a vervanger) from sharing a colleague's letter with themselves and keeping
   it after the end date; the endpoint gate of 4.7 covers only a hulp.

A share with a hulp gives `see` only: a hulp never edits a letter that was shared rather than
granted (a share row of a hulp counts as `grant_see` for question 1).

### 4.4 "Namens"

Every write a member makes on a letter that a grant opened for them is recorded with the
person: `DocumentEvent.on_behalf_of` (nullable FK to `Person`, `SET_NULL`) and
`on_behalf_of_name` (copied, like `person_name`). The actor stays the member. The history
reads "Anne namens Mama: taak afgerond". `Task` changes are history lines (MT11), so they
follow.

Rule for "opened by a grant": a grant of the actor covers a person among the letter's
addressees and the actor is not themselves an addressee or the manager of one. When two
granted persons are on one letter, the first by name is named.

**Why not a third level.** In today's Brievie no action goes out of the house: no e-mail, no
payment, no message to a sender. "Act on behalf" would differ from "handle" only in
owner-only actions (private and public, sharing), and those are exactly what a helper must not
do. The word comes back as a level only when an outgoing action exists (forwarding by e-mail,
paying through a QR code; both on the wish list). B3.

### 4.5 Who gives, and private post

- **The person**, signed in, for the post on their own name: any level, any receiver who is a
  member, an end date as 4.1 says. Including private post needs a tick ("Ook mijn privépost")
  and a password typed within the last 15 minutes (`recently_authenticated`, the rule of
  `createPairingCode`); otherwise 403 `reauthentication_required`.
- **An admin, for a person without an account** (Mama has no login; the regelaar is admin):
  any level, an end date required, **never private post** (409 `grant_private_needs_person`).
  This is "Beheerd door" with an end date and without private post; "Beheerd door" itself
  stays for a member of the family (M slice C) and is refused for a hulp.
- **An admin, for a person with an account**: no (M6: an adult decides who reads their post).
  The acute case (someone ill) is emergency access, one hour, read-only, already built. A
  vervanger set by an admin is B8.
- **Nobody** grants to themselves (409 `cannot_grant_self`), grants on a department, or grants
  further what they received.

**Care post of a person without an account.** With "Zorg is privé" on, `make_private`
keeps the scanner and the current user as readers (`visibility.make_private`, the scanner
gets a share). So a Zorg letter of Mama that the regelaar scanned **is** private, read by the
regelaar; only a letter nobody can read (no scanner, no account: the scan folder) stays
non-private (`private_skipped`). An admin-made grant therefore does **not** show Mama's care
letters to a hulp: what a bewindvoerder should not see, but also what a mantelzorger may need.
The way for a mantelzorger is a share per letter with an end date (4.6) by the regelaar, or
B7. The grant dialog says it ("Zorgpost van Mama is privé; die ziet Anne niet. Deel een
zorgbrief los als dat nodig is.").

**Private letters** are seen only through reader rows (S 4.9.3). A grant with private post
gives reader rows with reason `grant_see` or `grant_handle` (the grant's level) and
`expires_at = ends_at`, written by `recompute()`.
`recompute` must therefore compare `(user, reason, expires_at)` and update an end date that
moved; today it compares `(user, reason)` only.

### 4.6 A share with an end date

`DocumentShare.expires_at` (nullable). The share's reader row carries it. A share with a hulp
**requires** an end date (422 `share_end_required`) and may be made only by an addressee of
the letter, the manager of one, or an admin for a person without an account (403
`share_not_yours`). Today any member who may edit can share with any member; that stays for
full members. Expired shares are removed by the nightly check and their history line says
"Delen met Piet afgelopen" (origin `system`).

A share with an end date is not in the receiver's member export (`member_document_ids` counts
only `share` rows without `expires_at`): an export is a copy that outlives the date.

### 4.7 The endpoint gate for a hulp

`workspace_member(..., helpers: bool = False)`. A hulp gets 403 `helper_not_allowed` ("Dit
kan een hulp niet doen.") on every endpoint that does not pass `helpers=True`. Default deny:
a new endpoint is closed to a hulp until someone opens it. A test lists every operation id
that opens it, so the list is reviewed in each PR that changes it.

Open to a hulp: the letter list and counts, a letter, its pages, history and tasks, search,
Mijn post, Mijn taken, upload and review of their own scans, the confirm and task operations
of 4.3 (still gated per letter), labels list (for handle), their own grants, their own
notices. Closed: members, people list (a hulp gets the granted persons only, through the
grant list), departments, rules, settings, AI, audit, exports, trash, duplicates, Wie ziet
wat, invitations.

Label names stay readable for a hulp with `handle` (they need them to label). S 4.6's line on
the label page already says not to name a label after a sensitive topic.

### 4.8 Ending

A grant ends by: the person, the receiver ("Ik stop met helpen"), an admin (always; the
person is told), the end date, the receiver leaving the workspace, the person being deleted,
or the person getting an account (an admin-made grant only; M6, the person may give it again).
A person being archived does not end it: post stays on their name.

The end date is a predicate (4.1): at the second it passes the SQL arm and the reader rows
stop. The job `record_ended_grants` (every 15 minutes, as the system) does the bookkeeping
only: sets `ended_at` and `end_reason`, writes the audit row, sends the notices, calls
`release_unseeing_assignees` (MT6) and ends running exports of the receiver. A grant whose
end passed but whose job has not run is already closed everywhere; the test of 11 proves it
with the job not run.

Three days before an end date, both sides get a notice ("Je hulp voor Mama loopt af op 12
januari."); renewing is a new end date through the same confirmation as giving.

### 4.9 Family mail and "meekijken": how it maps

| Situation | What it is in this model |
|---|---|
| Thuis, "Iedereen ziet alle post" on (default) | Everyone already sees all non-private post. Meekijken matters only for **private** post: "Laat Anne ook je privépost zien" (the person, 4.5). |
| Thuis, "Ieder zijn eigen post" (Iedereen off) | Each sees own post; parents see post without a name as admins and sorters (S 4.1). Meekijken is a grant: "Bert mag mijn post zien". No end date needed between full members. |
| Thuis, the regelaar and a parent without an account | The regelaar is admin of the parent's workspace (SPEC 6), or manages the parent (Beheerd door). Outside help (thuiszorg, bewindvoerder) is a hulp with an admin-made grant. |
| Organisatie (Iedereen off, departments on) | A vervanger or a secretary is a grant from the person. Department post needs no grant: the department's members see it. |
| A bewindvoerder for one person in a family workspace | A hulp with a grant on that person, never seeing the rest of the household, never private post unless the person gives it. |

Defaults: Thuis and Organisatie differ only in the dialog's preset (Thuis: "Meekijken", no end
date between full members; Organisatie: "Vervanger", helpen, end date in two weeks). No new
workspace switch.

---

## 5. Data model

| Table / field | Kind | Notes |
|---|---|---|
| `PostGrant` (in `apps.people`) | new `WorkspaceModel`, forced RLS | `person` (FK `Person`, kind person, `CASCADE` after the audit row), `grantee` (FK user), `level` (`see`, `handle`), `includes_private` (bool), `ends_at` (nullable timestamptz; required by 4.1), `granted_by` (FK user, `SET_NULL`), `granted_by_name`, `origin` (`person`, `admin`), `ended_at`, `end_reason`, `suspended_at`; partial unique (person, grantee) where `ended_at IS NULL`; check `grantee` is not the person's user |
| `Membership.is_helper` | bool, default false | check: not with role `admin`; refused by link, manage, department and sorter writers |
| `Invitation.as_helper` | bool, default false | accepting makes `is_helper` true; the role must be `member` or `viewer` |
| `Invitation.grant_person`, `grant_level`, `grant_ends_at` | nullable | only for an admin-made grant on a person without an account: accepting creates the grant in the same transaction |
| `DocumentShare.expires_at` | nullable | 4.6 |
| `DocumentReader.Reason.GRANT_SEE`, `GRANT_HANDLE` | new values | private letters of a grant with `includes_private`, by its level; `expires_at` from the grant |
| `DocumentEvent.on_behalf_of`, `on_behalf_of_name` | nullable FK, text | 4.4 |
| `DocumentEvent.Kind.SHARE_EXPIRED` | new value | 4.6 |

**Policy on `PostGrant`** (restrictive select): system; or `grantee_id = actor`; or the
person's `user_id = actor`; or the actor is admin of the workspace. A hulp sees only their own
rows.

**SQL.** `brievie_my_post_ids(uid uuid)` keeps its signature (the policies call it; a
`CREATE OR REPLACE` with another parameter list would make a second overload, and the helpers
are never dropped). Only its body changes, gaining:

```sql
UNION ALL
SELECT g.person_id FROM public.people_postgrant g
 WHERE g.grantee_id = uid AND g.ended_at IS NULL AND g.suspended_at IS NULL
   AND (g.ends_at IS NULL OR g.ends_at > pg_catalog.now())
```

Two **new** functions with the same attributes answer the questions of 4.3:
`brievie_own_post_ids(uid)` (the body as it is today, without grants) and
`brievie_handle_post_ids(uid)` (today's body plus the arm above with `AND g.level = 'handle'`).
Neither is used by a policy. And `brievie_sees_all_post(uid)` / `brievie_actor_sorts_post(uid)` gain `AND NOT m.is_helper`.
One migration replaces the functions in place, freezing the 0009 text for its own migration
(as 0009 did for 0007). The functions are `SECURITY INVOKER`: run for the actor (the policy,
`member_filter`, `can_edit`) they read `people_postgrant` under its own policy, which lets the
grantee read their own rows; run as the system (`viewer_pairs_sql`, the preview) they read
all. The grant's policy reads persons and memberships, never documents, so there is no
circle. `now()` is the transaction's start: a grant that ends during a long transaction ends
for that transaction's next statement in a new one. Accepted; requests are short.

**Mirrors that must follow** (each gets the arm or the flag, and a test compares it with the
SQL): `visibility_rules.MemberFacts` (`granted_ids`, `is_helper`), `expected_sight`, `diff`
and `sight_categories` (category `grant:<person>`), `viewer_reasons` ("Mama gaf toegang tot 12
januari"), `policy_text.describe`, `tests/test_task_release_callers.py` (the grant service and
the job are narrowing writers), the `visibility-perf` CI job (one more arm per user), and
`member_document_ids` / `admin_document_ids` (grant reader reasons are not "own"; an admin's
export leaves out grant-only letters). `workspace_member` is the only caller of
`enter_workspace_for_transaction`, so the hulp gate of 4.7 has no side entrance.

## 6. API (additive, `/api/v1`)

Every operation has a typed schema and a camelCase `operation_id`; every error is an
`ApiError` with a Dutch sentence. Nullable fields are primitives with a default; no `anyOf`.

| Operation | Method and path | Auth | Notes |
|---|---|---|---|
| `listPostGrants` | GET `/workspaces/{id}/post-grants` | session or device | given and received grants of the caller; all for an admin; `person_name`, `grantee_name`, `level`, `includes_private`, `ends_at`, `origin`, `last_opened_at` (the grantee's latest `opened_at` on the person's letters, shown to the person and admins only) |
| `previewPostGrant` | POST `.../post-grants/preview` | session | what the receiver gains, in S 4.4 categories; a `preview_token` |
| `createPostGrant` | POST `.../post-grants` | session | `person_id`, `grantee_id`, `level`, `ends_at`, `includes_private`, `confirmed`, `preview_token`; 201 |
| `updatePostGrant` | PATCH `.../post-grants/{grant_id}` | session | shorten the end or lower the level without confirmation; a longer end or a higher level needs the preview again |
| `endPostGrant` | POST `.../post-grants/{grant_id}/end` | session or device | by the person, the receiver, an admin |
| `createInvitation` | existing | session | gains `as_helper: bool = False`, `grant_person_id: str | None = None`, `grant_level: str = ""`, `grant_ends_at: datetime | None = None` |
| `setDocumentVisibility` | existing (`DocumentVisibilityIn.shared_user_ids`) | session or device | gains `share_ends_at: datetime | None = None` for the shares it adds |
| `WorkspaceOut` | existing | | gains `is_helper: bool = False` |
| `DocumentEventOut` | existing | | gains `on_behalf_of_name: str = ""` |
| `TaskItemOut` (in `MyTasksOut`), `TaskOut` | existing | | gain `through_grant: bool = False` (8.3) |

Grant changes are `session_auth`: a device token gets 401, like every operation that
administers sight. Ending works from a device too (taking access away must be easy).

**Errors** (new): `grant_not_found` 404 (also for a grant the caller may not see),
`helper_not_allowed` 403 / 409, `grant_read_only` 403, `grant_not_allowed` 403,
`grant_exists` 409, `grant_end_required` 422,
`grant_too_long` 422, `grant_private_needs_person` 409, `grant_person_has_account` 409 (admin
for an active person), `grant_on_department` 409, `share_end_required` 422, `share_not_yours`
403. Existing: `cannot_grant_self`, `confirmation_required`, `preview_outdated`,
`reauthentication_required` (as used by the second-factor screens), `member_not_found`.

## 7. Audit and notices

**Audit codes** (closed list; target kind `person`, named; values only these keys):

| Code | Dutch label | Values |
|---|---|---|
| `post_grant_created` | Toegang tot post gegeven | `member` (receiver's name), `level`, `until` (ISO date or empty), `private` (bool), `by` (`person`, `admin`) |
| `post_grant_changed` | Toegang tot post gewijzigd | `member`, `level`, `until` |
| `post_grant_ended` | Toegang tot post beëindigd | `member`, `reason` (`person`, `grantee`, `admin`, `expired`, `member_removed`, `person_deleted`, `person_activated`) |
| `post_grant_suspended` | Toegang tot post gepauzeerd | `member`, `reason` (`restore`) |

`invitation_created` and `invitation_accepted` gain the value key `helper` (bool).
A share's end is `visibility_changed` with `share: expired` (existing keys). Reads are not
audited (as today); the person sees the receiver's last opening instead (G6), from
`DocumentReadMark.opened_at`, which exists.

**Notices** (`AccountNotice.Code`, content-free, with `workspace`): `post_grant_received` (to
the receiver: "Mama geeft je toegang tot haar post tot 12 januari."), `post_grant_given` (to
the person when an admin gave it or changed it, and to the admins when a person gave access
to a hulp), `post_grant_ending` (both, three days before), `post_grant_ended` (both, with the
reason in words). Values: `person`, `member`, `level`, `until`. Never a sender, subject or
label.

## 8. Screens

### 8.1 Web

- **"Wie kan mijn post zien?"** (exists, S 4.15) gains a block "Toegang die jij gaf": one line
  per grant ("Anne kan je post bekijken tot 12 januari. Laatst geopend: 3 december."),
  buttons "Wijzigen" and "Stoppen", and "Iemand toegang geven". A block "Toegang die jij
  kreeg" for the receiver, with "Ik stop met helpen".
- **The dialog "Iemand toegang geven"** (also from a person's page in Mensen, for an admin and
  a person without an account): choose a member (or "Nieuwe hulp uitnodigen", admins), the
  level as two cards ("Meekijken: alleen lezen" / "Helpen: ook taken afronden en gegevens
  nakijken"), an end date (Thuis: "Geen einddatum" allowed between full members; a hulp and a
  vervanger require one), the private tick for the person only, then the preview sentence
  ("Anne ziet dan 214 brieven op jouw naam, geen privépost.") and the button that says what
  happens ("Ja, Anne mag meekijken tot 12 januari").
- **Mensen**: a hulp has a badge "Hulp" and the line "Ziet alleen post van Mama, tot 12
  januari." Invitation dialog: a switch "Als hulp (ziet alleen wat iemand deelt)".
- **A letter's history**: "Anne namens Mama: …". **"Wie kan deze brief zien?"**: "Anne (hulp),
  toegang van Mama tot 12 januari".
- **A hulp's own screens**: the menu shows only what 4.7 opens; Mijn post is "Post van Mama",
  one section per granted person; a banner "Je helpt Mama tot 12 januari."

### 8.2 iOS (requirements; built in `Brievie_ios`)

Status only, no grant administration (session-only operations): the settings list "Toegang
die je gaf" and "Toegang die je kreeg" with "Stoppen" (`endPostGrant` works with a device
token). A hulp's app shows the banner and the granted persons as scopes, as the per-person
scopes of the post screen do today.

### 8.3 What a phone keeps

These hold whatever the app caches today (section 3, not verified):

1. A letter that answers 404 is removed from every local store at once: list, pages, widget,
   reminders.
2. Each list sync removes local letters and tasks the server no longer returns (the calendar
   already does this for tasks, MT 2).
3. A workspace that disappears from `listWorkspaces`, or whose `is_helper` flips, has its local
   data wiped.
4. **Through a grant, nothing goes to the phone's calendar or widget** (`through_grant` on a
   task): EventKit calendars sync to iCloud and to other devices, out of Brievie's reach, so
   an event would outlive the end date. Local reminders may stay (they are content-free and
   replanned at each sync).
5. Pages seen through a grant are kept in memory only, never on disk.

## 9. Security and privacy: abuse cases

Every new read path starts from `visible_documents` because the grant is an arm of the policy
itself, not a second query. The table walks S 4.10 with a grant in mind; the cases the brief
named come first.

| Abuse | How it is closed | What stays |
|---|---|---|
| **A hulp who keeps access after the end** | The end is a predicate in the SQL arm and in the reader rows' `expires_at`; no job needs to run. Tested with the clock past the end and the job not run, on every path below. | The server's clock decides. A server admin who sets the clock back extends every grant; a server admin can read everything anyway (S 10). |
| **A revoked hulp's cached data on the phone** | The device token stays valid (the account is not removed), but every letter answers 404 and every list leaves it out; 8.3 makes the app delete what it holds; nothing reached the calendar or widget; pages were in memory. Removing the hulp as member revokes nothing on the device but closes the workspace (404 `workspace_not_found`). | What the hulp saw, photographed or wrote down. Said in the dialog: "Wat Anne al gezien heeft, weet ze." |
| **A bewindvoerder seeing private mail** | Private letters are only in a grant when the person ticks it, signed in, with the password typed again. An admin can never include them; "Beheerd door" (which does include them) is refused for a hulp. The hulp is never in arm 1, so "Iedereen ziet alle post" at home does not reach them. | Care letters of a person without an account are not private (4.5, B7): the dialog names them. |
| **Audit gaps** | Every start, change and end is an audit row, including the job's end (`expired`) and the cascades (`member_removed` from `forget_member`, `person_deleted` before the delete, `person_activated`). A notice to both sides for each. | Reads are not audited per letter; the person sees "laatst geopend". |
| A hulp passing access on | `can_edit`, `only_through_grant` and the endpoint gate: no share, no private/public, no export, no grant, no addressee change. Default deny for new endpoints. | |
| **A vervanger who shares a colleague's letter with themselves** to keep it after the end date (or makes it public, moves it to their own name, trashes it) | `only_through_grant` refuses every never-action for anyone who sees the letter only through a grant, full member or hulp (4.3). | |
| A member sharing family post with an outsider | A share with a hulp only by an addressee, a manager, or an admin for a person without account, always with an end date (4.6). | A member can still show a letter on a screen. |
| An admin reading someone's post through a grant to themselves | `cannot_grant_self`; an admin cannot grant for a person with an account; every grant tells the person and the admins. | Two admins together are seen, not stopped (S 10). |
| A restore that brings back a revoked grant | After a restore every grant is suspended (`suspended_at`, audit `post_grant_suspended`) until the person or an admin renews it; the restore checklist (R28) lists grants and hulpen. | For the time between the backup and the restore, the log of the newer grants is gone with the database. |
| A letter on two names | A grant on Mama shows a letter on Mama and Papa entirely, including Papa's name. The dialog says "brieven op naam van Mama, ook als er nog iemand op staat". | Accepted; a letter is one thing. |
| A letter made private after the grant | Without `includes_private` the receiver loses it; `make_private` goes through `addressee_scope`, so assignments are released. | |
| Mijn taken and lock screens | Tasks through a grant are grouped "Voor Mama" and reminders keep their content-free body; no calendar or widget (8.3). | |
| Exports and originals | A hulp cannot export; a grant is not "own post" in a member export; a share with an end date is not either; an admin's "Alles exporteren" (`admin_document_ids`) leaves out letters the admin sees only through a grant, as it does for emergency access. The original file endpoint follows the letter's policy. | A file downloaded before the end stays on that computer. |
| A hulp reading names | The people list is closed to a hulp; persons come only through their grants. Label names are readable at `handle`. | Names on the letters they may read. |
| Search, counts, duplicates, history, suggestions | All start at `visible_documents` or the child policies; the grant arm is inside. | |
| A hostile invitation link | Invitations are unchanged (one-time, hashed, admin-made); `as_helper` is fixed at creation. | |
| A remote hulp creating an account | Unchanged: a new account on the public route answers `second_factor_needed_outside`. The hulp accepts at home or over the VPN, then signs in from outside with the second factor (B9). | One visit or a VPN for a professional who works remotely. |
| Logs | No grant logs a name, a letter id with a person, or a reason text. | |

**Who can see what, in one sentence per role**: a person sees their grants; a receiver sees
what they received; an admin sees all grants of the workspace (names, levels, dates, never the
letters it opens unless they see them anyway); a hulp sees only their own.

## 10. Failure modes

| What fails | Effect | Answer |
|---|---|---|
| The job does not run | Access still ends on time; audit row and notices come late | The nightly check also records ended grants |
| Two admins grant at once | The partial unique index refuses the second | 409 `grant_exists` ("Anne heeft al toegang; wijzig die.") |
| A preview older than a change | as S 4.4 | 409 `preview_outdated` |
| The receiver leaves during a grant | `forget_member` ends it in the same transaction | audit `member_removed` |
| `recompute` fails while ending a private grant | The reader rows keep `expires_at`, so they stop at the end anyway; the nightly check repairs | |
| An old app without `is_helper` | It shows the hulp what the server returns, which is only what they may see; it may show menus that answer 403 | the 403 text is a full sentence |

## 11. Tests

**Must prove** (⚠ = security, a failing test blocks the merge):

- ⚠ With the clock past `ends_at` and the job **not** run: the list, counts, a letter, pages,
  history, search, Mijn post, Mijn taken, `listTasks`, the original file, duplicates and
  `viewers()` all leave the letter out or answer 404; the same for an expired share and for
  private letters through reader rows.
- ⚠ A hulp in a Thuis workspace with every switch on sees only granted, shared and
  own-scanned letters; is never a sorter, never admin; arm 1 and arm 4 false in SQL.
- ⚠ The table-driven test of S 4.4 gains rows for grant given, changed, ended, expired, and a
  hulp invited; `expected_sight` equals the policy for every actor, as today.
- ⚠ Every endpoint without `helpers=True` answers 403 to a hulp (a route enumeration, like
  `test_visibility_seams.py`); the list of opened operation ids is a fixture.
- ⚠ `see` level: every write on a granted letter answers 403 `grant_read_only`, also on a
  **private** letter opened by a `see` grant with private post; `handle`: the allowed writes
  work and every never-action answers 403 `grant_not_allowed`, for a hulp **and for a full
  member** (a vervanger sharing with themselves); a viewer with `handle` reads only; a share
  with a hulp is read-only.
- ⚠ An admin cannot include private post; cannot grant for a person with an account; nobody
  grants to themselves; private needs a password within 15 minutes.
- ⚠ A share with a hulp without an end date, or by someone who is not an addressee: refused.
- ⚠ No notice or audit row of a grant holds a sender, subject, label or letter id.
- After a restore every grant is suspended; renewing restores sight.
- `on_behalf_of` is set when a grant opened the letter and the actor is not an addressee, and
  never as actor.
- `release_unseeing_assignees` after each narrowing (`test_task_release_callers.py`).
- Member export leaves out grant letters and shares with an end date.
- Performance: the `visibility-perf` job with 25 grants and 5 hulpen in the 100,000-letter
  set; the ≤ 250 ms median of S 4.9.5 holds.

No new CI job: the existing `visibility-perf` job gets the new data set; the rest runs in
`make test`.

## 12. Migration and rollout

Additive: one table, four nullable or defaulted fields, two enum values, the functions
replaced in place (0009's pattern), the frozen older text kept. No data changes: nobody is a
hulp, no grant exists, so every workspace's sight is unchanged after the migration (tested by
the transition test on a migrated copy). Old apps keep working (section 10, last row). The feature is
visible from the first slice; there is no switch.

---

## 13. The mailroom: validate first

The mailroom (S 7, "Part B") stays designed and unbuilt. WPM is clear: it is Brievie's least
occupied place and its least proven one; no office has been spoken to; nobody has checked
what an employer may open (briefgeheim, AVG). This design adds no new mailroom model. It adds
the order: **talk, then the thinnest build, then the rest only if the talks say so.**

### 13.1 Slice P0: no code (validation)

- **Who**: 5 to 10 organisations with a reception that receives paper post for named people:
  2 to 3 small offices (accountancy, law, a GP practice), 2 healthcare or care organisations,
  1 to 2 municipalities' or housing corporations' post rooms, 1 bewind or budget office.
- **Questions** (one hour each, at their desk, watching the post come in):
  1. Who opens what today, and what is never opened? Is there a written rule?
  2. How does an addressee learn post is waiting? How long does it lie there?
  3. What happens with post for someone absent, someone who left, an unknown name?
  4. What would make you stop using a scan of the envelope: time per envelope, a works
     council, the privacy officer, the employees?
  5. Who would pay, and what do you pay now (PostNL Digitale postbus from € 15 a month)?
- **Kill criteria** (stop part B when): fewer than 3 of the organisations keep closed
  envelopes apart today; or registering takes them more than 20 seconds per envelope in a
  paper trial; or the privacy officer of 2 or more says no to an envelope photo.
- **Legal**: one hour with a jurist on: may an employer register (photograph) the outside of a
  personally addressed envelope; how long may it keep the photo; does "Persoonlijk" change
  that; does a bewindvoerder's post room differ. No claim in the product or on the site before
  that answer.
- **Optional paper trial with today's Brievie** (at one office, two weeks): the desk scans only
  the front of each envelope as a letter for the addressee, in an Organisatie workspace with
  AI **off**; after confirm only the addressee sees it (S 4.8, the scanner loses it at done).
  Measures time per envelope and whether addressees react. It bends a letter into an envelope
  and fills the archive; it is a probe, not a product.

### 13.2 Slice P1: the thinnest registration (only after P0 says yes)

From S 7, only: `MailItem` with `number`, `received_on`, `registered_by`, `person`,
`personal`/`confidential`/`registered`, and the states `waiting`, `collected`, `closed`;
`Membership.mail_desk`; registration in the web (no photo, no sender, no AI, no push);
"Er ligt post voor je" at the top of Mijn post; the audit codes of S 7.3 for those states.
The rule of S 7.2 for who sees an item, plus: an active `handle` grant on the person receives
items not marked Persoonlijk or Vertrouwelijk (a vervanger picks up a colleague's post). Size
M.

### 13.3 Conditional (each only when P0 and P1 ask for it)

Envelope photo and its retention; sender category or name; urgency; opening policy;
reminders and escalation to leads; forwarding; the iOS mailroom mode; push (S 7.6, also
waits for Q3 there). All as S 7. Envelope data never in a grant's notice and never through a
grant to a hulp.

## 14. Workspaces as separate spaces

The wish (21-11): "een werkruimte moet voelen als een tweede installatie, geheel los van
afdelingen", and the switch button that did nothing.

**Already true.**

- Data, key and rights: every workspace table is under forced RLS on `workspace_id`; each
  workspace has its own data key (`WorkspaceKey`); its own members, roles, persons,
  departments, labels, rules, tasks, AI settings and consent, autopilot, retention, lingering
  settings and audit rows.
- Navigation (N 4.3, built): a switcher with the workspace's initial, name and kind; one
  workspace shows a plain block, never a dead button; choosing another opens its Mijn post; the
  workspace subtree remounts; no counts of other workspaces; notices only in their workspace
  (`AccountNotice.workspace`); the page title names the workspace.
- **The switch bug is fixed**: with one workspace the old button sent you back to the same page
  (N 2.1). `web/src/components/workspace-switcher.tsx` now renders a plain block for one
  workspace and navigates to `/w/<id>/mijn-post` for another (DECISIONS, navigation, around
  line 2567). The iOS app has its own picker (iOS #27).

**Not true, and cannot be without a second server.** One account per person on the server
(one password, one second factor, one language); one server admin; one backup and one restore
for all workspaces; one update moment; one external address; and a **paired phone reaches
every workspace of its account** (`Device` belongs to the user).

**What would make it feel like a second installation** (small, each optional):

1. A server admin can make a workspace in the web ("Nieuwe werkruimte" on the server page),
   not only with `manage.py create_workspace`. S 5.2 and R40 left the button out on purpose,
   to steer organisations to departments; the page keeps that sentence ("Wil je post scheiden
   binnen je organisatie? Maak afdelingen."). B12. Size S.
2. A colour per workspace, chosen at creation, used for the initial square and the app bar,
   so "Thuis" and "Werk" look different at a glance. Size S.
3. A phone paired for **one** workspace (`Device.workspace`, nullable: null is today's "all").
   For a work phone that must not show home post. Size M with iOS. Later, only if asked.

## 15. Build order

Relative size as S 13: S ≈ 5 tasks, M ≈ 10–15, L ≈ 25–30.

| Order | Slice | Size | Ships alone? | Validate first? |
|---|---|---|---|---|
| 0 | **H0** 5–10 conversations: 3 regelaars or mantelzorgers, 2 bewindvoerders or budget coaches, 2 offices about substitutes. Show the dialog of 8.1 on paper. Ask: end date yes or no, which letters must a bewindvoerder never see, is "namens" needed | — | — | this is the validation |
| 1 | **H1** `PostGrant` at level `see` between full members; the SQL arm; the end as predicate; audit, notices, job; "Wie kan mijn post zien?" blocks; mirrors and perf | M | yes | no: meekijken at home is low risk and asked for |
| 2 | **H2** level `handle`, `can_edit`, `on_behalf_of`, vervanger preset, Mijn taken grouping | M | after H1 | no |
| 3 | **H3** `is_helper`, invitation as hulp, the endpoint gate, admin grant for a person without account, shares with an end date | M | after H1 | yes (H0) |
| 4 | **H4** private post in a grant (reader rows with end, password again) | S | after H1 | no |
| 5 | **H5** suspend on restore, checklist lines | S | after H1 | no |
| 6 | **iOS** 8.2 and 8.3 | M | after H1; 8.3 rule 4 before H3 ships | no |
| 7 | **W1** web "Nieuwe werkruimte" and colour per workspace | S | yes | no |
| 8 | **P0** mailroom conversations and jurist | — | — | this is the validation |
| 9 | **P1** thinnest registration | M | after P0 says yes | yes |
| later | P conditional parts (13.3); a phone for one workspace; "namens" as a level when an outgoing action exists; admin-set vervanger (B8) | | | |

Roughly 30–40 host tasks for H1–H5 and W1, and an M for iOS.

**What not to build.** Sight by label, sender or folder; grants on departments; a third
level before something goes out of the house; a "machtiging" document or legal wording;
reading audit per letter; a helper portal outside the workspace; anything of the mailroom
before P0; a new role value.

## 16. Besluiten voor Stijn

Antwoord met ja of nee; bij nee kies ik het alternatief dat erbij staat.

- **B1. Delegatie komt terug als één begrip, "toegang tot je post"** (vervangt R43 en S 9:
  "later"). Iemand geeft een lid toegang tot de post op zijn naam, met niveau en einddatum.
  *Advies: ja.* Kost als fout: een extra regel in de databaseregels voor zicht; terugdraaien
  is één migratie, omdat niets anders erop leunt.
- **B2. De woorden: "Meekijken" (zien) en "Helpen" (behandelen); een buitenstaander heet
  "Hulp", een collega bij afwezigheid "Vervanger".** "Meekijken" was ooit de naam van de rol
  Alleen lezen (R29); die is weg. *Advies: ja.* Kost als fout: alleen teksten en de
  woordenlijst.
- **B3. "Namens" wordt geen derde rechtenlaag, alleen een vermelding: "Anne namens Mama".**
  Er gaat nu niets het huis uit (geen e-mail, geen betaling), dus een derde laag zou niets
  extra's mogen. *Advies: ja; de laag komt pas met doorsturen of betalen.* Kost als fout: een
  derde laag later toevoegen is één waarde erbij.
- **B4. Een hulp van buiten ziet nooit alle post, ook thuis niet** (ook als "Iedereen ziet
  alle post" aan staat), alleen wat iemand deelt. *Advies: ja.* Kost als fout: een
  bewindvoerder zou de post van het hele huishouden zien.
- **B5. Einddatum: verplicht voor een hulp (hooguit 12 maanden, te verlengen) en een
  vervanger (hooguit 90 dagen); tussen huisgenoten mag "geen einddatum".** *Advies: ja.*
  Kost als fout: te kort is elk jaar verlengen; geen einddatum voor een hulp is precies het
  risico dat de brief noemt.
- **B6. Privépost alleen als de persoon het zelf aanvinkt, met opnieuw het wachtwoord; een
  beheerder kan dat nooit.** *Advies: ja.* Kost als fout: een mantelzorger van iemand zonder
  account ziet echte privépost niet (wel zorgpost, zie B7).
- **B7. Een beheerder mag in een toegang voor iemand zonder account geen privépost zetten,
  dus ook geen zorgpost (die is privé zodra iemand hem scande).** Een mantelzorger krijgt een
  zorgbrief dan alleen per brief gedeeld, met einddatum. Alternatief: de beheerder mag het
  wel, met bevestiging, zoals bij "Beheerd door". *Advies: ja (niet toestaan).* Kost als
  fout: een mantelzorger mist zorgbrieven tot de regelaar ze los deelt; andersom zou een
  bewindvoerder ze zien.
- **B8. Een beheerder mag geen vervanger aanwijzen voor iemand met een account; bij ziekte is
  er noodtoegang (een uur, alleen lezen).** *Advies: ja, voor nu; opnieuw bekijken na de
  gesprekken met kantoren.* Kost als fout: een kantoor moet bij langdurige ziekte elk uur
  noodtoegang openen of de post laten verdelen.
- **B9. Een hulp maakt zijn account thuis of via de VPN aan (de regel voor tweestaps
  blijft); daarna logt hij van buiten in met de code.** *Advies: ja.* Kost als fout: een
  bewindvoerder moet één keer langskomen.
- **B10. Post die je via een toegang ziet, komt niet in de agenda van je telefoon en niet in
  de widget.** Agenda's gaan via iCloud naar andere apparaten en blijven na het einde staan.
  *Advies: ja.* Kost als fout: een hulp mist termijnen in zijn agenda; de melding in de app
  blijft.
- **B11. Postkamer: eerst 5 tot 10 gesprekken en een uur met een jurist, geen code; daarna
  alleen de dunste registratie (nummer, voor wie, kenmerken, "Er ligt post voor je").**
  *Advies: ja.* Kost als fout: een paar weken later; bouwen zonder gesprekken kost een L aan
  werk voor een onbewezen probleem.
- **B12. Een serverbeheerder mag in de webinterface een nieuwe werkruimte maken** (wijzigt
  R40, dat dit alleen op de server toeliet). *Advies: ja, met de zin "Wil je post scheiden
  binnen je organisatie? Maak afdelingen."* Kost als fout: organisaties maken werkruimtes
  waar afdelingen horen; dat is te herstellen, niet te voorkomen.
- **B13. Na het terugzetten van een back-up staat elke toegang op pauze tot de persoon of een
  beheerder hem opnieuw bevestigt.** *Advies: ja.* Kost als fout: na een herstel moet iedereen
  zijn hulp opnieuw toegang geven.

Zelf besloten (mijn keuze): een vlag `is_helper` in plaats van een nieuwe rol (4.2); het
niveau en de verboden handelingen afgedwongen in de database-vraag, niet per scherm (4.3);
een toegang haalt de post niet weg bij wie post verdeelt (4.1); geen toegang op een afdeling;
lezen komt niet in het logboek, wel "laatst geopend" (7); delen met een hulp alleen met
einddatum en door wie op de brief staat (4.6), en dan alleen lezen; post via toegang en
delen met einddatum horen niet in een export; een toegang die een beheerder gaf, stopt als
de persoon een eigen account krijgt (M6).

## 17. Lines for `docs/GLOSSARY.md` and `docs/DECISIONS.md` (when built)

Glossary: toegang tot je post → post grant (`PostGrant`); meekijken (niveau) → level `see`,
English "View"; helpen (niveau) → level `handle`, English "Help"; hulp → helper
(`Membership.is_helper`), English "Helper"; vervanger → substitute, English "Substitute";
namens → on behalf of (`DocumentEvent.on_behalf_of`), English "for"; Er ligt post voor je →
mail waiting, English "Mail is waiting for you".

Decisions (one line each): the grant as an arm of `brievie_my_post_ids` and the end as a
predicate; `is_helper` excluded from arms 1 and 4 in SQL; `can_edit` and
`only_through_grant` through `brievie_handle_post_ids` / `brievie_own_post_ids`; the endpoint gate default-deny for a hulp; R43 withdrawn; R40
changed (B12); no new runtime dependency.
