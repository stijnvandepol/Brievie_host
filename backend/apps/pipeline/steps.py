"""The pipeline: a row of small steps from stored text to proposals for review.

Each step has its own input and output and may run again without harm: a job is
retried after a failure, and a document that is no longer `processing` is left alone.
"""

import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import NamedTuple
from uuid import UUID

from django.db import transaction
from django.db.models import Max, QuerySet
from django.utils import timezone

from apps.common.errors import ApiError
from apps.common.privacy import mask_bsns
from apps.common.text import normalise
from apps.documents import duplicates, new_persons, review, suggestions, visibility
from apps.documents.models import LIVE, Document, DocumentSuggestion, Extraction
from apps.documents.schemas import ConfirmIn
from apps.labels.models import Label
from apps.people.matching import PRESELECT_FROM, PersonNames, match_addressees
from apps.people.models import Person
from apps.pipeline import plain_reading, send_log
from apps.pipeline.autopilot import apply_open_proposals, decide_confirmation
from apps.pipeline.choices import AI_TASKS, CONFIRM_TASKS, ExtractionRequest, aliased
from apps.pipeline.errors import PermanentError, PipelineError, PostponedError
from apps.pipeline.exclusions import Kept, NameReader, exclusion, stored_choices
from apps.pipeline.models import AIRequestLog, AISettings
from apps.pipeline.outgoing import Letter, Outgoing, known_entities, parse_answer, prepare
from apps.pipeline.own_network import AddressRefusedError
from apps.pipeline.persons import active_persons, every_person
from apps.pipeline.providers import LLMProvider
from apps.pipeline.schema import ExtractionPayload
from apps.pipeline.settings_service import (
    PAUSED,
    SendState,
    Service,
    ai_mode,
    autopilot_in_force,
    is_paused,
    provider_for,
    send_state,
    stored_service,
)
from apps.pipeline.validation import (
    ValidatedChoice,
    ValidatedNewName,
    ValidatedValue,
    validate,
    validate_choices,
    validate_new_names,
)
from apps.rules import triggers
from apps.tasks import nl_terms
from apps.tasks.models import Task
from apps.workspaces.context import SYSTEM, current_workspace_id, workspace_context
from apps.workspaces.models import Membership, Workspace

logger = logging.getLogger(__name__)

Outcome = AIRequestLog.Outcome

ProviderFactory = Callable[[UUID], LLMProvider | None]

# At most this many confirmed senders are read for plain reading, the most recent first,
# from letters confirmed in the last this many years.
KNOWN_SENDERS_MAX = 2000
KNOWN_SENDERS_YEARS = 2

# How often one request is made: when what it was made from changed meanwhile it is made once
# more, and a second change postpones the letter.
MAX_BUILDS = 2


def run_pipeline(
    workspace_id: UUID,
    document_id: UUID,
    *,
    provider_factory: ProviderFactory = provider_for,
    today: Callable[[], date] = timezone.localdate,
) -> None:
    """Process one document. Safe to run twice: only a `processing` document is touched.

    Every database step has its own short workspace context; no transaction stays
    open while the AI call runs. A letter kept from the AI (`apps.pipeline.exclusions`)
    is read as with AI off; every reading with AI on leaves one send log row. While the AI is
    paused a letter is read as with AI off too, without a row (`Document.ai_kept_reason`).

    Raises `PostponedError` when the settings keep changing while the request is made: the job
    starts again with what is stored then.
    """
    started = time.monotonic()
    day = today()
    names = NameReader()
    _read_names_ahead(workspace_id, document_id, names)
    with workspace_context(workspace_id, actor=SYSTEM):
        document = _lock_processing(document_id)
        if document is None:
            logger.info("Skipped document %s in workspace %s", document_id, workspace_id)
            return
        if document.kind == Document.Kind.DOCUMENT:
            finish_own_document(document)
            logger.info(
                "Processed own document %s in %.1f s", document_id, time.monotonic() - started
            )
            return
        text = load_text(document)
        persons = active_persons()
        # What the AI service would be asked, or why the letter is kept from it; None when AI
        # is off.
        reading = _read_for_ai(document, provider_factory, names, today=day)
        own_names = [name for person in persons for name in person.names]
        own_names.append(_workspace_name(workspace_id))
        scanner_id = document.scanned_by_id

    # The senders the scanner knows: for plain reading (its proposals show them).
    known: list[str] = []
    if scanner_id is not None:
        # As the member who scanned the letter: only senders of letters they may see,
        # so an upload cannot ask whether a letter hidden from its uploader exists.
        with workspace_context(workspace_id, actor=scanner_id):
            known = known_senders(workspace_id, scanner_id, today=day)

    asked: _Answer | Kept | None = None
    if reading is not None:
        asked = _ask(
            workspace_id,
            document_id,
            reading,
            lambda: _read_again(workspace_id, document_id, provider_factory, names, today=day),
        )
    answer = asked if isinstance(asked, _Answer) else None
    kept = asked if isinstance(asked, Kept) else None
    # Who read the letter: the AI service, or nobody (plain reading), as with AI off.
    reader = answer.provider if answer is not None else None

    values: list[ValidatedValue] = []
    choices: list[ValidatedChoice] = []
    new_names: list[ValidatedNewName] = []
    dropped = 0
    if answer is not None:
        # The answer's tags are restored: every check reads the letter's own words. The
        # picks are judged against the lists as they were sent.
        text = answer.text
        values = validate(answer.payload, text, today=day)
        choices, dropped = validate_choices(answer.payload, text, answer.request)
        new_names = validate_new_names(answer.payload, text)
    else:
        values = read_plainly(text, known, own_names, today=day)

    with workspace_context(workspace_id, actor=SYSTEM):
        document = _lock_processing(document_id)
        if document is None:
            # Confirmed, failed or deleted while the AI was reading: leave it.
            logger.info("Document %s changed during processing; result dropped", document_id)
            return
        if reader is not None:
            store_proposals(document, values, reader.name, reader.model)
        else:
            store_proposals(document, values, plain_reading.PROVIDER, "")
        # Saved at once: what follows may reload the letter, or end in a confirm.
        document.ai_kept_reason = _kept_reason(
            document, answered=reader is not None, kept=kept, names=names
        )
        document.save(update_fields=["ai_kept_reason", "updated_at"])
        # Before the autopilot: an open duplicate pair (or a check that failed) stops the
        # AI's confirm, so a letter scanned twice never gets its tasks twice.
        detected = _detect_guarded(document)
        # One addressee scope around proposing, applying and confirming: the letter's
        # addressee list and readers are synced once, after all of it.
        with visibility.addressee_scope(document):
            organised = _organise_guarded(document, text, persons, choices, new_names)
            # When proposing failed, nothing automatic happens: whatever is open is not
            # this run's proposals, and nothing says the persons are right. A person looks.
            in_force = (
                autopilot_in_force(workspace_id) if reader is not None and organised else None
            )
            applied_ok = True
            if in_force is not None and in_force.organise:
                applied_ok = _autopilot_guarded(document)
            confirmed = False
            # When applying failed, nothing says the persons are right either. Nor is an
            # answer whole that lost a value on the way back (a code that was never sent):
            # a dropped action could be the one without a date that stops the confirm. Nor is
            # one to a request without a task that confirming needs, also when that task is on
            # again by now.
            confirmable = (
                _confirmable_payload(document_id, answer)
                if in_force is not None and in_force.confirm and applied_ok
                else None
            )
            if in_force is not None and confirmable is not None:
                confirmed = _confirm_guarded(
                    document,
                    confirmable,
                    values,
                    text,
                    day,
                    organised=in_force.organise,
                    blocked_by_duplicate=not detected or duplicates.has_open_pair(document.id),
                )
        if not confirmed:
            document.status = Document.Status.NEEDS_REVIEW
            document.save(update_fields=["status", "updated_at"])
        suggestion_count = _open_suggestion_count(document)
    logger.info(
        "Processed document %s: %d proposals, %d suggestions, %d AI picks dropped, "
        "confirmed by AI: %s, in %.1f s",
        document_id,
        len(values),
        suggestion_count,
        dropped,
        confirmed,
        time.monotonic() - started,
    )


def finish_own_document(document: Document, *, failure_code: str = "") -> None:
    """The document branch (archive spec S 6.2): an own document ends `done`, confirmed by
    its uploader, who named it, chose its type and its person in the form; that is the
    confirmation (AR3). No AI call, no proposals, no rules, no autopilot, no task. Its
    duplicates are looked for among own documents only (AR5). A failure ends `done` too,
    with `failure_code` set: it is findable by title and person, and never enters the
    Inbox. The caller holds the row lock on the `processing` document, as the system."""
    _detect_guarded(document)
    document.status = Document.Status.DONE
    document.failure_code = failure_code
    document.confirmed_by_id = document.scanned_by_id
    document.confirmed_at = timezone.now()
    document.confirmed_by_ai = False
    document.save(
        update_fields=[
            "status",
            "failure_code",
            "confirmed_by",
            "confirmed_at",
            "confirmed_by_ai",
            "updated_at",
        ]
    )


def organise_processed(
    document: Document,
    text: str,
    persons: Sequence[PersonNames],
    ai_choices: Sequence[ValidatedChoice],
    new_names: Sequence[ValidatedNewName] = (),
) -> None:
    """Propose labels and addressees for a processed document (design 17).

    Runs in the transaction that holds the document's row lock. A run replaces the
    open proposals of an earlier run; accepted and dismissed rows stay. Name matching,
    then the AI's picks, then the rules (trigger `processed`). Rules come last so they
    see the other proposals: a rule's proposal of the same change strengthens that row
    to origin `rule`. Every id is looked up again: a person or label deleted or
    archived since the lists were read is skipped.
    """
    suggestions.clear_open(
        document,
        {
            DocumentSuggestion.Origin.NAME_MATCH,
            DocumentSuggestion.Origin.AI,
            DocumentSuggestion.Origin.RULE,
        },
    )
    matches = match_addressees(text, persons)
    ai_persons = [c.target_id for c in ai_choices if c.kind == "addressee"]
    found_persons = {
        person.id: person
        for person in Person.objects.filter(
            id__in=[m.person_id for m in matches] + ai_persons, archived_at__isnull=True
        )
    }
    found_labels = Label.objects.in_bulk([c.target_id for c in ai_choices if c.kind == "label"])
    for match in matches:
        person = found_persons.get(match.person_id)
        if person is None:
            continue
        suggestions.propose(
            document,
            action=DocumentSuggestion.Action.ADD_ADDRESSEE,
            person=person,
            origin=DocumentSuggestion.Origin.NAME_MATCH,
            quote=match.quote,
            confidence=match.confidence,
            preselected=match.confidence >= PRESELECT_FROM,
        )
    for choice in ai_choices:
        if choice.kind == "addressee":
            person = found_persons.get(choice.target_id)
            if person is None:
                continue
            suggestions.propose(
                document,
                action=DocumentSuggestion.Action.ADD_ADDRESSEE,
                person=person,
                origin=DocumentSuggestion.Origin.AI,
                quote=choice.quote,
                confidence=choice.confidence,
            )
        else:
            label = found_labels.get(choice.target_id)
            if label is None:
                continue
            suggestions.propose(
                document,
                action=DocumentSuggestion.Action.ADD_LABEL,
                label=label,
                origin=DocumentSuggestion.Origin.AI,
                confidence=choice.confidence,
            )
    # A name nobody has: a proposal of a new person, never a person (spec M7).
    new_persons.propose(document, new_names)
    triggers.on_processed(document)


def _as_choices(persons: Sequence[PersonNames]) -> list[tuple[UUID, str, Sequence[str]]]:
    return [(person.person_id, person.names[0], person.names[1:]) for person in persons]


def _summary_language(workspace_id: UUID) -> str:
    return str(Workspace.objects.values_list("summary_language", flat=True).get(id=workspace_id))


def _workspace_name(workspace_id: UUID) -> str:
    return str(Workspace.objects.values_list("name", flat=True).get(id=workspace_id))


def ai_labels() -> list[tuple[UUID, str]]:
    """The labels the AI may choose from: never one marked "nooit naar AI" (its name is
    not sent either, as the external notice promises)."""
    return list(Label.objects.filter(never_to_ai=False).values_list("id", "name"))


def _has_open_addressee_proposal(document: Document) -> bool:
    return DocumentSuggestion.objects.filter(
        document=document,
        state=DocumentSuggestion.State.OPEN,
        action=DocumentSuggestion.Action.ADD_ADDRESSEE,
    ).exists()


def _open_suggestion_count(document: Document) -> int:
    return DocumentSuggestion.objects.filter(
        document=document, state=DocumentSuggestion.State.OPEN
    ).count()


def load_text(document: Document) -> str:
    """The document's text for the AI, masked once more: no BSN may leave the server."""
    return mask_bsns(document.ocr_text)


@dataclass(frozen=True)
class _Answer:
    """The service's answer, its tags restored, and the request as it was sent: its person
    and label lists are what a pick is checked against. `left_out` > 0 means the answer is
    not whole: the autopilot never confirms it. `provider`: who answered; `text`: the letter
    it was asked about, before masking."""

    payload: ExtractionPayload
    request: ExtractionRequest = field(repr=False)
    provider: LLMProvider
    text: str = field(repr=False)
    # How many strings held a code that was not sent (each became "" or its list item went).
    left_out: int = 0


def _confirmable_payload(document_id: UUID, answer: _Answer | None) -> ExtractionPayload | None:
    """The AI's answer when it may be confirmed automatically, else None: the request asked for
    all of `CONFIRM_TASKS`, and the answer came back whole (none of its values held a code that
    was never sent, and it says who the letter is for: whom of the list, when the request held
    one, and whether somebody nobody knows. An empty list says "nobody"; without the field
    nobody can tell)."""
    if answer is None:
        return None
    not_asked = [task for task in AI_TASKS if task in CONFIRM_TASKS - answer.request.tasks]
    if not_asked:
        logger.info(
            "Document %s not confirmed by AI: it was not asked for %s",
            document_id,
            ", ".join(not_asked),
        )
        return None
    if answer.left_out:
        logger.info(
            "Document %s not confirmed by AI: %d values of its answer were left out",
            document_id,
            answer.left_out,
        )
        return None
    if "new_persons" not in answer.payload.model_fields_set:
        logger.info(
            "Document %s not confirmed by AI: its answer does not say who else it is for",
            document_id,
        )
        return None
    # Only a request with a list asks for this field (`schema.json_schema`).
    if answer.request.persons and "addressees" not in answer.payload.model_fields_set:
        logger.info(
            "Document %s not confirmed by AI: its answer does not say who it is for", document_id
        )
        return None
    return answer.payload


def _kept_reason(
    document: Document, *, answered: bool, kept: Kept | None, names: NameReader
) -> str:
    """The letter's `ai_kept_reason`: the choice that kept it (`kept.reason`), or `paused` when
    no answer of the AI came and the workspace is paused now, else "". A letter that would not
    have gone without the pause either (`exclusion` says so now) has no reason, as without a
    pause: which choice held is written only when it kept the letter, never worked out here.

    A choice gives no reason either when the letter's text left in an earlier attempt or before
    a manual retry: the letter must not say it stayed home. The send log knows that for
    `send_log.RETENTION_DAYS`; a letter tried again after its rows were purged does get the
    reason, as nothing remembers that it left."""
    if answered:
        return ""
    if kept is not None:
        return "" if kept.reason and _left_before(document) else kept.reason
    workspace_id = document.workspace_id
    if not is_paused(workspace_id):
        return ""
    outside = ai_mode(workspace_id) != AISettings.Mode.LOCAL
    return PAUSED if exclusion(document, outside=outside, names=names) is None else ""


def _left_before(document: Document) -> bool:
    """Whether the send log has a request about the letter that left, or may have."""
    return AIRequestLog.objects.filter(
        workspace_id=document.workspace_id,
        document_id=document.id,
        outcome__in=(Outcome.SENT, Outcome.FAILED),
    ).exists()


class SendersToMask(NamedTuple):
    """The senders `strict` masks: `shared` of letters every member may know of, and
    `private_only` known only from private letters (masked, never counted)."""

    shared: list[str]
    private_only: list[str]


@dataclass(frozen=True)
class _Reading:
    """Everything a request to the AI service is made from, read at one moment with the letter
    locked. `kept`: why the letter may not go; then the rest says only which service it would
    have been."""

    provider: LLMProvider
    # The service as stored just before `provider` was made from it.
    service: Service | None
    sending: SendState
    kept: Kept | None
    request: ExtractionRequest = field(repr=False)
    # Whom the masker must know (archived persons too).
    persons: frozenset[PersonNames] = field(repr=False)
    senders: SendersToMask = field(repr=False)

    def letter(self) -> Letter:
        text = self.request.text
        persons = sorted(self.persons, key=lambda person: str(person.person_id))
        return Letter(
            self.request,
            known_entities(
                text, persons, self.senders.shared, uncounted_senders=self.senders.private_only
            ),
        )

    def still_holds(self, now: "_Reading") -> bool:
        """Whether a request made from this reading, and its provider, are what `now` would
        give: the same service and key, privacy, tasks and notice, the same letter text,
        language, persons and labels, and under `strict` no sender that was not known yet (one
        that is gone is masked for nothing)."""
        return (
            now.sending == self.sending
            and now.sending.service == self.service
            and now.request == self.request
            and now.persons == self.persons
            and not (self.sending.policy.strict and self._misses_a_sender(now))
        )

    def _misses_a_sender(self, now: "_Reading") -> bool:
        return not (
            set(now.senders.shared) <= set(self.senders.shared)
            and set(now.senders.private_only) <= set(self.senders.private_only)
        )


def _read_names_ahead(workspace_id: UUID, document_id: UUID, names: NameReader) -> None:
    """Let `names` read whom the letter names before its row is locked: that masks the letter,
    too slow for a lock. Only when a person stands among the workspace's choices; with AI off,
    and for an own document, nobody asks. `exclusion` asks again under the lock, which
    costs something only when the text or the persons changed in between."""
    with workspace_context(workspace_id, actor=SYSTEM):
        if ai_mode(workspace_id) == AISettings.Mode.OFF:
            return
        text = (
            Document.objects.filter(
                LIVE,
                id=document_id,
                kind=Document.Kind.LETTER,
                status=Document.Status.PROCESSING,
            )
            .values_list("ocr_text", flat=True)
            .first()
        )
        if text is None or not stored_choices(workspace_id).person_ids:
            return
        persons = every_person()
    names.named(text, persons)


def _read_for_ai(
    document: Document, provider_factory: ProviderFactory, names: NameReader, *, today: date
) -> _Reading | None:
    """What the AI service would be asked about `document` now, or None when AI is off or
    paused, or has no consent in force. The caller holds the letter's row lock, as the system."""
    workspace_id = document.workspace_id
    service = stored_service(workspace_id)
    provider = provider_factory(workspace_id)
    sending = send_state(workspace_id, provider) if provider is not None else None
    if provider is None or sending is None:
        return None
    return _Reading(
        provider=provider,
        service=service,
        sending=sending,
        kept=exclusion(document, outside=sending.outside, names=names),
        request=ExtractionRequest(
            load_text(document),
            *aliased(_as_choices(active_persons()), ai_labels()),
            summary_language=_summary_language(workspace_id),
        ),
        persons=frozenset(every_person()),
        # Every settled sender of the workspace, also for a letter from the scan folder (no
        # scanner) or a scanner who cannot see them.
        senders=senders_to_mask(today=today),
    )


def _read_again(
    workspace_id: UUID,
    document_id: UUID,
    provider_factory: ProviderFactory,
    names: NameReader,
    *,
    today: date,
) -> _Reading | None:
    """The check right before each request, in a short transaction with the letter locked: who
    sees a letter, its flag and labels, the rules, the choices, the persons and the AI settings
    can all change while the request is made or an earlier one runs. None: send nothing and log
    nothing (the letter is no longer processing, or AI is off or paused now)."""
    _read_names_ahead(workspace_id, document_id, names)
    with workspace_context(workspace_id, actor=SYSTEM):
        current = _lock_processing(document_id)
        if current is None:
            return None
        return _read_for_ai(current, provider_factory, names, today=today)


def _record_kept(
    workspace_id: UUID,
    document_id: UUID,
    reading: _Reading,
    kept: AIRequestLog.Outcome,
    counts: Mapping[str, int] | None = None,
) -> None:
    send_log.record(
        workspace_id,
        document_id,
        provider=reading.provider,
        notice_version=reading.sending.notice_version,
        outcome=kept,
        preset=reading.sending.preset,
        counts=counts,
    )
    logger.info("Document %s kept from the AI: %s", document_id, kept)


def _prepare_guarded(reading: _Reading) -> Outgoing | None:
    """The request under the privacy and the tasks in force, or None when masking or the guard
    failed: then nothing is sent (fail closed)."""
    sending = reading.sending
    try:
        return prepare(reading.letter(), sending.preset, sending.policy, sending.tasks)
    except Exception as exc:  # noqa: BLE001 - nothing leaves when the masker fails
        # The type only: an exception message may quote the letter.
        logger.error("Unexpected %s while masking a letter for the AI", type(exc).__name__)
        return None


def _another_service(before: Service | None, after: Service | None) -> bool:
    """Whether the workspace moved to another address or mode (another model at the same
    address is the same service)."""
    if before is None or after is None:
        return before is not after
    return (before.mode, before.base_url) != (after.mode, after.base_url)


def _last_check(
    workspace_id: UUID,
    document_id: UUID,
    reading: _Reading,
    outgoing: Outgoing | None,
    read_again: Callable[[], _Reading | None],
    *,
    left: bool,
) -> tuple[_Reading, Outgoing] | Kept | None:
    """What may go to the service now: `outgoing` when everything it was made from is still so
    (`_Reading.still_holds`), else the request made anew from what is stored now, checked again;
    when that changed too, `PostponedError`. Or the reason the letter is kept, or None when
    nothing goes without a reason to log. `left`: its text already went out once, so it goes to
    no other service, and being kept adds no log row and gives the letter no reason (the first
    row says the text did leave)."""
    for build in range(1, MAX_BUILDS + 1):
        now = read_again()
        if now is None:
            return None
        if now.kept is not None:
            if left:
                return Kept(now.kept.logged)
            _record_kept(workspace_id, document_id, now, now.kept.logged)
            return now.kept
        if reading.still_holds(now):
            if outgoing is not None and not outgoing.blocked:
                return reading, outgoing
            if not left:
                found = outgoing.found_counts() if outgoing is not None else {}
                _record_kept(workspace_id, document_id, reading, Outcome.BLOCKED_BY_GUARD, found)
            return Kept(Outcome.BLOCKED_BY_GUARD)
        if left and _another_service(reading.service, now.service):
            return None
        if build < MAX_BUILDS:
            reading, outgoing = now, _prepare_guarded(now)
    logger.info("Document %s postponed: the AI settings keep changing", document_id)
    raise PostponedError("ai_settings_changing")


def _ask(
    workspace_id: UUID,
    document_id: UUID,
    reading: _Reading,
    read_again: Callable[[], _Reading | None],
) -> _Answer | Kept | None:
    """Ask the AI service about the letter and parse its answer, one more try when the
    answer is unusable. Else the reason the letter was kept from it, or None when nothing
    usable comes of it without an error (AI is off or paused now, or the letter is gone).

    Masking can take a while, so the last thing before each request is `_last_check` (no
    transaction is open while masking or during the request); the provider that is asked was
    made from the same state as the request. When the last guard still finds something, nothing
    is sent (`blocked_by_guard`).

    The answer's tags are restored before the schema is checked. One send log row per request
    that left, with the preset, counts and notice of that request: `sent`, or `failed` when
    no usable answer came (also for the first of two tries). `address_refused` when the address
    of a local service was refused (`AddressRefusedError`); the error is raised again for the
    job, unless the AI was paused meanwhile (`_paused_meanwhile`): then None. A letter kept
    before anything left gets one row with the reason."""
    if reading.kept is not None:
        _record_kept(workspace_id, document_id, reading, reading.kept.logged)
        return reading.kept
    outgoing = _prepare_guarded(reading)
    for attempt in range(2):
        checked = _last_check(
            workspace_id, document_id, reading, outgoing, read_again, left=attempt > 0
        )
        if not isinstance(checked, tuple):
            return checked
        reading, request = checked
        outgoing = request
        provider, sending = reading.provider, reading.sending
        try:
            raw = provider.extract(request.request)
        except Exception as error:
            if isinstance(error, AddressRefusedError):
                # Refused before a connection was made: `failed` would say text may have left.
                _record_kept(workspace_id, document_id, reading, Outcome.ADDRESS_REFUSED)
            else:
                _record(workspace_id, document_id, provider, sending, request, failed=True)
            # Only a known failure of the service: a bug stays visible, paused or not.
            if isinstance(error, PipelineError) and _paused_meanwhile(
                workspace_id, document_id, error.code
            ):
                return None
            raise
        parsed = parse_answer(raw, request.tag_map, request.request.tasks)
        # An unusable answer repeats the letter, so it is neither logged nor passed on.
        _record(workspace_id, document_id, provider, sending, request, failed=parsed is None)
        if parsed is None:
            continue
        if parsed.dropped:
            logger.info(
                "Document %s: %d values of the AI's answer held an unknown tag and were left out",
                document_id,
                parsed.dropped,
            )
        return _Answer(
            parsed.payload, request.request, provider, reading.request.text, parsed.dropped
        )
    if _paused_meanwhile(workspace_id, document_id, "ai_invalid_output"):
        return None
    raise PermanentError("ai_invalid_output") from None


def _paused_meanwhile(workspace_id: UUID, document_id: UUID, code: str) -> bool:
    """Whether the AI was paused while it was asked, so its failure `code` no longer matters:
    the letter is read without AI, at once, instead of failing or being tried again."""
    with workspace_context(workspace_id, actor=SYSTEM):
        paused = is_paused(workspace_id)
    if paused:
        logger.info("Document %s: read without AI, paused after %s", document_id, code)
    return paused


def _record(
    workspace_id: UUID,
    document_id: UUID,
    provider: LLMProvider,
    sending: SendState,
    outgoing: Outgoing,
    *,
    failed: bool,
) -> None:
    send_log.record(
        workspace_id,
        document_id,
        provider=provider,
        notice_version=sending.notice_version,
        outcome=Outcome.FAILED if failed else Outcome.SENT,
        preset=outgoing.preset,
        counts=outgoing.masked_counts(),
        # Read just before this request, with the choices `outgoing` was made from.
        shared=sending.shared,
    )


def known_senders(workspace_id: UUID, user_id: UUID, *, today: date) -> list[str]:
    """The senders of confirmed letters the member `user_id` may see (through
    `visibility.visible_documents`), confirmed in the last `KNOWN_SENDERS_YEARS` years, the
    most recently confirmed first (at most `KNOWN_SENDERS_MAX`). Runs as that member.
    A private letter's sender never counts, also not one the member reads: proposing it
    on a letter others read would tell that somebody got post from that sender. None for
    somebody who is no (active) member any more."""
    membership = Membership.objects.filter(
        workspace_id=workspace_id, user_id=user_id, user__is_active=True
    ).first()
    if membership is None:
        return []
    since = timezone.make_aware(
        datetime.combine(today - timedelta(days=365 * KNOWN_SENDERS_YEARS), datetime.min.time())
    )
    rows = (
        visibility.visible_documents(membership)
        .filter(
            kind=Document.Kind.LETTER,
            visibility=Document.Visibility.WORKSPACE,
            confirmed_at__gte=since,
        )
        .exclude(sender="")
        .values("sender")
        .annotate(last=Max("confirmed_at"))
        .order_by("-last", "sender")[:KNOWN_SENDERS_MAX]
    )
    return [str(row["sender"]) for row in rows]


def senders_to_mask(*, today: date) -> SendersToMask:
    """The senders `strict` masks in a letter: those of every confirmed letter of the
    workspace, private ones too, confirmed in the last `KNOWN_SENDERS_YEARS` years, the most
    recent first (at most `KNOWN_SENDERS_MAX` of each kind).

    Read as the system, not as the scanner: a letter from the scan folder has no scanner,
    and a scanner may not see every letter, so the scanner's senders would leave a known
    sender unmasked. A sender known only from private letters (a debt counsellor, a mental
    health service) is the most sensitive kind, so it is masked in every other letter too,
    but apart (`private_only`): its masks are not counted, so neither the send log (which
    admins read, who may not see the private letter) nor anything else tells that such a
    letter exists. The member's preview reads the member's own senders and so does not
    change either. Needs the workspace's RLS context, as the system; outside one RLS shows
    no letter and every sender would leave, so it fails before anything is sent."""
    if current_workspace_id() is None:
        raise RuntimeError("Reading the senders to mask needs a workspace context.")
    since = timezone.make_aware(
        datetime.combine(today - timedelta(days=365 * KNOWN_SENDERS_YEARS), datetime.min.time())
    )
    confirmed = Document.objects.filter(
        LIVE, kind=Document.Kind.LETTER, confirmed_at__gte=since
    ).exclude(sender="")

    def senders(letters: QuerySet[Document]) -> list[str]:
        rows = (
            letters.values("sender")
            .annotate(last=Max("confirmed_at"))
            .order_by("-last", "sender")[:KNOWN_SENDERS_MAX]
        )
        return [str(row["sender"]) for row in rows]

    shared = senders(confirmed.filter(visibility=Document.Visibility.WORKSPACE))
    private = senders(confirmed.filter(visibility=Document.Visibility.RESTRICTED))
    known = {normalise(sender) for sender in shared}
    return SendersToMask(shared, [sender for sender in private if normalise(sender) not in known])


def read_plainly(
    text: str, known: Sequence[str], own_names: Sequence[str], *, today: date
) -> list[ValidatedValue]:
    """The proposals of plain reading (no AI): a known sender in the letterhead (never one
    of `own_names`: the workspace's and its persons' names) and the letter's date, each
    with the modest `plain_reading.CONFIDENCE`."""
    values: list[ValidatedValue] = []
    found_sender = plain_reading.sender(text, known, exclude=own_names)
    if found_sender is not None:
        values.append(
            ValidatedValue(
                "sender", 0, found_sender.value, found_sender.quote, plain_reading.CONFIDENCE
            )
        )
    found_date = plain_reading.letter_date(text, today=today)
    if found_date is not None:
        values.append(
            ValidatedValue(
                "letter_date", 0, found_date.value, found_date.quote, plain_reading.CONFIDENCE
            )
        )
    return values


def store_proposals(
    document: Document, values: list[ValidatedValue], provider: str, model: str
) -> None:
    """Replace the document's proposals; `provider` and `model` say who read them (the AI
    service, or `plain_reading.PROVIDER` with no model)."""
    document.extractions.all().delete()
    for value in values:
        Extraction.objects.create(
            workspace_id=document.workspace_id,
            document=document,
            field=value.field,
            group=value.group,
            value=mask_bsns(value.value),
            quote=mask_bsns(value.quote),
            confidence=value.confidence,
            provider=provider,
            model=model,
        )


def mark_failed(workspace_id: UUID, document_id: UUID, code: str) -> None:
    """Record that processing failed. Only a `processing` document is touched.

    The deterministic proposals are still made (design 17): the user organises the
    document by hand and finds them there.
    """
    with workspace_context(workspace_id, actor=SYSTEM):
        document = _lock_processing(document_id)
        if document is None:
            return
        if document.kind == Document.Kind.DOCUMENT:
            finish_own_document(document, failure_code=code)
            logger.warning("Own document %s failed: %s", document_id, code)
            return
        # The text came with the upload: a failed AI step only means fewer facts.
        _detect_guarded(document)
        with visibility.addressee_scope(document):
            _organise_guarded(document, load_text(document), active_persons(), [])
        document.status = Document.Status.FAILED
        document.failure_code = code
        # A failed letter says what failed; why it was read without AI is for a letter that was.
        document.ai_kept_reason = ""
        document.save(update_fields=["status", "failure_code", "ai_kept_reason", "updated_at"])
    logger.warning("Document %s failed: %s", document_id, code)


def _organise_guarded(
    document: Document,
    text: str,
    persons: Sequence[PersonNames],
    ai_choices: Sequence[ValidatedChoice],
    new_names: Sequence[ValidatedNewName] = (),
) -> bool:
    """`organise_processed` in a savepoint; whether it succeeded. When proposing fails,
    its writes are rolled back and the caller still stores what it has (the AI's
    proposals, a failure) and moves the document on, so it never stays `processing`."""
    try:
        with transaction.atomic():
            organise_processed(document, text, persons, ai_choices, new_names)
    except Exception as exc:  # noqa: BLE001 - the document must not stay processing
        # The type only: an exception message may quote the document.
        logger.error(
            "Unexpected %s while proposing for document %s", type(exc).__name__, document.id
        )
        return False
    return True


def _detect_guarded(document: Document) -> bool:
    """`duplicates.detect` in a savepoint; whether it ran. When it fails, its writes are
    rolled back and the caller treats the letter as having an open pair (no automatic
    confirm): fail closed."""
    try:
        with transaction.atomic():
            duplicates.detect(document)
    except Exception as exc:  # noqa: BLE001 - the document must not stay processing
        # The type only: an exception message may quote the document.
        logger.error(
            "Unexpected %s while looking for duplicates of document %s",
            type(exc).__name__,
            document.id,
        )
        return False
    return True


def _autopilot_guarded(document: Document) -> bool:
    """`apply_open_proposals` in a savepoint; whether it ran. When it fails, its writes
    are rolled back and the document still moves on to review with its proposals open."""
    try:
        with transaction.atomic():
            apply_open_proposals(document)
    except Exception as exc:  # noqa: BLE001 - the document must not stay processing
        # The type only: an exception message may quote the document.
        logger.error(
            "Unexpected %s while applying proposals for document %s",
            type(exc).__name__,
            document.id,
        )
        return False
    return True


def _confirm_guarded(
    document: Document,
    payload: ExtractionPayload,
    values: Sequence[ValidatedValue],
    text: str,
    today: date,
    *,
    organised: bool,
    blocked_by_duplicate: bool,
) -> bool:
    """Confirm the document when every guard rail holds; whether it was confirmed.

    `blocked_by_duplicate` (an open duplicate pair, or the duplicate check failed) stops it
    before anything is decided: a confirmed duplicate would make its tasks a second time.
    So does a document made from an uploaded PDF (or one from the scan folder).

    An addressee proposal still open after the organise step also stops it when
    `organised`: whose letter it is, is then still a question. An open label proposal
    does not: it says nothing about the sender, the date or the tasks, and it stays
    visible as a proposal on the confirmed letter. The decision and the confirmation run
    in a savepoint:
    when either fails (validation of the built review included), its writes are rolled back
    and the document is reloaded, so the caller moves it on to review with its proposals.
    """
    if blocked_by_duplicate:
        logger.info("Document %s not confirmed by AI: it may be a duplicate", document.id)
        return False
    if document.original_kind == Document.OriginalKind.PDF:
        # A PDF can hold text the reader does not see; its pages are read by OCR, but a
        # person confirms what came from a file (security review of PR #58).
        logger.info("Document %s not confirmed by AI: it came from a PDF file", document.id)
        return False
    try:
        with transaction.atomic():
            data = decide_confirmation(payload=payload, values=values, text=text, today=today)
            if data is None or (organised and _has_open_addressee_proposal(document)):
                return False
            # A decision that says one can object, without a printed date for it, gets the
            # calculated objection term as a proposal: only a person confirms that (spec
            # S 7). `mentions_term` already stops the usual wording ("binnen zes weken");
            # this also stops a letter that names bezwaar without a term.
            if _objection_waits_for_a_person(data, text):
                logger.info(
                    "Document %s not confirmed by AI: it names an objection term", document.id
                )
                return False
            # The AI says the letter is for somebody nobody knows: a person decides.
            if new_persons.has_open(document):
                return False
            review.confirm_automatically(document, data)
    except ApiError:
        # Expected: the built review did not pass the confirm's own checks (a quote that
        # is not literally in the text). The message may quote the document.
        logger.info(
            "Document %s not confirmed by AI: the review did not pass validation", document.id
        )
        document.refresh_from_db()
        return False
    except Exception as exc:  # noqa: BLE001 - the document must not stay processing
        # The type only: an exception message may quote the document.
        logger.error("Unexpected %s while confirming document %s", type(exc).__name__, document.id)
        document.refresh_from_db()
        return False
    return True


def _objection_waits_for_a_person(data: ConfirmIn, text: str) -> bool:
    if data.document_type not in nl_terms.AWB_6_7.applies_to:
        return False
    dated = any(t.type == Task.Type.OBJECT and t.deadline is not None for t in data.tasks)
    return not dated and nl_terms.names_objection(text)


def _lock_processing(document_id: UUID) -> Document | None:
    """The document, locked, when it exists in this workspace, is still processing and is
    not in the trash (a letter trashed meanwhile is left alone: no AI call, no result)."""
    return (
        Document.objects.select_for_update(no_key=True)
        .filter(LIVE, id=document_id, status=Document.Status.PROCESSING)
        .first()
    )
