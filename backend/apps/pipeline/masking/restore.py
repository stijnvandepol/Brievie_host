"""The way back: tags in the AI's answer become the letter's own words again.

Restore runs on every string of the answer before any validation, so the literal-quote
checks, the IBAN checks and the autopilot's name checks see real text, as they do
without masking.

Never guess. A tag that is not in this request's map, or something that tries to be a
tag and is not well formed ("[PERSOON 1]", "PERSOON_1", "[IBAN_1"), makes the whole
string invalid: `restore` returns None and `restore_payload` drops the string and names
its path. The BSN mask `[BSN]` is no tag of ours and passes unchanged.

One tag can stand for several forms of one person ("J. de Vries", "dhr. De Vries").
When a restored string is a quote, the forms are tried so that the result is a literal
piece of the letter (whitespace and case ignored, as `validation.quote_in_text` does);
otherwise the tag's primary form is used (a person's display name).
"""

import itertools
from collections.abc import Sequence
from dataclasses import dataclass

from apps.common.privacy import MASK
from apps.pipeline.masking.tags import (
    MALFORMED_TAG,
    TAG_PATTERN,
    TagMap,
    is_tag_word,
    normalise_quote,
)

type JsonValue = str | int | float | bool | list[JsonValue] | dict[str, JsonValue] | None

# At most this many combinations of forms are tried for one string.
_MAX_COMBINATIONS = 64
_MAX_FORMS = 4


@dataclass(frozen=True, slots=True)
class _Piece:
    """A string cut at its tags: the text between them and, per tag, the forms to try."""

    texts: tuple[str, ...]
    choices: tuple[tuple[str, ...], ...]


def _cut(value: str, tag_map: TagMap) -> _Piece | None:
    texts: list[str] = []
    choices: list[tuple[str, ...]] = []
    position = 0
    for match in TAG_PATTERN.finditer(value):
        tag = match.group()
        if tag == MASK:
            continue
        entry = tag_map.entry(tag)
        if entry is None:
            if is_tag_word(match["kind"]):
                return None
            continue
        texts.append(value[position : match.start()])
        forms = (entry.primary, *(s for s in entry.surfaces if s != entry.primary))
        choices.append(forms[:_MAX_FORMS])
        position = match.end()
    texts.append(value[position:])
    if any(MALFORMED_TAG.search(text) for text in texts):
        return None
    return _Piece(tuple(texts), tuple(choices))


def _join(texts: Sequence[str], forms: Sequence[str]) -> str:
    parts = [texts[0]]
    for form, text in zip(forms, texts[1:], strict=True):
        parts += (form, text)
    return "".join(parts)


def restore(value: str, tag_map: TagMap) -> str | None:
    """`value` with every tag of `tag_map` replaced by the original, or None when it
    holds a tag that is unknown or malformed."""
    piece = _cut(value, tag_map)
    if piece is None:
        return None
    if not piece.choices:
        return value
    primary = _join(piece.texts, [forms[0] for forms in piece.choices])
    if all(len(forms) == 1 for forms in piece.choices):
        return primary
    source = tag_map.normalised_source
    combinations = itertools.islice(itertools.product(*piece.choices), _MAX_COMBINATIONS)
    for forms in combinations:
        candidate = _join(piece.texts, forms)
        if normalise_quote(candidate) in source:
            return candidate
    return primary


@dataclass(frozen=True, slots=True)
class RestoredPayload:
    """The answer with its tags restored. A string that could not be restored is `None`
    in `value` and its path is in `dropped` ("acties[0].omschrijving"): the caller
    decides per field whether to drop it or the whole answer. Paths hold schema keys
    and indexes only, never content."""

    value: JsonValue
    dropped: tuple[str, ...]


def restore_payload(payload: JsonValue, tag_map: TagMap) -> RestoredPayload:
    """`payload` (a parsed JSON answer) with every string restored. Keys are left as
    they are: they are the schema's, not the letter's."""
    dropped: list[str] = []
    value = _walk(payload, tag_map, "", dropped)
    return RestoredPayload(value, tuple(dropped))


def _walk(node: JsonValue, tag_map: TagMap, path: str, dropped: list[str]) -> JsonValue:
    if isinstance(node, str):
        restored = restore(node, tag_map)
        if restored is None:
            dropped.append(path or "$")
        return restored
    if isinstance(node, list):
        return [
            _walk(item, tag_map, f"{path}[{index}]", dropped) for index, item in enumerate(node)
        ]
    if isinstance(node, dict):
        return {
            key: _walk(item, tag_map, f"{path}.{key}" if path else key, dropped)
            for key, item in node.items()
        }
    return node
