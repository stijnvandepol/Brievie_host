"""The start gate of a compose install: pure, no database."""

from dataclasses import replace
from pathlib import Path

from apps.updates import gate
from apps.updates.gate import (
    ACCEPTED_REVISIONS,
    GateDecision,
    accepted_for,
    decide_start,
    reason_code,
    revision_refusal,
)
from apps.updates.release import Decision, Release, Version, refusal_message

ROOT = Path(__file__).resolve().parents[2]


def v(text: str) -> Version:
    return Version.parse(text)


INSTALLED = v("0.4.0")
RELEASE = Release(v("0.5.0"), v("0.3.0"), 18)


def decide(
    *,
    installed: Version | None = INSTALLED,
    database_major: int | None = 18,
    unknown_migrations: bool = False,
    compose_revision: int = 1,
    accepted_revisions: frozenset[int] = ACCEPTED_REVISIONS["services"],
    adopt_version: Version | None = None,
    has_data: bool = True,
    free_bytes: int = 10,
    derived: bool = False,
) -> GateDecision:
    return decide_start(
        image=v("0.5.0"),
        installed=installed,
        release=RELEASE,
        database_major=database_major,
        unknown_migrations=unknown_migrations,
        compose_revision=compose_revision,
        accepted_revisions=accepted_revisions,
        adopt_version=adopt_version,
        has_data=has_data,
        free_bytes=free_bytes,
        needed_bytes=10,
        derived=derived,
    )


def test_update_within_the_jump_is_allowed_with_space_exactly_equal() -> None:
    assert decide() == GateDecision("update")


def test_equal_versions_are_the_same() -> None:
    assert decide(installed=v("0.5.0")).outcome == "same"


def test_lower_image_refuses_as_downgrade() -> None:
    assert decide(installed=v("0.6.0")) == GateDecision("refused", "downgrade")


def test_unknown_migrations_refuse_even_when_versions_are_equal() -> None:
    result = decide(installed=v("0.5.0"), unknown_migrations=True)
    assert result == GateDecision("refused", "unknown_migrations")


def test_min_upgrade_from_boundary() -> None:
    assert decide(installed=v("0.3.0")).outcome == "update"
    result = decide(installed=v("0.2.9"))
    assert result == GateDecision("refused", "jump_too_large", v("0.3.0"))


def test_postgres_major_differs() -> None:
    assert decide(database_major=17) == GateDecision("refused", "postgres_major_differs")
    assert decide(database_major=None).outcome == "update"


def test_compose_revision_both_directions() -> None:
    old = decide(compose_revision=1, accepted_revisions=frozenset({2}))
    new = decide(compose_revision=2, accepted_revisions=frozenset({1}))
    assert old == GateDecision("refused", "compose_too_old")
    assert new == GateDecision("refused", "compose_too_new")


def test_the_accepted_revisions_per_layout() -> None:
    assert {
        "services": frozenset({1}),
        "two": frozenset({2}),
        "one": frozenset({3}),
    } == ACCEPTED_REVISIONS
    assert accepted_for("services") == frozenset({1})
    assert accepted_for("two") == frozenset({2})
    assert accepted_for("one") == frozenset({3})
    # An image that names no layout, or one this code does not know, is the nine services.
    assert accepted_for("") == frozenset({1})
    assert accepted_for("three") == frozenset({1})


def test_a_revision_against_a_set() -> None:
    two = frozenset({2})
    assert revision_refusal(2, two) == ""
    assert revision_refusal(1, two) == "compose_too_old"
    assert revision_refusal(3, two) == "compose_too_new"
    # Missing or not a number arrives as 0: refused, never taken for the newest.
    assert revision_refusal(0, two) == "compose_too_old"
    assert revision_refusal(2, frozenset({1})) == "compose_too_new"
    # A gap inside the set is too old (there is none today).
    assert revision_refusal(2, frozenset({1, 3})) == "compose_too_old"
    assert revision_refusal(3, frozenset({1, 3})) == ""


def test_the_two_container_image_accepts_two_and_refuses_one_and_nothing() -> None:
    two = accepted_for("two")
    assert decide(compose_revision=2, accepted_revisions=two) == GateDecision("update")
    assert decide(compose_revision=1, accepted_revisions=two).code == "compose_too_old"
    assert decide(compose_revision=0, accepted_revisions=two).code == "compose_too_old"
    assert decide(compose_revision=3, accepted_revisions=two).code == "compose_too_new"
    # The nine-service image refuses the two-container file.
    assert decide(compose_revision=2).code == "compose_too_new"


def test_one_accepts_only_3() -> None:
    one = accepted_for("one")
    assert one == frozenset({3})
    assert decide(compose_revision=3, accepted_revisions=one) == GateDecision("update")
    for revision, code in ((2, "compose_too_old"), (1, "compose_too_old"), (0, "compose_too_old")):
        assert decide(compose_revision=revision, accepted_revisions=one).code == code
    assert decide(compose_revision=4, accepted_revisions=one).code == "compose_too_new"
    # The two-container file (revision 2) on the one-container image names the new file.
    assert reason_code("compose_too_old", "one") == "compose_too_old_one"
    assert reason_code("compose_too_new", "one") == "compose_too_new"
    text = refusal_message(
        Decision("refused", reason_code("compose_too_old", "one")),
        installed=v("0.6.0"),
        target=v("0.7.0"),
        postgres_major=18,
    )
    assert "brievie.com/nl/install" in text
    assert text.endswith("Er is niets veranderd.")


def test_a_downgrade_still_wins_over_a_revision() -> None:
    result = decide(installed=v("0.6.0"), compose_revision=0, accepted_revisions=frozenset({2}))
    assert result == GateDecision("refused", "downgrade")


def test_the_old_form_on_the_new_image_names_the_new_file() -> None:
    assert reason_code("compose_too_old", "two") == "compose_too_old_two"
    assert reason_code("compose_too_old", "services") == "compose_too_old"
    assert reason_code("compose_too_new", "two") == "compose_too_new"
    text = refusal_message(
        Decision("refused", reason_code("compose_too_old", "two")),
        installed=v("0.5.0"),
        target=v("0.5.0"),
        postgres_major=18,
    )
    assert text == (
        "Dit bestand hoort bij de oude vorm van Brievie. Gebruik het nieuwe bestand van "
        "brievie.com/nl/install. Er is niets veranderd."
    )


def test_space_one_below_the_need_refuses_only_for_an_update() -> None:
    assert decide(free_bytes=9) == GateDecision("refused", "no_space")
    assert decide(installed=v("0.5.0"), free_bytes=0).outcome == "same"
    adopting = {"installed": None, "adopt_version": v("0.5.0")}
    assert decide(**adopting, free_bytes=9) == GateDecision("refused", "no_space")  # type: ignore[arg-type]
    assert decide(**adopting, free_bytes=10) == GateDecision("adopt")  # type: ignore[arg-type]


def test_first_refusing_rule_wins() -> None:
    result = decide(installed=v("0.2.0"), database_major=17, compose_revision=2, free_bytes=0)
    assert result.code == "jump_too_large"
    result = decide(database_major=17, compose_revision=2, free_bytes=0)
    assert result.code == "postgres_major_differs"
    result = decide(compose_revision=2, free_bytes=0)
    assert result.code == "compose_too_new"
    assert decide(installed=v("0.6.0"), unknown_migrations=True).code == "unknown_migrations"


def test_no_data_and_no_installed_version_is_fresh() -> None:
    assert decide(installed=None, has_data=False, database_major=None) == GateDecision("fresh")


def test_data_without_an_installed_version_needs_the_adopt_version() -> None:
    assert decide(installed=None).code == "adopt_needed"
    assert decide(installed=None, adopt_version=v("0.4.0")).code == "adopt_differs"
    # Taking the data over at the image's version is an adoption: it gets its back-up.
    assert decide(installed=None, adopt_version=v("0.5.0")) == GateDecision("adopt")
    # Without data there is nothing to adopt: a new server.
    fresh = decide(installed=None, has_data=False, adopt_version=v("0.5.0"))
    assert fresh == GateDecision("fresh")


def test_a_version_derived_from_the_update_history_is_an_adoption() -> None:
    """A `./brievie` install that ran `./brievie update` has no recorded version, only its
    update history: on the two-container image that is still data taken over, with its
    own back-up and the adoption's mark (review of PR #74, lifecycle M1)."""
    assert decide(installed=v("0.5.0"), derived=True).code == "adopt_needed"
    assert decide(installed=v("0.5.0"), derived=True, adopt_version=v("0.4.0")).code == (
        "adopt_differs"
    )
    adopted = decide(installed=v("0.5.0"), derived=True, adopt_version=v("0.5.0"))
    assert adopted == GateDecision("adopt")
    # An older derived version within the jump is taken over and migrated.
    older = decide(installed=v("0.4.0"), derived=True, adopt_version=v("0.5.0"))
    assert older == GateDecision("adopt")
    # The derived version still judges the downgrade and the jump.
    newer = decide(installed=v("0.6.0"), derived=True, adopt_version=v("0.5.0"))
    assert newer.code == "downgrade"
    too_old = decide(installed=v("0.2.0"), derived=True, adopt_version=v("0.5.0"))
    assert too_old.code == "jump_too_large"
    # A recorded version is never an adoption.
    assert decide(installed=v("0.5.0"), adopt_version=v("0.5.0")) == GateDecision("same")


def test_every_refusal_has_a_dutch_sentence_that_ends_in_nothing_changed() -> None:
    codes = [
        "downgrade",
        "unknown_migrations",
        "jump_too_large",
        "postgres_major_differs",
        "compose_too_old",
        "compose_too_old_two",
        "compose_too_old_one",
        "compose_too_new",
        "no_space",
        "adopt_needed",
        "adopt_differs",
    ]
    for code in codes:
        text = refusal_message(
            Decision("refused", code, go_first=v("0.3.0")),
            installed=v("0.2.0"),
            target=v("0.5.0"),
            postgres_major=18,
        )
        assert text.endswith("Er is niets veranderd."), code
        assert "{" not in text, code


def test_gate_is_pure() -> None:
    source = (ROOT / "backend/apps/updates/gate.py").read_text()
    assert "import django" not in source
    assert "from django" not in source
    assert replace(RELEASE) == RELEASE


def test_dockerfile_carries_the_release_and_the_revision() -> None:
    text = (ROOT / "deploy/Dockerfile").read_text()
    assert "COPY deploy/release.json /app/release.json" in text
    # No BRIEVIE_COMPOSE_* variable in the image: the image knows its revision from the code
    # (gate.ACCEPTED_REVISIONS), and only the standalone compose file says "compose install".
    assert "BRIEVIE_COMPOSE" not in text
    assert "BRIEVIE_LAYOUT" not in text
    assert gate.accepted_for("") == gate.ACCEPTED_REVISIONS["services"]


def test_the_old_single_revision_is_gone() -> None:
    assert not hasattr(gate, "COMPOSE_REVISION")
