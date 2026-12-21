"""Which letters no AI service may read (AI privacy, PR A).

A letter kept from the AI is read as with AI off: plain reading, rules, known senders and
name matching, and nothing of the autopilot. Three reasons, in this order:

- private (`Document.Visibility.RESTRICTED`): never to a service outside the own network;
  a local service may read it;
- marked "niet naar AI" (`Document.never_to_ai`): no service at all;
- a label marked "nooit naar AI" (`Label.never_to_ai`) on the letter: no service at all.

The pipeline asks when the reading starts, under the letter's row lock, and once more just
before the request: who may see a letter, and its labels, can change in between.
"""

from apps.documents.models import Document, DocumentLabel
from apps.pipeline.models import AIRequestLog

Outcome = AIRequestLog.Outcome


def exclusion(document: Document, *, outside: bool) -> Outcome | None:
    """Why `document` must not go to the AI service, or None when it may. `outside`: the
    service is not on the own network (`settings_service.reads_outside`). Reads the
    letter's labels: needs the workspace's RLS context, as the system (a label link the
    letter's readers cannot see still counts)."""
    if outside and document.visibility == Document.Visibility.RESTRICTED:
        return Outcome.EXCLUDED_PRIVATE
    if document.never_to_ai:
        return Outcome.EXCLUDED_FLAG
    if DocumentLabel.objects.filter(document_id=document.id, label__never_to_ai=True).exists():
        return Outcome.EXCLUDED_LABEL
    return None
