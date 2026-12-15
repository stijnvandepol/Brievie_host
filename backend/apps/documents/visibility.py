"""Who reads a letter beyond the switches, and the letter's addressee list (S 4.9.2, 4.9.4).

The one writer of `Document.addressee_ids` and of `DocumentReader` rows. Both are derived:
`addressee_ids` from the letter's `DocumentAddressee` rows, the reader rows from its
privacy, addressees, departments and shares. Every write here runs as the system, after
the caller's own authorisation; the nightly check repairs whatever went astray.

`addressee_scope` makes the sync impossible to forget: `organise` refuses to change a
letter's addressees outside one, and the outermost scope syncs once, at its end, in the
same transaction (P3).

`visible_documents` is the one seam of every member-facing read: the list, the inbox
counts, a letter's detail, pages and history, and search all start from it. The
policies decide what a member sees; the seam adds the member filter so PostgreSQL can use
the indexes, leaves out the letters in the trash, and refuses to run as anyone but the
member it is asked for. `trashed_documents` is its sibling for the trash, on the same
rights.
"""

import logging
import threading
from collections.abc import Collection, Iterator, Sequence
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Final, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from django.db import DatabaseError, connection, transaction
from django.db.models import Q, QuerySet
from django.utils import formats, timezone
from django.utils.translation import gettext as _

from apps.accounts.models import User
from apps.audit.codes import AuditCode, TargetKind
from apps.audit.services import AuditActor, AuditTarget, record
from apps.common.errors import ApiError, is_try_again
from apps.common.privacy import mask_bsns
from apps.documents.models import (
    LIVE,
    Document,
    DocumentAddressee,
    DocumentEvent,
    DocumentReader,
    DocumentReadMark,
    DocumentShare,
)
from apps.people.models import DepartmentMember, Person
from apps.workspaces.context import SYSTEM, current_actor, system_actor, workspace_context
from apps.workspaces.locks import lock_own_membership
from apps.workspaces.models import Membership, Workspace
from apps.workspaces.visibility_sql import (
    document_condition,
    ever_granted_any_sql,
    helped_for_sql,
    helped_person_ids_sql,
    viewer_pairs_sql,
)

if TYPE_CHECKING:
    from apps.rules.models import Rule

logger = logging.getLogger(__name__)

_NON_EMERGENCY = (
    DocumentReader.Reason.ADDRESSEE,
    DocumentReader.Reason.DEPARTMENT,
    DocumentReader.Reason.SHARE,
    DocumentReader.Reason.MANAGED,
)


class _Scopes(threading.local):
    def __init__(self) -> None:
        self.depth: dict[UUID, int] = {}
        # Per letter inside `keep_own_access`: whether the caller saw it only through a
        # grant when the block began (re-review 2 of PR #128, I3 and minor 2).
        self.keeping: dict[UUID, bool] = {}
        # Letters whose confirm may hand them over to their person (re-review 3).
        self.hand_over: set[UUID] = set()


_scopes = _Scopes()


@contextmanager
def addressee_scope(document: Document) -> Iterator[None]:
    """The block may change the letter's addressees; the outermost scope then syncs
    `addressee_ids` and the reader rows once, as the system. Re-entrant per letter. A
    block that raises syncs nothing (its transaction rolls back anyway)."""
    depth = _scopes.depth.get(document.id, 0)
    _scopes.depth[document.id] = depth + 1
    try:
        yield
    finally:
        if depth == 0:
            del _scopes.depth[document.id]
        else:
            _scopes.depth[document.id] = depth
    if depth == 0:
        if sync_addressee_ids(document):
            # Imported here: `reading` reads letters through this module.
            from apps.documents.reading import recompute_addressee_opened

            recompute_addressee_opened(document)
            _drop_helper_keeps(document)
        recompute(document)
        _release_assignees(document.workspace_id, [document.id])


def _release_assignees(workspace_id: UUID, document_ids: Collection[UUID] | None) -> int:
    """An assignment ends when the assignee may no longer read the letter (Mijn taken
    S 5.3): after every change of who reads it. Imported here: the tasks app reads
    letters through this module."""
    from apps.tasks.assignment import release_unseeing_assignees

    return release_unseeing_assignees(workspace_id=workspace_id, document_ids=document_ids)


def in_addressee_scope(document_id: UUID) -> bool:
    return _scopes.depth.get(document_id, 0) > 0


def sync_addressee_ids(document: Document) -> bool:
    """`addressee_ids` := the letter's addressee links, sorted; as the system. Whether the
    list changed."""
    with system_actor(), connection.cursor() as c:
        c.execute("SELECT addressee_ids FROM documents_document WHERE id = %s", [document.id])
        before = c.fetchone()
        c.execute(
            "UPDATE documents_document SET addressee_ids = ("
            " SELECT COALESCE(array_agg(person_id ORDER BY person_id), '{}')"
            " FROM documents_documentaddressee WHERE document_id = %s)"
            " WHERE id = %s",
            [document.id, document.id],
        )
        c.execute("SELECT addressee_ids FROM documents_document WHERE id = %s", [document.id])
        row = c.fetchone()
    document.addressee_ids = list(row[0]) if row else []
    return (list(before[0]) if before else []) != document.addressee_ids


def _members(workspace_id: UUID, user_ids: Collection[UUID]) -> set[UUID]:
    return set(
        Membership.objects.filter(workspace_id=workspace_id, user_id__in=user_ids).values_list(
            "user_id", flat=True
        )
    )


def desired_readers(
    document: Document, *, extra_user_ids: Collection[UUID] = (), private: bool | None = None
) -> set[tuple[UUID, str]]:
    """The non-emergency reader rows the letter should have: `share` rows for its shares
    (every letter, R44) and `extra_user_ids`; for a private letter also `addressee` rows
    for the accounts of its persons and `department` rows for the members of its
    departments. Current members only. As the system. `private` None reads the letter's
    stored visibility; `make_private` passes True before the flip."""
    with system_actor():
        wanted: set[tuple[UUID, str]] = set()
        shares = set(
            DocumentShare.objects.filter(document=document).values_list("user_id", flat=True)
        )
        for user_id in {*shares, *extra_user_ids}:
            wanted.add((user_id, DocumentReader.Reason.SHARE))
        if private is None:
            private = Document.objects.filter(
                id=document.id, visibility=Document.Visibility.RESTRICTED
            ).exists()
        if private:
            on = list(document.addressee_links.values_list("person_id", flat=True))
            for user_id in Person.objects.filter(
                id__in=on, kind=Person.Kind.PERSON, user__isnull=False
            ).values_list("user_id", flat=True):
                if user_id is not None:
                    wanted.add((user_id, DocumentReader.Reason.ADDRESSEE))
            # "Beheerd door": the manager of a person without an account reads their post.
            for manager_id in Person.objects.filter(
                id__in=on, kind=Person.Kind.PERSON, user__isnull=True, managed_by__isnull=False
            ).values_list("managed_by_id", flat=True):
                if manager_id is not None:
                    wanted.add((manager_id, DocumentReader.Reason.MANAGED))
            for user_id in DepartmentMember.objects.filter(department_id__in=on).values_list(
                "user_id", flat=True
            ):
                wanted.add((user_id, DocumentReader.Reason.DEPARTMENT))
        members = _members(document.workspace_id, {u for u, _reason in wanted})
        return {(u, reason) for u, reason in wanted if u in members}


def recompute(document: Document, *, private: bool | None = None) -> int:
    """Make the letter's non-emergency reader rows exactly `desired_readers`; the number
    of rows inserted plus deleted. Never raises because the caller loses sight: the
    caller decides that before (PB ruling c). Takes no row lock."""
    with transaction.atomic(), system_actor():
        wanted = desired_readers(document, private=private)
        rows = {
            (r.user_id, r.reason): r.id
            for r in DocumentReader.objects.filter(document=document, reason__in=_NON_EMERGENCY)
        }
        stale = [row_id for key, row_id in rows.items() if key not in wanted]
        if stale:
            DocumentReader.objects.filter(id__in=stale).delete()
        added = [key for key in wanted if key not in rows]
        DocumentReader.objects.bulk_create(
            DocumentReader(
                workspace_id=document.workspace_id,
                document=document,
                user_id=user_id,
                reason=reason,
            )
            for user_id, reason in added
        )
        return len(stale) + len(added)


def recompute_where(
    *, workspace_id: UUID, person_id: UUID | None = None, user_id: UUID | None = None
) -> int:
    """`recompute` for every letter whose readers may depend on that person (an addressee)
    or user (a reader, a share, a linked person, a department membership)."""
    with transaction.atomic(), system_actor():
        documents = Document.objects.filter(workspace_id=workspace_id)
        condition = Q(pk__in=[])
        if person_id is not None:
            condition |= Q(
                visibility=Document.Visibility.RESTRICTED, addressee_ids__contains=[person_id]
            )
        if user_id is not None:
            post_ids = [
                *Person.objects.filter(workspace_id=workspace_id, user_id=user_id).values_list(
                    "id", flat=True
                ),
                *Person.objects.filter(
                    workspace_id=workspace_id, managed_by_id=user_id, user__isnull=True
                ).values_list("id", flat=True),
                *DepartmentMember.objects.filter(
                    workspace_id=workspace_id, user_id=user_id
                ).values_list("department_id", flat=True),
            ]
            condition |= (
                Q(readers__user_id=user_id)
                | Q(shares__user_id=user_id)
                | Q(visibility=Document.Visibility.RESTRICTED, addressee_ids__overlap=post_ids)
            )
        return sum(recompute(d) for d in documents.filter(condition).distinct().order_by("id"))


def can_read(document_id: UUID) -> bool:
    """Whether the current actor sees the letter (the policies decide, no system)."""
    return Document.objects.filter(id=document_id).exists()


def member_filter() -> Q | None:
    """For a user who neither sees all post nor sorts it: a condition the lists add so
    PostgreSQL can use the indexes (S 4.9.5). Otherwise None.

    A superset of what the policy shows such a user, every arm on an index: the
    addressees through the GIN index, the scanner through its foreign key, the reader
    rows (a private letter is seen only through one) through theirs. The policy still
    decides; the filter changes no result. One query, through the policy's own helpers.
    """
    actor = current_actor()
    if not isinstance(actor, UUID):
        return None
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT public.brievie_sees_all_post(%s), public.brievie_actor_sorts_post(%s),"
            " public.brievie_my_post_ids(%s)",
            [actor, actor, actor],
        )
        row = cursor.fetchone()
    if row is None or row[0] or row[1]:
        return None
    my_post_ids: list[UUID] = list(row[2])
    return (
        Q(addressee_ids__overlap=my_post_ids)
        | Q(scanned_by_id=actor)
        | Q(id__in=DocumentReader.objects.filter(user_id=actor).values("document_id"))
    )


def visibility_of(document_id: UUID) -> str:
    """A letter's visibility, also when the caller no longer sees it; as the system."""
    with system_actor():
        value = Document.objects.filter(id=document_id).values_list("visibility", flat=True).first()
    return value or Document.Visibility.WORKSPACE


def status_of(document_id: UUID) -> str:
    """A letter's status, also when the caller no longer sees it (the answer of a
    hand-over, `can_read` false: the id and status only). As the system."""
    with system_actor():
        status = Document.objects.filter(id=document_id).values_list("status", flat=True).first()
    return status or ""


def reader_names(documents: Sequence[Document]) -> dict[UUID, list[str]]:
    """The names of the readers of the private letters among `documents` the current
    actor may read, sorted without regard to case."""
    readable = set(
        Document.objects.filter(
            id__in=[d.id for d in documents], visibility=Document.Visibility.RESTRICTED
        ).values_list("id", flat=True)
    )
    if not readable:
        return {}
    now = timezone.now()
    with system_actor():
        rows = list(
            DocumentReader.objects.filter(document_id__in=readable, reason__in=_NON_EMERGENCY)
            .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=now))
            .values_list("document_id", "user__name")
            .distinct()
        )
    names: dict[UUID, set[str]] = {}
    for document_id, name in rows:
        names.setdefault(document_id, set()).add(name)
    return {d: sorted(n, key=str.casefold) for d, n in names.items()}


def viewers(document_ids: Collection[UUID]) -> dict[UUID, frozenset[UUID]]:
    """Every current member who sees each letter, by the policy's own condition run for
    each member (`visibility_sql.viewer_pairs_sql`, reader rows included), as the system."""
    ids = list(dict.fromkeys(document_ids))
    found: dict[UUID, set[UUID]] = {d: set() for d in ids}
    if not ids:
        return {}
    with system_actor(), connection.cursor() as c:
        c.execute(viewer_pairs_sql("d.id = ANY(%s::uuid[])"), [ids])
        for document_id, user_id in c.fetchall():
            found[document_id].add(user_id)
    return {d: frozenset(users) for d, users in found.items()}


# Emergency access ends at a time of day in the Netherlands, whatever the server's zone.
_REASON_ZONE = ZoneInfo("Europe/Amsterdam")


def viewer_reasons(document: Document) -> dict[UUID, list[str]]:
    """Who sees the letter and why ("Wie kan deze brief zien?", S 4.15): every viewer of
    `viewers()`, each with the arms of S 4.1 that hold for them, read as the system. A
    private letter's viewers are its readers: as addressee ("op naam van"), department
    member, share or emergency access. A grant (spec 2026-12-09) reads "Mama gaf toegang tot
    12 januari": the end's day in the Netherlands, in the reader's language."""
    from apps.people.post_grants import open_ends
    from apps.workspaces.visibility_rules import ADMIN
    from apps.workspaces.visibility_settings import snapshot

    seen = viewers([document.id]).get(document.id, frozenset())
    policy = snapshot(Workspace.objects.get(id=document.workspace_id))
    now = timezone.now()
    with system_actor():
        letter = Document.objects.get(id=document.id)
        rows = [
            (user_id, reason, expires_at)
            for user_id, reason, expires_at in DocumentReader.objects.filter(
                document_id=document.id
            ).values_list("user_id", "reason", "expires_at")
            if expires_at is None or expires_at > now
        ]
    on = set(letter.addressee_ids)
    private = letter.visibility == Document.Visibility.RESTRICTED
    switches = policy.switches
    ends = open_ends(letter.workspace_id) if any(m.granted_ids & on for m in policy.members) else {}
    unread = not on & policy.covered_ids
    found: dict[UUID, list[str]] = {}
    for member in policy.members:
        if member.user_id not in seen:
            continue
        reasons: list[str] = []
        readers = {reason: expires for user, reason, expires in rows if user == member.user_id}
        persons = sorted(
            policy.person_names[p] for p in on & (member.person_ids - member.managed_ids)
        )
        managed = sorted(policy.person_names[p] for p in on & member.managed_ids)
        departments = sorted(policy.department_names[d] for d in on & member.department_ids)
        if not private:
            if switches.everyone_sees_all:
                reasons.append(_("ziet alle post"))
            elif switches.admins_read_all and member.role == ADMIN:
                reasons.append(_("beheerder, leest alle post"))
        if not private or DocumentReader.Reason.ADDRESSEE in readers:
            reasons += [_("op naam van %(person)s") % {"person": p} for p in persons]
        if not private or DocumentReader.Reason.MANAGED in readers:
            reasons += [_("beheert de post van %(person)s") % {"person": p} for p in managed]
        if (not private and switches.departments_enabled) or (
            DocumentReader.Reason.DEPARTMENT in readers
        ):
            reasons += [_("afdeling %(department)s") % {"department": d} for d in departments]
        if not private:
            # `.get`: the names and the grants are two reads (review of PR #126, M7).
            granted = {
                p: name
                for p in on & member.granted_ids
                if (name := policy.person_names.get(p)) is not None
            }
            for person_id, name in sorted(granted.items(), key=lambda kv: kv[1].casefold()):
                reasons.append(_grant_reason(name, ends.get((member.user_id, person_id))))
        if not private and unread and member.user_id in policy.sorter_ids:
            reasons.append(_("verdeelt post"))
        if (
            not private
            and letter.scanned_by_id == member.user_id
            and letter.status != Document.Status.DONE
        ):
            reasons.append(_("heeft de brief gescand"))
        if DocumentReader.Reason.SHARE in readers:
            reasons.append(_("is gedeeld"))
        expires = readers.get(DocumentReader.Reason.EMERGENCY)
        if expires is not None:
            until = timezone.localtime(expires, _REASON_ZONE).strftime("%H:%M")
            reasons.append(_("noodtoegang tot %(time)s") % {"time": until})
        found[member.user_id] = reasons
    return found


def _grant_reason(person: str, ends_at: datetime | None) -> str:
    """ "Mama gaf toegang tot 12 januari", or "Mama gaf toegang" without an end. The day is
    the end's day in the Netherlands (a day picked in a client ends at its last moment)."""
    if ends_at is None:
        return _("%(person)s gaf toegang") % {"person": person}
    day = formats.date_format(timezone.localtime(ends_at, _REASON_ZONE).date(), "j F")
    return _("%(person)s gaf toegang tot %(date)s") % {"person": person, "date": day}


MakePrivateResult = Literal["made_private", "already_private", "nobody_could_read"]


def _grant_not_allowed() -> ApiError:
    return ApiError(403, "grant_not_allowed", _("Dit mag je niet doen met toegang van een ander."))


def _grant_letter_private() -> ApiError:
    return ApiError(
        409,
        "grant_letter_private",
        _(
            "Deze brief wordt privé. Met toegang van een ander kun je hem niet "
            "nakijken: laat dit aan de persoon zelf."
        ),
    )


_DROPPABLE: Final = (DocumentShare.KeptAs.SCANNER, DocumentShare.KeptAs.ACTOR)


def _drop_helper_keeps(document: Document) -> None:
    """A private letter that gets persons loses the shares `make_private` kept for someone
    one of them ever gave a grant (re-review 2 of PR #128, I2b): private post never reaches
    a helper. Only a kept share (`kept_as` not ""; a share somebody chose stays), only for
    someone without another right (no addressee, department or "beheerd door" row), and of
    an admin only the scanner's keep: what an admin made private herself stays hers. When
    nobody else reads it, the admins do (a `kept_as=admin` share): the letter never becomes
    visible by this, nor unreadable (re-review 3, minor 2). At the end of the
    outermost `addressee_scope`, as the system, before its `recompute`."""
    from apps.people.post_grants import ever_granted

    with system_actor():
        if not document.addressee_ids or not _is_private(document):
            return
        kept = list(
            DocumentShare.objects.filter(document=document)
            .filter(kept_as__in=_DROPPABLE)
            .values_list("user_id", "kept_as")
        )
        if not kept:
            return
        admins = set(
            Membership.objects.filter(
                workspace_id=document.workspace_id,
                role=Membership.Role.ADMIN,
                user_id__in=[user_id for user_id, _kept in kept],
            ).values_list("user_id", flat=True)
        )
        own = {
            user_id
            for user_id, reason in desired_readers(document, private=True)
            if reason != DocumentReader.Reason.SHARE
        }
        drop = sorted(
            user_id
            for user_id, kept_as in kept
            if (user_id not in admins or kept_as == DocumentShare.KeptAs.SCANNER)
            and user_id not in own
            and ever_granted(document.workspace_id, user_id, document.addressee_ids)
        )
        if not drop:
            return
        DocumentShare.objects.filter(
            document=document, user_id__in=drop, kept_as__in=_DROPPABLE
        ).delete()
        # Nobody else reads it now (a person without an account, emergency access off in
        # Thuis): the admins do, never nobody (re-review 3, minor 2); also an admin whose
        # keep just went, as `make_private` does (re-review 4, I2).
        added: list[UUID] = []
        if not desired_readers(document, private=True):
            added = list(_admins(document.workspace_id))
            DocumentShare.objects.bulk_create(
                DocumentShare(
                    workspace_id=document.workspace_id,
                    document=document,
                    user_id=user_id,
                    kept_as=DocumentShare.KeptAs.ADMIN,
                )
                for user_id in added
            )
        names = dict(User.objects.filter(id__in=[*drop, *added]).values_list("id", "name"))
        for kind, ids in (
            (DocumentEvent.Kind.SHARE_REMOVED, drop),
            (DocumentEvent.Kind.SHARE_ADDED, added),
        ):
            for user_id in ids:
                _history(
                    document,
                    kind,
                    actor_id=None,
                    origin=DocumentEvent.Origin.SYSTEM,
                    person_name=names.get(user_id, ""),
                )
    for share, ids in (("removed", drop), ("added", added)):
        for user_id in ids:
            _audit_visibility(
                document,
                AuditActor.system(),
                {
                    "visibility": Document.Visibility.RESTRICTED,
                    "share": share,
                    "member": names.get(user_id, ""),
                },
            )


def _member_not_found() -> ApiError:
    return ApiError(404, "member_not_found", _("We kunnen dit lid niet vinden."))


# Origins of a change a member made by hand: only those can be "namens" someone.
_BY_HAND: Final = (
    DocumentEvent.Origin.USER,
    DocumentEvent.Origin.SUGGESTION,
    DocumentEvent.Origin.UNDO,
)


def opened_by_grant(document: Document, user_id: UUID) -> Person | None:
    """The person whose grant opened the letter to `user_id` (spec 2026-12-09 S 4.4): a
    person among its addressees that the grant arm gives the user (`brievie_my_post_ids`
    minus `brievie_own_post_ids`, so the end, the pause and the walls are the arm's), while
    the user is no addressee and manages none (no overlap with their own post). Of two, the
    first by name. Only on a letter the user sees through the grant alone (the question of
    `only_through_grant`, so never a private letter, nor one they own by another right;
    review of PR #128, M4). None otherwise. One query, as the system; for words only,
    never sight."""
    with system_actor(), connection.cursor() as c:
        c.execute(
            "SELECT p.id FROM public.documents_document d"  # noqa: S608 - fixed fragments
            " CROSS JOIN (SELECT %s::uuid AS uid) u"
            " JOIN public.people_person p ON p.id = ANY(d.addressee_ids)"
            " WHERE d.id = %s AND d.visibility = 'workspace'"
            " AND NOT d.addressee_ids OPERATOR(pg_catalog.&&) public.brievie_own_post_ids(u.uid)"
            " AND p.id = ANY(ARRAY(SELECT pg_catalog.unnest(public.brievie_my_post_ids(u.uid))"
            " EXCEPT SELECT pg_catalog.unnest(public.brievie_own_post_ids(u.uid))))"
            f" AND ({_SEEN_WITHOUT_EMERGENCY}) AND NOT {_OWNS}"
            " ORDER BY p.display_name, p.id LIMIT 1",
            [user_id, document.id],
        )
        row = c.fetchone()
        if row is None:
            return None
        return Person.objects.filter(id=row[0]).first()


def new_event(document: Document, **fields: object) -> DocumentEvent:
    """The one writer of a letter's history line (`tests/test_post_grants_on_behalf.py`
    holds it to that). A change a member made by hand on a letter a grant opened to them
    names the person ("Anne namens Mama"); the actor stays the member, and a line without
    an actor (a rule, the system) names nobody."""
    actor = fields.get("actor")
    actor_id = actor.id if isinstance(actor, User) else fields.get("actor_id")
    origin = fields.get("origin", DocumentEvent.Origin.USER)
    if isinstance(actor_id, UUID) and origin in _BY_HAND and "on_behalf_of" not in fields:
        person = opened_by_grant(document, actor_id)
        if person is not None:
            fields["on_behalf_of"] = person
            fields["on_behalf_of_name"] = person.display_name
    return DocumentEvent.objects.create(
        workspace_id=document.workspace_id, document=document, **fields
    )


def _history(
    document: Document,
    kind: str,
    *,
    actor_id: UUID | None,
    origin: str,
    rule: "Rule | None" = None,
    person: Person | None = None,
    person_name: str = "",
    note: str = "",
) -> None:
    """A line in the letter's history about who reads it (no label or addressee change:
    those are `organise`'s)."""
    new_event(
        document,
        kind=kind,
        origin=origin,
        actor_id=actor_id,
        rule=rule,
        rule_name=rule.name if rule is not None else "",
        person=person,
        person_name=person.display_name if person is not None else person_name,
        note=note,
    )


def _is_private(document: Document) -> bool:
    with system_actor():
        return Document.objects.filter(
            id=document.id, visibility=Document.Visibility.RESTRICTED
        ).exists()


def _audit_visibility(document: Document, actor: AuditActor, values: dict[str, str]) -> None:
    """`visibility_changed` on the letter by its id only (never a sender or text)."""
    record(
        AuditCode.VISIBILITY_CHANGED,
        actor=actor,
        target=AuditTarget(TargetKind.DOCUMENT, document.id),
        workspace_id=document.workspace_id,
        values=values,
    )


def make_private(
    document: Document,
    *,
    actor: AuditActor,
    origin: str,
    rule: "Rule | None" = None,
    share_user_ids: Collection[UUID] = (),
) -> MakePrivateResult:
    """Make the letter private (PB T7, S 4.8). The caller holds the letter's lock (and in a
    request its own membership first).

    The readers are the scanner (while a member), the current user, `share_user_ids` (each
    a member, else 404 `member_not_found`) as shares, and the accounts of its persons and
    the members of its departments. Nobody among them → nothing changes: a
    `private_skipped` line, and the admins get one notice per letter (ruling d). Order:
    the history line, the shares and readers as the system, then the flip **as the
    current actor**, so the database proves the actor kept access (PB decision 6)."""
    with transaction.atomic():
        if _is_private(document):
            document.visibility = Document.Visibility.RESTRICTED
            return "already_private"
        current = current_actor()
        # Someone who reads the letter only through a grant never makes it private by hand
        # (spec 2026-12-09 S 4.3), and never becomes its reader when a rule or the Zorg
        # label does it during their request: a share would outlive the grant's end.
        # Asked on the letter's links (`only_through_grant`), so a request that named the
        # person a moment ago is judged on that person (re-review 2 of PR #128, I3). Where
        # everyone sees all post (Thuis) nobody is "only through a grant": a non-admin whom
        # a person on the letter ever gave a grant counts the same (re-review 3, I1).
        through_grant = isinstance(current, UUID) and (
            only_through_grant(document) or helper_of(document, current)
        )
        scanner = document.scanned_by_id
        # A confirm by the letter's scanner that makes it the person's hands it over: the
        # person reads it, the scanner keeps nothing (re-review 3, I2 and I3).
        handing_over = through_grant and current == scanner and document.id in _scopes.hand_over
        if through_grant and actor.user_id is not None and not handing_over:
            # The letter became the person's in this same request (a confirm or an upload
            # that names them): leave it for the person, with M9's answer (minor 2).
            if _scopes.keeping.get(document.id) is False:
                raise _grant_letter_private()
            raise _grant_not_allowed()
        wanted = set(share_user_ids)
        if wanted - _members(document.workspace_id, wanted):
            raise _member_not_found()
        extra = set(wanted)
        kept: dict[UUID, str] = {}
        left_out = through_grant
        # The scanner keeps the letter, unless they scanned it as someone's helper (review
        # of PR #128, I2): private post never reaches a helper, also after the grant's end.
        # A letter without persons keeps its scanner: the share goes when a person who
        # helped them is named (`_drop_helper_keeps`; re-review 3).
        if scanner is not None:
            if scanned_as_helper(document, scanner):
                left_out = True
            else:
                extra.add(scanner)
                kept[scanner] = DocumentShare.KeptAs.SCANNER
        if isinstance(current, UUID) and not through_grant:
            extra.add(current)
            kept[current] = DocumentShare.KeptAs.ACTOR
        extra &= _members(document.workspace_id, extra)
        if left_out and not desired_readers(document, extra_user_ids=extra, private=True):
            # A helper left out and nobody else to read it: the admins do, so the letter is
            # neither the household's nor nobody's (re-review 3, minor 2).
            for admin_id in _admins(document.workspace_id):
                if admin_id not in extra:
                    extra.add(admin_id)
                    kept[admin_id] = DocumentShare.KeptAs.ADMIN
        if not desired_readers(document, extra_user_ids=extra, private=True):
            _private_skipped(document, actor=actor, origin=origin, rule=rule)
            return "nobody_could_read"
        _history(
            document,
            DocumentEvent.Kind.MADE_PRIVATE,
            actor_id=actor.user_id,
            origin=origin,
            rule=rule,
        )
        with system_actor():
            known = set(
                DocumentShare.objects.filter(document=document).values_list("user_id", flat=True)
            )
            DocumentShare.objects.bulk_create(
                DocumentShare(
                    workspace_id=document.workspace_id,
                    document=document,
                    user_id=user_id,
                    created_by_id=actor.user_id,
                    # A share somebody chose stays theirs; a kept one says why.
                    kept_as=""
                    if user_id in wanted
                    else kept.get(user_id, DocumentShare.KeptAs.CHOSEN),
                )
                for user_id in sorted(extra - known)
            )
            recompute(document, private=True)
        # As the current actor: 42501 when they would not read it afterwards. Through a
        # grant (or as a helper) the actor is meant to lose it: the flip is the system's.
        with system_actor() if through_grant else nullcontext():
            flipped = Document.objects.filter(id=document.id).update(
                visibility=Document.Visibility.RESTRICTED, updated_at=timezone.now()
            )
        if flipped != 1:
            raise RuntimeError("make_private ran as an actor who does not see the letter.")
        document.visibility = Document.Visibility.RESTRICTED
        _release_assignees(document.workspace_id, [document.id])
        _audit_visibility(
            document, actor, {"visibility": Document.Visibility.RESTRICTED, "origin": origin}
        )
        return "made_private"


def _private_skipped(
    document: Document, *, actor: AuditActor, origin: str, rule: "Rule | None"
) -> None:
    """Ruling d: the letter stays visible; the history says so and every admin hears it
    once per letter. The line's kind says why: no stored sentence (it would not follow
    the reader's language)."""
    from apps.accounts.notices import notify  # accounts imports this module's callers

    with system_actor():
        told = DocumentEvent.objects.filter(
            document=document, kind=DocumentEvent.Kind.PRIVATE_SKIPPED
        ).exists()
        _history(
            document,
            DocumentEvent.Kind.PRIVATE_SKIPPED,
            actor_id=actor.user_id,
            origin=origin,
            rule=rule,
        )
    if told:
        return
    workspace = Workspace.objects.get(id=document.workspace_id)
    admins = list(
        Membership.objects.filter(
            workspace_id=document.workspace_id, role=Membership.Role.ADMIN
        ).select_related("user")
    )
    # The letter stays visible by the switches: only an admin who sees it learns which
    # letter it is. When none does, every admin hears that it happened, without the id
    # (the letter's readers see the history line on it).
    seen = regular_viewers([document.id]).get(document.id, frozenset())
    named = [m for m in admins if m.user_id in seen]
    for membership in named:
        notify(
            membership.user,
            "private_without_readers",
            actor_name="Brievie",
            values={"document_id": str(document.id), "workspace": workspace.name},
            workspace_id=workspace.id,
        )
    if not named:
        for membership in admins:
            notify(
                membership.user,
                "private_without_readers_unnamed",
                actor_name="Brievie",
                values={"workspace": workspace.name},
                workspace_id=workspace.id,
            )


def own_person_ids(workspace_id: UUID, user_id: UUID) -> set[UUID]:
    """The persons that are `user_id`'s own account in the workspace. As the system."""
    with system_actor():
        return set(
            Person.objects.filter(
                workspace_id=workspace_id, kind=Person.Kind.PERSON, user_id=user_id
            ).values_list("id", flat=True)
        )


def belongs_to(document: Document, user_id: UUID) -> bool:
    """Whether the letter is on one of `user_id`'s own persons (an addressee). As the
    system."""
    own = own_person_ids(document.workspace_id, user_id)
    with system_actor():
        return document.addressee_links.filter(person_id__in=own).exists()


def can_make_public(document: Document, user_id: UUID) -> bool:
    """A reader through an addressee or department row may; when the letter has no such
    rows at all (no addressee with an account), any reader may. As the system."""
    with system_actor():
        rows = DocumentReader.objects.filter(document=document).filter(
            Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now())
        )
        own = set(
            rows.filter(user_id=user_id)
            .exclude(reason=DocumentReader.Reason.EMERGENCY)
            .values_list("reason", flat=True)
        )
        if own & {DocumentReader.Reason.ADDRESSEE, DocumentReader.Reason.DEPARTMENT}:
            return True
        addressed = rows.filter(
            reason__in=(DocumentReader.Reason.ADDRESSEE, DocumentReader.Reason.DEPARTMENT)
        ).exists()
        return bool(own) and not addressed


def make_public(document: Document, *, actor: AuditActor, user_id: UUID) -> bool:
    """Make a private letter visible by the switches again (PB T7); False when it was not
    private. 403 `cannot_make_public` for someone not addressed while an addressee reads
    it. Its shares go (switched private again it starts from scanner and actor, PB
    decision 9). The flip runs as the current actor while their reader row still exists,
    then the readers follow as the system."""
    with transaction.atomic():
        if not _is_private(document):
            return False
        if only_through_grant(document):
            raise _grant_not_allowed()
        if not can_make_public(document, user_id):
            raise ApiError(
                403,
                "cannot_make_public",
                _(
                    "Alleen iemand op wiens naam deze brief staat, kan hem weer voor "
                    "iedereen zichtbaar maken."
                ),
            )
        _history(document, DocumentEvent.Kind.MADE_PUBLIC, actor_id=actor.user_id, origin="user")
        Document.objects.filter(id=document.id).update(
            visibility=Document.Visibility.WORKSPACE, updated_at=timezone.now()
        )
        document.visibility = Document.Visibility.WORKSPACE
        with system_actor():
            DocumentShare.objects.filter(document=document).delete()
            DocumentReader.objects.filter(
                document=document, reason=DocumentReader.Reason.EMERGENCY
            ).delete()
            recompute(document, private=False)
        _release_assignees(document.workspace_id, [document.id])
        _audit_visibility(
            document, actor, {"visibility": Document.Visibility.WORKSPACE, "origin": "user"}
        )
        return True


def kept_share_ids(document: Document) -> set[UUID]:
    """The members whose share `make_private` kept (`kept_as` not ""), as the system."""
    with system_actor():
        return set(
            DocumentShare.objects.filter(document=document)
            .exclude(kept_as=DocumentShare.KeptAs.CHOSEN)
            .values_list("user_id", flat=True)
        )


def shared_user_ids(document: Document) -> list[UUID]:
    """The members the letter is shared with, as the system."""
    with system_actor():
        return list(
            DocumentShare.objects.filter(document=document)
            .order_by("user_id")
            .values_list("user_id", flat=True)
        )


def set_shares(
    document: Document,
    *,
    user_ids: Collection[UUID],
    actor: AuditActor,
) -> None:
    """The letter's shares become exactly `user_ids` ("Delen met"), on any letter (R44).

    Each a current member (404 `member_not_found`). A history line and an audit row per
    added or removed share; then the readers follow. Removing one's own share is allowed:
    the caller may lose the letter (the endpoint answers `can_read` false)."""
    wanted = set(user_ids)
    with transaction.atomic():
        if wanted - _members(document.workspace_id, wanted):
            raise _member_not_found()
        private = _is_private(document)
        shown = Document.Visibility.RESTRICTED if private else Document.Visibility.WORKSPACE
        with system_actor():
            current = set(
                DocumentShare.objects.filter(document=document).values_list("user_id", flat=True)
            )
            names = dict(User.objects.filter(id__in=wanted | current).values_list("id", "name"))
            added = sorted(wanted - current)
            removed = sorted(current - wanted)
            if (added or removed) and only_through_grant(document):
                raise _grant_not_allowed()
            # A helper does not share the person's letter with himself (Thuis, where he
            # sees it anyway): the share would outlive the grant (re-review 4, minor 2).
            if actor.user_id in added and helper_of(document, actor.user_id):
                raise _grant_not_allowed()
            for user_id in added:
                DocumentShare.objects.create(
                    workspace_id=document.workspace_id,
                    document=document,
                    user_id=user_id,
                    created_by_id=actor.user_id,
                )
            DocumentShare.objects.filter(document=document, user_id__in=removed).delete()
            # A share only sent again keeps its `kept_as`: the dialog sends every current
            # share back, so that is no choice (re-review 4, I1). Only an added one is.
            for kind, ids in (
                (DocumentEvent.Kind.SHARE_ADDED, added),
                (DocumentEvent.Kind.SHARE_REMOVED, removed),
            ):
                for user_id in ids:
                    _history(
                        document,
                        kind,
                        actor_id=actor.user_id,
                        origin="user",
                        person_name=names.get(user_id, ""),
                    )
            recompute(document)
        _release_assignees(document.workspace_id, [document.id])
        for share, ids in (("added", added), ("removed", removed)):
            for user_id in ids:
                _audit_visibility(
                    document,
                    actor,
                    {"visibility": shown, "share": share, "member": names.get(user_id, "")},
                )


@contextmanager
def keep_own_access(document: Document, *, hand_over: bool = False) -> Iterator[None]:
    """409 `would_lose_access` when the current user could read the private letter before
    the block and cannot after it (PB ruling c): around an organising change of its
    addressees, outside its `addressee_scope` so the readers are recomputed first. Only
    for a private letter (S 4.9.3): handing over a letter that is not private is allowed
    (`can_read` false). A no-op for the system and the empty actor.

    A helper of the letter's persons gets 409 `grant_letter_private` instead (M9). With
    `hand_over` (the confirm) the letter's scanner who helped its person hands it over:
    the person reads it, the scanner loses it, the request succeeds (re-review 3)."""
    actor = current_actor()
    before = isinstance(actor, UUID) and can_read(document.id)
    # A helper is never made a reader of a letter that becomes private (`make_private`):
    # say why, and keep it for the person (review of PR #128, M9).
    helping = before and only_through_grant(document)
    earlier = _scopes.keeping.get(document.id)
    _scopes.keeping[document.id] = helping
    handing = hand_over and document.id not in _scopes.hand_over
    if handing:
        _scopes.hand_over.add(document.id)
    try:
        yield
    finally:
        if earlier is None:
            _scopes.keeping.pop(document.id, None)
        else:
            _scopes.keeping[document.id] = earlier
        if handing:
            _scopes.hand_over.discard(document.id)
    if before and _is_private(document) and not can_read(document.id):
        # Also when the request itself named a person who helped the caller (re-review 2
        # of PR #128, I3): asked on the letter as it is now.
        helper_now = isinstance(actor, UUID) and scanned_as_helper(document, actor)
        if hand_over and helper_now and actor == document.scanned_by_id:
            return
        if helping or helper_now:
            raise _grant_letter_private()
        raise ApiError(409, "would_lose_access", _("Dan kun je deze brief zelf niet meer lezen."))


def has_private_post(person: Person) -> bool:
    """Whether a private letter is on this person's (or department's) name; as the system."""
    with system_actor():
        return Document.objects.filter(
            workspace_id=person.workspace_id,
            visibility=Document.Visibility.RESTRICTED,
            addressee_ids__contains=[person.id],
        ).exists()


def _private_reader_rows() -> QuerySet[DocumentReader]:
    """Non-emergency, unexpired reader rows on private letters (the current workspace)."""
    return DocumentReader.objects.filter(
        reason__in=_NON_EMERGENCY, document__visibility=Document.Visibility.RESTRICTED
    ).filter(Q(expires_at__isnull=True) | Q(expires_at__gt=timezone.now()))


def reads_private_post(user_id: UUID) -> bool:
    """Whether the user reads a private letter of the current workspace (not by emergency
    access); as the system."""
    with system_actor():
        return _private_reader_rows().filter(user_id=user_id).exists()


def private_post_readers() -> set[UUID]:
    """The users who read a private letter of the current workspace; one query."""
    with system_actor():
        return set(_private_reader_rows().values_list("user_id", flat=True).distinct())


def forget_member(workspace_id: UUID, user_id: UUID) -> None:
    """A member leaves: their reader rows, shares, department memberships and read marks
    ("Ongelezen", navigation S 6.3) in this workspace go, as the system. Nothing else
    changes: the readers of every letter are then the old ones without this user."""
    from apps.tasks.models import TaskSnooze  # imported here: tasks reads letters through here

    with transaction.atomic(), system_actor():
        DocumentReadMark.objects.filter(workspace_id=workspace_id, user_id=user_id).delete()
        DocumentReader.objects.filter(workspace_id=workspace_id, user_id=user_id).delete()
        DocumentShare.objects.filter(workspace_id=workspace_id, user_id=user_id).delete()
        DepartmentMember.objects.filter(workspace_id=workspace_id, user_id=user_id).delete()
        # Their snoozes ("uitgesteld tot") are theirs alone and go with them.
        TaskSnooze.objects.filter(workspace_id=workspace_id, user_id=user_id).delete()


def record_grant(person: Person, *, grantee: User, actor_user_id: UUID | None) -> int:
    """Someone was given sight of the person's private post (linked, or added to the
    department): an `access_granted` line on each of its private letters, which its
    readers see. The number of letters."""
    with transaction.atomic(), system_actor():
        documents = list(
            Document.objects.filter(
                workspace_id=person.workspace_id,
                visibility=Document.Visibility.RESTRICTED,
                addressee_ids__contains=[person.id],
            ).order_by("id")
        )
        for document in documents:
            _history(
                document,
                DocumentEvent.Kind.ACCESS_GRANTED,
                actor_id=actor_user_id,
                origin="user",
                person=person,
                note=grantee.name,
            )
        return len(documents)


EMERGENCY_HOURS = 1
REASON_MIN = 10
# The audit log cuts strings at 200: the whole reason stays readable there.
REASON_MAX = 200


@dataclass(frozen=True)
class EmergencyResult:
    opened_count: int
    expires_at: datetime


def open_emergency(
    *, workspace: Workspace, person: Person, actor: AuditActor, reason: str
) -> EmergencyResult:
    """Emergency access (S 4.7, D 8.5, PB T20): the admin reads, for one hour, every letter
    on the person's or department's name they cannot see now, private or not.

    409 `emergency_access_off` before anything else when the workspace has it off; the
    reason, BSN-masked and trimmed, is 10 to 200 characters (422). As the system: an
    `emergency` reader row per letter (renewed when there is one), a history line with the
    reason on each, one audit row; the person's account or the department's members get
    a notice when something opened. Read-only: see `require_editable`."""
    from apps.accounts.notices import notify  # accounts imports this module's callers

    if not Workspace.objects.filter(id=workspace.id, emergency_access=True).exists():
        raise ApiError(409, "emergency_access_off", _("Noodtoegang staat uit in deze werkruimte."))
    reason = mask_bsns(reason).strip()
    if not REASON_MIN <= len(reason) <= REASON_MAX:
        raise ApiError(
            422,
            "validation_error",
            _("Geef een reden van %(min)d tot %(max)d tekens.")
            % {"min": REASON_MIN, "max": REASON_MAX},
        )
    if actor.user_id is None:
        raise RuntimeError("Emergency access is opened by a member.")
    admin_id = actor.user_id
    expires_at = timezone.now() + timedelta(hours=EMERGENCY_HOURS)
    with transaction.atomic():
        lock_own_membership(workspace.id, admin_id)
        with system_actor():
            on_name = list(
                Document.objects.filter(
                    workspace_id=workspace.id, addressee_ids__contains=[person.id]
                )
                .filter(LIVE)
                .order_by("id")
            )
            # An hour already running is renewed: only regular sight counts as seeing.
            seen = regular_viewers([d.id for d in on_name])
            opened = [d for d in on_name if admin_id not in seen.get(d.id, frozenset())]
            for document in opened:
                DocumentReader.objects.update_or_create(
                    document=document,
                    user_id=admin_id,
                    reason=DocumentReader.Reason.EMERGENCY,
                    defaults={"workspace_id": workspace.id, "expires_at": expires_at},
                )
                _history(
                    document,
                    DocumentEvent.Kind.EMERGENCY_OPENED,
                    actor_id=admin_id,
                    origin="user",
                    note=reason,
                )
        record(
            AuditCode.EMERGENCY_ACCESS_USED,
            actor=actor,
            target=AuditTarget(TargetKind.PERSON, person.id, person.display_name),
            workspace_id=workspace.id,
            values={"reason": reason, "document_count": len(opened)},
        )
        if opened:
            concerned = (
                [person.user_id]
                if person.user_id is not None
                else list(
                    DepartmentMember.objects.filter(department=person).values_list(
                        "user_id", flat=True
                    )
                )
            )
            for user in User.objects.filter(id__in=concerned):
                notify(
                    user,
                    "emergency_access_used",
                    actor_name=actor.name,
                    values={"person": person.display_name, "count": str(len(opened))},
                    workspace_id=workspace.id,
                )
    return EmergencyResult(opened_count=len(opened), expires_at=expires_at)


def end_emergency_access(workspace_id: UUID) -> int:
    """Emergency access was switched off: every running hour ends now, in the caller's
    transaction, and an assignment that rested on it goes. The number of rows removed."""
    with workspace_context(workspace_id, actor=SYSTEM), transaction.atomic():
        removed, _rows = DocumentReader.objects.filter(
            workspace_id=workspace_id, reason=DocumentReader.Reason.EMERGENCY
        ).delete()
        if removed:
            _release_assignees(workspace_id, None)
        return removed


def _sees_without_emergency(document: Document, user_id: UUID) -> bool:
    """Whether the user would see the letter without their emergency rows: the rows are
    taken away inside a savepoint that is rolled back, and the policy's own condition
    asked (`viewers`)."""
    with transaction.atomic(), system_actor():
        DocumentReader.objects.filter(
            document=document, user_id=user_id, reason=DocumentReader.Reason.EMERGENCY
        ).delete()
        seen = user_id in viewers([document.id]).get(document.id, frozenset())
        transaction.set_rollback(True)
    return seen


def _has_emergency(document: Document, user_id: UUID) -> bool:
    with system_actor():
        return DocumentReader.objects.filter(
            document=document,
            user_id=user_id,
            reason=DocumentReader.Reason.EMERGENCY,
            expires_at__gt=timezone.now(),
        ).exists()


# Reader rows that never make a letter editable: emergency access reads (PB decision 10),
# and a `see` grant reads (spec 2026-12-09 S 4.3). `grant_see` rows come with private post in
# a grant (a later slice); the name is fixed here so the question is right from the start.
_READ_ONLY_REASONS: Final = ("grant_see", "emergency")
# Reader rows that come from someone's grant, and emergency access: neither is the member's
# own sight of a letter (`only_through_grant`).
_GRANT_REASONS: Final = ("grant_see", "grant_handle")
_EMERGENCY: Final = ("emergency",)


def _condition_for(
    *, my_ids_function: str, excluded: tuple[str, ...], scanner_arm: bool = True
) -> str:
    """The policy's own condition for the user `u.uid`, with another "my post" function and
    without some reader rows (`visibility_sql.document_condition`). Fixed fragments only.

    Wrapped in `COALESCE(..., false)`: the condition can be NULL (a letter not `done`
    without a scanner makes the scanner arm NULL), and a policy reads NULL as "not
    seen". Unwrapped, `NOT (NULL)` stays NULL and a combined question would answer
    nothing where it must answer "yes, only through a grant"."""
    return (
        "COALESCE(("
        + document_condition(
            user="u.uid",
            sees_all="public.brievie_sees_all_post(u.uid)",
            my_ids=f"public.{my_ids_function}(u.uid)",
            sorts="public.brievie_actor_sorts_post(u.uid)",
            covered="public.brievie_covered_post_ids()",
            table="d",
            reader_reasons_excluded=excluded,
            scanner_arm=scanner_arm,
        )
        + "), false)"
    )


# May edit (before the former-helper rule below): own post and the post of persons who gave
# a `handle` grant (spec 2026-12-09 S 4.3, plan Task 12), never a `see` grant, without the
# reader rows that only read.
_EDITABLE_ANY_SCAN: Final = _condition_for(
    my_ids_function="brievie_handle_post_ids", excluded=_READ_ONLY_REASONS
)
_EDITABLE_NOT_SCANNING: Final = _condition_for(
    my_ids_function="brievie_handle_post_ids", excluded=_READ_ONLY_REASONS, scanner_arm=False
)
# Sees it without emergency access, grants included.
_SEEN_WITHOUT_EMERGENCY: Final = _condition_for(
    my_ids_function="brievie_my_post_ids", excluded=_EMERGENCY
)
# Sees it as their own: no grant, no grant reader row, no emergency access.
_SEEN_AS_OWN: Final = _condition_for(
    my_ids_function="brievie_own_post_ids", excluded=(*_GRANT_REASONS, *_EMERGENCY)
)
# The same, by another right than having scanned it (review of PR #128, I2).
_OWN_NOT_SCANNING: Final = _condition_for(
    my_ids_function="brievie_own_post_ids",
    excluded=(*_GRANT_REASONS, *_EMERGENCY),
    scanner_arm=False,
)
# One of its persons ever gave the user a grant: open, paused or ended, any level (re-review
# of PR #128, I1 and minor 3). A helper is a helper for good: the end of the grant gives no
# scanner's rights back. The addressee column and the links, so a confirm that sets the
# addressees in the same request is not missed (I2). Asked as the system.
_HELPED_FOR: Final = helped_for_sql(user="u.uid", table="d")
# Owns the letter. Scanning it counts only for someone who never helped one of its
# persons: a helper who scans for the person, or gets the review back, also after the
# grant's end, has no scanner's rights on the person's post.
_OWNS: Final = f"(({_OWN_NOT_SCANNING}) OR (({_SEEN_AS_OWN}) AND NOT ({_HELPED_FOR})))"
# A former helper: one of the letter's persons once gave the user a grant, and none of them
# is in their "my post" now (the grant ended or paused). Only to take away.
_FORMER_HELPER: Final = (
    f"(({_HELPED_FOR}) AND NOT COALESCE(d.addressee_ids OPERATOR(pg_catalog.&&)"
    " public.brievie_my_post_ids(u.uid), false))"
)
# May edit. Having scanned a letter that is not done yet counts, but not for a former helper
# of one of its persons (security review of 0.9.0, K2): the end of a grant ends the right to
# confirm, label or change the payment of a letter they scanned for the person and left in
# review, and their tasks on it are released (`editors`). A helper whose grant is open keeps
# the review of their own scan (spec 2026-12-09 S 4.3, S 4.7).
_EDITABLE: Final = (
    f"(({_EDITABLE_NOT_SCANNING}) OR (({_EDITABLE_ANY_SCAN}) AND NOT {_FORMER_HELPER}))"
)


# The letter's row with `addressee_ids` read from its links: inside an `addressee_scope`
# the column is synced only at its end (re-review 2 of PR #128, I3). Every column the
# conditions name. Fixed SQL.
_FRESH_ROW: Final = (
    "(SELECT d0.id, d0.workspace_id, d0.visibility, d0.status, d0.scanned_by_id,"
    " ARRAY(SELECT a.person_id FROM public.documents_documentaddressee a"
    " WHERE a.document_id = d0.id ORDER BY a.person_id) AS addressee_ids"
    " FROM public.documents_document d0 WHERE d0.id = %s)"
)


def _ask(document_id: UUID, user_id: UUID, expression: str, *, fresh: bool = False) -> bool | None:
    """One question about one letter and one user, in one query, as the system (the
    condition alone decides, for `user_id`). None when the letter is not there or the
    database fails: the caller fails closed. Its own savepoint, so a failure does not
    poison the caller's transaction."""
    try:
        with transaction.atomic(), system_actor(), connection.cursor() as c:
            source = _FRESH_ROW if fresh else "public.documents_document"
            params = [document_id, user_id, document_id] if fresh else [user_id, document_id]
            c.execute(
                f"SELECT {expression} FROM {source} d"  # noqa: S608 - fixed fragments
                " CROSS JOIN (SELECT %s::uuid AS uid) u WHERE d.id = %s",
                params,
            )
            row = c.fetchone()
    except DatabaseError as error:
        # Two changes met (a deadlock, a serialization failure): not a "no", but "try
        # again", which the API answers as 409 `try_again` (security review of PR #124,
        # M5). Anything else fails closed.
        if is_try_again(error):
            raise
        logger.warning("A visibility question about a letter failed; answered closed.")
        return None
    return None if row is None else bool(row[0])


def editable_by(document_id: UUID, user_id: UUID) -> bool:
    """Whether `user_id` may change the letter (spec 2026-12-09 S 4.3): the policy's
    condition with `brievie_handle_post_ids` (own post and `handle` grants, never `see`)
    and without the reader rows that only read (`grant_see`, `emergency`). Not the role
    (`can_edit` adds it), and not what a grant never allows (`require_not_through_grant`).
    False on any database error."""
    return _ask(document_id, user_id, _EDITABLE) is True


def can_edit(document: Document, user: User) -> bool:
    """S 4.9.3 and spec 2026-12-09 S 4.3: a member or admin who reads the letter by their
    own rights, not only through emergency access (read-only, PB decision 10) or a `see`
    grant. One query; False on any database error."""
    membership = Membership.objects.filter(
        workspace_id=document.workspace_id, user_id=user.id
    ).first()
    if membership is None or membership.role == Membership.Role.VIEWER:
        return False
    return editable_by(document.id, user.id)


def only_through_emergency(document: Document) -> bool:
    """Whether the current user sees the letter only through emergency access (the system
    never does). The caller found the letter as the user already."""
    actor = current_actor()
    if not isinstance(actor, UUID) or not _has_emergency(document, actor):
        return False
    return not _sees_without_emergency(document, actor)


def only_through_grant(document: Document) -> bool:
    """Whether the current user sees the letter only through someone's grant (spec
    2026-12-09 S 4.3, question 2): they see it without emergency access, but not as their
    own (no grant, no grant reader row, no emergency). The system never does. Fails closed:
    True on a database error, so a never-action is refused.

    Emergency access stays out of both sides: a letter read only through emergency access is
    `only_through_emergency`, with its own answer."""
    actor = current_actor()
    if not isinstance(actor, UUID):
        return False
    answer = _ask(document.id, actor, f"({_SEEN_WITHOUT_EMERGENCY}) AND NOT {_OWNS}", fresh=True)
    return answer is not False


def owns_without_scanning(document_id: UUID, user_id: UUID) -> bool:
    """Whether `user_id` owns the letter by another right than having scanned it (no grant,
    no emergency). False on a database error. `reopenDocument` through a grant asks it of
    the scanner: a review back must not give a scanner sight that is not theirs."""
    return _ask(document_id, user_id, _OWN_NOT_SCANNING) is True


def _persons_on(document: Document) -> list[UUID]:
    """The letter's persons: its links and its column (inside an `addressee_scope` the
    column follows only at the end), as the system."""
    with system_actor():
        linked = set(
            DocumentAddressee.objects.filter(document_id=document.id).values_list(
                "person_id", flat=True
            )
        )
    return sorted(linked | set(document.addressee_ids))


def _admins(workspace_id: UUID) -> list[UUID]:
    return sorted(
        Membership.objects.filter(
            workspace_id=workspace_id, role=Membership.Role.ADMIN
        ).values_list("user_id", flat=True)
    )


def helper_of(document: Document, user_id: UUID) -> bool:
    """Whether `user_id` is, on this letter, someone a person on it ever gave a grant
    (`post_grants.ever_granted`, any state or level), and not an admin, and none of its
    persons is their own (their person, a department they are in, a person they manage).
    Where everyone sees all post the policy cannot tell a helper from an owner; this can
    (re-review 3 of PR #128, I1). Only to take away."""
    from apps.people.post_grants import ever_granted

    persons = _persons_on(document)
    if not persons or not ever_granted(document.workspace_id, user_id, persons):
        return False
    with system_actor():
        if Membership.objects.filter(
            workspace_id=document.workspace_id, user_id=user_id, role=Membership.Role.ADMIN
        ).exists():
            return False
        own = (
            Person.objects.filter(id__in=persons)
            .filter(Q(user_id=user_id) | Q(user__isnull=True, managed_by_id=user_id))
            .exists()
            or DepartmentMember.objects.filter(department_id__in=persons, user_id=user_id).exists()
        )
    return not own


def scanned_as_helper(document: Document, user_id: UUID) -> bool:
    """Whether `user_id` holds, or held, a grant from one of the letter's persons
    (`post_grants.ever_granted`, the definition of `_HELPED_FOR`): as the letter's scanner
    they are then never made its reader when it becomes private. The scanner of a letter
    that is not on a person who helped them keeps it, as before.

    The persons are the column and the links: inside a confirm the column is synced only
    when its `addressee_scope` ends, the links at once (re-review of PR #128, I2)."""
    from apps.people.post_grants import ever_granted

    persons = _persons_on(document)
    return ever_granted(document.workspace_id, user_id, persons)


def _columns_condition(*, my_ids: str, excluded: tuple[str, ...], scanner_arm: bool = True) -> str:
    """The policy's condition for the user in the row `u` (columns `uid`, `sees_all`,
    `sorts`, the "my post" column `my_ids` names) and `c.covered`, as `_condition_for`
    says it with the helper calls. The helpers run once per user in a MATERIALIZED `u`,
    never once per letter (re-review of PR #124, N3; as `viewer_pairs_sql`)."""
    return (
        "COALESCE(("
        + document_condition(
            user="u.uid",
            sees_all="u.sees_all",
            my_ids=f"u.{my_ids}",
            sorts="u.sorts",
            covered="c.covered",
            table="d",
            reader_reasons_excluded=excluded,
            scanner_arm=scanner_arm,
        )
        + "), false)"
    )


# The helpers once per user (`x.uid`) and once for the workspace: the facts the batch
# questions below ask the condition with. Fixed SQL.
_USER_FACTS: Final = (
    "u AS MATERIALIZED (SELECT x.uid,"  # noqa: S608 - fixed fragments
    " public.brievie_sees_all_post(x.uid) AS sees_all,"
    " public.brievie_my_post_ids(x.uid) AS my_ids,"
    " public.brievie_own_post_ids(x.uid) AS own_ids,"
    " public.brievie_handle_post_ids(x.uid) AS handle_ids,"
    " public.brievie_actor_sorts_post(x.uid) AS sorts,"
    f" {helped_person_ids_sql('x.uid')} AS helped_ids"
    " FROM (SELECT DISTINCT pg_catalog.unnest(%s::uuid[]) AS uid) x),"
    " c AS MATERIALIZED (SELECT public.brievie_covered_post_ids() AS covered)"
)
_OWN_EXCLUDED: Final = (*_GRANT_REASONS, *_EMERGENCY)
# As `_HELPED_FOR`, on the columns: the column only (the batch never runs inside a confirm).
_HELPED_FOR_COLUMNS: Final = "COALESCE(d.addressee_ids OPERATOR(pg_catalog.&&) u.helped_ids, false)"
# As `_OWNS` (`only_through_grant`), on the columns.
_ONLY_THROUGH_GRANT_COLUMNS: Final = (
    f"({_columns_condition(my_ids='my_ids', excluded=_EMERGENCY)})"
    f" AND NOT (({_columns_condition(my_ids='own_ids', excluded=_OWN_EXCLUDED, scanner_arm=False)})"
    f" OR (({_columns_condition(my_ids='own_ids', excluded=_OWN_EXCLUDED)})"
    f" AND NOT {_HELPED_FOR_COLUMNS}))"
)
# As `_EDITABLE` (and `_FORMER_HELPER`), on the columns.
_FORMER_HELPER_COLUMNS: Final = (
    f"({_HELPED_FOR_COLUMNS}"
    " AND NOT COALESCE(d.addressee_ids OPERATOR(pg_catalog.&&) u.my_ids, false))"
)
_EDITABLE_COLUMNS: Final = (
    f"(({_columns_condition(my_ids='handle_ids', excluded=_READ_ONLY_REASONS, scanner_arm=False)})"
    f" OR (({_columns_condition(my_ids='handle_ids', excluded=_READ_ONLY_REASONS)})"
    f" AND NOT {_FORMER_HELPER_COLUMNS}))"
)


def has_grant_sight(user_id: UUID) -> bool:
    """Whether a grant gives, or gave, `user_id` anything in the current workspace: a
    person in their "my post" that is not their own, an unexpired grant reader row, or any
    grant ever given to them (`_HELPED_FOR`: a former helper's scan stays the person's).
    One query, as the system. False means no letter is seen only through a grant, so the
    batch question needs no pass over the letters."""
    with system_actor(), connection.cursor() as c:
        c.execute(
            "SELECT EXISTS (SELECT pg_catalog.unnest(public.brievie_my_post_ids(%s))"  # noqa: S608
            " EXCEPT SELECT pg_catalog.unnest(public.brievie_own_post_ids(%s)))"
            " OR EXISTS (SELECT 1 FROM public.documents_documentreader r"
            " WHERE r.user_id = %s AND r.reason = ANY(%s::text[])"
            " AND (r.expires_at IS NULL OR r.expires_at > pg_catalog.now()))"
            f" OR {ever_granted_any_sql('%s')}",
            [user_id, user_id, user_id, list(_GRANT_REASONS), user_id],
        )
        row = c.fetchone()
    return bool(row and row[0])


def grant_only_ids(user_id: UUID, document_ids: Collection[UUID] | None = None) -> frozenset[UUID]:
    """The letters of the current workspace (or of `document_ids`) that `user_id` sees only
    through someone's grant (the question of `only_through_grant`, for many letters at
    once), as the system. For what must never be kept, the admin's "Alles exporteren"
    (security review of PR #124, I3), and for `through_grant` on tasks. Without any grant
    sight, no pass over the letters. A database error is raised: the caller fails, it never
    widens."""
    if document_ids is not None and not document_ids:
        return frozenset()
    if not has_grant_sight(user_id):
        return frozenset()
    among = "" if document_ids is None else " AND d.id = ANY(%s::uuid[])"
    params: list[list[UUID]] = [[user_id]]
    if document_ids is not None:
        params.append(list(document_ids))
    with system_actor(), connection.cursor() as c:
        c.execute(
            f"WITH {_USER_FACTS}"  # noqa: S608 - fixed fragments
            " SELECT d.id FROM public.documents_document d CROSS JOIN u CROSS JOIN c"
            f" WHERE ({_ONLY_THROUGH_GRANT_COLUMNS}){among}",
            params,
        )
        return frozenset(row[0] for row in c.fetchall())


def editors(document_ids: Collection[UUID]) -> dict[UUID, frozenset[UUID]]:
    """Every current member who reads each letter by their own right (`editable_by`: not
    only through emergency access or a `see` grant), as the system. Who may be given a
    task, and keep it (security review of PR #124, I4). Not the role: the callers leave
    out viewers themselves. The helpers run once per member (N3)."""
    seen = viewers(document_ids)
    pairs = [(d, u) for d, users in seen.items() for u in users]
    if not pairs:
        return {d: frozenset() for d in seen}
    with system_actor(), connection.cursor() as c:
        c.execute(
            f"WITH {_USER_FACTS}"  # noqa: S608 - fixed fragments
            " SELECT d.id, u.uid FROM public.documents_document d"
            " JOIN ROWS FROM (pg_catalog.unnest(%s::uuid[]), pg_catalog.unnest(%s::uuid[]))"
            " AS p(did, uid) ON p.did = d.id"
            " JOIN u ON u.uid = p.uid CROSS JOIN c"
            f" WHERE {_EDITABLE_COLUMNS}",
            [[u for _d, u in pairs], [d for d, _u in pairs], [u for _d, u in pairs]],
        )
        found: dict[UUID, set[UUID]] = {d: set() for d in seen}
        for document_id, user_id in c.fetchall():
            found[document_id].add(user_id)
    return {d: frozenset(users) for d, users in found.items()}


def require_not_through_grant(document: Document) -> None:
    """403 `grant_not_allowed` when the current user sees the letter only through
    someone's grant: no "Delen met" (also not with themselves), no private or public, no
    addressees, no trash or purge, no AI retry. What a grant opens is never passed on or
    kept after its end. Called before `require_editable` by every such action."""
    if only_through_grant(document):
        raise _grant_not_allowed()


def require_editable(document: Document) -> None:
    """403 `emergency_read_only` when the current user sees the letter only through
    emergency access: no organising, sharing, publishing, confirming, retrying or task
    change, so an hour's access can never be kept or the letter sent to the AI again.
    403 `grant_read_only` when they read it by no right of their own (a `see` grant, spec
    2026-12-09 S 4.3; also on a database error). A no-op for the system. The caller found
    the letter as the user already."""
    if only_through_emergency(document):
        raise ApiError(
            403, "emergency_read_only", _("Met noodtoegang kun je deze brief alleen lezen.")
        )
    actor = current_actor()
    if isinstance(actor, UUID) and not editable_by(document.id, actor):
        raise ApiError(403, "grant_read_only", _("Je mag deze brief alleen bekijken."))


def regular_viewers(document_ids: Collection[UUID]) -> dict[UUID, frozenset[UUID]]:
    """`viewers` without emergency access: who reads each letter by the switches, links,
    departments, scanning and shares. The emergency rows are taken away inside a savepoint
    that is rolled back, so the condition stays the policy's own. For what lasts beyond an
    emergency hour (an assignment) and for what that hour opens."""
    ids = list(dict.fromkeys(document_ids))
    if not ids:
        return {}
    with transaction.atomic(), system_actor():
        DocumentReader.objects.filter(
            document_id__in=ids, reason=DocumentReader.Reason.EMERGENCY
        ).delete()
        seen = viewers(ids)
        transaction.set_rollback(True)
    return seen


@dataclass(frozen=True)
class VisibilityCheck:
    addressee_ids_fixed: int
    reader_rows_fixed: int
    # Assignments taken back because the assignee may no longer read the letter.
    assignments_released: int = 0


_REPAIR_ADDRESSEE_IDS = (
    "UPDATE documents_document d SET addressee_ids = s.ids"
    " FROM (SELECT d2.id, COALESCE(array_agg(a.person_id ORDER BY a.person_id)"
    " FILTER (WHERE a.person_id IS NOT NULL), '{}') AS ids"
    " FROM documents_document d2"
    " LEFT JOIN documents_documentaddressee a ON a.document_id = d2.id"
    " GROUP BY d2.id) s"
    " WHERE s.id = d.id AND d.addressee_ids IS DISTINCT FROM s.ids"
)


def verify_visibility(workspace_id: UUID) -> VisibilityCheck:
    """Repair the workspace's derived visibility, as the system: every `addressee_ids`
    that differs from the links, expired emergency rows and shares of former members
    removed, and the reader rows of every letter that has any. Counts only."""
    with transaction.atomic(), system_actor():
        with connection.cursor() as c:
            c.execute(_REPAIR_ADDRESSEE_IDS)
            fixed_ids = c.rowcount
        DocumentReader.objects.filter(
            reason=DocumentReader.Reason.EMERGENCY, expires_at__lte=timezone.now()
        ).delete()
        members = Membership.objects.filter(workspace_id=workspace_id).values("user_id")
        DocumentShare.objects.exclude(user_id__in=members).delete()
        documents = (
            Document.objects.filter(
                Q(visibility=Document.Visibility.RESTRICTED)
                | Q(shares__isnull=False)
                | Q(readers__reason__in=_NON_EMERGENCY)
            )
            .distinct()
            .order_by("id")
        )
        fixed_readers = sum(recompute(d) for d in documents)
        released = _release_assignees(workspace_id, None)
    return VisibilityCheck(
        addressee_ids_fixed=fixed_ids,
        reader_rows_fixed=fixed_readers,
        assignments_released=released,
    )


def verify_all() -> VisibilityCheck:
    """`verify_visibility` for every workspace, each in its own short transaction."""
    fixed_ids = fixed_readers = released = 0
    for workspace_id in Workspace.objects.order_by("id").values_list("id", flat=True):
        with workspace_context(workspace_id, actor=SYSTEM):
            check = verify_visibility(workspace_id)
        fixed_ids += check.addressee_ids_fixed
        fixed_readers += check.reader_rows_fixed
        released += check.assignments_released
    return VisibilityCheck(
        addressee_ids_fixed=fixed_ids,
        reader_rows_fixed=fixed_readers,
        assignments_released=released,
    )


def _readable(membership: Membership) -> QuerySet[Document]:
    """Every letter `membership`'s user may read in its workspace, in the trash or not.

    The document policies decide (S 4.1), with the request's actor; the member filter
    (S 4.9.5) only lets PostgreSQL use the indexes and changes no result. Runs only as
    that member: as the system or another user the policies would show other letters,
    so that is a programming error (fail closed). The generated search vector is not
    loaded: no reader needs it, and it is about as large as the text.
    """
    if current_actor() != membership.user_id:
        raise RuntimeError("The document seam runs only as the member it is asked for.")
    documents = Document.objects.filter(workspace_id=membership.workspace_id).defer("search_vector")
    member = member_filter()
    return documents if member is None else documents.filter(member)


def visible_documents(membership: Membership) -> QuerySet[Document]:
    """The letters `membership`'s user may see in its workspace, the trash left out.

    Every query that returns or counts letters to a user starts here or at its siblings
    (`trashed_documents` for the trash, `readable_documents` for a reference): the list,
    the inbox counts, a letter's detail, pages and history, search, and the duplicate
    pairs (shown only when both letters are readable). It runs under the caller's actor;
    the policy decides, the member filter only lets PostgreSQL use the indexes. A count
    of hidden matches is never returned. A system-side comparison (duplicate detection)
    runs inside `system_actor()` and answers the user only through these seams or
    `can_read`. `tests/test_visibility_seams.py` fails a member-facing read that does not
    start here."""
    return _readable(membership).filter(LIVE)


def readable_documents(membership: Membership) -> QuerySet[Document]:
    """Every letter `membership`'s user may read, the trash included: only to decide
    whether a reference to another letter (a history line's `related_document`) may be
    shown. Lists and detail start from `visible_documents`."""
    return _readable(membership)


def trashed_documents(membership: Membership) -> QuerySet[Document]:
    """The letters in the trash `membership`'s user may see, on the same rights as
    `visible_documents`: the only read of the trash (list, count, restore, purge-now,
    empty). A letter whose purge started is in neither."""
    return _readable(membership).filter(trashed_at__isnull=False, purge_started_at__isnull=True)
