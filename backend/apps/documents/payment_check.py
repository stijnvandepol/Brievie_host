"""The IBAN check against earlier letters (spec S 8.3): is this the account the sender used
before? Read as the member: only letters they may see count, the trash never.

It is not a fraud check; it compares digests, never IBANs, and tells the member nothing
about letters they cannot see (a hidden letter neither confirms nor contradicts).
"""

from uuid import UUID

from apps.documents import visibility
from apps.documents.models import Document
from apps.tasks.models import Task
from apps.workspaces.models import Membership

SEEN = "seen"
FIRST = "first"
DIFFERS = "differs"


def iban_checks(membership: Membership, document: Document, tasks: list[Task]) -> dict[UUID, str]:
    """For each confirmed `pay` task of `document` with an IBAN: "seen" when a confirmed
    payment of an earlier letter (arrived before this one) of the same sender
    (case-insensitive) that the member sees used the same account, "differs" when such
    payments exist but none used it, "first" when there are none. Only earlier letters: a
    later forged letter must not put a warning on the genuine one. A letter without a sender
    compares with nothing."""
    with_iban = [t for t in tasks if t.type == Task.Type.PAY and t.iban_digest]
    sender = document.sender.strip()
    if not with_iban or not sender:
        return {}
    letters = (
        visibility.visible_documents(membership)
        .filter(sender__iexact=sender, created_at__lt=document.created_at)
        .exclude(id=document.id)
    )
    earlier = set(
        Task.objects.filter(
            workspace_id=document.workspace_id, document__in=letters, type=Task.Type.PAY
        )
        .exclude(iban_digest="")
        .values_list("iban_digest", flat=True)
    )
    return {
        task.id: FIRST if not earlier else SEEN if task.iban_digest in earlier else DIFFERS
        for task in with_iban
    }
