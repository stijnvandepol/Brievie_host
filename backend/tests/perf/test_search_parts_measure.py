"""Slice 0 of "From letter to done": can a second tsvector of compound parts sit beside
`search_vector` without slowing the exact searches (spec S 11, plan Task 1)?

A measurement, not product code. Runs only with BRIEVIE_PERF=1 (the job `visibility-perf`
picks the file up with the rest of `tests/perf`), on the throw-away test database:

- 10,000 generated Dutch letters (`duplicates_corpus`: tax, health, energy, municipality,
  bank and school templates, compound words like "zorgverzekering" and "ouderbijdrage"),
  read through the real seam (`search._filtered` starts at `visible_documents`) by a member,
  under forced row-level security, with `jit` off as the app runs.
- A throw-away `search_parts` column and a `parts_vector` column with a GIN index, added
  here with `ALTER TABLE` and dropped again at the end (never a migration). A stub splitter
  fills them: a short list of tails with an optional linking `s` or `en`, a head of at least
  three letters, tail and head emitted, as the design says. The stub is not the product
  splitter (Task 9); it is close enough in size and shape to time the OR.
- Per term, the lookup of `search._exact` (the newest `MAX_CANDIDATES` ids) once as it is
  (`search_vector @@ q`) and once as the design would have it
  (`search_vector @@ q OR parts_vector @@ q`), both timed in the same run: first run, then
  nine timed runs, the median reported.

The gate (plan Task 1): the exact searches with the OR under 100 ms (median), and the gated
lists (`list_documents`, `inbox_counts`) under 250 ms on this world. If red: Task 9 stops
and the numbers are reported; nothing here is tuned to pass. The report is printed and, when
BRIEVIE_PERF_REPORT names a file, written next to it as `search-parts-measure.md`.
"""

import os
import platform
import random
import statistics
import time
import uuid
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Final
from uuid import UUID

import pytest
from django.db import connection, models, transaction
from django.db.models.expressions import RawSQL
from django.utils import timezone
from pytest_django import DjangoDbBlocker

from apps.documents import search
from apps.documents import services as documents
from apps.workspaces.models import Membership
from tests.perf import duplicates_corpus as corpus

pytestmark = pytest.mark.skipif(
    os.environ.get("BRIEVIE_PERF") != "1",
    reason="The compound-parts measurement runs with BRIEVIE_PERF=1 (CI job visibility-perf).",
)

SEED: Final = 20261209
LETTERS: Final = 10_000
CHUNK: Final = 2_500
RUNS: Final = 9
# The gate of plan Task 1.
EXACT_MS: Final = 100.0
LIST_MS: Final = 250.0

# The stub's tails: words that matter in post (a subset of what Task 9's list will hold).
TAILS: Final = (
    "belasting",
    "verzekering",
    "bijdrage",
    "toeslag",
    "premie",
    "bedrag",
    "tarief",
    "nummer",
    "kantoor",
    "afrekening",
    "aanslag",
    "termijn",
    "schuld",
    "huur",
    "zorg",
    "gemeente",
    "rekening",
    "dienst",
)
LINKS: Final = ("", "s", "e", "en")
# Terms: the compound part ones ("verzekering" is in "zorgverzekering", "bijdrage" in
# "ouderbijdrage", "belasting" in "energiebelasting"), a word in every letter, a sender
# (two words), and two words together.
TERMS: Final = (
    "verzekering",
    "bijdrage",
    "belasting",
    "klantnummer",
    "zorgverzekeraar noord",
    "premie verzekering",
)


def stub_parts(text: str) -> list[str]:
    """Tail and head of every word of 8 to 40 letters that ends in a listed tail."""
    found: list[str] = []
    for word in text.lower().replace("\f", " ").split():
        letters = "".join(c for c in word if c.isalpha())
        if not 8 <= len(letters) <= 40:
            continue
        for tail in TAILS:
            if not letters.endswith(tail) or len(letters) == len(tail):
                continue
            head = letters[: -len(tail)]
            for link in LINKS:
                if link and head.endswith(link) and len(head) - len(link) >= 3:
                    head = head[: -len(link)]
                    break
            if len(head) >= 3:
                found += [tail, head]
            break
    return found


class World:
    def __init__(self, workspace_id: UUID, user_id: UUID) -> None:
        self.workspace_id = workspace_id
        self.user_id = user_id
        self.parts_per_letter = 0.0
        self.letters_with_parts = 0


def _letters() -> list[tuple[UUID, datetime, corpus.Letter]]:
    rng = random.Random(SEED)  # noqa: S311 - test data, not a secret
    today = date(2026, 12, 9)
    now = timezone.now()
    found = []
    for i in range(LETTERS):
        meta = corpus.new_meta(rng, i % 40, today)
        found.append(
            (
                uuid.UUID(int=rng.getrandbits(128), version=4),
                now - timedelta(minutes=i),
                corpus.Letter(meta, corpus.render(meta)),
            )
        )
    return found


def _set_context(workspace_id: UUID) -> None:
    with connection.cursor() as c:
        c.execute("SELECT set_config('brievie.workspace_id', %s, true)", [str(workspace_id)])
        c.execute("SELECT set_config('brievie.actor', 'system', true)")


@pytest.fixture(scope="module")
def world(django_db_setup: None, django_db_blocker: DjangoDbBlocker) -> Iterator[World]:
    workspace_id, user_id = uuid.uuid4(), uuid.uuid4()
    now = timezone.now()
    with django_db_blocker.unblock():
        with connection.cursor() as c:
            c.execute(
                "INSERT INTO accounts_user (id, password, last_login, is_superuser, created_at,"
                " updated_at, email, name, language, explanation_language, is_active,"
                " is_server_admin)"
                " VALUES (%s, '!', NULL, false, %s, %s, 'parts-meting@example.test', 'Meting',"
                " 'nl', 'nl', true, false)",
                [user_id, now, now],
            )
            c.execute(
                "INSERT INTO workspaces_workspace (id, created_at, updated_at, name, kind,"
                " modules, allow_member_export, everyone_sees_all, departments_enabled,"
                " admins_read_all, care_is_private, emergency_access)"
                " VALUES (%s, %s, %s, 'Delenmeting', 'business', '{}', false, true, false, true,"
                " false, true)",
                [workspace_id, now, now],
            )
            c.execute(
                "INSERT INTO workspaces_membership (id, created_at, updated_at, user_id,"
                " workspace_id, role, sorts_post, unread_from)"
                " VALUES (gen_random_uuid(), %s, %s, %s, %s, 'admin', false, %s)",
                [now, now, user_id, workspace_id, now - timedelta(days=90)],
            )
        built = World(workspace_id, user_id)
        letters = _letters()
        for start in range(0, len(letters), CHUNK):
            part = letters[start : start + CHUNK]
            with transaction.atomic(), connection.cursor() as c:
                _set_context(workspace_id)
                c.execute(
                    "INSERT INTO documents_document (id, created_at, updated_at, workspace_id,"
                    " client_id, scanned_by_id, source, status, failure_code, page_count,"
                    " ocr_text, sender, document_type, letter_date, summary, summary_by_ai,"
                    " confirmed_by_id, confirmed_at, confirmed_by_ai, confirmed_organisation,"
                    " visibility, addressee_ids, has_automatic_link)"
                    " SELECT id, created, created, %s, gen_random_uuid(), NULL, 'scan', 'done',"
                    " '', pages, body, sender, kind, dated, '', false, NULL, created, false,"
                    " NULL, 'workspace', '{}', false"
                    " FROM unnest(%s::uuid[], %s::timestamptz[], %s::int[], %s::text[],"
                    "             %s::text[], %s::text[], %s::date[])"
                    "   AS t(id, created, pages, body, sender, kind, dated)",
                    [
                        workspace_id,
                        [i for i, _, _ in part],
                        [c_ for _, c_, _ in part],
                        [lt.meta.pages for _, _, lt in part],
                        [lt.text for _, _, lt in part],
                        [lt.meta.sender for _, _, lt in part],
                        [corpus.TYPES[lt.meta.kind] for _, _, lt in part],
                        [lt.meta.letter_date for _, _, lt in part],
                    ],
                )
        # The throw-away columns and the stub's parts.
        with connection.cursor() as c:
            c.execute(
                "ALTER TABLE documents_document ADD COLUMN search_parts text NOT NULL DEFAULT ''"
            )
            c.execute("ALTER TABLE documents_document ADD COLUMN parts_vector tsvector")
        counts = []
        for start in range(0, len(letters), CHUNK):
            part = letters[start : start + CHUNK]
            parts = [" ".join(stub_parts(lt.text)) for _, _, lt in part]
            counts += [len(p.split()) for p in parts]
            with transaction.atomic(), connection.cursor() as c:
                _set_context(workspace_id)
                c.execute(
                    "UPDATE documents_document d SET search_parts = t.p,"
                    " parts_vector = setweight(to_tsvector('dutch', t.p), 'D')"
                    " FROM unnest(%s::uuid[], %s::text[]) AS t(id, p) WHERE d.id = t.id",
                    [[i for i, _, _ in part], parts],
                )
        with connection.cursor() as c:
            c.execute(
                "CREATE INDEX documents_document_parts_measure ON documents_document"
                " USING gin (parts_vector)"
            )
            c.execute('VACUUM (ANALYZE) "documents_document"')
        built.letters_with_parts = sum(1 for n in counts if n)
        built.parts_per_letter = sum(counts) / len(counts)
        try:
            yield built
        finally:
            # What this measurement added: the index and the columns, then its letters, so the
            # visibility measurement that runs after it finds the schema as the migrations
            # left it.
            with connection.cursor() as c:
                c.execute("DROP INDEX IF EXISTS documents_document_parts_measure")
                c.execute("ALTER TABLE documents_document DROP COLUMN IF EXISTS parts_vector")
                c.execute("ALTER TABLE documents_document DROP COLUMN IF EXISTS search_parts")
            with transaction.atomic(), connection.cursor() as c:
                _set_context(workspace_id)
                c.execute("DELETE FROM documents_document WHERE workspace_id = %s", [workspace_id])


class Results:
    def __init__(self) -> None:
        self.lines: list[str] = []
        self.failures: list[str] = []
        self.terms: list[tuple[str, float, float, float, float, int, int]] = []
        self.lists: list[tuple[str, float]] = []
        self.explain = ""


@pytest.fixture(scope="module")
def results() -> Results:
    return Results()


def _member(world: World) -> Membership:
    _set_context(world.workspace_id)
    with connection.cursor() as c:
        c.execute("SELECT set_config('brievie.actor', %s, true)", [str(world.user_id)])
    return Membership.objects.select_related("workspace").get(
        workspace_id=world.workspace_id, user_id=world.user_id
    )


def _jit() -> str:
    with connection.cursor() as c:
        c.execute("SHOW jit")
        row = c.fetchone()
    return str(row[0]) if row else "?"


def _timed(call: Callable[[], object]) -> tuple[float, float]:
    """The first run (ms) and the median of the timed runs (ms)."""
    start = time.perf_counter()
    call()
    first = (time.perf_counter() - start) * 1000
    runs = []
    for _ in range(RUNS):
        start = time.perf_counter()
        call()
        runs.append((time.perf_counter() - start) * 1000)
    return first, statistics.median(runs)


def _lookup(member: Membership, words: list[str], *, with_parts: bool) -> list[UUID]:
    """`search._exact`'s lookup of the text-only words: the newest MAX_CANDIDATES ids."""
    rows = search._filtered(member, search.SearchFilters())
    query = search._tsquery(words)
    if with_parts:
        lexemes = " & ".join(search._lexeme(word) for word in words)
        rows = rows.annotate(
            parts_hit=RawSQL(
                "documents_document.parts_vector @@ to_tsquery('dutch', %s)",
                [lexemes],
                output_field=models.BooleanField(),
            )
        ).filter(models.Q(search_vector=query) | models.Q(parts_hit=True))
    else:
        rows = rows.filter(search_vector=query)
    ordered = rows.order_by("-created_at", "-id")
    return list(ordered.values_list("pk", flat=True)[: search.MAX_CANDIDATES])


@pytest.mark.parametrize("term", TERMS)
def test_measure_exact_search(term: str, world: World, results: Results) -> None:
    member = _member(world)
    assert _jit() == "off"
    words = search.search_words(term)[0]
    assert words

    base_ids = _lookup(member, words, with_parts=False)
    or_ids = _lookup(member, words, with_parts=True)
    # The OR finds every letter the exact step found, as far as the newest MAX_CANDIDATES go
    # (it may find more, so the cut can fall higher up).
    assert len(or_ids) >= min(len(base_ids), search.MAX_CANDIDATES)

    base_first, base_median = _timed(lambda: _lookup(member, words, with_parts=False))
    or_first, or_median = _timed(lambda: _lookup(member, words, with_parts=True))
    results.terms.append(
        (term, base_first, base_median, or_first, or_median, len(base_ids), len(or_ids))
    )
    if or_median >= EXACT_MS:
        results.failures.append(f"'{term}': OR median {or_median:.1f} ms >= {EXACT_MS:.0f} ms")


def test_the_or_uses_its_own_index(world: World, results: Results) -> None:
    """The plan of the OR variant for one term, for the report (not asserted)."""
    member = _member(world)
    words = search.search_words("verzekering")[0]
    rows = search._filtered(member, search.SearchFilters())
    lexemes = " & ".join(search._lexeme(word) for word in words)
    rows = rows.annotate(
        parts_hit=RawSQL(
            "documents_document.parts_vector @@ to_tsquery('dutch', %s)",
            [lexemes],
            output_field=models.BooleanField(),
        )
    ).filter(models.Q(search_vector=search._tsquery(words)) | models.Q(parts_hit=True))
    sql, params = (
        rows.order_by("-created_at", "-id")
        .values_list("pk", flat=True)[: search.MAX_CANDIDATES]
        .query.sql_with_params()
    )
    with connection.cursor() as c:
        c.execute("EXPLAIN (ANALYZE, BUFFERS) " + sql, params)
        results.explain = "\n".join(str(r[0]) for r in c.fetchall())


def test_measure_gated_lists(world: World, results: Results) -> None:
    """The lists P1 gates, on this world with the extra column and index in place."""
    member = _member(world)
    assert _jit() == "off"
    calls: dict[str, Callable[[], object]] = {
        "list_documents": lambda: documents.list_documents(member),
        "inbox_counts": lambda: documents.inbox_counts(member),
    }
    for name, call in calls.items():
        _first, median = _timed(call)
        results.lists.append((name, median))
        if median >= LIST_MS:
            results.failures.append(f"{name}: median {median:.1f} ms >= {LIST_MS:.0f} ms")


def _server() -> list[str]:
    lines = [f"- machine: {platform.system()} {platform.machine()}, {os.cpu_count()} CPUs"]
    with connection.cursor() as c:
        c.execute("SELECT version()")
        row = c.fetchone()
        lines.append(f"- postgres: {row[0] if row else '?'}")
        for setting in ("shared_buffers", "work_mem", "jit", "random_page_cost"):
            c.execute(f"SHOW {setting}")
            row = c.fetchone()
            lines.append(f"- {setting}: {row[0] if row else '?'}")
        c.execute("SELECT pg_size_pretty(pg_relation_size('documents_document'))")
        row = c.fetchone()
        lines.append(f"- table: {row[0] if row else '?'}")
        c.execute("SELECT pg_size_pretty(pg_relation_size('documents_document_parts_measure'))")
        row = c.fetchone()
        lines.append(f"- parts GIN index: {row[0] if row else '?'}")
        c.execute("SELECT pg_size_pretty(pg_relation_size('documents_document_search'))")
        row = c.fetchone()
        lines.append(f"- text GIN index: {row[0] if row else '?'}")
    return lines


def test_verdict(request: pytest.FixtureRequest, world: World, results: Results) -> None:
    """Runs last (file order): writes the report and applies the gate."""
    lines = [
        "# Compound parts: measurement (slice 0)",
        "",
        *_server(),
        f"- letters: {LETTERS:,}; with parts: {world.letters_with_parts:,}; "
        f"parts per letter: {world.parts_per_letter:.1f}",
        "",
        "## Exact lookup (newest 1,000 ids, as a member, forced RLS, jit off), ms",
        "",
        "| term | text only: first | median | with OR: first | median | hits | hits with OR |",
        "|---|---|---|---|---|---|---|",
    ]
    for term, bf, bm, of, om, bn, on in results.terms:
        lines.append(f"| {term} | {bf:.1f} | {bm:.1f} | {of:.1f} | {om:.1f} | {bn} | {on} |")
    lines += ["", f"Gate: OR median < {EXACT_MS:.0f} ms.", "", "## Gated lists (median, ms)", ""]
    lines += [f"- {name}: {median:.1f} (gate < {LIST_MS:.0f})" for name, median in results.lists]
    lines += ["", "## Plan of the OR variant for 'verzekering'", "", "```", results.explain, "```"]
    if results.failures:
        lines += [
            "",
            "## Gate missed: stop Task 9 and report",
            "",
            *(f"- {f}" for f in results.failures),
        ]
    text = "\n".join(lines)
    value = os.environ.get("BRIEVIE_PERF_REPORT", "")
    if value:
        Path(value).with_name("search-parts-measure.md").write_text(text)
    # In the job log, also when the gate holds (pytest keeps the output of a passing test).
    reporter = request.config.pluginmanager.getplugin("terminalreporter")
    if reporter is not None:
        for line in text.splitlines():
            reporter.write_line(line)
    assert not results.failures, "\n".join(results.failures)
