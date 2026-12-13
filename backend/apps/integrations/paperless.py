"""The Paperless-ngx sender (export-integration spec S 7.2): one letter as a document in
Paperless, and the poll that learns which document it became.

Two jobs, two steps:

1. `send` (the `paperless` sender of the outbox, run by `deliveries.run_delivery` with no
   transaction open): reads the letter as it is now, as the member the call runs as (the
   member who pressed "Naar Paperless", or for a rule the integration's owner), looks the
   sender, the type and the labels up in Paperless (made when missing), and hands the file
   over (`post_document`). Right before that call it checks again, in its own short
   transaction, that the letter may still go (`deliveries.recheck`, review of PR #129, N7):
   a letter made private, put in the trash or hidden meanwhile is `skipped`, never sent.
   The delivery is then `sent` with the consumption task (`remote_id` "task:<id>").
2. `confirm` (job `confirm_paperless`, 30 seconds, 2 and 10 minutes after): asks Paperless
   for the task and stores the document's id ("doc:<n>", so the letter page shows "In
   Paperless"), or marks the delivery `failed` with `paperless_duplicate` or
   `paperless_consume_failed`.

What goes (B9): the original file when the letter has one, else the PDF of its pages; the
title "<afzender> - <datum>" (or an own document's title); the letter's date; the sender
as correspondent; the type in Dutch; the labels and the tag "brievie" as tags. Never the
summary, the text, the tasks or the persons. The file is read through the same seams as a
download (`intake.services.read_original`, `documents.services.read_page`), as the member.

The receiver's own dedupe: Paperless 3.5.1 keeps a second copy of a file posted twice (the
CI proof), so before handing the file over Brievie asks for a document with the file's
SHA-256 (Paperless's `checksum`) and checks its metadata; one that is there already
(an earlier attempt cut off mid-call, or the same file sent by hand) is taken as the
document this delivery became. A retry while Paperless still consumes the first copy finds
nothing yet and can make a second one (DECISIONS, slice 5).

Logs carry ids and codes only: never a name, a title, an address, a token or a body.
"""

import hashlib
import io
import logging
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Final
from uuid import UUID

from django.db import transaction
from django.utils import timezone, translation

from apps.common import outbound
from apps.common.errors import ApiError
from apps.common.privacy import mask_bsns
from apps.documents import services as document_services
from apps.documents.models import Document, DocumentPage
from apps.documents.pdf import pdf_can_hold, write_pdf
from apps.integrations import deliveries, paperless_api, settings_service
from apps.integrations.deliveries import NO_LONGER_ALLOWED, Outcome, Prepared
from apps.integrations.models import Integration, OutboundDelivery
from apps.integrations.sending import DOCUMENT_PREFIX, TASK_PREFIX
from apps.labels.models import Label
from apps.workspaces.context import SYSTEM, workspace_context
from apps.workspaces.models import Membership

logger = logging.getLogger(__name__)

# The tag every letter from Brievie gets (option `tag`, renamable; "" = none).
DEFAULT_TAG: Final = "brievie"
# The most Brievie hands over in one call (spec S 5.2: an upload of 25 MB on a LAN).
MAX_FILE: Final = 25 * 1024 * 1024
# When the consumption task is asked after (30 s, 2 min, 10 min after the hand-over).
CONFIRM_AFTER: Final = (timedelta(seconds=30), timedelta(minutes=2), timedelta(minutes=10))
# The letter's file could not be read (gone or damaged on Brievie's disk).
FILE_UNREADABLE: Final = "file_unreadable"
TOO_LARGE: Final = outbound.TOO_LARGE

_CONTENT_TYPES: Final = {
    Document.OriginalKind.PDF: ("application/pdf", "pdf"),
    Document.OriginalKind.JPEG: ("image/jpeg", "jpg"),
    Document.OriginalKind.PNG: ("image/png", "png"),
}


@dataclass(frozen=True)
class Read:
    """The letter as it goes, read in one short transaction."""

    title: str
    created: date | None
    sender: str
    document_type: str
    labels: tuple[str, ...]
    content_type: str
    file_name: str
    data: bytes = field(repr=False)


def _membership(prepared: Prepared) -> Membership | None:
    return Membership.objects.filter(
        workspace_id=prepared.workspace_id, user_id=prepared.runs_as
    ).first()


def _type_in_dutch(value: str) -> str:
    if value not in Document.Type.values:
        return ""
    with translation.override("nl"):
        return str(Document.Type(value).label)


_MONTHS: Final = (
    "januari",
    "februari",
    "maart",
    "april",
    "mei",
    "juni",
    "juli",
    "augustus",
    "september",
    "oktober",
    "november",
    "december",
)


def _title(document: Document, type_name: str) -> str:
    """ "<afzender> - <datum>" in Dutch (an own document: its title); Paperless's own word,
    so in Dutch whatever the member's language."""
    if document.kind == Document.Kind.DOCUMENT:
        return document.title or type_name or "Document"
    sender = document.sender or "Onbekende afzender"
    day = document.letter_date
    if day is None:
        return sender
    return f"{sender} \u2013 {day.day} {_MONTHS[day.month - 1]} {day.year}"


def _pdf_of_pages(membership: Membership, document: Document) -> bytes | None:
    """The letter's pages as one PDF (None when a page cannot go in a PDF as it is)."""
    indexes = list(
        DocumentPage.objects.filter(document=document)
        .order_by("index")
        .values_list("index", flat=True)
    )
    if not indexes:
        return None
    pages: list[bytes] = []
    for index in indexes:
        data, _content_type = document_services.read_page(
            membership=membership, document_id=document.id, index=index
        )
        if not pdf_can_hold(data):
            return None
        pages.append(data)
    out = io.BytesIO()
    write_pdf(iter(pages), out)
    return out.getvalue()


def read_letter(prepared: Prepared) -> Read | str:
    """The letter as it is now, as the member the call runs as; a code when it may no
    longer go (checked first) or its file cannot be read."""
    code = deliveries.recheck(prepared)
    if code:
        return code
    from apps.intake import services as intake_services

    with (
        transaction.atomic(),
        workspace_context(prepared.workspace_id, actor=prepared.runs_as),
    ):
        membership = _membership(prepared)
        if membership is None:
            return NO_LONGER_ALLOWED
        try:
            document = document_services.get_document(
                membership=membership, document_id=prepared.document_id
            )
        except ApiError:
            return NO_LONGER_ALLOWED
        type_name = _type_in_dutch(document.document_type)
        labels = tuple(
            Label.objects.filter(document_links__document=document)
            .order_by("name")
            .values_list("name", flat=True)
        )
        try:
            if document.original_kind in _CONTENT_TYPES:
                data, _type, _name = intake_services.read_original(
                    membership=membership, document_id=document.id
                )
                content_type, extension = _CONTENT_TYPES[
                    Document.OriginalKind(document.original_kind)
                ]
            else:
                made = _pdf_of_pages(membership, document)
                if made is None:
                    return FILE_UNREADABLE
                data, content_type, extension = made, "application/pdf", "pdf"
        except (ApiError, OSError):
            return FILE_UNREADABLE
    if len(data) > MAX_FILE:
        return TOO_LARGE
    title = mask_bsns(_title(document, type_name))
    return Read(
        title=title,
        created=document.letter_date,
        sender=mask_bsns(document.sender) if document.kind == Document.Kind.LETTER else "",
        document_type=type_name,
        labels=labels,
        content_type=content_type,
        file_name=f"brievie-{prepared.document_id}.{extension}",
        data=data,
    )


def _tag_option(prepared: Prepared) -> str:
    if prepared.integration_id is None:
        return DEFAULT_TAG
    with workspace_context(prepared.workspace_id, actor=SYSTEM):
        options = (
            Integration.objects.filter(id=prepared.integration_id)
            .values_list("options", flat=True)
            .first()
        )
    tag = options.get("tag", DEFAULT_TAG) if isinstance(options, dict) else DEFAULT_TAG
    return tag if isinstance(tag, str) else DEFAULT_TAG


def client_for(prepared: Prepared) -> paperless_api.Client:
    return paperless_api.Client(
        address=prepared.address,
        token=prepared.secret,
        plain_http=prepared.plain_http,
        ca_pem=prepared.ca_pem,
    )


def send(
    prepared: Prepared,
    *,
    make_client: Callable[[Prepared], paperless_api.Client] = client_for,
) -> Outcome:
    """The `paperless` sender of the outbox."""
    if not prepared.secret:
        return Outcome(deliveries.SECRET_MISSING)
    letter = read_letter(prepared)
    if isinstance(letter, str):
        return Outcome(letter, skipped=letter in (NO_LONGER_ALLOWED, deliveries.INTEGRATION_PAUSED))
    client = make_client(prepared)
    # First whether Paperless holds this exact file already (an attempt cut off after the
    # hand-over, or the same file sent before): that document is this delivery's, and no
    # name is made for it (review of PR #131, M6: its tags are not changed).
    checksum = hashlib.sha256(letter.data).hexdigest()
    held = _held(client, checksum)
    if held is not None:
        return held

    def may_create() -> bool:
        # M1: no name of a letter that may no longer go is made in Paperless.
        return deliveries.recheck(prepared) == ""

    names: dict[str, int | None] = {}
    wanted = [
        (paperless_api.CORRESPONDENTS, letter.sender),
        (paperless_api.DOCUMENT_TYPES, letter.document_type),
        *((paperless_api.TAGS, name) for name in (*letter.labels, _tag_option(prepared))),
    ]
    tags: list[int] = []
    for kind, name in wanted:
        if not paperless_api.clean(name, paperless_api.MAX_NAME):
            continue
        found = paperless_api.find_or_create(client, kind, name, may_create=may_create)
        if found.code == paperless_api.STOPPED:
            return _stopped(deliveries.recheck(prepared) or NO_LONGER_ALLOWED)
        if found.code:
            return Outcome(found.code)
        if kind != paperless_api.TAGS:
            names[kind] = found.id
        elif found.id is not None and found.id not in tags:
            tags.append(found.id)
    # Asked again after the names: a copy that arrived meanwhile (another delivery, or a
    # person) is this delivery's too, never a second import.
    held = _held(client, checksum)
    if held is not None:
        return held
    # The last wall, right before the letter leaves (N7): nothing between it and the post.
    code = deliveries.recheck(prepared)
    if code:
        return _stopped(code)
    task = paperless_api.post_document(
        client,
        paperless_api.Letter(
            data=letter.data,
            content_type=letter.content_type,
            file_name=letter.file_name,
            title=letter.title,
            created=letter.created,
            correspondent=names.get(paperless_api.CORRESPONDENTS),
            document_type=names.get(paperless_api.DOCUMENT_TYPES),
            tags=tags,
        ),
        boundary=f"brievie-{secrets.token_hex(16)}",
    )
    if isinstance(task, paperless_api.Found):
        return Outcome(task.code or paperless_api.UNEXPECTED)
    return Outcome(remote_id=f"{TASK_PREFIX}{task}")


def _stopped(code: str) -> Outcome:
    """The outcome of a recheck that said no: a skip, except a key sealed again meanwhile,
    which is tried again (the next attempt opens the key as it is now)."""
    return Outcome(code, skipped=code != deliveries.KEY_CHANGED)


def _held(client: paperless_api.Client, checksum: str) -> Outcome | None:
    """The outcome when Paperless holds a document with exactly these bytes (or cannot say);
    None when it holds none."""
    there = paperless_api.find_document(client, checksum)
    if there.code:
        return Outcome(there.code)
    if there.id is not None:
        return Outcome(remote_id=f"{DOCUMENT_PREFIX}{there.id}")
    return None


def after_sent(delivery: OutboundDelivery) -> None:
    """In `finish`'s transaction: the first poll of a handed-over file's task."""
    if delivery.remote_id.startswith(TASK_PREFIX):
        _defer_confirm(delivery.workspace_id, delivery.id, 0)


def _defer_confirm(workspace_id: UUID, delivery_id: UUID, round_number: int) -> None:
    from apps.integrations.jobs import confirm_paperless

    confirm_paperless.configure(
        lock=f"delivery:{delivery_id}",
        schedule_in={"seconds": int(CONFIRM_AFTER[round_number].total_seconds())},
    ).defer(workspace_id=str(workspace_id), delivery_id=str(delivery_id), round_number=round_number)


@dataclass(frozen=True)
class _Poll:
    task_id: str
    client: paperless_api.Client


def _poll_target(workspace_id: UUID, delivery_id: UUID) -> _Poll | None:
    """The task to ask about, with the consent and the token as they are now; None when
    there is nothing to ask (done, removed, or the integration may no longer be called)."""
    with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
        delivery = (
            OutboundDelivery.objects.select_for_update()
            .filter(
                id=delivery_id,
                kind=OutboundDelivery.Kind.PAPERLESS,
                state=OutboundDelivery.State.SENT,
            )
            .first()
        )
        if delivery is None or not delivery.remote_id.startswith(TASK_PREFIX):
            return None
        integration = (
            Integration.objects.filter(id=delivery.integration_id).first()
            if delivery.integration_id is not None
            else None
        )
        token = (
            settings_service.open_secret(integration)
            if integration is not None
            and settings_service.consent_in_force(integration)
            and integration.consent_id == delivery.consent_id
            and integration.state != Integration.State.PAUSED
            else None
        )
        if not token or integration is None:
            # The chain ends here (review of PR #131, M2): say so on the delivery rather
            # than "being processed" for ever.
            _unconfirmed(delivery)
            return None
        return _Poll(
            task_id=delivery.remote_id[len(TASK_PREFIX) :],
            client=paperless_api.Client(
                address=integration.address,
                token=token,
                plain_http=integration.plain_http,
                ca_pem=integration.ca_pem,
            ),
        )


def confirm(
    workspace_id: UUID,
    delivery_id: UUID,
    round_number: int,
    *,
    ask: Callable[[paperless_api.Client, str], paperless_api.TaskState] = (
        paperless_api.task_state
    ),
) -> str:
    """The `confirm_paperless` job: ask for the task (no transaction open during the call)
    and write what it says. Returns the delivery's state after it ("" when nothing was
    asked)."""
    target = _poll_target(workspace_id, delivery_id)
    if target is None:
        return ""
    deliveries.check_no_transaction()
    try:
        state = ask(target.client, target.task_id)
    except Exception as exc:  # noqa: BLE001 - a poll that fails is asked again later
        logger.error("Paperless poll %s failed with %s", delivery_id, type(exc).__name__)
        state = paperless_api.TaskState(code=deliveries.INTERNAL_ERROR)
    now = timezone.now()
    with transaction.atomic(), workspace_context(workspace_id, actor=SYSTEM):
        delivery = (
            OutboundDelivery.objects.select_for_update()
            .filter(
                id=delivery_id,
                state=OutboundDelivery.State.SENT,
                remote_id=f"{TASK_PREFIX}{target.task_id}",
            )
            .first()
        )
        if delivery is None:
            return ""
        if state.done and state.document_id is not None:
            delivery.remote_id = f"{DOCUMENT_PREFIX}{state.document_id}"
            delivery.save(update_fields=["remote_id", "updated_at"])
        elif state.failed:
            delivery.state = OutboundDelivery.State.FAILED
            delivery.failure_code = state.code or paperless_api.CONSUME_FAILED
            delivery.finished_at = now
            delivery.save(update_fields=["state", "failure_code", "finished_at", "updated_at"])
            if delivery.integration_id is not None:
                Integration.objects.filter(id=delivery.integration_id).update(
                    last_failure_code=delivery.failure_code, last_failure_at=now, updated_at=now
                )
            logger.info("Delivery %s: %s", delivery_id, delivery.failure_code)
        else:
            if state.code and delivery.integration_id is not None:
                # Paperless would not say (e.g. no right to view tasks): the administrator
                # sees why on Koppelingen; the delivery itself was handed over and stays sent.
                Integration.objects.filter(id=delivery.integration_id).update(
                    last_failure_code=state.code, last_failure_at=now, updated_at=now
                )
                logger.info("Delivery %s: poll %s", delivery_id, state.code)
            if round_number + 1 < len(CONFIRM_AFTER):
                _defer_confirm(workspace_id, delivery_id, round_number + 1)
            else:
                _unconfirmed(delivery)
        return delivery.state


def _unconfirmed(delivery: OutboundDelivery) -> None:
    """The letter was handed over and stays `sent`; Brievie will not ask about it again."""
    delivery.failure_code = paperless_api.UNCONFIRMED
    delivery.save(update_fields=["failure_code", "updated_at"])


def check_connection(target: deliveries.CheckTarget) -> str:
    """ "Verbinding testen" for Paperless: one authenticated read ("" when it answered)."""
    if not target.secret:
        return deliveries.SECRET_MISSING
    return paperless_api.check(
        paperless_api.Client(
            address=target.address,
            token=target.secret,
            plain_http=target.plain_http,
            ca_pem=target.ca_pem,
        )
    )


__all__ = [
    "CONFIRM_AFTER",
    "DEFAULT_TAG",
    "FILE_UNREADABLE",
    "MAX_FILE",
    "Read",
    "after_sent",
    "check_connection",
    "confirm",
    "read_letter",
    "send",
]
