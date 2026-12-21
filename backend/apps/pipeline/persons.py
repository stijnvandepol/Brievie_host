"""The workspace's persons as the pipeline reads them: the ones that may be chosen, and every
one the masker must know (AI privacy, PR B2). Needs the workspace's RLS context."""

from django.db.models import QuerySet

from apps.common.privacy import holds_bsn
from apps.people.matching import PersonNames
from apps.people.models import Person
from apps.workspaces.context import current_workspace_id


def _names(rows: "QuerySet[Person]") -> list[PersonNames]:
    # Outside a workspace context RLS shows no person at all: the masker would know nobody
    # and send every name. A read without context is a bug, so it fails before anything leaves.
    if current_workspace_id() is None:
        raise RuntimeError("Reading persons needs a workspace context.")
    # A variant masked before a BSN was refused there is left out: it says nothing.
    return [
        PersonNames(person_id, (name, *(v for v in variants if not holds_bsn(v))))
        for person_id, name, variants in rows.values_list("id", "display_name", "name_variants")
    ]


def active_persons() -> list[PersonNames]:
    """The workspace's non-archived persons with every way their name is written; its
    departments only while departments are on (S 4.5: off, nobody reads through them).
    What may be chosen as an addressee, and what name matching proposes."""
    return _names(
        Person.objects.filter(archived_at__isnull=True).exclude(
            kind=Person.Kind.DEPARTMENT, workspace__departments_enabled=False
        )
    )


def every_person() -> list[PersonNames]:
    """Every person of the workspace, archived ones and departments included: whom the
    masker and the last guard must know. An ex-partner or a deceased parent who was
    archived still appears on letters, and their name must not go out (masking knows
    more, never fewer)."""
    return _names(Person.objects.all())
