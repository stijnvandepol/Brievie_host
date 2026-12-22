# Categories, receipts and a removal term

Status: proposal, not approved. Nothing is built. Date: 2026-12-22.

## In het kort (voor Stijn)

- **Categorieën** naast labels. Alles wat geen post is, zit in precies één categorie:
  Bonnetjes, Afgiftebewijzen, Garantie, Documenten, of een die je zelf maakt.
- **Labels binnen een categorie.** Bij Bonnetjes bijvoorbeeld Boodschappen en Zakelijk, bij
  Afgiftebewijzen PostNL en DHL.
- **Verwijderen na** is instelbaar per categorie en per label, en per bon aan te passen. Je
  kiest ook wat er dan gebeurt: vanzelf naar de prullenbak (standaard) of eerst vragen.
- **Scannen en herkennen.** Brievie leest winkel, datum, totaal, btw en volgnummer op je eigen
  server, zonder AI. Jij kijkt het na.
- **Pas na jouw controle** gaat een termijn lopen.

## 1. Why

The owner asked (2026-12-22) to scan receipts in the app and have them recognised, for the
bookkeeping and for home; to give each a removal term where needed, so a proof of handing in
a parcel fits too; that the term removes to the trash by itself; that this can be set; and for
categories beside labels ("Bonnetjes", "Afgiftebewijzen") whose items carry labels
("Boodschappen", "PostNL", "DHL").

What he decided: both uses; a term per item where needed; to the trash by itself at the end;
configurable; categories beside labels, labels within them. Everything else here is a
proposal. The choices most worth his check are in section 12.

## 2. What exists (0.10.0)

- Own documents (`Document.kind = document`, archive spec): added from the iPhone or the web
  with a form filled in *before* the upload; `status = done` at once; never in the Inbox, no
  AI, no rules, no tasks except the "Geldig tot" reminder.
- `document_type` has `receipt` and `warranty`, a closed list in code. No amounts are kept.
- `retain_until` ("Bewaren tot") only *prevents* a purge. Nothing trashes by itself, and
  `trash.move_to_trash` refuses `user=None`: a system trash "brings its own origin".
- `apps.pipeline.plain_reading`: pure, linear-time reading without AI, for letters.
- The iPhone scales a page to 2400 px on its longest edge *before* text recognition
  (`PageImageEncoder.maxLongEdge`). An 80 x 600 mm receipt is then about 320 px wide, which is
  likely unreadable. The server allows sides up to 20,000 px (`documents/jpeg.py`).

## 3. Goals, non-goals, anti-goals

Goals
- Scan ten receipts in a row without typing; check them later in one go.
- Find a receipt by shop, category, label, year or text.
- A total per period, and a file the bookkeeper can use.
- Paper that matters for a short while leaves by itself.

Non-goals (this design)
- Bookkeeping: ledger accounts, VAT returns, matching with bank transactions.
- Reading the separate lines (articles) of a receipt.
- Sending receipts to an AI service (section 9).
- Categories inside categories, or several categories on one item.
- Turning a letter into a receipt after it was saved (`kind` never changes, AR2).

Anti-goals
- Something disappears that nobody agreed to remove.
- A wrong amount that looks confirmed.
- A receipt more widely visible than an own document is today.

## 4. Categories

New `WorkspaceModel` `documents.Category` (RLS enabled and forced):

| Field | Meaning |
|---|---|
| `name` | Unique per workspace, case-insensitive. |
| `form` | `receipt`, `proof` or `plain`: which fields are read and shown. Fixed after creation. |
| `removal_term` | Nullable primitive: number of days or years, with `removal_unit` (`days`, `years`). Empty: no term. |
| `at_term` | `trash` (default) or `ask`. |
| `position`, `archived_at` | Order in the menu; an archived category is no longer offered. |

- `Document.category`: nullable FK, `PROTECT`. Own documents only; post has none. The UI
  presents post as its own fixed group, so every item reads as belonging to one place.
- Four categories are created for new *and existing* workspaces:

| Category | `form` | Term |
|---|---|---|
| Bonnetjes | `receipt` | none |
| Afgiftebewijzen | `proof` | 30 days |
| Garantie | `receipt` | none; follows "Geldig tot", see 6 |
| Documenten | `plain` | none |

- The migration places existing own documents: `receipt` in Bonnetjes, `warranty` in Garantie,
  the rest in Documenten. It gives none of them a removal date.
- `document_type` stays (the API is additive). A new own document gets it from the category:
  `receipt`, `warranty`, the new type `handover_proof` ("Afgiftebewijs"), and for `plain` the
  type the form asks for today.
- An own document sent without a category (an older app) is placed by its type, as in the
  migration.
- A category that holds documents can be archived, not deleted.
- Only an admin, from a web session, creates or changes categories (audited: id and changed
  field, never the name).

### Labels within a category

- `Label.category`: nullable FK, `SET_NULL`. A label with a category is offered first there and
  is grouped under it in Labels. It is ordering, not a wall: the server accepts any label on any
  document, so existing labels and filters keep working.
- `Label.removal_term` and `removal_unit`: the label's own term, which goes before the
  category's. With several such labels the longest term counts.
- Starting labels, only when a workspace has no label of that name: Boodschappen (90 days) and
  Zakelijk (7 years) under Bonnetjes; PostNL, DHL, DPD and UPS under Afgiftebewijzen.
- `Label.retention_years` ("Bewaren tot") keeps its meaning and stays for letters.

## 5. Scan first, check later

1. iPhone: "Bon of bewijs scannen" under the scan button and on Archief. Choose the category
   (last used one first), scan, done. One scan is one receipt; "Nog een" goes on. It uses the
   upload queue, so it works offline. Web: the category is a choice in "Document toevoegen".
2. When a normal post scan looks like a receipt (a pure check on the text already on the
   phone), the app asks once, before sending: "Dit lijkt een bon. Als bon bewaren?" It never
   switches by itself.
3. The server reads the fields (section 7) and stores them as unchecked.
4. The item is `done` and findable at once, marked "Nakijken". It never enters the Inbox; the
   category page and Archief show how many are left to check.
5. Checking shows the image beside shop, date, total, VAT, labels and "Verwijderen na".
   One button: "Klopt". Any editor of the document may do it.

New `documents.SlipDetails` (one-to-one, `CASCADE`): `total` (Decimal, null), `currency`
(default `EUR`), `reference`, `checked_at`, `checked_by`. VAT lines are rows `SlipVat` (`rate`,
`base`, `amount`, all Decimal). Shop is the existing `Document.sender` and date is
`letter_date`, so search, facets and filters work without change.

- `Document.confirmed_by` is set at the check, not at the upload: nobody confirmed the values
  before that. `finish_own_document` keeps its behaviour for `plain`.
- The title is optional for `receipt` and `proof`; empty, the server names it "<shop or
  category> <date>".
- Unchecked values show as a proposal everywhere and are counted apart in totals.
- Reading again never overwrites checked values.

## 6. "Verwijderen na"

`Document.remove_on`: a nullable date, own documents only. It is a day, not a duration, so
everybody sees when.

**Set by a person.** The check form fills in the proposal: the longest label term, else the
category's, counted from the document date (else from today); years end on 31 December. With
"Geldig tot" (warranty) and no other term it is 30 days after that date. The date is saved by
"Klopt" or by a later edit. An unchecked item has none, so it is never removed. Changing a
category's or label's term changes no saved date; the settings page says so.

**At the end.** A daily job, as the system, per workspace, in short transactions, takes own
documents with `remove_on` before today (Europe/Amsterdam), under the row lock:

- `trash`: to the trash with history origin `system`, no actor, `trashed_by` empty and audit
  reason `term`. Then the usual 30 days; the trash shows "Door Brievie: termijn voorbij".
- `ask`: nothing moves. The item is marked "Termijn voorbij" with "Weggooien" and "Langer
  bewaren", and counts with "Nakijken".
- `at_term` is read from the category at that moment. A document without a category is `ask`.

**Rules**
- "Bewaren tot" wins: the job skips a document while `retain_until` has not passed. The form
  warns when the two dates conflict.
- An open "Geldig tot" reminder does not stop the removal. The form warns when `remove_on` lies
  before `expires_on`.
- Restoring from the trash clears `remove_on` when it has passed. Otherwise the next run would
  remove it again.
- `move_to_trash` keeps refusing `user=None` except for reason `term`, which only the job uses.
- Setting it needs the same rights as throwing the document away (`require_editable`,
  `require_not_through_grant`, no viewer).
- Each change is one history line and one audit row with the date only.

## 7. Reading without AI

`apps.pipeline.slip_reading`: pure, no Django, linear-time (bounded quantifiers), like
`plain_reading`. It reads the BSN-masked text. It leaves a field empty rather than guess.

- **Total:** the amount at a total word ("Totaal", "Te betalen", "Total") on the same line or
  the next (the phone's text recognition may split them). "Subtotaal", "Korting", "Wisselgeld"
  and "Contant" never count. Two different candidates give nothing unless the paid amount
  ("Pin", "Betaald") settles it.
- **VAT:** lines whose rate, base and amount agree to a cent. Rates are read, not assumed.
- **Date:** the formats of `plain_reading` plus two-digit years; not in the future.
- **Shop:** a shop this workspace confirmed before, else the first line that looks like a name,
  as a proposal.
- **Reference (proof):** a code at a word such as "Barcode", "Zendingnummer", "Track & Trace"
  or "Ordernummer".
- **Labels:** the carrier named in the text; and for a shop checked before, the labels of its
  last checked receipt. Proposals, ticked in the form and applied by "Klopt" through
  `organise`.

A nine-digit reference that looks like a BSN is masked, as everywhere, and the field stays empty.

**Long receipts (iPhone).** Scale by width as well as length: a narrow page keeps at least about
1000 px across, up to 8000 px long, and text recognition runs in overlapping parts. The
measurement fixes these numbers.

**Measure first.** Before part 2 is built: about 30 real Dutch receipts and proofs (supermarket,
fuel, restaurant, DIY, web shop, long, creased, faded, parcel point), read with the app's own
recogniser on a Mac. Per field: right, empty, wrong. Go on when total and date are right on at
least 85% and wrong on at most 2%. Below that, improve the capture first. The images stay out
of git; tests use made-up texts.

## 8. Overview and export

- Each category is a filter and an entry under Archief: `/w/$id/archief?categorie=<id>`. Main
  menu entries do not grow.
- For `receipt` the list shows shop, date, total and labels, with the sum per currency of what
  the filter shows. Unchecked amounts are listed apart, never in the sum.
- "Exporteren voor de boekhouding": year or quarter, category and labels give a ZIP with one
  PDF per receipt and `bonnen.csv` (date, shop, total, currency, base and VAT per rate, labels,
  checked, file name). It goes through `export_context` and `export_files.py`, holds only what
  the member may see, and guards cells against spreadsheet formulas.
- The full export gains category, amounts and removal date (a new export version).

Everything starts at `visible_documents`, sums and counts included. Who may see an item does not
change: a category never widens or narrows it.

## 9. AI

None in this design. Own documents go to no AI service today, and the consent notice speaks of
letters; sending receipts would need a new notice version and new consent. If the measurement
shows that plain reading falls short, AI on receipts becomes its own design, under the same
masking and consent.

## 10. API (additive)

- `listCategories`, `createCategory`, `updateCategory` (the last two `auth=session_auth`).
- Upload metadata, `listDocuments`, `searchDocuments` and the facets: optional category.
- `DocumentOut` and `DocumentSummaryOut`: category id and name, total, currency, reference,
  `needs_check`, `remove_on`, `removal_due`, all with defaults; amounts as decimal strings,
  empty when unknown.
- `checkSlip`: saves the checked fields, labels and removal date in one call.
- `updateDocumentDetails`: `category_id`, `remove_on`, `clear_remove_on`.
- `getSlipTotals` and the export request with its filter.
- An older app shows these items as own documents with a title and keeps working.

## 11. Order of work

| Part | Content | Usable result |
|---|---|---|
| 0 | Measurement with real receipts | Go, or improve the capture first |
| 1 | Categories, labels within them, "Verwijderen na" and the job; settings in the web | Tidy own documents, terms work by hand |
| 2 | Reading, checking, overview and totals in the web | Receipts by upload |
| 3 | iPhone: scan series, long receipts, check, category filter | What was asked for |
| 4 | Export for the bookkeeper | Quarterly file |

Parts 0 and 1 do not depend on each other. Each part has its own plan and release.

Tests that matter most: the job never touches a letter, an unchecked item or a retained one;
a restored item stays; a term change moves no saved date; no sum or count reveals a document
the member may not see; the reader stays linear on hostile text.

CLAUDE.md, DECISIONS, GLOSSARY and PRIVACY change with part 1: "nothing automatic trashes"
becomes "only the removal job does, on a date a person saved".

## 12. My calls, to check

1. Post has no categories; it stays its own group. Categories are for everything else.
2. "Zakelijk" is a label with 7 years, not a category. The bookkeeper should confirm the
   term, and whether the scan may replace the paper.
3. The system names no term for Bonnetjes itself: only the label or a person does.
4. A receipt is checked before a term starts. Unchecked receipts stay for ever.
5. Only admins manage categories; everybody who may edit can use them.
6. Without AI first.
