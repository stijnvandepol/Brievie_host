"""The 100,000-letter world of S 4.9.5, for the visibility measurement.

Two halves. `make_plan` decides everything (who is in which department, which letter is
private, on whom, scanned by whom, which labels, tasks and reader rows) in plain Python
from a fixed seed, so it is tested without a database (tests/perf/test_data_plan.py)
and every run measures the same world. `build` writes that plan with a handful of
`INSERT … SELECT … FROM unnest(…)` statements as the system, every `NOT NULL` column
explicit, then `VACUUM ANALYZE`, as autovacuum would have done on a real server.

Shape (S 4.9.5, plan Task 1): 100,000 letters, 10 % private; 25 members, each linked to
a person, and 25 persons without an account; 5 departments of 5 members; 2 admins; 1
flagged sorter; addressees 60 % one person, 25 % one department, 10 % a person and a
department, 5 % none; 2 % of the persons managed by a member ("Beheerd door"); 20 labels
with 100,000 links; 20,000 tasks; 300,000 events; a
private letter has one `addressee` and one `share` reader row.

Archive (archive plan Task 12): every fourth reviewed letter is an own document (with a
title, an own document's type and no letter facts), a quarter of those (about 5 %)
with an end date; 400 distinct senders; the letters spread over 8 years.

Navigation (plan Task 10): each member linked to a letter's addressee (their person, a
department they are in) has read it in 70 % of the cases, the sorter 20 % of all letters
too; "Ongelezen" starts 90 days back for every member; 3 % of the confirmed letters with
addressees are not opened by any of them ("Blijft liggen"), the rest opened when
confirmed; the workspace has "Blijft liggen" on.
"""

import itertools
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Final, NamedTuple
from uuid import UUID

from django.db import connection, transaction

from apps.tasks.letter_state import LetterFacts, TaskFacts, facts_of

SEED: Final = 20261120

# Members by index. The first five are in no department: the two admins, the flagged
# sorter, the plain member and one more; the other twenty fill the departments.
ADMINS: Final = (0, 1)
SORTER: Final = 2
PLAIN: Final = 3
OUTSIDE_DEPARTMENTS: Final = 5
# "Beheerd door" (Mensen slice C): this member manages the first persons without an
# account (2 % of all persons, at least one), so the managed-post arms are measured too.
MANAGER: Final = 6
MANAGED_PERCENT: Final = 2
# Toegang tot je post (plan Task 9): the members whose persons give grants (from this
# index on, each to one receiver), and how many of the grants go to the plain member;
# the rest go to the future hulpen. Every `GRANT_EXPIRED_EVERY`th grant's end has passed
# without the job having recorded it (the arm closes it at the database).
GRANT_GIVERS_FROM: Final = 7
GRANTS_TO_PLAIN: Final = 5
GRANT_EXPIRED_EVERY: Final = 8


@dataclass(frozen=True)
class Shape:
    letters: int = 100_000
    private_percent: int = 10
    members: int = 25  # each linked to one person
    unlinked_persons: int = 25
    departments: int = 5
    department_size: int = 5
    labels: int = 20
    label_links: int = 100_000
    tasks: int = 20_000
    letterless_tasks: int = 200  # of `tasks`, made by a member (the R39 arm)
    events_per_letter: int = 3
    # Percentages of letters per addressee pattern; they add up to 100.
    addressee_mix: tuple[tuple[str, int], ...] = (
        ("person", 60),
        ("department", 25),
        ("both", 10),
        ("none", 5),
    )
    status_mix: tuple[tuple[str, int], ...] = (
        ("done", 85),
        ("needs_review", 8),
        ("processing", 5),
        ("failed", 2),
    )
    sorter_scans_percent: int = 70
    # An autopilot workspace: links the AI made, letters it confirmed.
    automatic_percent: int = 10  # of letters (their addressee links) and of label links
    by_ai_percent: int = 5  # of done letters
    public_share_percent: int = 1  # non-private letters shared with one more member
    ocr_words: int = 45  # 45 hex words of 33 characters: about 1,500 characters a letter
    years: int = 8
    # Navigation: read marks of the members a letter is addressed to, and of the sorter.
    read_mark_percent: int = 70
    sorter_mark_percent: int = 20
    # Confirmed letters with addressees that none of them opened.
    unopened_percent: int = 3
    # "Ongelezen" starts this many days back for every member.
    unread_days: int = 90
    # Future hulpen (slice H): plain members without a person, for now; and the open
    # grants of "toegang tot je post" (spec 2026-12-09).
    helpers: int = 5
    grants: int = 25


DEFAULT: Final = Shape()


class Letter(NamedTuple):
    private: bool
    status: str
    scanned_by: int  # member index
    persons: tuple[int, ...]  # person indexes (members' persons first, then unlinked)
    departments: tuple[int, ...]  # department indexes
    age_seconds: int


class TaskRow(NamedTuple):
    letter: int | None
    open: bool
    assigned_to: int | None
    created_by: int | None
    deadline_days: int | None


class Reader(NamedTuple):
    letter: int
    member: int
    reason: str


@dataclass(frozen=True)
class Plan:
    shape: Shape
    roles: list[str]  # per member: "admin" or "member"
    departments: list[list[int]]  # per department: member indexes
    letters: list[Letter]
    label_links: list[tuple[int, int]]  # (letter, label)
    tasks: list[TaskRow]
    readers: list[Reader]
    automatic_addressees: frozenset[int]  # letters whose addressee links are automatic
    automatic_labels: frozenset[int]  # indexes into label_links
    by_ai: frozenset[int]  # letters the AI confirmed
    # Navigation: (letter, member) read marks; letters no addressee opened.
    read_marks: list[tuple[int, int]] = field(default_factory=list)
    unopened: frozenset[int] = frozenset()

    @property
    def department_member(self) -> int:
        """A member in exactly one department, and in no other role."""
        counts = [sum(m in d for d in self.departments) for m in range(self.shape.members)]
        return next(m for m in range(OUTSIDE_DEPARTMENTS, self.shape.members) if counts[m] == 1)


def _exact_mix(rng: random.Random, n: int, mix: Sequence[tuple[str, int]]) -> list[str]:
    """Exactly the given percentages of `n` (the last one takes the rounding), shuffled."""
    if sum(percent for _, percent in mix) != 100:
        raise ValueError("A mix adds up to 100.")
    values: list[str] = []
    for name, percent in mix[:-1]:
        values += [name] * (n * percent // 100)
    values += [mix[-1][0]] * (n - len(values))
    rng.shuffle(values)
    return values


def _departments(shape: Shape) -> list[list[int]]:
    """`departments` groups over the members after the first five, overlapping by one.

    Each department has its own block of members plus the first of the next block, so
    some members are in two departments, as in a real office.
    """
    pool = list(range(OUTSIDE_DEPARTMENTS, shape.members))
    block = len(pool) // shape.departments
    if block + 1 != shape.department_size:
        raise ValueError("The members after the first five do not fill the departments.")
    return [
        [*pool[d * block : (d + 1) * block], pool[((d + 1) % shape.departments) * block]]
        for d in range(shape.departments)
    ]


def make_plan(shape: Shape = DEFAULT, seed: int = SEED) -> Plan:
    rng = random.Random(seed)  # noqa: S311 - test data, not a secret
    persons = shape.members + shape.unlinked_persons
    departments = _departments(shape)
    patterns = _exact_mix(rng, shape.letters, shape.addressee_mix)
    statuses = _exact_mix(rng, shape.letters, shape.status_mix)
    private = [True] * (shape.letters * shape.private_percent // 100)
    private += [False] * (shape.letters - len(private))
    rng.shuffle(private)
    span = shape.years * 365 * 24 * 3600

    letters = []
    for i in range(shape.letters):
        pattern = patterns[i]
        on_persons = (rng.randrange(persons),) if pattern in ("person", "both") else ()
        on_departments = (
            (rng.randrange(shape.departments),) if pattern in ("department", "both") else ()
        )
        scanner = (
            SORTER
            if rng.randrange(100) < shape.sorter_scans_percent
            else rng.randrange(shape.members)
        )
        letters.append(
            Letter(
                private=private[i],
                status=statuses[i],
                scanned_by=scanner,
                persons=on_persons,
                departments=on_departments,
                age_seconds=rng.randrange(span),
            )
        )

    pairs = rng.sample(range(shape.letters * shape.labels), shape.label_links)
    label_links = sorted((p // shape.labels, p % shape.labels) for p in pairs)

    on_letters = shape.tasks - shape.letterless_tasks
    tasks = [
        TaskRow(
            letter=letter,
            open=rng.randrange(100) < 70,
            assigned_to=rng.randrange(shape.members) if rng.randrange(2) else None,
            created_by=None,
            deadline_days=rng.randrange(-60, 120) if rng.randrange(10) else None,
        )
        for letter in rng.sample(range(shape.letters), on_letters)
    ]
    tasks += [
        TaskRow(
            letter=None,
            open=True,
            assigned_to=rng.randrange(shape.members),
            created_by=rng.randrange(shape.members),
            deadline_days=rng.randrange(0, 60),
        )
        for _ in range(shape.letterless_tasks)
    ]

    readers = []
    for i, letter in enumerate(letters):
        if not letter.private:
            continue
        if letter.persons and letter.persons[0] < shape.members:
            first = letter.persons[0]  # the member linked to the person
        elif letter.departments:
            first = departments[letter.departments[0]][0]
        else:
            first = letter.scanned_by
        others = [m for m in range(shape.members) if m != first]
        readers.append(Reader(i, first, "addressee"))
        readers.append(Reader(i, rng.choice(others), "share"))

    # Drawn from their own generator, so the rest of the world stays as it was.
    extra = random.Random(seed + 2)  # noqa: S311 - test data, not a secret
    automatic_addressees = frozenset(
        i for i in range(shape.letters) if extra.randrange(100) < shape.automatic_percent
    )
    automatic_labels = frozenset(
        j for j in range(len(label_links)) if extra.randrange(100) < shape.automatic_percent
    )
    by_ai = frozenset(
        i
        for i, x in enumerate(letters)
        if x.status == "done" and extra.randrange(100) < shape.by_ai_percent
    )
    for i, letter in enumerate(letters):
        if not letter.private and extra.randrange(100) < shape.public_share_percent:
            readers.append(Reader(i, extra.randrange(shape.members), "share"))

    # Navigation, from a generator of its own: the rest of the world stays as measured.
    reading = random.Random(seed + 3)  # noqa: S311 - test data, not a secret
    read_marks: list[tuple[int, int]] = []
    unopened: set[int] = set()
    for i, letter in enumerate(letters):
        addressed = {p for p in letter.persons if p < shape.members}
        for d in letter.departments:
            addressed |= set(departments[d])
        for member in sorted(addressed):
            if reading.randrange(100) < shape.read_mark_percent:
                read_marks.append((i, member))
        if SORTER not in addressed and reading.randrange(100) < shape.sorter_mark_percent:
            read_marks.append((i, SORTER))
        has_addressee = bool(letter.persons or letter.departments)
        if (
            letter.status == "done"
            and has_addressee
            and reading.randrange(100) < shape.unopened_percent
        ):
            unopened.add(i)

    return Plan(
        shape=shape,
        roles=["admin" if m in ADMINS else "member" for m in range(shape.members)],
        departments=departments,
        letters=letters,
        label_links=label_links,
        tasks=tasks,
        readers=readers,
        automatic_addressees=automatic_addressees,
        automatic_labels=automatic_labels,
        by_ai=by_ai,
        read_marks=read_marks,
        unopened=frozenset(unopened),
    )


@dataclass(frozen=True)
class PerfWorld:
    workspace_id: UUID
    plain_member: UUID
    department_member: UUID
    sorter: UUID
    admin: UUID
    plain_person_id: UUID
    own_person: dict[UUID, UUID]  # member -> the person linked to them


def waiting_offset(n: int, is_open: bool) -> int | None:
    """Days from today a task waits until, from its row number (1-based): 5 % of the open
    tasks wait, a third of those for a day that has passed. The SQL that writes the tasks
    uses the same rule."""
    if not is_open or n % 20 != 7:
        return None
    return -(1 + n % 30) if n % 3 == 0 else 1 + n % 60


def letter_task_facts(plan: Plan, today: date) -> list[LetterFacts]:
    """The cached facts of every letter, from the plan (what `letter_sync` would compute)."""
    per_letter: list[list[TaskFacts]] = [[] for _ in plan.letters]
    for n, task in enumerate(plan.tasks, start=1):
        if task.letter is None:
            continue
        offset = waiting_offset(n, task.open)
        per_letter[task.letter].append(
            TaskFacts(
                open=task.open,
                deadline=None
                if task.deadline_days is None
                else today + timedelta(days=task.deadline_days),
                waiting_until=None if offset is None else today + timedelta(days=offset),
            )
        )
    return [facts_of(tasks) for tasks in per_letter]


def _ids(rng: random.Random, n: int) -> list[UUID]:
    return [UUID(int=rng.getrandbits(128), version=4) for _ in range(n)]


_SENDERS: Final = [f"Afzender {n:03d}" for n in range(400)]
_TYPES: Final = ["invoice", "assessment", "bill", "reminder", "policy", "information", "other"]
_DOCUMENT_TYPES: Final = ["identity", "diploma", "warranty", "contract", "policy", "other"]
# Words an own document's title is made of: things, never names.
TITLE_WORDS: Final = [
    f"{thing} {part}"
    for thing in (
        "Paspoort", "Rijbewijs", "Diploma", "Garantiebewijs", "Polis", "Contract",
        "Huurcontract", "Zorgpas", "Loonstrook", "Aangifte", "Factuur", "Keuring",
    )
    for part in ("wasmachine", "auto", "woning", "fiets", "school")
]  # fmt: skip


class ArchiveRow(NamedTuple):
    kind: str
    document_type: str
    title: str
    expires_in_days: int | None  # from today; None: no end date


def archive_row(i: int, status: str) -> ArchiveRow:
    """The archive's fields of row `i`: every fourth reviewed row is an own document (about
    20 % of all rows), every fourth of those has an end date (about 5 %), spread around
    today."""
    if status == "done" and i % 4 == 3:
        return ArchiveRow(
            kind="document",
            document_type=_DOCUMENT_TYPES[i // 4 % len(_DOCUMENT_TYPES)],
            title=f"{TITLE_WORDS[i // 4 % len(TITLE_WORDS)]} {i}",
            expires_in_days=(i % 400) - 100 if i % 16 == 15 else None,
        )
    return ArchiveRow("letter", _TYPES[i % len(_TYPES)], "", None)


_TASK_TYPES: Final = ["pay", "respond", "object", "renew", "other"]


def build(workspace_id: UUID, shape: Shape = DEFAULT, seed: int = SEED) -> PerfWorld:
    """Write the plan into the workspace `workspace_id` (created here), as the system.

    Needs the migrated visibility schema (Task 7) and a connection outside
    any transaction: the data is committed, then vacuumed and analysed. Seeding the
    world takes single statements past the app's `statement_timeout` (settings, DECISIONS
    "Database time limits"), so this session lifts it while it builds; the measured
    queries afterwards run under the limit a request gets.
    """
    with connection.cursor() as c:
        c.execute("SET statement_timeout = 0")
    try:
        return _build(workspace_id, shape, seed)
    finally:
        with connection.cursor() as c:
            c.execute("RESET statement_timeout")


def _build(workspace_id: UUID, shape: Shape, seed: int) -> PerfWorld:
    plan = make_plan(shape, seed)
    rng = random.Random(seed + 1)  # noqa: S311 - test data, not a secret
    users = _ids(rng, shape.members)
    persons = _ids(rng, shape.members + shape.unlinked_persons)
    departments = _ids(rng, shape.departments)
    labels = _ids(rng, shape.labels)
    letters = _ids(rng, shape.letters)
    now = datetime.now(UTC)
    today = now.date()

    task_facts = letter_task_facts(plan, today)
    archive = [archive_row(i, x.status) for i, x in enumerate(plan.letters)]
    # An own document has no letter facts (archive AR7): its tasks are no waiting post.
    task_facts = [
        LetterFacts(0, None, None) if row.kind == "document" else facts
        for row, facts in zip(archive, task_facts, strict=True)
    ]

    def addressee_ids(plan: Plan, i: int) -> list[UUID]:
        letter = plan.letters[i]
        return [persons[p] for p in letter.persons] + [departments[d] for d in letter.departments]

    with transaction.atomic(), connection.cursor() as c:
        c.execute("SELECT set_config('brievie.workspace_id', %s, true)", [str(workspace_id)])
        c.execute("SELECT set_config('brievie.actor', 'system', true)")
        c.execute(
            "INSERT INTO accounts_user (id, password, last_login, is_superuser, created_at,"
            " updated_at, email, name, language, explanation_language, is_active,"
            " is_server_admin)"
            " SELECT u, '!', NULL, false, %s, %s, 'perf-' || n || '@example.test',"
            " 'Lid ' || n, 'nl', 'nl', true, false"
            " FROM unnest(%s::uuid[]) WITH ORDINALITY AS t(u, n)",
            [now, now, users],
        )
        c.execute(
            "INSERT INTO workspaces_workspace (id, created_at, updated_at, name, kind, modules,"
            " allow_member_export, everyone_sees_all, departments_enabled, admins_read_all,"
            " care_is_private, emergency_access, lingering_enabled)"
            " VALUES (%s, %s, %s, 'Meetkantoor', 'business', '{}', false, true, false, true,"
            " false, true, true)",
            [workspace_id, now, now],
        )
        c.execute(
            "INSERT INTO workspaces_membership (id, created_at, updated_at, user_id,"
            " workspace_id, role, sorts_post, unread_from)"
            " SELECT gen_random_uuid(), %s, %s, u, %s, r, n - 1 = %s, %s"
            " FROM unnest(%s::uuid[], %s::text[]) WITH ORDINALITY AS t(u, r, n)",
            [
                now,
                now,
                workspace_id,
                SORTER,
                now - timedelta(days=shape.unread_days),
                users,
                plan.roles,
            ],
        )
        person_users: list[UUID | None] = [*users, *([None] * shape.unlinked_persons)]
        c.execute(
            "INSERT INTO people_person (id, created_at, updated_at, workspace_id, display_name,"
            " name_variants, user_id, archived_at, kind, former_email)"
            " SELECT p, %s, %s, %s, 'Persoon ' || n, '[]', u, NULL, 'person', ''"
            " FROM unnest(%s::uuid[], %s::uuid[]) WITH ORDINALITY AS t(p, u, n)",
            [now, now, workspace_id, persons, person_users],
        )
        managed = persons[
            shape.members : shape.members
            + max(1, (shape.members + shape.unlinked_persons) * MANAGED_PERCENT // 100)
        ]
        c.execute(
            "UPDATE people_person SET managed_by_id = %s WHERE id = ANY(%s::uuid[])",
            [users[MANAGER], managed],
        )
        c.execute(
            "INSERT INTO people_person (id, created_at, updated_at, workspace_id, display_name,"
            " name_variants, user_id, archived_at, kind, former_email)"
            " SELECT p, %s, %s, %s, 'Afdeling ' || n, '[]', NULL, NULL, 'department', ''"
            " FROM unnest(%s::uuid[]) WITH ORDINALITY AS t(p, n)",
            [now, now, workspace_id, departments],
        )
        memberships = [(d, m) for d, members in enumerate(plan.departments) for m in members]
        c.execute(
            "INSERT INTO people_departmentmember (id, created_at, updated_at, workspace_id,"
            " department_id, user_id, is_lead)"
            " SELECT gen_random_uuid(), %s, %s, %s, d, u, l"
            " FROM unnest(%s::uuid[], %s::uuid[], %s::boolean[]) AS t(d, u, l)",
            [
                now,
                now,
                workspace_id,
                [departments[d] for d, _ in memberships],
                [users[m] for _, m in memberships],
                [plan.departments[d][0] == m for d, m in memberships],
            ],
        )
        c.execute(
            "INSERT INTO labels_label (id, created_at, updated_at, workspace_id, name, color,"
            " system_key)"
            " SELECT l, %s, %s, %s, 'Label ' || n, 'grey', ''"
            " FROM unnest(%s::uuid[]) WITH ORDINALITY AS t(l, n)",
            [now, now, workspace_id, labels],
        )
        c.execute(
            "INSERT INTO documents_document (id, created_at, updated_at, workspace_id, client_id,"
            " scanned_by_id, source, status, failure_code, page_count, ocr_text, sender,"
            " document_type, letter_date, summary, summary_by_ai, confirmed_by_id, confirmed_at,"
            " confirmed_by_ai, confirmed_organisation, visibility, addressee_ids,"
            " has_automatic_link, addressee_opened_at, task_open_count, task_wait_until,"
            " task_overdue_from, kind, title, expires_on, remind_days, retain_until)"
            " SELECT id, %s - make_interval(secs => age), %s - make_interval(secs => age), %s,"
            " gen_random_uuid(), scanner, 'scan', status,"
            " CASE WHEN status = 'failed' THEN 'ocr_failed' ELSE '' END, (1 + n %% 3)::int,"
            " (SELECT string_agg(md5(n::text || '-' || w::text), ' ')"
            "    FROM generate_series(1, %s) w),"
            " sender, doc_type, (%s::date - (age / 86400 + 3)::int),"
            " 'Samenvatting van brief ' || n, false,"
            " CASE WHEN status = 'done' THEN scanner END,"
            " CASE WHEN status = 'done' THEN %s - make_interval(secs => age) END,"
            " by_ai, NULL, CASE WHEN is_private THEN 'restricted' ELSE 'workspace' END,"
            " addressees::uuid[], false,"
            " CASE WHEN status = 'done' AND addressees <> '{}' AND NOT unopened"
            "  THEN %s - make_interval(secs => age) END,"
            " open_count, wait_until, overdue_from, doc_kind, title, expires_on, 30, NULL"
            " FROM unnest(%s::uuid[], %s::uuid[], %s::text[], %s::int[], %s::boolean[],"
            "             %s::text[], %s::text[], %s::boolean[], %s::text[], %s::boolean[],"
            "             %s::int[], %s::date[], %s::date[], %s::text[], %s::text[], %s::date[])"
            "   WITH ORDINALITY AS t(id, scanner, status, age, is_private, sender, doc_type,"
            "                        by_ai, addressees, unopened, open_count, wait_until,"
            "                        overdue_from, doc_kind, title, expires_on, n)",
            [
                now,
                now,
                workspace_id,
                shape.ocr_words,
                today,
                now,
                now,
                letters,
                [users[x.scanned_by] for x in plan.letters],
                [x.status for x in plan.letters],
                [x.age_seconds for x in plan.letters],
                [x.private for x in plan.letters],
                [_SENDERS[i % len(_SENDERS)] for i in range(shape.letters)],
                [row.document_type for row in archive],
                [i in plan.by_ai for i in range(shape.letters)],
                # Written with the letter, sorted as the sync will (ORDER BY id), so the
                # table is not rewritten by an UPDATE of every row: a bulk rewrite leaves
                # it twice its size, which a server that grew letter by letter is not.
                [
                    "{" + ",".join(str(a) for a in sorted(addressee_ids(plan, i))) + "}"
                    for i in range(shape.letters)
                ],
                [i in plan.unopened for i in range(shape.letters)],
                # The cached task facts (letter status), written with the letter for the same
                # reason: an UPDATE of every letter rewrites the table and its text indexes.
                [f.open_count for f in task_facts],
                [f.wait_until for f in task_facts],
                [f.overdue_from for f in task_facts],
                [row.kind for row in archive],
                [row.title for row in archive],
                [
                    None
                    if row.expires_in_days is None
                    else today + timedelta(days=row.expires_in_days)
                    for row in archive
                ],
            ],
        )
        links = [(i, persons[p]) for i, x in enumerate(plan.letters) for p in x.persons]
        links += [(i, departments[d]) for i, x in enumerate(plan.letters) for d in x.departments]
        c.execute(
            "INSERT INTO documents_documentaddressee (id, created_at, updated_at, workspace_id,"
            " document_id, person_id, automatic)"
            " SELECT gen_random_uuid(), %s, %s, %s, d, p, a"
            " FROM unnest(%s::uuid[], %s::uuid[], %s::boolean[]) AS t(d, p, a)",
            [
                now,
                now,
                workspace_id,
                [letters[i] for i, _ in links],
                [p for _, p in links],
                [i in plan.automatic_addressees for i, _ in links],
            ],
        )
        c.execute(
            "INSERT INTO documents_documentlabel (id, created_at, updated_at, workspace_id,"
            " document_id, label_id, automatic)"
            " SELECT gen_random_uuid(), %s, %s, %s, d, l, a"
            " FROM unnest(%s::uuid[], %s::uuid[], %s::boolean[]) AS t(d, l, a)",
            [
                now,
                now,
                workspace_id,
                [letters[i] for i, _ in plan.label_links],
                [labels[label] for _, label in plan.label_links],
                [j in plan.automatic_labels for j in range(len(plan.label_links))],
            ],
        )
        # What `organise.sync_automatic` keeps for every letter.
        c.execute(
            "UPDATE documents_document d SET has_automatic_link = true"
            " WHERE d.workspace_id = %s AND (EXISTS (SELECT 1 FROM documents_documentlabel l"
            " WHERE l.document_id = d.id AND l.automatic) OR EXISTS (SELECT 1"
            " FROM documents_documentaddressee a WHERE a.document_id = d.id AND a.automatic))",
            [workspace_id],
        )
        c.execute(
            "INSERT INTO tasks_task (id, created_at, updated_at, workspace_id, document_id, type,"
            " description, deadline, deadline_source, deadline_quote, status, assigned_to_id,"
            " completed_at, created_by_ai, created_by_id, amount, term_quote, waiting_until)"
            " SELECT gen_random_uuid(), %s, %s, %s, d, (%s::text[])[1 + (n %% %s)::int],"
            " 'Taak ' || n, %s::date + days, 'in_document', '',"
            " CASE WHEN is_open THEN 'open' ELSE 'done' END, assignee,"
            " CASE WHEN is_open THEN NULL ELSE %s END, false, maker,"
            # Mijn taken: an amount on 3 in 10 payments, a term on half the undated tasks
            # (5 % of all); from the row number, so the drawn world stays as measured.
            " CASE WHEN (%s::text[])[1 + (n %% %s)::int] = 'pay' AND n %% 10 < 3"
            "  THEN (n %% 100000) / 100.0 END,"
            " CASE WHEN days IS NULL AND n %% 2 = 0"
            "  THEN 'binnen zes weken na dagtekening' ELSE '' END,"
            # Letter status: 5 % of the open tasks wait for a reply, a third of those with a
            # date that has passed (the waiting is over); again from the row number.
            " CASE WHEN is_open AND n %% 20 = 7 THEN %s::date"
            "  + (CASE WHEN n %% 3 = 0 THEN -(1 + n %% 30) ELSE 1 + n %% 60 END)::int END"
            " FROM unnest(%s::uuid[], %s::boolean[], %s::uuid[], %s::uuid[], %s::int[])"
            "   WITH ORDINALITY AS t(d, is_open, assignee, maker, days, n)",
            [
                now,
                now,
                workspace_id,
                _TASK_TYPES,
                len(_TASK_TYPES),
                today,
                now,
                _TASK_TYPES,
                len(_TASK_TYPES),
                today,
                [None if t.letter is None else letters[t.letter] for t in plan.tasks],
                [t.open for t in plan.tasks],
                [None if t.assigned_to is None else users[t.assigned_to] for t in plan.tasks],
                [None if t.created_by is None else users[t.created_by] for t in plan.tasks],
                [t.deadline_days for t in plan.tasks],
            ],
        )
        # 2 % of the open tasks of a member are snoozed by that member (a stable pick).
        c.execute(
            "INSERT INTO tasks_tasksnooze (id, created_at, updated_at, workspace_id, task_id,"
            " user_id, until)"
            " SELECT gen_random_uuid(), %s, %s, workspace_id, id, assigned_to_id, %s::date + 5"
            " FROM tasks_task WHERE workspace_id = %s AND status = 'open'"
            " AND assigned_to_id IS NOT NULL AND document_id IS NOT NULL"
            " AND abs(hashtext(id::text)) %% 50 = 0",
            [now, now, today, workspace_id],
        )
        c.execute(
            "INSERT INTO documents_documentevent (id, created_at, updated_at, workspace_id,"
            " document_id, kind, origin, actor_id, person_id, person_name, label_id, label_name,"
            " rule_id, rule_name, undoes_id, note)"
            " SELECT gen_random_uuid(), d.created_at, d.created_at, d.workspace_id, d.id,"
            " (ARRAY['addressee_added', 'label_added', 'confirmed'])[1 + ((g - 1) %% 3)::int],"
            " 'user', d.scanned_by_id, NULL, '', NULL, '', NULL, '', NULL, ''"
            " FROM documents_document d CROSS JOIN generate_series(1, %s) g"
            " WHERE d.workspace_id = %s",
            [shape.events_per_letter, workspace_id],
        )
        c.execute(
            "INSERT INTO documents_documentreader (id, created_at, updated_at, workspace_id,"
            " document_id, user_id, reason, expires_at)"
            " SELECT gen_random_uuid(), %s, %s, %s, d, u, r, NULL"
            " FROM unnest(%s::uuid[], %s::uuid[], %s::text[]) AS t(d, u, r)",
            [
                now,
                now,
                workspace_id,
                [letters[r.letter] for r in plan.readers],
                [users[r.member] for r in plan.readers],
                [r.reason for r in plan.readers],
            ],
        )

        # Navigation: who read which letter, read when it arrived (half an hour later).
        c.execute(
            "INSERT INTO documents_documentreadmark (id, created_at, updated_at, workspace_id,"
            " document_id, user_id, read_at)"
            " SELECT gen_random_uuid(), %s, %s, %s, d, u, %s - make_interval(secs => age)"
            " + interval '30 minutes'"
            " FROM unnest(%s::uuid[], %s::uuid[], %s::int[]) AS t(d, u, age)",
            [
                now,
                now,
                workspace_id,
                now,
                [letters[i] for i, _ in plan.read_marks],
                [users[m] for _, m in plan.read_marks],
                [plan.letters[i].age_seconds for i, _ in plan.read_marks],
            ],
        )

    with connection.cursor() as c:
        for table in (
            "accounts_user",
            "workspaces_workspace",
            "workspaces_membership",
            "people_person",
            "people_departmentmember",
            "labels_label",
            "documents_document",
            "documents_documentaddressee",
            "documents_documentlabel",
            "documents_documentevent",
            "documents_documentreader",
            "documents_documentreadmark",
            "tasks_task",
            "tasks_tasksnooze",
        ):
            c.execute(f'VACUUM (ANALYZE) "{table}"')

    _grants(workspace_id, shape, users, persons, now)

    department_member = plan.department_member
    return PerfWorld(
        workspace_id=workspace_id,
        plain_member=users[PLAIN],
        department_member=users[department_member],
        sorter=users[SORTER],
        admin=users[ADMINS[0]],
        plain_person_id=persons[PLAIN],
        own_person={users[m]: persons[m] for m in range(shape.members)},
    )


def grant_pairs(shape: Shape) -> list[tuple[int, int | None]]:
    """(giving member, receiving member or None for the n-th helper) per grant: the first
    `GRANTS_TO_PLAIN` to the plain member, the rest spread over the helpers."""
    pairs: list[tuple[int, int | None]] = []
    for n in range(shape.grants):
        giver = GRANT_GIVERS_FROM + n % (shape.members - GRANT_GIVERS_FROM)
        pairs.append((giver, PLAIN if n < GRANTS_TO_PLAIN else None))
    return pairs


def _grants(
    workspace_id: UUID, shape: Shape, users: list[UUID], persons: list[UUID], now: datetime
) -> None:
    """The helpers and the grants, as the system: each from a member's own person
    (`granted_by` that member), made after the receiver joined."""
    rng = random.Random(SEED + 2)  # noqa: S311 - test data, not a secret
    helpers = _ids(rng, shape.helpers)
    receivers: list[UUID] = []
    for n, (_giver, receiver) in enumerate(grant_pairs(shape)):
        receivers.append(users[receiver] if receiver is not None else helpers[n % len(helpers)])
    givers = [giver for giver, _ in grant_pairs(shape)]
    ends = [
        now - timedelta(days=1)
        if n % GRANT_EXPIRED_EVERY == GRANT_EXPIRED_EVERY - 1
        else (None if n % 2 else now + timedelta(days=30 + n))
        for n in range(shape.grants)
    ]
    with transaction.atomic(), connection.cursor() as c:
        c.execute("SELECT set_config('brievie.workspace_id', %s, true)", [str(workspace_id)])
        c.execute("SELECT set_config('brievie.actor', 'system', true)")
        c.execute(
            "INSERT INTO accounts_user (id, password, last_login, is_superuser, created_at,"
            " updated_at, email, name, language, explanation_language, is_active,"
            " is_server_admin)"
            " SELECT u, '!', NULL, false, %s, %s, 'perf-hulp-' || n || '@example.test',"
            " 'Hulp ' || n, 'nl', 'nl', true, false"
            " FROM unnest(%s::uuid[]) WITH ORDINALITY AS t(u, n)",
            [now, now, helpers],
        )
        c.execute(
            "INSERT INTO workspaces_membership (id, created_at, updated_at, user_id,"
            " workspace_id, role, sorts_post, unread_from)"
            " SELECT gen_random_uuid(), %s, %s, u, %s, 'member', false, %s"
            " FROM unnest(%s::uuid[]) AS t(u)",
            [now, now, workspace_id, now, helpers],
        )
        c.execute(
            "INSERT INTO people_postgrant (id, created_at, updated_at, workspace_id,"
            " person_id, grantee_id, level, includes_private, ends_at, granted_by_id,"
            " granted_by_name, origin, ended_at, end_reason, suspended_at, suspended_reason,"
            " suspension_recorded)"
            " SELECT gen_random_uuid(), %s, %s, %s, p, g, 'see', false, e, b, 'Lid', 'person',"
            " NULL, '', NULL, '', true"
            " FROM unnest(%s::uuid[], %s::uuid[], %s::timestamptz[], %s::uuid[]) AS t(p, g, e, b)",
            [
                now,
                now,
                workspace_id,
                [persons[giver] for giver in givers],
                receivers,
                ends,
                [users[giver] for giver in givers],
            ],
        )
    with connection.cursor() as c:
        for table in ("accounts_user", "workspaces_membership", "people_postgrant"):
            c.execute(f'VACUUM (ANALYZE) "{table}"')


# The AI send log (letters no AI reads, plan Task 7): rows in the 180 days it is kept. Of every
# ten, eight say that a letter the reader may not see was kept home, one the same of a letter
# they may see, and one that a letter they may not see was sent (which the log does show).
SEND_LOG_ROWS: Final = 100_000
SEND_LOG_DAYS: Final = 180
SEND_LOG_SHOWN: Final = SEND_LOG_ROWS * 2 // 10


def build_send_log(workspace_id: UUID, *, seen: Sequence[UUID], hidden: Sequence[UUID]) -> None:
    """Write the log rows, as the system: committed, then vacuumed and analysed, as `build`.
    `seen` and `hidden`: the letters the reader may and may not see, newest first; the newest
    rows are about the newest letters. A list that is too short starts again (a letter can
    have more than one row). Needs a connection outside any transaction."""
    of_seen, of_hidden = itertools.cycle(seen), itertools.cycle(hidden)
    rows = [
        (next(of_seen), "excluded_choice")
        if n % 10 == 1
        else (next(of_hidden), "sent" if n % 10 == 0 else "excluded_choice")
        for n in range(SEND_LOG_ROWS)
    ]
    with transaction.atomic(), connection.cursor() as c:
        c.execute("SELECT set_config('brievie.workspace_id', %s, true)", [str(workspace_id)])
        c.execute("SELECT set_config('brievie.actor', 'system', true)")
        c.execute(
            "INSERT INTO pipeline_airequestlog (id, created_at, updated_at, workspace_id,"
            " document_id, host, model, preset, outcome, masked_counts, notice_version, shared)"
            " SELECT gen_random_uuid(), moment, moment, %s, d, 'ai.example.test', 'model',"
            " 'masked', o, CASE WHEN o = 'sent' THEN '{\"names\": 2}' ELSE '{}' END::jsonb, 4, '[]'"
            " FROM (SELECT d, o, %s - n * make_interval(secs => %s) AS moment"
            "       FROM unnest(%s::uuid[], %s::text[]) WITH ORDINALITY AS t(d, o, n)) r",
            [
                workspace_id,
                datetime.now(UTC),
                SEND_LOG_DAYS * 86400 / SEND_LOG_ROWS,
                [letter for letter, _ in rows],
                [outcome for _, outcome in rows],
            ],
        )
    with connection.cursor() as c:
        c.execute('VACUUM (ANALYZE) "pipeline_airequestlog"')
