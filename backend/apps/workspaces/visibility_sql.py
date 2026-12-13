"""The one source of "who may see this letter" in SQL (spec S 4.9).

Strings only, no Django import: the migrations (Task 7, through `rls`) and
`documents.visibility.viewers()` (Task 8) render the rule from here, so there is no
second copy of it.

The four functions read the switches, roles, sorting flags, person links and
department memberships live from their tables, for a user given as a parameter. The
policy passes the actor; `viewer_pairs_sql` passes every member of the workspace, as the
system, to answer the same question about everyone else.
"""

import re
from typing import Final

ACTOR: Final = "(SELECT public.brievie_actor_id())"

_REASON: Final = re.compile(r"^[a-z_]{1,30}$")

_WORKSPACE: Final = "NULLIF(pg_catalog.current_setting('brievie.workspace_id', true), '')::uuid"
_ATTRIBUTES: Final = "LANGUAGE sql STABLE PARALLEL SAFE SECURITY INVOKER SET search_path = ''"

# Arm 1: everyone sees all, or the user is an admin and admins read all.
_SEES_ALL: Final = f"""CREATE FUNCTION public.brievie_sees_all_post(uid uuid) RETURNS boolean
{_ATTRIBUTES}
AS $$
  SELECT COALESCE((
    SELECT w.everyone_sees_all OR (w.admins_read_all AND m.role = 'admin')
    FROM public.workspaces_workspace w
    JOIN public.workspaces_membership m ON m.workspace_id = w.id
    WHERE w.id = {_WORKSPACE}
      AND m.user_id = uid), false)
$$"""  # noqa: S608 - fixed SQL, no input

# Arms 2 and 3: the persons linked to the user, and the user's departments while on.
# As created by workspaces/0007 (before "Beheerd door"); kept for that migration only.
_MY_POST_IDS_0007: Final = f"""CREATE FUNCTION public.brievie_my_post_ids(uid uuid) RETURNS uuid[]
{_ATTRIBUTES}
AS $$
  SELECT COALESCE(pg_catalog.array_agg(id), '{{}}') FROM (
    SELECT p.id FROM public.people_person p
     WHERE p.user_id = uid AND p.kind = 'person'
    UNION ALL
    SELECT dm.department_id FROM public.people_departmentmember dm
      JOIN public.workspaces_workspace w ON w.id = dm.workspace_id
     WHERE dm.user_id = uid AND w.departments_enabled) s
$$"""  # noqa: S608 - fixed SQL, no input

# Arms 2 and 3: the persons linked to the user, the persons without an account the user
# manages ("Beheerd door", Mensen slice C), and the user's departments while on. As
# created by workspaces/0009 (before grants); kept for that migration only.
_MY_POST_IDS_0009: Final = f"""CREATE FUNCTION public.brievie_my_post_ids(uid uuid) RETURNS uuid[]
{_ATTRIBUTES}
AS $$
  SELECT COALESCE(pg_catalog.array_agg(id), '{{}}') FROM (
    SELECT p.id FROM public.people_person p
     WHERE p.user_id = uid AND p.kind = 'person'
    UNION ALL
    SELECT p.id FROM public.people_person p
     WHERE p.managed_by_id = uid AND p.user_id IS NULL AND p.kind = 'person'
    UNION ALL
    SELECT dm.department_id FROM public.people_departmentmember dm
      JOIN public.workspaces_workspace w ON w.id = dm.workspace_id
     WHERE dm.user_id = uid AND w.departments_enabled) s
$$"""  # noqa: S608 - fixed SQL, no input

# Arms 2 and 3, and the grants (spec 2026-12-09 S 5): the persons linked to the user, the
# persons without an account the user manages, the user's departments while on, and the
# persons who gave the user an active grant ("toegang tot je post"). Active: not ended, not
# suspended, and no end or an end after `now()` (the transaction's start). The end is a
# predicate here, so a grant closes at the second it passes, whatever job ran.
# The grant also holds only while the world it was given in holds (security review of
# PR #124, I1 and M7), so no service has to be remembered for sight to close:
# - on a person, never a department, and never the receiver's own;
# - a person's own grant only while the person is still linked to the giver, an admin's
#   only while the person has no account;
# - the receiver a member since before the grant (leaving and coming back by a new
#   invitation brings no old sight back).
_MY_POST_IDS: Final = f"""CREATE FUNCTION public.brievie_my_post_ids(uid uuid) RETURNS uuid[]
{_ATTRIBUTES}
AS $$
  SELECT COALESCE(pg_catalog.array_agg(id), '{{}}') FROM (
    SELECT p.id FROM public.people_person p
     WHERE p.user_id = uid AND p.kind = 'person'
    UNION ALL
    SELECT p.id FROM public.people_person p
     WHERE p.managed_by_id = uid AND p.user_id IS NULL AND p.kind = 'person'
    UNION ALL
    SELECT dm.department_id FROM public.people_departmentmember dm
      JOIN public.workspaces_workspace w ON w.id = dm.workspace_id
     WHERE dm.user_id = uid AND w.departments_enabled
    UNION ALL
    SELECT g.person_id FROM public.people_postgrant g
      JOIN public.people_person gp ON gp.id = g.person_id AND gp.kind = 'person'
     WHERE g.grantee_id = uid AND g.ended_at IS NULL AND g.suspended_at IS NULL
       AND (g.ends_at IS NULL OR g.ends_at > pg_catalog.now())
       AND gp.user_id IS DISTINCT FROM uid
       AND ((g.origin = 'person' AND gp.user_id = g.granted_by_id)
         OR (g.origin = 'admin' AND gp.user_id IS NULL))
       AND EXISTS (SELECT 1 FROM public.workspaces_membership gm
                    WHERE gm.workspace_id = g.workspace_id AND gm.user_id = uid
                      AND gm.created_at <= g.created_at)) s
$$"""  # noqa: S608 - fixed SQL, no input

# The user's own post without any grant: the body of `brievie_my_post_ids` before grants.
# No policy calls it. It answers "may edit" and "sees it only through someone's grant"
# (`documents.visibility.can_edit`, `only_through_grant`; spec S 4.3).
_OWN_POST_IDS: Final = _MY_POST_IDS_0009.replace(
    "public.brievie_my_post_ids(", "public.brievie_own_post_ids(", 1
)

# "May edit" (spec 2026-12-09 S 4.3, plan Task 12): the user's own post and the post of the
# persons who gave them a `handle` grant ("helpen"), never a `see` grant. The text of
# `brievie_my_post_ids` with one more predicate on the grant arm, so the end, the pause and
# the walls are the same text, never a second copy. No policy calls it.
_HANDLE_GRANT_ARM: Final = "g.ended_at IS NULL AND g.suspended_at IS NULL"
_HANDLE_POST_IDS: Final = _MY_POST_IDS.replace(
    "public.brievie_my_post_ids(", "public.brievie_handle_post_ids(", 1
).replace(_HANDLE_GRANT_ARM, f"{_HANDLE_GRANT_ARM} AND g.level = 'handle'", 1)

# Arm 4: addressees somebody reads through: persons with an account, and departments
# with members while departments are on. As created by workspaces/0007.
_COVERED_POST_IDS_0007: Final = f"""CREATE FUNCTION public.brievie_covered_post_ids() RETURNS uuid[]
{_ATTRIBUTES}
AS $$
  SELECT COALESCE(pg_catalog.array_agg(id), '{{}}') FROM (
    SELECT p.id FROM public.people_person p WHERE p.user_id IS NOT NULL
    UNION
    SELECT dm.department_id FROM public.people_departmentmember dm
      JOIN public.workspaces_workspace w ON w.id = dm.workspace_id
     WHERE w.departments_enabled) s
$$"""  # noqa: S608 - fixed SQL, no input

# Arm 4: addressees somebody reads through: persons with an account, persons without one
# that a member manages, and departments with members while departments are on.
_COVERED_POST_IDS: Final = f"""CREATE FUNCTION public.brievie_covered_post_ids() RETURNS uuid[]
{_ATTRIBUTES}
AS $$
  SELECT COALESCE(pg_catalog.array_agg(id), '{{}}') FROM (
    SELECT p.id FROM public.people_person p WHERE p.user_id IS NOT NULL
    UNION
    SELECT p.id FROM public.people_person p
     WHERE p.managed_by_id IS NOT NULL AND p.user_id IS NULL
    UNION
    SELECT dm.department_id FROM public.people_departmentmember dm
      JOIN public.workspaces_workspace w ON w.id = dm.workspace_id
     WHERE w.departments_enabled) s
$$"""  # noqa: S608 - fixed SQL, no input

# Arm 4: the user sorts post: flagged, or an admin while nobody is flagged.
_SORTS_POST: Final = f"""CREATE FUNCTION public.brievie_actor_sorts_post(uid uuid) RETURNS boolean
{_ATTRIBUTES}
AS $$
  SELECT COALESCE((
    SELECT m.sorts_post
        OR (m.role = 'admin' AND NOT EXISTS (
              SELECT 1 FROM public.workspaces_membership o
               WHERE o.workspace_id = m.workspace_id AND o.sorts_post))
    FROM public.workspaces_membership m
    WHERE m.workspace_id = {_WORKSPACE}
      AND m.user_id = uid), false)
$$"""  # noqa: S608 - fixed SQL, no input

DROP_VISIBILITY_FUNCTIONS: Final[list[str]] = [
    "DROP FUNCTION public.brievie_sees_all_post(uuid)",
    "DROP FUNCTION public.brievie_my_post_ids(uuid)",
    "DROP FUNCTION public.brievie_covered_post_ids()",
    "DROP FUNCTION public.brievie_actor_sorts_post(uuid)",
]


def visibility_functions_sql() -> list[str]:
    """The four `CREATE FUNCTION` statements of S 4.9.1, the user as parameter."""
    return [_SEES_ALL, _MY_POST_IDS, _COVERED_POST_IDS, _SORTS_POST]


def visibility_functions_sql_0007() -> list[str]:
    """The four functions as workspaces/0007 created them (frozen: a migration replays the
    text of its own time; the managed-post arms read a column made later)."""
    return [_SEES_ALL, _MY_POST_IDS_0007, _COVERED_POST_IDS_0007, _SORTS_POST]


def _or_replace(statement: str) -> str:
    return statement.replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def managed_post_functions_sql() -> list[str]:
    """workspaces/0009: the two helpers with the managed-post arms ("Beheerd door"), as
    0009 wrote them (frozen: the grant arm reads a table made later)."""
    return [_or_replace(_MY_POST_IDS_0009), _or_replace(_COVERED_POST_IDS)]


def managed_post_functions_reverse_sql() -> list[str]:
    """Back to the text of workspaces/0007 (the policies call the helpers: never dropped)."""
    return [_or_replace(_MY_POST_IDS_0007), _or_replace(_COVERED_POST_IDS_0007)]


DROP_OWN_POST_IDS: Final = "DROP FUNCTION public.brievie_own_post_ids(uuid)"


def grant_functions_sql() -> list[str]:
    """workspaces/0011: `brievie_my_post_ids` with the grant arm, replaced in place (same
    signature: the policies call it, and another parameter list would be a second
    overload), and the new `brievie_own_post_ids`."""
    return [_or_replace(_MY_POST_IDS), _OWN_POST_IDS]


def grant_functions_reverse_sql() -> list[str]:
    """Back to the text of workspaces/0009; `brievie_own_post_ids` goes (no policy uses it)."""
    return [_or_replace(_MY_POST_IDS_0009), DROP_OWN_POST_IDS]


DROP_HANDLE_POST_IDS: Final = "DROP FUNCTION public.brievie_handle_post_ids(uuid)"


def handle_functions_sql() -> list[str]:
    """workspaces/0012: the new `brievie_handle_post_ids` ("may edit", level `handle`)."""
    return [_HANDLE_POST_IDS]


def handle_functions_reverse_sql() -> list[str]:
    """Back to 0011: the function goes (no policy uses it)."""
    return [DROP_HANDLE_POST_IDS]


# Per member of the current workspace: the persons whose post the member sees only through
# a grant, as `brievie_my_post_ids` minus `brievie_own_post_ids`, so the mirror
# (`visibility_settings.snapshot`, `MemberFacts.granted_ids`) is the arm itself, its end,
# pause and walls included, never a second copy of them. Run as the system.
GRANTED_POST_IDS: Final = (
    "SELECT m.user_id, ARRAY("  # noqa: S608 - fixed SQL, no input
    "SELECT x FROM pg_catalog.unnest(public.brievie_my_post_ids(m.user_id)) x"
    " EXCEPT SELECT y FROM pg_catalog.unnest(public.brievie_own_post_ids(m.user_id)) y)"
    f" FROM public.workspaces_membership m WHERE m.workspace_id = {_WORKSPACE}"
)


def helped_for_sql(*, user: str, table: str) -> str:
    """Whether one of the letter's persons ever gave `user` a grant: open, paused or ended,
    any level (re-review of PR #128, I1). Read here, with the grant arm, but only to take
    away: a helper is a helper for good, so scanning gives no scanner's rights on the
    person's post, also after the end. The addressee column and the links (a confirm syncs
    the column only when its scope ends, I2). Asked as the system."""
    return (
        "EXISTS (SELECT 1 FROM public.people_postgrant g"  # noqa: S608 - fixed fragments
        f" WHERE g.workspace_id = {table}.workspace_id AND g.grantee_id = {user}"
        f" AND (g.person_id = ANY({table}.addressee_ids) OR EXISTS ("
        "SELECT 1 FROM public.documents_documentaddressee a"
        f" WHERE a.document_id = {table}.id AND a.person_id = g.person_id)))"
    )


def helped_person_ids_sql(user: str) -> str:
    """The persons who ever gave `user` a grant, as an array (the batch form of
    `helped_for_sql`, once per user). Only to take away."""
    return (
        "ARRAY(SELECT g.person_id FROM public.people_postgrant g"  # noqa: S608 - fixed
        f" WHERE g.grantee_id = {user})"
    )


def ever_granted_any_sql(user: str) -> str:
    """Whether `user` ever got any grant (the batch's early question). Only to take away."""
    return (
        "EXISTS (SELECT 1 FROM public.people_postgrant g"  # noqa: S608 - fixed
        f" WHERE g.grantee_id = {user})"
    )


# After a restore (spec 2026-12-09 B13, plan Task 17): a back-up may hold a grant that was
# ended or removed since, so every open grant pauses until the person confirms it again.
# The restore step runs these on its own connection, right after `pg_restore` and before
# any service starts, in one transaction with closing the runs. The arm reads
# `suspended_at`, so sight closes at once; the audit row and the notices follow from the
# bookkeeping job (`suspension_recorded = false`). Only takes sight away. A grant the dump
# holds paused already keeps its pause as it is (and its books), so a second restore writes
# no second audit row and sends no second notice (review of PR #130, minor 4).
#
# A dump of a Brievie without grants (0.7.0) has no table: nothing to pause.
GRANT_TABLE_PRESENT: Final = "SELECT pg_catalog.to_regclass('public.people_postgrant') IS NOT NULL"
# Per workspace, as the system (the context module's raw statement): the table's policies bind
# every role but a superuser.
GRANT_WORKSPACES: Final = "SELECT w.id FROM public.workspaces_workspace w ORDER BY w.id"
SUSPEND_OPEN_GRANTS: Final = (
    "UPDATE public.people_postgrant SET suspended_at = pg_catalog.now(),"
    " suspended_reason = 'restore', suspension_recorded = false,"
    " updated_at = pg_catalog.now()"
    " WHERE workspace_id = %s AND ended_at IS NULL AND suspended_at IS NULL"
)


def document_condition(
    *,
    user: str,
    sees_all: str,
    my_ids: str,
    sorts: str,
    covered: str,
    table: str = '"documents_document"',
    reader_reasons_excluded: tuple[str, ...] = (),
    scanner_arm: bool = True,
) -> str:
    """The S 4.9.3 condition without its leading system arm, every column qualified.

    Every argument is a fixed SQL fragment chosen by the caller in code, never user
    input: the policy passes the helper calls, `viewer_pairs_sql` the member columns.

    The reader-row arm comes last, unlike in the spec's text: PostgreSQL evaluates the
    arms of an OR in the order written, and this is the only arm that probes another
    table for every row. Last, it runs only for letters the cheap arms leave out (the
    private ones, and the ones the user does not see otherwise). Same truth table.

    `reader_reasons_excluded` leaves reader rows of those reasons out of the reader arm
    (`can_edit` and `only_through_grant` ask the condition without emergency or grant
    rows). Empty, the condition is the policy's own, byte for byte.

    `scanner_arm` False leaves out "scanned it, not done yet": `only_through_grant` asks
    whether someone owns the letter by another right than scanning it (review of PR #128,
    I2). True, the condition is the policy's own.
    """
    for reason in reader_reasons_excluded:
        if not _REASON.fullmatch(reason):
            raise ValueError(f"Not a reader reason: {reason!r}")
    excluded = (
        " AND r.reason <> ALL(ARRAY["
        + ", ".join(f"'{reason}'" for reason in reader_reasons_excluded)
        + "]::text[])"
        if reader_reasons_excluded
        else ""
    )
    scanner = (
        f" OR ({table}.scanned_by_id = {user} AND {table}.status <> 'done')" if scanner_arm else ""
    )
    return (
        f"(({table}.visibility = 'workspace' AND ("  # noqa: S608 - fixed fragments, no input
        f"{sees_all}"
        f" OR {table}.addressee_ids OPERATOR(pg_catalog.&&) {my_ids}"
        f"{scanner}"
        f" OR ({sorts} AND NOT {table}.addressee_ids OPERATOR(pg_catalog.&&) {covered})))"
        " OR EXISTS ("
        'SELECT 1 FROM "documents_documentreader" r'
        f" WHERE r.document_id = {table}.id"
        f" AND r.user_id = {user}{excluded}"
        " AND (r.expires_at IS NULL OR r.expires_at > pg_catalog.now())))"
    )


POLICY_CONDITION: Final[str] = (
    "(SELECT public.brievie_is_system()) OR ("
    + document_condition(
        user=ACTOR,
        sees_all=f"(SELECT public.brievie_sees_all_post({ACTOR}))",
        my_ids=f"(SELECT public.brievie_my_post_ids({ACTOR}))",
        sorts=f"(SELECT public.brievie_actor_sorts_post({ACTOR}))",
        covered="(SELECT public.brievie_covered_post_ids())",
    )
    + ")"
)


def viewer_pairs_sql(document_filter: str) -> str:
    """(document id, user id) for every member of the current workspace who sees it.

    `document_filter` is a fixed SQL fragment over `d` with `%s` placeholders for its
    values (never user text). Run as the system: the document policy then lets every
    row through and this condition alone decides, with each member's id as the user.

    `m` and `c` are MATERIALIZED: referenced once, PostgreSQL would otherwise inline
    them and call the helper functions (not inlinable: they `SET search_path`) once per
    letter and member instead of once per member.
    """
    if ";" in document_filter or "--" in document_filter or "/*" in document_filter:
        raise ValueError("document_filter must be one SQL fragment without comments.")
    condition = document_condition(
        user="m.user_id",
        sees_all="m.sees_all",
        my_ids="m.my_ids",
        sorts="m.sorts",
        covered="c.covered",
        table="d",
    )
    return (
        "WITH m AS MATERIALIZED ("  # noqa: S608 - fixed fragments from code, no input
        "SELECT user_id,"
        " public.brievie_sees_all_post(user_id) AS sees_all,"
        " public.brievie_my_post_ids(user_id) AS my_ids,"
        " public.brievie_actor_sorts_post(user_id) AS sorts"
        f" FROM public.workspaces_membership WHERE workspace_id = {_WORKSPACE}),"
        " c AS MATERIALIZED (SELECT public.brievie_covered_post_ids() AS covered)"
        " SELECT d.id, m.user_id FROM public.documents_document d"
        " CROSS JOIN m CROSS JOIN c"
        f" WHERE ({document_filter}) AND {condition}"
    )


def viewer_groups_sql(document_filter: str) -> str:
    """Who sees each group of alike letters: the preview's question, without a letter x member pass.

    Without reader rows, the switches decide a non-private letter's viewers from two
    things only: its `addressee_ids`, and its scanner while it is not done. Letters
    alike in both get the same viewers, so the condition runs once per group and member
    (a few thousand groups instead of every letter times every member). Rows:
    (addressee_ids, scanned_by_id, status, letters, sorted viewer ids); `scanned_by_id`
    is set only while not done, and `status` is "open" or "done" (the condition asks no
    more). A private letter's viewers come from its
    reader rows alone and do not depend on the switches, and a letter with an unexpired
    reader row is left out: ask `viewer_pairs_sql` about those one by one.

    `document_filter`: as `viewer_pairs_sql`. Run as the system.
    """
    if ";" in document_filter or "--" in document_filter or "/*" in document_filter:
        raise ValueError("document_filter must be one SQL fragment without comments.")
    condition = document_condition(
        user="m.user_id",
        sees_all="m.sees_all",
        my_ids="m.my_ids",
        sorts="m.sorts",
        covered="c.covered",
        table="g",
    )
    return (
        "WITH m AS MATERIALIZED ("  # noqa: S608 - fixed fragments from code, no input
        "SELECT user_id,"
        " public.brievie_sees_all_post(user_id) AS sees_all,"
        " public.brievie_my_post_ids(user_id) AS my_ids,"
        " public.brievie_actor_sorts_post(user_id) AS sorts"
        f" FROM public.workspaces_membership WHERE workspace_id = {_WORKSPACE}),"
        " c AS MATERIALIZED (SELECT public.brievie_covered_post_ids() AS covered),"
        " g AS (SELECT d.addressee_ids,"
        " CASE WHEN d.status <> 'done' THEN d.scanned_by_id END AS scanned_by_id,"
        " CASE WHEN d.status <> 'done' THEN 'open' ELSE 'done' END AS status,"
        " 'workspace'::text AS visibility, NULL::uuid AS id, pg_catalog.count(*) AS letters"
        " FROM public.documents_document d"
        f" WHERE ({document_filter}) AND d.visibility = 'workspace'"
        " AND NOT EXISTS (SELECT 1 FROM public.documents_documentreader r"
        " WHERE r.document_id = d.id"
        " AND (r.expires_at IS NULL OR r.expires_at > pg_catalog.now()))"
        " GROUP BY 1, 2, 3)"
        " SELECT g.addressee_ids, g.scanned_by_id, g.status, g.letters,"
        " COALESCE(pg_catalog.array_agg(m.user_id ORDER BY m.user_id)"
        f" FILTER (WHERE {condition}), '{{}}')"
        " FROM g CROSS JOIN m CROSS JOIN c"
        " GROUP BY g.addressee_ids, g.scanned_by_id, g.status, g.letters"
    )
