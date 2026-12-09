"""The visibility SQL as text: one condition, rendered for the policy and for `viewers()`.

No database: these tests read the generated statements. What the SQL does is measured
by tests/perf (CI job `visibility-perf`) and, from Task 7 on, tested on the real schema.
"""

import re
from pathlib import Path

import pytest

from apps.workspaces import visibility_sql
from apps.workspaces.visibility_sql import (
    ACTOR,
    DROP_VISIBILITY_FUNCTIONS,
    POLICY_CONDITION,
    document_condition,
    grant_functions_reverse_sql,
    grant_functions_sql,
    managed_post_functions_sql,
    viewer_groups_sql,
    viewer_pairs_sql,
    visibility_functions_sql,
)

MARKERS = {
    "user": "<<USER>>",
    "sees_all": "<<SEES_ALL>>",
    "my_ids": "<<MY_IDS>>",
    "sorts": "<<SORTS>>",
    "covered": "<<COVERED>>",
    "table": "<<TABLE>>",
}

POLICY_ARGS = {
    "user": ACTOR,
    "sees_all": f"(SELECT public.brievie_sees_all_post({ACTOR}))",
    "my_ids": f"(SELECT public.brievie_my_post_ids({ACTOR}))",
    "sorts": f"(SELECT public.brievie_actor_sorts_post({ACTOR}))",
    "covered": "(SELECT public.brievie_covered_post_ids())",
    "table": '"documents_document"',
}

VIEWER_ARGS = {
    "user": "m.user_id",
    "sees_all": "m.sees_all",
    "my_ids": "m.my_ids",
    "sorts": "m.sorts",
    "covered": "c.covered",
    "table": "d",
}


def _render(values: dict[str, str], *, reader_reasons_excluded: tuple[str, ...] = ()) -> str:
    return document_condition(
        user=values["user"],
        sees_all=values["sees_all"],
        my_ids=values["my_ids"],
        sorts=values["sorts"],
        covered=values["covered"],
        table=values["table"],
        reader_reasons_excluded=reader_reasons_excluded,
    )


def _substitute(template: str, values: dict[str, str]) -> str:
    for key, marker in MARKERS.items():
        template = template.replace(marker, values[key])
    return template


def test_policy_and_viewer_rendering_share_one_condition() -> None:
    template = _render(MARKERS)
    for marker in MARKERS.values():
        assert marker in template, marker
    policy = _substitute(template, POLICY_ARGS)
    assert f"(SELECT public.brievie_is_system()) OR ({policy})" == POLICY_CONDITION
    assert _substitute(template, VIEWER_ARGS) in viewer_pairs_sql("d.status = %s")


def test_functions_pin_search_path_and_take_the_user() -> None:
    statements = visibility_functions_sql()
    names = [re.search(r"CREATE FUNCTION (public\.\w+)\(", s) for s in statements]
    assert [n.group(1) for n in names if n] == [
        "public.brievie_sees_all_post",
        "public.brievie_my_post_ids",
        "public.brievie_covered_post_ids",
        "public.brievie_actor_sorts_post",
    ]
    for statement in statements:
        assert "SET search_path = ''" in statement
        assert "LANGUAGE sql STABLE PARALLEL SAFE SECURITY INVOKER" in statement
        # The user is a parameter: nothing reads the actor setting inside the functions.
        assert "brievie_actor_id" not in statement
        assert "brievie.actor" not in statement
        if "brievie_covered_post_ids" in statement:
            assert "(uid uuid)" not in statement
            assert "brievie_covered_post_ids()" in statement
        else:
            assert "(uid uuid)" in statement


def test_my_post_ids_takes_only_persons_from_the_person_arm() -> None:
    (my_ids,) = [s for s in visibility_functions_sql() if "brievie_my_post_ids" in s]
    person_arm = my_ids.split("UNION ALL", 1)[0]
    assert "p.user_id = uid" in person_arm
    assert "p.kind = 'person'" in person_arm


def test_every_function_has_a_drop() -> None:
    assert DROP_VISIBILITY_FUNCTIONS == [
        "DROP FUNCTION public.brievie_sees_all_post(uuid)",
        "DROP FUNCTION public.brievie_my_post_ids(uuid)",
        "DROP FUNCTION public.brievie_covered_post_ids()",
        "DROP FUNCTION public.brievie_actor_sorts_post(uuid)",
    ]


def test_the_reader_probe_is_the_last_arm() -> None:
    # OR arms run in the order written: the per-row probe of the reader table only
    # for letters the cheap arms leave out.
    condition = _render(MARKERS)
    assert condition.index("EXISTS (") > condition.index("<<SORTS>>")
    assert condition.rstrip(")").endswith("r.expires_at > pg_catalog.now(")


def test_condition_has_no_system_arm() -> None:
    assert "brievie_is_system" not in _render(MARKERS)
    assert "brievie_is_system" not in viewer_pairs_sql("true")


def test_condition_qualifies_every_document_column() -> None:
    condition = _render(MARKERS)
    for column in ("visibility", "addressee_ids", "scanned_by_id", "status"):
        for found in re.finditer(rf"([\w<>\"]*\.)?\b{column}\b", condition):
            assert found.group(1) == "<<TABLE>>.", (column, found.group(0))


def test_viewer_pairs_are_scoped_to_the_current_workspace() -> None:
    sql = viewer_pairs_sql("d.status = %s")
    assert "FROM public.workspaces_membership" in sql
    assert "current_setting('brievie.workspace_id', true)" in sql
    assert "(d.status = %s)" in sql


@pytest.mark.parametrize("fragment", ["true; DROP TABLE x", "a -- b", "a /* b */"])
def test_viewer_filter_is_a_single_fragment(fragment: str) -> None:
    with pytest.raises(ValueError, match="fragment"):
        viewer_pairs_sql(fragment)


def test_module_imports_no_django_model() -> None:
    source = visibility_sql.__file__
    assert source
    with open(source) as handle:
        text = handle.read()
    assert "from django" not in text
    assert "import django" not in text


def test_viewer_groups_use_the_same_condition() -> None:
    template = _render(MARKERS)
    groups = viewer_groups_sql("d.workspace_id = %s")
    assert _substitute(template, {**VIEWER_ARGS, "table": "g"}) in groups
    # Grouped on exactly what the arms read besides the member.
    assert "GROUP BY 1, 2, 3" in groups
    assert "d.visibility = 'workspace'" in groups
    assert "NOT EXISTS (SELECT 1 FROM public.documents_documentreader r" in groups
    with pytest.raises(ValueError, match="fragment"):
        viewer_groups_sql("true; x")


# --- the grant arm (spec 2026-12-09 S 5, plan Task 3) ----------------------------------

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_default_condition_text_unchanged() -> None:
    """Without excluded reasons the policy's condition is the text of 0010, byte for byte:
    the grant arm lives inside `brievie_my_post_ids`, not in the condition."""
    expected = (FIXTURES / "policy_condition_0010.txt").read_text(encoding="utf-8")
    assert expected == POLICY_CONDITION + "\n"


def test_0009_text_frozen() -> None:
    expected = (FIXTURES / "my_post_ids_0009.sql").read_text(encoding="utf-8")
    assert managed_post_functions_sql()[0] + "\n" == expected
    assert "people_postgrant" not in managed_post_functions_sql()[0]


def test_grant_functions_replace_in_place_and_add_own_post_ids() -> None:
    my_ids, own_ids = grant_functions_sql()
    assert my_ids.startswith(
        "CREATE OR REPLACE FUNCTION public.brievie_my_post_ids(uid uuid) RETURNS uuid[]"
    )
    assert "people_postgrant" in my_ids
    assert "g.grantee_id = uid AND g.ended_at IS NULL AND g.suspended_at IS NULL" in my_ids
    assert "(g.ends_at IS NULL OR g.ends_at > pg_catalog.now())" in my_ids
    assert own_ids.startswith("CREATE FUNCTION public.brievie_own_post_ids(uid uuid)")
    assert "people_postgrant" not in own_ids
    assert own_ids.replace("brievie_own_post_ids", "brievie_my_post_ids", 1) == (
        managed_post_functions_sql()[0].replace("CREATE OR REPLACE", "CREATE", 1)
    )
    for statement in (my_ids, own_ids):
        assert "LANGUAGE sql STABLE PARALLEL SAFE SECURITY INVOKER SET search_path = ''" in (
            statement
        )
        assert "brievie_actor_id" not in statement


def test_grant_reverse_restores_0009_and_drops_own_post_ids() -> None:
    my_ids, drop = grant_functions_reverse_sql()
    assert my_ids + "\n" == (FIXTURES / "my_post_ids_0009.sql").read_text(encoding="utf-8")
    assert drop == "DROP FUNCTION public.brievie_own_post_ids(uuid)"


def test_grant_never_covers_person() -> None:
    """A grant adds sight and takes nobody's away: `brievie_covered_post_ids` (arm 4) does
    not read the grants."""
    (covered,) = [s for s in visibility_functions_sql() if "brievie_covered_post_ids" in s]
    assert "people_postgrant" not in covered
    assert "postgrant" not in "".join(managed_post_functions_sql())


def test_condition_can_leave_reader_reasons_out() -> None:
    condition = _render(MARKERS, reader_reasons_excluded=("grant_see", "emergency"))
    assert "r.reason <> ALL(ARRAY['grant_see', 'emergency']::text[])" in condition
    assert condition.rstrip(")").endswith("r.expires_at > pg_catalog.now(")
    with pytest.raises(ValueError, match="reader reason"):
        _render(MARKERS, reader_reasons_excluded=("x'; DROP",))
