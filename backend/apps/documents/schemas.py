from datetime import date, datetime
from uuid import UUID

from ninja import Schema
from pydantic import AwareDatetime, Field

from apps.common.schemas import InputSchema
from apps.documents.models import DocumentEvent
from apps.documents.organise import AUTOMATIC_ORIGINS, UNDOABLE_ORIGINS


class FolderOut(Schema):
    id: UUID
    name: str
    path: str
    parent_id: UUID | None


class FolderIn(InputSchema):
    name: str = Field(max_length=200)
    parent_id: UUID | None = None


class PageMetaIn(InputSchema):
    """One page of an upload, in page order."""

    # Lower-case hex SHA-256 of the page's JPEG bytes.
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    # The text recognised on the device; may be empty.
    text: str


class UploadMetadataIn(InputSchema):
    """The `metadata` field of `createDocument`, as a JSON string."""

    # Chosen by the client; repeating an upload with the same id is safe.
    client_id: UUID
    pages: list[PageMetaIn]
    # Archive (spec S 6.2), all optional: an older app sends none and makes a letter.
    # `document` is an own document: it skips the Inbox and gets no tasks; then `title` and
    # `document_type` (one of the own documents' types) are required.
    kind: str = "letter"
    title: str = Field(default="", max_length=400)
    document_type: str = ""
    # The document's own date ("Datum"); stored as its `letter_date`.
    document_date: date | None = None
    person_ids: list[UUID] = Field(default=[], max_length=10)
    label_ids: list[UUID] = Field(default=[], max_length=30)
    # "Geldig tot" and how many days ahead its reminder starts (7, 30, 60 or 90).
    expires_on: date | None = None
    remind_days: int = 30
    # "Bewaren tot": no permanent delete before this day.
    retain_until: date | None = None
    # "Alleen voor deze persoon": make it private at once (only narrows). Absent: on for an
    # identity document, medical, a payslip and a tax return (Besluit B3), off otherwise; an
    # explicit false is honoured.
    private: bool | None = None
    # "Niet naar AI": no AI service reads this letter, also not a local one; it is read as
    # with AI off. Any kind (an own document is never read by AI anyway). Absent: off.
    never_to_ai: bool | None = None


class FileMetadataIn(InputSchema):
    """The `metadata` field of `uploadDocumentFile`, as a JSON string: `UploadMetadataIn`
    without pages (the server makes them from the file). The archive fields mean the same."""

    client_id: UUID
    kind: str = "letter"
    title: str = Field(default="", max_length=400)
    document_type: str = ""
    document_date: date | None = None
    person_ids: list[UUID] = Field(default=[], max_length=10)
    label_ids: list[UUID] = Field(default=[], max_length=30)
    expires_on: date | None = None
    remind_days: int = 30
    retain_until: date | None = None
    private: bool | None = None
    never_to_ai: bool | None = None


class DocumentSummaryOut(Schema):
    id: UUID
    client_id: UUID
    status: str
    page_count: int
    created_at: datetime
    sender: str
    document_type: str
    letter_date: date | None
    # The persons the document is "op naam van"; join with `listPersons`.
    addressee_ids: list[UUID] = Field(default_factory=list)
    # Join with `listLabels`.
    label_ids: list[UUID] = Field(default_factory=list)
    # "new", "review", "unassigned", or empty when the document is sorted.
    inbox_state: str = ""
    # Proposals (labels, addressees) waiting for the user.
    open_suggestion_count: int = 0
    # The AI confirmed this letter itself (the autopilot); `reopenDocument` takes it back.
    confirmed_by_ai: bool = False
    # How it arrived: "scan" (the app), "upload" (a browser) or "watch_folder" (the scan
    # folder). An uploaded file keeps its original ("Origineel downloaden",
    # `downloadDocumentOriginal`) and the base name it had.
    source: str = "scan"
    has_original: bool = False
    original_name: str = ""
    # Of `label_ids` and `addressee_ids`: the ones Brievie put there itself (the autopilot).
    auto_label_ids: list[UUID] = Field(default_factory=list)
    auto_addressee_ids: list[UUID] = Field(default_factory=list)
    # Of `auto_label_ids`: the ones the autopilot put there because a rule proposed them
    # (not the AI's own choice): show them as done by a rule.
    auto_rule_label_ids: list[UUID] = Field(default_factory=list)
    # Before a person confirmed the letter: the pipeline's strongest proposal for an empty
    # `sender`, `document_type` and `letter_date`, as the detail's `proposals` show it. A
    # proposal, never a fact: show it as one. Empty (null) once confirmed or without one.
    proposed_sender: str = ""
    proposed_document_type: str = ""
    proposed_letter_date: date | None = None
    # The proposals above came from plain reading (AI off: Brievie read them from the text
    # itself, `ProposalOut.provider` "plain"), not from an AI service. Say so ("Gevonden in
    # de tekst"), never "AI". False when there is no proposal or any of them is the AI's.
    proposed_from_text: bool = False
    # Open duplicate pairs with this letter that the caller sees in full (`listDuplicates`):
    # show a chip "Dubbel?". 0 for a viewer.
    open_duplicate_count: int = 0
    # "workspace", or "restricted": private, only its readers see it (show a lock).
    visibility: str = "workspace"
    # Of a private letter: who reads it ("Privé voor Anne en Bob"), by name. Filled in the
    # list and on the letter; empty elsewhere and for a letter that is not private.
    reader_names: list[str] = Field(default_factory=list)
    # "Ongelezen": the caller has not read this letter yet (navigation spec S 5; their own
    # state, nobody else's). Filled in `listDocuments` and the letter; false elsewhere.
    unread: bool = False
    # The letter's status (letter status spec S 4): "new" (not checked yet), "open", "waiting"
    # (every open task waits for a reply) or "handled" (no open task). Derived from the
    # review and the tasks, never set by a person; empty on an older server. Not the
    # per-user `unread`.
    letter_status: str = ""
    # The marker "Te laat": an open task whose deadline passed and that is not waiting.
    overdue: bool = False
    # Open tasks of the letter.
    open_task_count: int = 0
    # When `letter_status` is "waiting": the day the first waiting task is due back.
    waiting_until: date | None = None
    # Archive (spec S 10): "letter" (post) or "document" (an own document; it has a
    # `title`, no letter status and is never in the Inbox). A missing value means letter.
    kind: str = "letter"
    # An own document's name, shown where a letter shows its sender.
    title: str = ""
    # "Geldig tot" of an own document, and how many days ahead its reminder starts.
    expires_on: date | None = None
    remind_days: int = 30
    # "Bewaren tot": a permanent delete is refused before this day (either kind).
    retain_until: date | None = None
    # The open reminder task of `expires_on`, when there is one.
    reminder_task_id: UUID | None = None


class TrashedDocumentOut(DocumentSummaryOut):
    """A letter in the trash: its summary row, when and by whom it was trashed, and when
    it is purged (clients never compute the retention themselves)."""

    trashed_at: datetime
    # Empty when Brievie did it.
    trashed_by_name: str = ""
    # `trashed_at` plus the retention (30 days); purged within the hour after.
    purge_after: datetime
    # `trashDocument` only: the sentence the move came with ("Bewaren tot ... Weet je het
    # zeker?") when the document is retained; the clients ask it before (from
    # `retain_until`). Empty otherwise.
    warning: str = ""
    # Whether the caller may take "Bewaren tot" away here (`updateDocumentDetails` with only
    # `clear_retain_until`): an admin, and the person the document belongs to.
    can_clear_retention: bool = False


class TrashListOut(Schema):
    """The caller's trash, the most recently trashed first (at most 500)."""

    items: list[TrashedDocumentOut] = Field(default_factory=list)
    # How many days a letter stays in the trash.
    retention_days: int = 30
    # How many letters the caller's trash holds, also beyond the 500 listed: what
    # `emptyTrash` without a newer `up_to` would purge.
    total: int = 0


class EmptyTrashIn(InputSchema):
    """Empty the trash up to the newest `trashed_at` the caller showed (all when absent):
    a letter trashed while the admin read the question is not emptied. With an offset
    only (422 otherwise): a moment without one would be read in the server's zone."""

    up_to: AwareDatetime | None = None


class EmptyTrashOut(Schema):
    # How many letters are now being purged.
    document_count: int
    # How many stayed in the trash because of their "Bewaren tot".
    retained: int = 0


class RetentionBackfillOut(Schema):
    """ "Ook toepassen op bestaande brieven" (spec S 9.1)."""

    # How many letters the caller sees whose "Bewaren tot" the default would lengthen. The run
    # itself covers every letter of the workspace, also those the caller may not read.
    count: int = 0


class PageOut(Schema):
    index: int
    ocr_text: str


class ProposalOut(Schema):
    field: str
    group: int
    value: str
    # The words in the document this value was read from; empty for generated text.
    quote: str
    # Between 0 and 1, as a decimal string.
    confidence: str
    needs_attention: bool
    # Who read the value: the AI service's host name, or the stable value "plain" for plain
    # reading without AI (Brievie read it from the text itself; `model` is then empty).
    provider: str
    model: str
    # With field "objection_deadline" (spec S 7): the rule the date is calculated by
    # ("awb_6_7"); the quote is the letter's sentence about objecting. Its group is the
    # AI's `object` action without a date, or 0 when there is none (propose one). Derived
    # when read, never stored; a person confirms it with `deadline_source` "calculated".
    deadline_rule: str = ""


class TaskOut(Schema):
    id: UUID
    type: str
    description: str
    deadline: date | None
    deadline_source: str
    deadline_quote: str
    status: str
    completed_at: datetime | None = None
    # Made by the AI when it confirmed the letter itself.
    created_by_ai: bool = False
    # What a payment costs, a decimal string ("1234.56"); empty when unknown.
    amount: str = ""
    # For a task without a date: the letter's words that name a term ("Datum nodig").
    term_quote: str = ""
    # The member it is given to ("Aan Anne gegeven"); empty and null when nobody.
    assigned_to_name: str = ""
    assigned_to_id: UUID | None = None
    # What the caller may do with who does it, as `TaskItemOut` (navigation spec S 7).
    can_take: bool = False
    can_hand_over: bool = False
    can_release: bool = False
    # As `TaskItemOut`: waiting for a reply (shared), the day arrived, the caller's own snooze.
    waiting_until: date | None = None
    wait_over: bool = False
    snoozed_until: date | None = None
    # The rule of a `calculated` deadline ("awb_6_7"); then `deadline_quote` is the
    # letter's sentence the rule rests on. Empty for other sources.
    deadline_rule: str = ""
    # Payment details a person confirmed on a `pay` task (spec S 8.2); empty when none.
    # `iban` grouped by four ("NL91 ABNA 0417 1643 00").
    payee_name: str = ""
    iban: str = ""
    payment_reference: str = ""
    # The confirmed IBAN against the confirmed payments of the caller's other letters of
    # the same sender: "seen", "first" or "differs" (a warning); empty without an IBAN.
    iban_check: str = ""
    # As `TaskItemOut`: the caller sees the letter only through someone's grant.
    through_grant: bool = False


class SuggestionOut(Schema):
    id: UUID
    # "add_label" (then `label_id` is set) or "add_addressee" (then `person_id`).
    action: str
    label_id: UUID | None
    person_id: UUID | None
    # "rule", "name_match" or "ai".
    origin: str
    # The rule that proposed it; empty otherwise.
    rule_name: str
    # The words in the document that led to it; may be empty.
    quote: str
    # Between 0 and 1, as a decimal string.
    confidence: str
    # Shown ticked in the review (a strong name match).
    preselected: bool


class NewPersonSuggestionOut(Schema):
    """The AI's proposal that the letter is for somebody nobody knows yet (Mensen, B3)."""

    id: UUID
    # The name as the letter writes it.
    name: str
    # The words in the letter that led to it; may be empty.
    quote: str = ""
    # Between 0 and 1, as a decimal string.
    confidence: str = "0"


class DocumentOut(DocumentSummaryOut):
    # Why processing failed; empty otherwise.
    failure_code: str
    summary: str
    summary_by_ai: bool
    pages: list[PageOut]
    proposals: list[ProposalOut]
    tasks: list[TaskOut]
    # Open proposals only, preselected first, then by confidence.
    suggestions: list[SuggestionOut] = Field(default_factory=list)
    # Open proposals of a new person (a name nobody has), most certain first. Accepting one
    # makes the person (acceptNewPersonSuggestion); nothing makes it on its own.
    new_person_suggestions: list[NewPersonSuggestionOut] = Field(default_factory=list)
    # False after a change that handed the letter to someone else: the caller no longer
    # sees it, and this answer holds its id and status only (S 4.13).
    can_read: bool = True
    # The members the letter is shared with ("Delen met"), any letter.
    shared_user_ids: list[UUID] = Field(default_factory=list)
    # Whether the caller may make this private letter visible to everyone again.
    can_make_public: bool = False
    # Where `retain_until` comes from (spec S 9): empty until the retention defaults exist.
    retain_until_source: str = ""
    # What the letter's text says about paying (spec S 8.1): "direct_debit" (the amount is
    # collected: show no payment block), "several_ibans" (more than one account: look
    # which one), or empty.
    payment_notice: str = ""
    # "Niet naar AI": no AI service reads this letter (`updateDocumentDetails` changes it).
    never_to_ai: bool = False
    # Whether the caller may switch `never_to_ai` off now, by the same checks as
    # `updateDocumentDetails`: who may change the letter (not read-only, not only through
    # emergency access or someone's grant) and switched it on, or an admin; from a web
    # session (always false for a device token). False while it is off.
    can_switch_off_never_to_ai: bool = False
    # Why the letter was read without the AI: `paused` when the workspace's AI was paused then
    # (`pauseAi`), or the workspace's choice that kept it (`person`, `sender`,
    # `subject_health`, `subject_debt`, `subject_justice`, `scan_folder`), else "".
    # Such a letter is not sent later by itself.
    ai_kept_reason: str = ""


class TaskIn(InputSchema):
    # One of the task types: pay, respond, object, apply, inspection, cancel, renew,
    # file_tax, other.
    type: str
    description: str = Field(min_length=1, max_length=500)
    deadline: date | None = None
    # "in_document" (then `deadline` and `deadline_quote` are required), "manual", or
    # "calculated" (then `deadline_rule` names the rule and the server recomputes the date:
    # 422 `deadline_rule_mismatch` when it differs).
    deadline_source: str
    deadline_quote: str = ""
    # What a payment costs, as "1234.56" or "1234,56"; empty when unknown (older clients
    # send nothing: no amount is stored).
    amount: str = Field(default="", max_length=20)
    # The rule of a calculated deadline: "awb_6_7" (objection, six weeks after the letter's
    # date) for an `object` task on a decision or assessment. Empty otherwise.
    deadline_rule: str = Field(default="", max_length=20)
    # Payment details of a `pay` task as the person confirmed them (spec S 8.2); empty when
    # none. 422 `iban_invalid`, `payment_reference_invalid`, `payment_not_on_pay_task`.
    payee_name: str = Field(default="", max_length=70)
    iban: str = Field(default="", max_length=50)
    payment_reference: str = Field(default="", max_length=35)


class ConfirmIn(InputSchema):
    """What the user confirmed in the review. Nothing becomes a task without it."""

    sender: str = Field(max_length=200)
    # A document type code, or empty.
    document_type: str
    letter_date: date | None = None
    summary: str = Field(max_length=5000)
    # Whether `summary` is the AI's text (shown with a label) or the user's own.
    summary_by_ai: bool
    tasks: list[TaskIn] = Field(max_length=20)
    # When true, the document's labels and addressees become exactly `label_ids` and
    # `addressee_ids`, and the open suggestions not taken are dismissed. When false
    # (clients that do not know these fields), they are left alone.
    sets_organisation: bool = False
    label_ids: list[UUID] = Field(default=[], max_length=30)
    addressee_ids: list[UUID] = Field(default=[], max_length=10)
    # "" leaves the letter as it is (a Zorg label among the labels still makes it
    # private), "restricted" makes it private, "workspace" visible to everyone again.
    visibility: str = ""


class DocumentDetailsIn(InputSchema):
    """`updateDocumentDetails` (archive spec S 10): only what is sent changes. An empty
    text, a missing date, `remind_days` 0, the false flags and a missing `never_to_ai` mean
    "unchanged"; a date is cleared with its `clear_` flag. An own document takes every
    field; a letter only `retain_until`, `clear_retain_until` and `never_to_ai`."""

    title: str = Field(default="", max_length=400)
    document_type: str = ""
    # The document's own date ("Datum"), stored as `letter_date`.
    document_date: date | None = None
    expires_on: date | None = None
    clear_expires_on: bool = False
    # 7, 30, 60 or 90; 0 leaves it.
    remind_days: int = 0
    retain_until: date | None = None
    clear_retain_until: bool = False
    # "Niet naar AI" on or off. On, no AI service reads the letter again (a retry included);
    # what an earlier reading proposed stays.
    never_to_ai: bool | None = None


class AddresseesIn(InputSchema):
    # The document's addressees become exactly these persons.
    person_ids: list[UUID] = Field(max_length=10)


class LabelsIn(InputSchema):
    # The document's labels become exactly these labels.
    label_ids: list[UUID] = Field(max_length=30)


class LingeringLetterOut(DocumentSummaryOut):
    # Calendar days it has lain: since it arrived (Inbox) or was confirmed (not opened).
    days: int = 0


class LingeringOut(Schema):
    # "In de Inbox te lang": to check or without a name for `inbox_days` days or more.
    too_long_in_inbox: list[LingeringLetterOut]
    # "Nog niet geopend": confirmed `unopened_days` days or more ago, and none of its
    # addressees opened it.
    not_opened: list[LingeringLetterOut]
    inbox_days: int
    unopened_days: int


class MenuCountsOut(Schema):
    # Letters waiting in the Inbox (to check, or without a name), as `getInboxCounts`'s
    # review + unassigned.
    inbox: int = 0
    # Unread letters in "Mijn post" (the caller's own persons).
    my_post_unread: int = 0
    # Open tasks in "Mijn taken", and of those overdue (as `countMyTasks`).
    my_tasks: int = 0
    my_tasks_overdue: int = 0
    # "Blijft liggen": 0 unless `shows_lingering`.
    lingering: int = 0
    # The caller sorts post or is an admin of an organisation with "Blijft liggen" on.
    shows_lingering: bool = False
    # False when the caller's account is linked to no person: "Mijn post" is empty.
    has_person: bool = True


class MarkReadIn(InputSchema):
    # The letters to mark read ("Alles gelezen"): at most 200; ids the caller does not see
    # are skipped.
    document_ids: list[UUID] = Field(max_length=200)


class MarkReadOut(Schema):
    # How many letters were newly marked read.
    marked: int


class HandleDocumentIn(InputSchema):
    """\"Brief afhandelen\": the ids of the open tasks the person was shown (all of them,
    waiting ones included) and whether they confirmed that a payment among them was made
    or arranged. The server completes nothing when the ids differ from the letter's open
    tasks (409 `tasks_changed`) or a payment is not confirmed (409 `payment_not_confirmed`)."""

    task_ids: list[UUID] = Field(default_factory=list, max_length=200)
    payments_confirmed: bool = False


class LetterStatusCountsOut(Schema):
    """How many letters the caller sees in each status (and how many of them are late), of
    all post or of one person's. Only letters the caller may read are counted."""

    new: int = 0
    open: int = 0
    waiting: int = 0
    handled: int = 0
    overdue: int = 0


class ArchiveListIn(InputSchema):
    """`listArchive`: the archive's filters, every one optional; together they all apply. In
    a body, so a sender's name is never in a URL (security review of PR #54, point 1)."""

    kind: str = ""
    document_type: str = ""
    year: int = Field(default=0, ge=0, le=2200)
    # Exactly this sender, a value of `getArchiveFacets`.
    sender: str = Field(default="", max_length=200)
    person_id: UUID | None = None
    label_id: UUID | None = None
    letter_status: str = ""
    overdue: bool = False
    automatic: bool = False
    expiring: bool = False
    # "Bewaartermijn voorbij": only documents whose "Bewaren tot" is before today.
    retention_over: bool = False


class FacetOut(Schema):
    """One value a filter can choose and how many reviewed documents the caller sees with
    it."""

    value: str
    count: int


class ArchiveFacetsOut(Schema):
    """The choices of the archive's filters (`getArchiveFacets`), counted over the reviewed
    documents the caller sees: kinds (`letter`, `document`), types, years (the document's
    own date, else its upload's; newest first) and the 50 most frequent senders. A value
    with no document is left out."""

    kinds: list[FacetOut] = Field(default_factory=list)
    types: list[FacetOut] = Field(default_factory=list)
    years: list[FacetOut] = Field(default_factory=list)
    senders: list[FacetOut] = Field(default_factory=list)


class InboxCountsOut(Schema):
    new: int
    review: int
    unassigned: int
    # Documents the autopilot confirmed or put a label or addressee on.
    automatic: int = 0
    # Open duplicate pairs the caller sees in full (`listDuplicates`); 0 for a viewer.
    duplicate: int = 0


class DocumentEventOut(Schema):
    id: UUID
    created_at: datetime
    # "label_added", "label_removed", "addressee_added", "addressee_removed", "reopened", ...
    kind: str
    # "user", "rule", "suggestion", "undo", or "ai", "name_match" and "rule_autopilot"
    # (the autopilot; "rule_autopilot" applied a rule's label, `rule_name` names it).
    origin: str
    # The user who made the change; null for a rule, the system, or a deleted user.
    actor_id: UUID | None = None
    # Names are copies, so they stay readable after a delete; empty when not applicable.
    actor_name: str
    rule_name: str
    label_name: str
    person_name: str
    can_undo: bool
    undone: bool
    # The other letter of a duplicate pair (`merged`, `duplicate_dismissed`, `task_moved`,
    # and `trashed` with origin `merge`); null otherwise or once that letter is purged.
    related_document_id: UUID | None = None
    # A short text with the line: the reason of an emergency opening, or the name of whom
    # a grant gave sight (`access_granted`). Empty otherwise.
    note: str = ""
    # The day a line names: until when a task waits for a reply (`task_waiting`).
    on_date: date | None = None
    # "Namens" (spec 2026-12-09 S 4.4): the person whose access the actor used ("Anne namens
    # Mama: ..."); empty when the actor acted by their own right. Never an actor.
    on_behalf_of_name: str = ""

    @staticmethod
    def resolve_actor_name(obj: DocumentEvent) -> str:
        return obj.actor.name if obj.actor is not None else ""

    @staticmethod
    def resolve_can_undo(obj: DocumentEvent) -> bool:
        # A change a rule or the autopilot made, not undone yet, whose label or person is
        # still there and had nothing happen to it since (annotations of `list_document_events`).
        # The autopilot's change only while its link is still automatic (no person confirmed it).
        return (
            obj.origin in UNDOABLE_ORIGINS
            and obj.kind in (DocumentEvent.Kind.LABEL_ADDED, DocumentEvent.Kind.ADDRESSEE_ADDED)
            and not getattr(obj, "undone", False)
            and bool(getattr(obj, "still_linked", False))
            and not getattr(obj, "superseded", True)
            and (
                obj.origin not in AUTOMATIC_ORIGINS or bool(getattr(obj, "still_automatic", False))
            )
        )


class DuplicateDifferenceOut(Schema):
    # "sender", "letter_date", "document_type", "amount", "invoice_number",
    # "payment_reference" or "page_count".
    field: str
    # The value on `first` and on `second`: dates ISO, amounts as decimal text.
    first: str
    second: str
    # One side was read with little confidence: maybe a misread, maybe a real difference.
    uncertain: bool = False


class TaskTwinOut(Schema):
    """A done task on one letter with an equal open task on the other: a merge that keeps
    `open_document_id` can complete it (`complete_twin_tasks`)."""

    done_document_id: UUID
    open_document_id: UUID
    type: str
    description: str


class DuplicateOut(Schema):
    """Two letters that are probably one letter scanned twice. `first` and `second` are in
    id order; the caller sees both."""

    id: UUID
    # "open" (the lists only answer open pairs).
    state: str
    created_at: datetime
    first: DocumentSummaryOut
    second: DocumentSummaryOut
    # The letter to keep by default: the confirmed one, else the one further in review,
    # else the older.
    suggested_keep_id: UUID
    # How alike the two texts are, 0 to 100.
    text_similarity: int
    # The facts both letters share (field names as in `differences`).
    same: list[str] = Field(default_factory=list)
    # The facts that differ, uncertain ones first.
    differences: list[DuplicateDifferenceOut] = Field(default_factory=list)
    task_twins: list[TaskTwinOut] = Field(default_factory=list)
    # False when the two letters are not seen by the same people: a merge answers 409
    # `duplicate_visibility_differs`; offer "Het zijn twee brieven".
    can_merge: bool = True
    # "visibility_differs" when `can_merge` is false; empty otherwise.
    blocked_reason: str = ""


class MergeDuplicateIn(InputSchema):
    # One of the pair's two letters: it stays, the other goes to the trash.
    keep_document_id: UUID
    # Complete an open task on the kept letter whose equal is done on the other one
    # (`task_twins`).
    complete_twin_tasks: bool = True


class MyExportOut(Schema):
    """The member's own export of their post."""

    # Whether the workspace lets members export (an admin can switch it off).
    allowed: bool
    # `none`, `pending` (being built), `ready` (until `expires_at`) or `failed`.
    status: str
    id: UUID | None = None
    created_at: datetime | None = None
    expires_at: datetime | None = None
    document_count: int = 0
    # Bytes of the sealed file.
    size: int = 0
    # `mine` (the member's own post) or `all` (an admin's "Alles exporteren").
    scope: str = "mine"
    # Why a `failed` export failed, when known: `too_large` (over the server's limit) or
    # `not_enough_space` (the disk has no room) or `original_damaged` (an original file does not
    # read back as it was stored); empty otherwise.
    failure_code: str = ""


class DocumentSearchIn(InputSchema):
    """A search in the letters of the workspace. POST, so the term is never in a URL."""

    # Words to find; a BSN in it is removed (`bsn_removed`), and so is the literal [BSN].
    q: str = Field(max_length=200)
    # A document type code; empty for all.
    document_type: str = ""
    label_id: UUID | None = None
    person_id: UUID | None = None
    # "new", "review" or "unassigned"; empty for all.
    inbox_state: str = ""
    # On the letter date; a letter without one falls under its upload date.
    date_from: date | None = None
    date_to: date | None = None
    # Archive (spec S 5): "letter" or "document"; empty for both.
    kind: str = ""
    # The document's own date's year, else its upload's; 0 for all.
    year: int = Field(default=0, ge=0, le=2200)
    # Reviewed documents only (the archive).
    archived: bool = False
    limit: int = Field(default=30, ge=1, le=100)
    offset: int = Field(default=0, ge=0, le=1000)


class SnippetPartOut(Schema):
    """A piece of the fragment; `hit` pieces are what matched. Plain text, never HTML."""

    text: str
    hit: bool


class DocumentSearchHitOut(DocumentSummaryOut):
    # A short fragment (at most 240 characters) with the hit marked.
    snippet: list[SnippetPartOut] = Field(default_factory=list)


class DocumentSearchOut(Schema):
    items: list[DocumentSearchHitOut]
    # The `offset` of the next page; null when there is none.
    next_offset: int | None = None
    # No exact hit: these letters only look like the term (a typo, another spelling).
    fuzzy: bool = False
    # A BSN was taken out of the term before searching.
    bsn_removed: bool = False


class DocumentVisibilityIn(InputSchema):
    # "restricted" (private) or "workspace".
    visibility: str
    # The members the letter is shared with, afterwards exactly these (any letter).
    shared_user_ids: list[UUID] = Field(default=[], max_length=50)


class DocumentVisibilityOut(Schema):
    visibility: str
    reader_names: list[str] = Field(default_factory=list)
    shared_user_ids: list[UUID] = Field(default_factory=list)
    # False when the caller no longer reads the letter (they removed their own share).
    can_read: bool = True


class DocumentViewerOut(Schema):
    user_id: UUID
    name: str
    # Why this member sees the letter, in words: "op naam van Jan", "afdeling Finance",
    # "verdeelt post", "heeft de brief gescand", "is gedeeld", "ziet alle post",
    # "beheerder, leest alle post", "noodtoegang tot 14:30".
    reasons: list[str]


class DocumentAccessOut(Schema):
    """Who can see this letter, by name ("Wie kan deze brief zien?")."""

    viewers: list[DocumentViewerOut]
