"""The person and label lists under the letter (`apps.pipeline.choices`), as each preset
sends them.

Persons: with names masked, a person found in the letter goes as their tag
(`P1 = [PERSOON_1]`, under `strict` `P1 = [ONTVANGER]`), so the AI can still say on whose
name the letter is; a person the letter does not name is left out (the AI could not
quote them anyway). With names not masked the list goes as it is; `outgoing.prepare`
first leaves out whom the letter does not name under `named_persons_only`. The aliases
(`P1`) stay as `choices.aliased` gave them, so the answer maps back unchanged.

Labels: a policy with `label_names` off sends none (the AI makes no label picks; rules
still do). Else they go, except a label whose name holds something the guard
(`guard.guard_scan`) would stop (a person's name, an IBAN, under `strict` a known sender),
so the guard does not block the letter on the list. Under `strict` a label whose name the
masker would change stays back too: a name after a title ("Mevrouw Hendriks"), which the guard
does not know, is a code in the letter, so it may not go along in the list either.
"""

from collections.abc import Sequence

from apps.pipeline.choices import Choice
from apps.pipeline.masking.guard import guard_scan
from apps.pipeline.masking.masker import mask_text
from apps.pipeline.masking.values import Category, KnownEntities, MaskPolicy, MaskResult


def mask_people_list(
    persons: Sequence[Choice], result: MaskResult, policy: MaskPolicy
) -> tuple[Choice, ...]:
    """The person list to send with the letter `result` was made from."""
    if not policy.masks(Category.NAMES):
        return tuple(persons)
    return tuple(
        Choice(choice.alias, choice.target_id, result.person_tags[choice.target_id])
        for choice in persons
        if choice.target_id in result.person_tags
    )


def mask_label_list(
    labels: Sequence[Choice], known: KnownEntities, policy: MaskPolicy
) -> tuple[Choice, ...]:
    """The label list to send: none with label names off, else those the guard lets
    through, and under `strict` only those the masker leaves as they are."""
    if not policy.label_names:
        return ()
    return tuple(
        label
        for label in labels
        if guard_scan(label.name, known, policy).total == 0
        and not (policy.strict and mask_text(label.name, known, policy).text != label.name)
    )
