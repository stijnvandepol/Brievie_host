"""What goes to the AI service for one letter under the privacy preset in force, and the way
back (AI privacy, PR B2).

Pure: no database. The caller reads the workspace (its persons, labels, known senders and
settings) and builds a `Letter`; `prepare` masks the letter text and both lists with
`apps.pipeline.masking`, then runs the last guard on exactly the message the provider sends
(`providers.user_message`, the cut included). The pipeline and both previews call it, so a
preview shows what would really leave. `parse_answer` restores the tags in the service's
answer before anything validates it, so every check sees the letter's own words.

A preset is `full`, `masked` or `strict` (`AISettings.Privacy`); `full` masks the BSN only,
as every text sent before presets existed. Outside the own network it sends only the persons
the letter names (`MaskPolicy.named_persons_only`).

Nothing here logs. An `Outgoing` holds the text, the tag map and the masked lists, so its
`repr` shows the preset and the counts only.
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from pydantic import ValidationError

from apps.people.matching import PRESELECT_FROM, PersonNames, match_addressees
from apps.pipeline.choices import Choice, ExtractionRequest
from apps.pipeline.masking import (
    Category,
    JsonValue,
    KnownEntities,
    KnownPerson,
    MaskCounts,
    MaskPolicy,
    MaskResult,
    PersonRole,
    TagMap,
    guard_scan,
    mask_label_list,
    mask_people_list,
    mask_text,
    restore_payload,
)
from apps.pipeline.providers import cut, user_message
from apps.pipeline.schema import ExtractionPayload, fields_not_asked

# Without one of these an answer is unusable when it was asked; the lists of persons and
# labels may be missing.
_NEVER_MISSING = frozenset({"summary", "actions", "invoice"})


@dataclass(frozen=True)
class Letter:
    """One letter's request before masking: the BSN-masked text and the workspace's lists
    as `choices.aliased` gave them, and what the masker knows of the workspace."""

    request: ExtractionRequest = field(repr=False)
    known: KnownEntities = field(repr=False)


def known_entities(
    text: str,
    persons: Sequence[PersonNames],
    sender_names: Sequence[str] = (),
    *,
    uncounted_senders: Sequence[str] = (),
) -> KnownEntities:
    """What the workspace knows that a letter may print: its persons with every way their
    name is written, and the senders of letters confirmed before (masked under `strict`
    only). A person the letter names in its address block or after a salutation (a name
    match of `PRESELECT_FROM` or more) is the recipient: `strict` calls them `[ONTVANGER]`.
    `uncounted_senders` are masked under `strict` but never counted (private letters).
    Brievie stores no address, IBAN or customer number of a person, so the dictionary holds
    names only; the patterns find the rest."""
    recipients = {
        match.person_id
        for match in match_addressees(text, persons)
        if match.confidence >= PRESELECT_FROM
    }
    return KnownEntities(
        persons=tuple(
            KnownPerson(
                person_id=person.person_id,
                display_name=person.names[0],
                variants=tuple(person.names[1:]),
                role=PersonRole.RECIPIENT if person.person_id in recipients else None,
            )
            for person in persons
            if person.names
        ),
        sender_names=tuple(sender_names),
        uncounted_senders=tuple(uncounted_senders),
    )


def _counts(counts: MaskCounts, policy: MaskPolicy) -> dict[str, int]:
    """`counts` for the send log: each category the policy masks, and the BSN. `full`
    masks no category, so it counts the BSN only: a zero for a category would claim a check
    that never ran."""
    shown = {category.value: getattr(counts, category.value) for category in Category}
    return {
        **{name: value for name, value in shown.items() if Category(name) in policy.categories},
        "bsn": counts.bsn,
    }


@dataclass(frozen=True)
class Outgoing:
    """One request as it would leave: masked, with the way back and what the guard found.

    `request` is what the provider gets; `tag_map` turns the answer's tags back into the
    letter's words (in memory, for this request only); `masked` counts what was masked,
    `found` what the last guard still found in the message (anything: do not send).
    `shown_found` is what a reader of the log may see of `found` (see `prepare`).
    """

    preset: str
    policy: MaskPolicy
    masked: MaskCounts
    found: MaskCounts
    request: ExtractionRequest = field(repr=False)
    tag_map: TagMap = field(repr=False)
    # The tasks (`choices.AI_TASKS`) the request asks for.
    tasks: frozenset[str]
    shown_found: MaskCounts | None = None

    @property
    def blocked(self) -> bool:
        return self.found.total > 0

    @property
    def letter_text(self) -> str:
        """The letter's text exactly as it is sent: masked, then cut to size."""
        return cut(self.request.text)

    def masked_counts(self) -> dict[str, int]:
        """What the send log records for a request that left."""
        return _counts(self.masked, self.policy)

    def found_counts(self) -> dict[str, int]:
        """What the send log records for a request the guard stopped: no counts when only
        what a reader may not know of stopped it."""
        shown = self.found if self.shown_found is None else self.shown_found
        return _counts(shown, self.policy) if shown.total else {}


def prepare(letter: Letter, preset: str, policy: MaskPolicy, tasks: frozenset[str]) -> Outgoing:
    """`letter` as it would go to the service under `preset` and `policy`, asking for
    `tasks`: the text and the person list masked, the label list without the labels the
    policy keeps back, and the guard's verdict on the whole message (letter and lists, as
    the provider builds it). With the task `persons` off no person list goes along.

    Senders known only from private letters (`KnownEntities.uncounted_senders`) are masked
    and read by the guard, but every count shown (masked, and what the guard found) is
    that of the same letter masked without them, so no count tells that such a letter
    exists. When only they stop the letter, the stop shows no counts. That second pass is for
    the counts only: it leaves out the label list (the guard let each name through before it was
    in the list), so a stop that only the list as a whole causes shows no counts either."""
    result, request, found = _masked(letter, policy, tasks)
    masked, shown_found = result.counts, None
    # Only `strict` masks senders: under another preset the pass would find the same.
    if policy.strict and letter.known.uncounted_senders:
        public = replace(letter.known, uncounted_senders=())
        unlabelled = Letter(replace(letter.request, labels=()), public)
        plain, _plain_request, plain_found = _masked(unlabelled, policy, tasks)
        masked, shown_found = plain.counts, plain_found
    return Outgoing(
        preset=preset,
        policy=policy,
        masked=masked,
        found=found,
        request=request,
        tag_map=result.tag_map,
        tasks=tasks,
        shown_found=shown_found,
    )


def _masked(
    letter: Letter, policy: MaskPolicy, tasks: frozenset[str]
) -> tuple[MaskResult, ExtractionRequest, MaskCounts]:
    """The letter's request masked, and what the guard still finds in it."""
    known = letter.known
    result = mask_text(letter.request.text, known, policy)
    persons = _offered(letter.request, known, policy) if "persons" in tasks else ()
    request = replace(
        letter.request,
        text=result.text,
        persons=mask_people_list(persons, result, policy),
        labels=mask_label_list(letter.request.labels, known, policy, result),
        tasks=tasks,
    )
    found = guard_scan(user_message(request), known, policy)
    if Category.NAMES in policy.categories:
        # Fail closed: a person in the choice list the masker does not know (an empty or
        # incomplete dictionary) means names may go out unmasked, so the guard stops it. It
        # reads the workspace's whole list, also when the task `persons` is off.
        known_ids = {person.person_id for person in known.persons}
        unknown = sum(1 for c in letter.request.persons if c.target_id not in known_ids)
        if unknown:
            found = replace(found, names=found.names + unknown)
    return result, request, found


def _offered(
    request: ExtractionRequest, known: KnownEntities, policy: MaskPolicy
) -> tuple[Choice, ...]:
    """The persons the AI may choose from. Under `named_persons_only`: everybody whom a name
    may mean that `masked`, with every category on, masks in the letter as it is cut to
    size. Persons who share that name all go along (under `masked` a shared name has a code
    of its own, so it offers none of them), so the AI does not take a known person for a new
    one. Else all."""
    if not policy.named_persons_only:
        return request.persons
    named = mask_text(cut(request.text), known, MaskPolicy()).named_persons
    return tuple(person for person in request.persons if person.target_id in named)


@dataclass(frozen=True)
class Answer:
    """The service's answer with its tags restored. `dropped`: how many strings held a tag
    that is not in this request's map (each became `""` or its list item went)."""

    payload: ExtractionPayload
    dropped: int = 0


def parse_answer(raw: str, tag_map: TagMap, tasks: frozenset[str]) -> Answer | None:
    """The answer as a payload with every tag restored, or None when it is no JSON of the
    schema. The tags are restored before the schema is checked, so an answer is judged on
    the letter's own words, as without masking.

    `tasks` are those of the request. An answer without the summary, the actions or the
    invoice that was asked is unusable too: "no actions" must be said, or a letter could be
    confirmed while nobody saw its deadline. What was not asked is removed before the
    schema is checked, so it cannot spoil the answer either. An unknown tag in it still
    counts as `dropped`: an answer with a made-up code is not one to confirm unseen."""
    off = fields_not_asked(tasks)
    try:
        data: JsonValue = json.loads(strip_code_fence(raw))
    except (ValueError, RecursionError):
        return None
    try:
        restored = restore_payload(data, tag_map)
        value = restored.value
        if isinstance(value, dict):
            unasked = {str(ExtractionPayload.model_fields[name].alias) for name in off}
            value = {key: item for key, item in value.items() if key not in unasked}
        payload = ExtractionPayload.model_validate(value)
    except (ValidationError, RecursionError):
        return None
    if _NEVER_MISSING - set(off) - payload.model_fields_set:
        return None
    return Answer(payload, len(restored.dropped))


def strip_code_fence(raw: str) -> str:
    """Some models wrap their JSON in a Markdown code fence."""
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()
