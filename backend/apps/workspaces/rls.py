import re
from typing import Final

from django.db import migrations

from apps.workspaces.visibility_sql import POLICY_CONDITION

POLICY_NAME = "workspace_isolation"
SETTING_NAME = "brievie.workspace_id"

_TABLE_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")


def enable_rls(table: str) -> migrations.RunSQL:
    """Enable and force row-level security on a workspace table.

    Rows are visible and writable only when `brievie.workspace_id` equals their
    `workspace_id`. Without a context the setting is empty, NULLIF turns it into
    NULL and the comparison matches nothing, so code without a context sees zero
    rows. FORCE makes the policy bind the table owner as well.
    """
    if not _TABLE_NAME.fullmatch(table):
        raise ValueError(f"Not a plain table name: {table!r}")
    condition = f"workspace_id = NULLIF(current_setting('{SETTING_NAME}', true), '')::uuid"
    return migrations.RunSQL(
        sql=[
            f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY',
            f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY',
            f'CREATE POLICY {POLICY_NAME} ON "{table}"'
            f" USING ({condition}) WITH CHECK ({condition})",
        ],
        reverse_sql=[
            f'DROP POLICY {POLICY_NAME} ON "{table}"',
            f'ALTER TABLE "{table}" NO FORCE ROW LEVEL SECURITY',
            f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY',
        ],
    )


ACTOR_SETTING = "brievie.actor"

# PB T1. `CASE` casts only a well-formed id (an OR has no evaluation order); both are
# SECURITY INVOKER with a pinned search_path, and EXECUTE stays granted to PUBLIC so the
# app role may call them.
ACTOR_FUNCTIONS_SQL: tuple[str, ...] = (
    f"""CREATE FUNCTION public.brievie_actor_id() RETURNS uuid
LANGUAGE sql STABLE PARALLEL SAFE SET search_path = ''
AS $$
  SELECT CASE
    WHEN pg_catalog.current_setting('{ACTOR_SETTING}', true)
         ~ '^[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}$'
    THEN pg_catalog.current_setting('{ACTOR_SETTING}', true)::uuid
  END
$$""",
    f"""CREATE FUNCTION public.brievie_is_system() RETURNS boolean
LANGUAGE sql STABLE PARALLEL SAFE SET search_path = ''
AS $$
  SELECT COALESCE(pg_catalog.current_setting('{ACTOR_SETTING}', true), '') = 'system'
$$""",
)


def actor_functions() -> migrations.RunSQL:
    """`brievie_actor_id()` (a user actor's id, else NULL) and `brievie_is_system()`."""
    return migrations.RunSQL(
        sql=ACTOR_FUNCTIONS_SQL,
        reverse_sql=[
            "DROP FUNCTION public.brievie_actor_id()",
            "DROP FUNCTION public.brievie_is_system()",
        ],
    )


# The second layer (plan Task 7, S 4.9.3): restrictive policies that narrow what the
# workspace policy lets through. Restrictive policies are ANDed with the permissive
# `workspace_isolation`; INSERT (without RETURNING) checks only the latter.
VISIBILITY_POLICIES: Final = (
    "document_visibility",
    "document_visibility_update",
    "document_visibility_delete",
)
READER_POLICY: Final = "reader_scope"
READ_MARK_POLICY: Final = "read_mark_own"
_COMMANDS: Final = ("SELECT", "UPDATE", "DELETE")


def _checked(table: str) -> str:
    if not _TABLE_NAME.fullmatch(table):
        raise ValueError(f"Not a plain table name: {table!r}")
    return table


def _restrictive(table: str, condition: str) -> migrations.RunSQL:
    """The three restrictive policies with one condition. No WITH CHECK, deliberately:
    PostgreSQL then checks an UPDATE's new row with the same USING condition, so a write
    that would hide the row from the actor fails with 42501 instead of passing."""
    return migrations.RunSQL(
        sql=[
            f'CREATE POLICY {name} ON "{table}" AS RESTRICTIVE FOR {command} USING ({condition})'
            for name, command in zip(VISIBILITY_POLICIES, _COMMANDS, strict=True)
        ],
        reverse_sql=[f'DROP POLICY {name} ON "{table}"' for name in VISIBILITY_POLICIES],
    )


def document_visibility_policy() -> migrations.RunSQL:
    """Who sees, updates and deletes a letter: `visibility_sql.POLICY_CONDITION`."""
    return _restrictive("documents_document", POLICY_CONDITION)


def restrict_to_visible_documents(table: str, *, nullable: bool = False) -> migrations.RunSQL:
    """A row with a letter follows its letter: visible, updatable and deletable only when
    the letter is (the document policy runs inside the EXISTS)."""
    table = _checked(table)
    condition = (
        'EXISTS (SELECT 1 FROM "documents_document" d'  # noqa: S608 - checked table name
        f' WHERE d.id = "{table}".document_id)'
    )
    if nullable:
        condition = f'"{table}".document_id IS NULL OR {condition}'
    return _restrictive(table, condition)


def restrict_to_visible_document_pair(table: str) -> migrations.RunSQL:
    """A pair of letters (`first_id`, `second_id`) is visible, updatable and deletable
    only for an actor who reads both letters (the document policy runs inside each
    EXISTS; the system reads all)."""
    table = _checked(table)
    condition = (
        'EXISTS (SELECT 1 FROM "documents_document" d'  # noqa: S608 - checked table name
        f' WHERE d.id = "{table}".first_id)'
        ' AND EXISTS (SELECT 1 FROM "documents_document" d'
        f' WHERE d.id = "{table}".second_id)'
    )
    return _restrictive(table, condition)


def restrict_reader_rows() -> migrations.RunSQL:
    """A user sees their own reader rows; only the system writes them. No child policy on
    this table: the document policy reads it, and a policy back to the document would
    be a circle."""
    return migrations.RunSQL(
        sql=[
            f'CREATE POLICY {READER_POLICY} ON "documents_documentreader" AS RESTRICTIVE FOR ALL'
            " USING ((SELECT public.brievie_is_system())"
            " OR user_id = (SELECT public.brievie_actor_id()))"
            " WITH CHECK ((SELECT public.brievie_is_system()))"
        ],
        reverse_sql=[f'DROP POLICY {READER_POLICY} ON "documents_documentreader"'],
    )


def own_rows_policy(table: str, name: str) -> migrations.RunSQL:
    """A user reads and writes only their own rows (`user_id`), the system all of the
    workspace: a restrictive policy for every command, so it narrows whatever else the
    table allows (navigation spec S 5: the read marks)."""
    table = _checked(table)
    if not _TABLE_NAME.fullmatch(name):
        raise ValueError(f"Not a plain policy name: {name!r}")
    condition = (
        "(SELECT public.brievie_is_system())"
        f' OR "{table}".user_id = (SELECT public.brievie_actor_id())'
    )
    return migrations.RunSQL(
        sql=[
            f'CREATE POLICY {name} ON "{table}" AS RESTRICTIVE FOR ALL'
            f" USING ({condition}) WITH CHECK ({condition})"
        ],
        reverse_sql=[f'DROP POLICY {name} ON "{table}"'],
    )


# S 4.9.3: a task without a letter is seen by the system, whoever sees all post, its
# assignee and its maker (R39); a task on a letter follows the letter.
TASK_CONDITION: Final = (
    'CASE WHEN "tasks_task".document_id IS NULL THEN'
    " (SELECT public.brievie_is_system())"
    " OR (SELECT public.brievie_sees_all_post((SELECT public.brievie_actor_id())))"
    ' OR "tasks_task".assigned_to_id = (SELECT public.brievie_actor_id())'
    ' OR "tasks_task".created_by_id = (SELECT public.brievie_actor_id())'
    ' ELSE EXISTS (SELECT 1 FROM "documents_document" d WHERE d.id = "tasks_task".document_id)'
    " END"
)


def task_visibility_policy() -> migrations.RunSQL:
    return _restrictive("tasks_task", TASK_CONDITION)


TASK_SNOOZE_POLICY: Final = "task_snooze_own"

# "Toegang tot je post" (spec 2026-12-09 S 5): who reads a grant, and that only the system
# writes one. Restrictive, one per command, so the grantee cannot delete their own row.
POST_GRANT_READ_POLICY: Final = "post_grant_read"
POST_GRANT_INSERT_POLICY: Final = "post_grant_insert"
POST_GRANT_UPDATE_POLICY: Final = "post_grant_update"
POST_GRANT_DELETE_POLICY: Final = "post_grant_delete"

_SYSTEM: Final = "(SELECT public.brievie_is_system())"
_ACTOR_ID: Final = "(SELECT public.brievie_actor_id())"
# The system; the receiver; the person the grant is on (their linked account); or an admin
# of the grant's workspace. A policy on persons and memberships only, never on letters: the
# letter policy reads this table (through `brievie_my_post_ids`), so no circle.
POST_GRANT_READ_CONDITION: Final = (
    f"{_SYSTEM}"  # noqa: S608 - fixed SQL, no input
    f' OR "people_postgrant".grantee_id = {_ACTOR_ID}'
    ' OR EXISTS (SELECT 1 FROM "people_person" p'
    f' WHERE p.id = "people_postgrant".person_id AND p.user_id = {_ACTOR_ID})'
    ' OR EXISTS (SELECT 1 FROM "workspaces_membership" m'
    ' WHERE m.workspace_id = "people_postgrant".workspace_id'
    f" AND m.user_id = {_ACTOR_ID} AND m.role = 'admin')"
)


def post_grant_policies() -> migrations.RunSQL:
    """`people_postgrant`: read by `POST_GRANT_READ_CONDITION`, written by the system only
    (the service enters `system_actor()` after its own authorisation)."""
    table = '"people_postgrant"'
    return migrations.RunSQL(
        sql=[
            f"CREATE POLICY {POST_GRANT_READ_POLICY} ON {table} AS RESTRICTIVE FOR SELECT"
            f" USING ({POST_GRANT_READ_CONDITION})",
            f"CREATE POLICY {POST_GRANT_INSERT_POLICY} ON {table} AS RESTRICTIVE FOR INSERT"
            f" WITH CHECK ({_SYSTEM})",
            f"CREATE POLICY {POST_GRANT_UPDATE_POLICY} ON {table} AS RESTRICTIVE FOR UPDATE"
            f" USING ({_SYSTEM}) WITH CHECK ({_SYSTEM})",
            f"CREATE POLICY {POST_GRANT_DELETE_POLICY} ON {table} AS RESTRICTIVE FOR DELETE"
            f" USING ({_SYSTEM})",
        ],
        reverse_sql=[
            f"DROP POLICY {name} ON {table}"
            for name in (
                POST_GRANT_READ_POLICY,
                POST_GRANT_INSERT_POLICY,
                POST_GRANT_UPDATE_POLICY,
                POST_GRANT_DELETE_POLICY,
            )
        ],
    )


def restrict_to_visible_tasks(table: str) -> migrations.RunSQL:
    """A row of a task follows its task: visible, updatable and deletable only when the
    task is (the task policy, and through it the document policy, runs inside the EXISTS)."""
    table = _checked(table)
    condition = (
        'EXISTS (SELECT 1 FROM "tasks_task" t'  # noqa: S608 - checked table name
        f' WHERE t.id = "{table}".task_id)'
    )
    return _restrictive(table, condition)
