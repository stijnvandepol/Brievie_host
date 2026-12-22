"""`apps.pipeline.first_reading.judge` (pure): what the rules would settle on a letter before
any AI read it. The integration with the pipeline is in `test_pipeline_privacy_presets.py`."""

import uuid

from apps.pipeline.first_reading import Settled, judge
from apps.rules.engine import Action, Condition, DocumentFacts, RuleSpec
from tests.rules_support import text_word

SECRET = uuid.uuid4()  # a label marked "nooit naar AI"
ZORG = uuid.uuid4()  # a label whose arrival makes a letter private
PLAIN = uuid.uuid4()


def _facts(
    text: str = "Uw huisarts schrijft over de afspraak.",
    *,
    labels: frozenset[uuid.UUID] = frozenset(),
    dismissed: frozenset[uuid.UUID] = frozenset(),
) -> DocumentFacts:
    return DocumentFacts(
        text=text,
        sender="",
        document_type="",
        source="scan",
        label_ids=labels,
        addressee_ids=frozenset(),
        dismissed_label_ids=dismissed,
    )


def _rule(*conditions: Condition, action: Action, mode: str = "propose") -> RuleSpec:
    return RuleSpec(
        id=uuid.uuid4(),
        name="Regel",
        match="all",
        conditions=conditions,
        actions=(action,),
        mode=mode,
        stop=False,
    )


def _add(label: uuid.UUID) -> Action:
    return Action("add_label", label)


def _has(label: uuid.UUID) -> Condition:
    return Condition("label", "has", str(label))


def _judge(facts: DocumentFacts, *specs: RuleSpec) -> Settled:
    return judge(facts, specs, never_to_ai={SECRET}, makes_private={ZORG})


def test_nothing_is_settled_without_a_rule_that_holds() -> None:
    assert _judge(_facts(), _rule(text_word("dagvaarding"), action=_add(SECRET))) == Settled()


def test_a_label_a_rule_puts_on_counts_for_the_next_rule() -> None:
    """Rule 1 proposes an ordinary label; rule 2 on that label adds a never-to-AI label."""
    first = _rule(text_word("huisarts"), action=_add(PLAIN))
    second = _rule(_has(PLAIN), action=_add(SECRET))

    assert _judge(_facts(), first, second) == Settled(never_to_ai=True)


def test_a_chain_is_followed_also_when_the_rules_stand_in_reverse_order() -> None:
    first = _rule(text_word("huisarts"), action=_add(PLAIN))
    second = _rule(_has(PLAIN), action=_add(SECRET))

    assert _judge(_facts(), second, first) == Settled(never_to_ai=True)


def test_a_dismissed_label_does_not_count() -> None:
    rule = _rule(text_word("huisarts"), action=_add(SECRET))

    assert _judge(_facts(dismissed=frozenset({SECRET})), rule) == Settled()


def test_a_label_already_on_the_letter_is_not_new() -> None:
    """The letter carries it already: the exclusion itself keeps it back, not this."""
    rule = _rule(text_word("huisarts"), action=_add(SECRET))

    assert _judge(_facts(labels=frozenset({SECRET})), rule) == Settled()


def test_a_label_that_makes_the_letter_private_counts_as_private() -> None:
    rule = _rule(text_word("huisarts"), action=_add(ZORG))

    assert _judge(_facts(), rule) == Settled(private=True)


def test_make_private_counts_only_from_an_automatic_rule() -> None:
    private = Action("make_private", None)
    automatic = _rule(text_word("huisarts"), action=private, mode="auto")
    proposing = _rule(text_word("huisarts"), action=private, mode="propose")

    assert _judge(_facts(), automatic) == Settled(private=True)
    assert _judge(_facts(), proposing) == Settled()
