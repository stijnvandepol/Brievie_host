"""Masking a letter before an external AI reads it, and restoring the answer.

Pure: no database, no network, no Django. The caller turns the workspace's persons,
addresses, numbers, senders and settings into `KnownEntities` and a `MaskPolicy`; this
package does the rest in memory, for one request.

Two layers recognise what to mask (design: goals 4 to 6 of the AI privacy design):

1. The dictionary: what the workspace knows (persons and their name forms, addresses,
   IBANs, customer numbers; known senders under `strict`). See `dictionary`.
2. Patterns, with a checksum where one exists: IBAN (mod-97), postcode and street line,
   Dutch phone numbers, e-mail, licence plates, VAT ids, runs of nine digits or more,
   reference numbers after a word that names them, and a date of birth. See `patterns`;
   `strict` adds names after a title or salutation (`names`).

Dates and amounts are never masked, except a date of birth. The BSN is always masked,
whatever the policy. The guard (`guard`) checks what leaves with rules of its own.

The flow of one request::

    result = mask_text(letter_text, known, policy)
    persons = mask_people_list(request_persons, result, policy)
    labels = mask_label_list(request_labels, known, policy, result)
    if guard_scan(outgoing_text, known, policy).total:   # text plus both lists
        ...  # do not send: the letter takes the route without a provider
    answer = provider.extract(...)
    restored = restore_payload(answer_json, result.tag_map)  # before any validation

How the workspace presets map onto this package:

=============  =====================================================================
Preset         Here
=============  =====================================================================
``full``       ``MaskPolicy.bsn_only()`` with ``named_persons_only``: only the BSN, as
               every text already gets, and only the persons the letter names.
``masked``     ``MaskPolicy(Preset.MASKED, categories)``.
``strict``     ``MaskPolicy(Preset.STRICT, categories)``: roles, ``[AFZENDER]``, names
               after a title, the person list without names.
``local_only`` Not here: nothing goes to an external service.
=============  =====================================================================
"""

from apps.pipeline.masking.guard import guard_scan
from apps.pipeline.masking.lists import mask_label_list, mask_people_list
from apps.pipeline.masking.masker import mask_text
from apps.pipeline.masking.restore import JsonValue, RestoredPayload, restore, restore_payload
from apps.pipeline.masking.tags import EMPTY_TAG_MAP, TagEntry, TagKind, TagMap
from apps.pipeline.masking.values import (
    ALL_CATEGORIES,
    Category,
    KnownEntities,
    KnownPerson,
    MaskCounts,
    MaskPolicy,
    MaskResult,
    PersonRole,
    Preset,
)

__all__ = [
    "ALL_CATEGORIES",
    "EMPTY_TAG_MAP",
    "Category",
    "JsonValue",
    "KnownEntities",
    "KnownPerson",
    "MaskCounts",
    "MaskPolicy",
    "MaskResult",
    "PersonRole",
    "Preset",
    "RestoredPayload",
    "TagEntry",
    "TagKind",
    "TagMap",
    "guard_scan",
    "mask_label_list",
    "mask_people_list",
    "mask_text",
    "restore",
    "restore_payload",
]
