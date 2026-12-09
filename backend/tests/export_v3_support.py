"""Helpers for the export version 3 tests: originals, and a small JSON Schema walker that
knows only the keywords `export_schema.json` uses (no `jsonschema` package)."""

import hashlib
from collections.abc import Mapping
from typing import cast

from apps.common import crypto
from apps.documents.intake import original_aad, original_path
from apps.documents.models import Document
from apps.documents.storage import default_storage
from apps.workspaces.context import SYSTEM
from apps.workspaces.keys import workspace_key
from apps.workspaces.models import Workspace
from tests.visibility_support import as_actor

# `$schema` is the dialect line and `title`/`description` are annotations; the four others
# are the only keywords that validate.
ANNOTATIONS = {"$schema", "title", "description"}
KEYWORDS = {"type", "properties", "required", "items"}


def give_original(
    ws: Workspace, document: Document, data: bytes, kind: str = "pdf", *, sha256: str = ""
) -> None:
    """Seal `data` as the document's original and record it (what intake does)."""
    with as_actor(ws, SYSTEM):
        sealed = crypto.seal(workspace_key(ws.id), data, aad=original_aad(ws.id, document.id))
    default_storage().write(original_path(ws.id, document.id), sealed)
    with as_actor(ws, SYSTEM):
        Document.objects.filter(id=document.id).update(
            original_kind=kind,
            original_sha256=sha256 or hashlib.sha256(data).hexdigest(),
            original_size=len(data),
            original_name="brief.pdf",
        )


def keywords_used(schema: Mapping[str, object]) -> set[str]:
    """Every keyword of a schema and of its sub-schemas (`properties` values are
    sub-schemas by name, not keywords themselves)."""
    used = set(schema)
    properties = schema.get("properties")
    if isinstance(properties, dict):
        for sub in properties.values():
            used |= keywords_used(cast("Mapping[str, object]", sub))
    items = schema.get("items")
    if isinstance(items, dict):
        used |= keywords_used(cast("Mapping[str, object]", items))
    return used


def _is(kind: str, value: object) -> bool:
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    if kind == "string":
        return isinstance(value, str)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "integer":
        # A JSON `true` is no integer, though Python's bool is an int.
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "null":
        return value is None
    raise AssertionError(f"the walker does not know the type {kind}")


def validate(value: object, schema: Mapping[str, object], path: str = "$") -> list[str]:
    """The problems of `value` against `schema`, empty when it is valid."""
    unknown = set(schema) - ANNOTATIONS - KEYWORDS
    assert not unknown, f"{path}: the walker does not know {sorted(unknown)}"
    declared = schema.get("type")
    kinds = [declared] if isinstance(declared, str) else list(cast("list[str]", declared or []))
    if kinds and not any(_is(kind, value) for kind in kinds):
        return [f"{path}: expected {kinds}"]
    problems: list[str] = []
    if isinstance(value, dict):
        for key in cast("list[str]", schema.get("required", [])):
            if key not in value:
                problems.append(f"{path}: missing {key}")
        properties = cast("Mapping[str, Mapping[str, object]]", schema.get("properties", {}))
        for key, sub in properties.items():
            if key in value:
                problems += validate(value[key], sub, f"{path}.{key}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        items = cast("Mapping[str, object]", schema["items"])
        for number, element in enumerate(value):
            problems += validate(element, items, f"{path}[{number}]")
    return problems


def as_object(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def as_objects(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list)
    return [as_object(element) for element in value]
