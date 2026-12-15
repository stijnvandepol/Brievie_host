"""The objection term as a rule (spec "From letter to done" S 7): pure, no database."""

import time
from datetime import date

import pytest

from apps.tasks.nl_terms import (
    AWB_6_7,
    RULES,
    calculated_deadline,
    names_objection,
    objection_deadline,
    objection_proposal,
    objection_quote,
)

TODAY = date(2026, 12, 10)
LETTER = (
    "Gemeente Utrecht\nDatum 9 december 2026\n"
    "Wij hebben besloten uw aanvraag af te wijzen.\n"
    "Bent u het niet eens met dit besluit? Dan kunt u binnen zes weken na de dagtekening\n"
    "van deze brief bezwaar maken. Stuur uw bezwaarschrift naar het college."
)


def test_the_rule_table_holds_the_awb_term() -> None:
    rule = RULES["awb_6_7"]
    assert rule is AWB_6_7
    assert rule.weeks == 6
    assert rule.version == 1
    assert rule.applies_to == ("decision", "assessment")
    assert rule.task_type == "object"
    assert "6:7" in rule.source
    assert rule.url.startswith("https://wetten.overheid.nl/")


def test_the_deadline_is_six_weeks_after_the_letter_date() -> None:
    # The example of the spec: 9 December 2026 gives 20 January 2027.
    assert objection_deadline(date(2026, 12, 9), TODAY) == date(2027, 1, 20)
    assert objection_deadline(TODAY, TODAY) == date(2027, 1, 21)


def test_no_deadline_without_a_date_for_a_future_date_or_after_the_term() -> None:
    assert objection_deadline(None, TODAY) is None
    assert objection_deadline(date(2026, 12, 11), TODAY) is None
    # The term ended yesterday.
    assert objection_deadline(date(2026, 10, 28), TODAY) is None
    # The last day itself still counts.
    assert objection_deadline(date(2026, 10, 29), TODAY) == TODAY


@pytest.mark.parametrize(
    "text",
    [
        "U kunt bezwaar maken.",
        "Binnen zes weken kunt u een bezwaarschrift indienen.",
        "De bezwaartermijn is zes weken.",
        "Wilt u BEZWAAR maken? Schrijf ons.",
        "Tegen dit besluit kunt u bezwaar\naantekenen.",
    ],
)
def test_a_letter_that_says_one_can_object(text: str) -> None:
    assert names_objection(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Geen bezwaren tegen de verbouwing.",
        "U moet betalen vóór 1 december 2026.",
        "Wij maken uw toeslag over.",
    ],
)
def test_a_letter_that_does_not(text: str) -> None:
    assert not names_objection(text)


def test_the_quote_is_the_sentence_about_objecting() -> None:
    assert objection_quote(LETTER) == (
        "Dan kunt u binnen zes weken na de dagtekening van deze brief bezwaar maken."
    )
    assert objection_quote("Niets hierover.") == ""


def test_the_quote_is_bsn_masked_and_bounded() -> None:
    quote = objection_quote("Uw BSN 111222333: u kunt bezwaar maken " + "lang " * 200)
    assert "111222333" not in quote
    assert len(quote) <= 200


def test_a_proposal_for_a_decision_or_assessment_without_a_printed_date() -> None:
    found = objection_proposal(
        document_type="decision",
        letter_date=date(2026, 12, 9),
        text=LETTER,
        has_object_deadline=False,
        today=TODAY,
    )
    assert found is not None
    assert found.deadline == date(2027, 1, 20)
    assert found.rule == "awb_6_7"
    assert "bezwaar maken" in found.quote
    assert (
        objection_proposal(
            document_type="assessment",
            letter_date=date(2026, 12, 9),
            text=LETTER,
            has_object_deadline=False,
            today=TODAY,
        )
        is not None
    )


@pytest.mark.parametrize(
    ("document_type", "letter_date", "text", "has_object_deadline"),
    [
        ("invoice", date(2026, 12, 9), LETTER, False),
        ("decision", date(2026, 12, 9), LETTER, True),
        ("decision", None, LETTER, False),
        ("decision", date(2026, 12, 11), LETTER, False),
        ("decision", date(2026, 10, 1), LETTER, False),
        ("decision", date(2026, 12, 9), "Uw aanvraag is toegekend.", False),
    ],
)
def test_no_proposal(
    document_type: str, letter_date: date | None, text: str, has_object_deadline: bool
) -> None:
    assert (
        objection_proposal(
            document_type=document_type,
            letter_date=letter_date,
            text=text,
            has_object_deadline=has_object_deadline,
            today=TODAY,
        )
        is None
    )


def test_the_server_recomputes_only_for_the_rule_its_letter_and_its_task() -> None:
    day = date(2026, 12, 9)
    assert calculated_deadline(
        "awb_6_7", document_type="decision", task_type="object", letter_date=day, today=TODAY
    ) == date(2027, 1, 20)
    for rule, kind, task_type in [
        ("other", "decision", "object"),
        ("awb_6_7", "invoice", "object"),
        ("awb_6_7", "decision", "pay"),
    ]:
        assert (
            calculated_deadline(
                rule, document_type=kind, task_type=task_type, letter_date=day, today=TODAY
            )
            is None
        )


@pytest.mark.parametrize(
    "text",
    [
        "bezwaar " * 20_000,
        "bezwaar" * 15_000,
        "maken " * 20_000 + "bezwaar",
        "bezwaar." * 12_500,
        "b" * 100_000,
        "\n" * 100_000 + "bezwaar maken",
    ],
)
def test_the_matcher_is_linear_on_100_000_characters(text: str) -> None:
    assert len(text) >= 100_000
    started = time.monotonic()
    names_objection(text)
    objection_quote(text)
    assert time.monotonic() - started < 1.0
