"""A sender known only from private letters is masked in what leaves, yet no count shown
(the send log an admin reads, who may not see the private letter) differs from the same
letter without that private letter (review of PR 192, F3)."""

import uuid

import pytest

from apps.pipeline.choices import AI_TASKS, ExtractionRequest
from apps.pipeline.masking import (
    ALL_CATEGORIES,
    Category,
    KnownEntities,
    KnownPerson,
    MaskPolicy,
    Preset,
)
from apps.pipeline.outgoing import Letter, prepare

JO = KnownPerson(uuid.UUID(int=101), "Jo Jansen")
STRICT = MaskPolicy(Preset.STRICT, ALL_CATEGORIES)
ALL = frozenset(AI_TASKS)


@pytest.mark.parametrize(
    ("sender", "text"),
    [
        # The private sender overlaps a name, an address and a number that are counted.
        ("Schuldhulp Jansen", "Uw dossier bij Schuldhulp Jansen. Beste Jo Jansen,"),
        ("Stichting Kerkstraat 12", "Brief van Stichting Kerkstraat 12 in 3511 AB Utrecht."),
        ("Fonds 123456789", "Uitkering Fonds 123456789 en dossier 987654321."),
        ("GGZ Rond", "GGZ Rond, Jo Jansen, 06-12345678, Kerkweg 3."),
    ],
)
@pytest.mark.parametrize(
    "policy",
    [STRICT, MaskPolicy(Preset.STRICT, frozenset({Category.NAMES}))],
    ids=["all", "names"],
)
def test_counts_are_those_of_the_letter_without_the_private_letter(
    sender: str, text: str, policy: MaskPolicy
) -> None:
    request = ExtractionRequest(text=text)
    without = prepare(Letter(request, KnownEntities(persons=(JO,))), "strict", policy, ALL)
    with_private = prepare(
        Letter(request, KnownEntities(persons=(JO,), uncounted_senders=(sender,))),
        "strict",
        policy,
        ALL,
    )

    assert sender not in with_private.request.text
    assert "[AFZENDER]" in with_private.request.text
    assert not with_private.blocked
    assert with_private.masked_counts() == without.masked_counts()
    assert with_private.found_counts() == without.found_counts()


POSSESSIVES = [
    # The sender with an "s" glued on: the guard reads it, so the masker must too, or only
    # the real request (with the private letter) is stopped (re-review of PR 192, item 2).
    ("Reclassering Nederland", "Reclassering Nederlands rapport"),
    ("Rabobank", "Rabobanks klantenservice"),
    ("Zorg", "Zorgs"),
    ("Schuldhulp Utrecht", "Schuldhulp Utrechts"),
]


@pytest.mark.parametrize(("sender", "text"), POSSESSIVES)
@pytest.mark.parametrize(
    "policy",
    [STRICT, MaskPolicy(Preset.STRICT, frozenset({Category.NAMES}))],
    ids=["all", "names"],
)
def test_a_private_sender_with_an_s_changes_neither_outcome_nor_counts(
    sender: str, text: str, policy: MaskPolicy
) -> None:
    request = ExtractionRequest(text=text)
    without = prepare(Letter(request, KnownEntities()), "strict", policy, ALL)
    with_private = prepare(
        Letter(request, KnownEntities(uncounted_senders=(sender,))), "strict", policy, ALL
    )

    assert "[AFZENDER]" in with_private.request.text
    assert with_private.blocked == without.blocked
    assert not with_private.blocked
    assert with_private.masked_counts() == without.masked_counts()
    assert with_private.found_counts() == without.found_counts()


@pytest.mark.parametrize(("sender", "text"), POSSESSIVES)
def test_a_shared_sender_with_an_s_is_masked_and_sent(sender: str, text: str) -> None:
    request = ExtractionRequest(text=text)

    shared = prepare(Letter(request, KnownEntities(sender_names=(sender,))), "strict", STRICT, ALL)

    assert not shared.blocked
    assert shared.request.text.startswith("[AFZENDER]")


def test_a_stop_only_a_private_sender_causes_shows_no_counts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Were the masker to miss the private sender, the guard stops the letter; the stop
    then names no category, as nothing else was found."""
    from apps.pipeline import outgoing
    from apps.pipeline.masking import mask_text

    def without_senders(text: str, known: KnownEntities, policy: MaskPolicy) -> object:
        from dataclasses import replace

        return mask_text(text, replace(known, uncounted_senders=()), policy)

    monkeypatch.setattr(outgoing, "mask_text", without_senders)
    request = ExtractionRequest(text="Uw dossier bij Schuldhulp Rond.")
    known = KnownEntities(uncounted_senders=("Schuldhulp Rond",))

    stopped = prepare(Letter(request, known), "strict", STRICT, ALL)

    assert stopped.blocked
    assert stopped.found_counts() == {}
