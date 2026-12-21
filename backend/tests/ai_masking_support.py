"""Shared data for the tests of `apps.pipeline.masking`: fixed persons and the synthetic
letters of `fixtures/ai_privacy_letters.json`."""

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from apps.pipeline.masking import KnownEntities, KnownPerson, PersonRole

FIXTURE = Path(__file__).parent / "fixtures" / "ai_privacy_letters.json"

JAN_ID = uuid.UUID("0b8a4d8e-6f43-4d38-9b0a-5f1d7a3c2e01")
PETRA_ID = uuid.UUID("0b8a4d8e-6f43-4d38-9b0a-5f1d7a3c2e02")
LOTTE_ID = uuid.UUID("0b8a4d8e-6f43-4d38-9b0a-5f1d7a3c2e03")
KEES_ID = uuid.UUID("0b8a4d8e-6f43-4d38-9b0a-5f1d7a3c2e04")

JAN = KnownPerson(JAN_ID, "Jan de Vries", ("J. de Vries",), PersonRole.RECIPIENT)
PETRA = KnownPerson(PETRA_ID, "Petra de Vries", (), PersonRole.PARTNER)
LOTTE = KnownPerson(LOTTE_ID, "Lotte Hoekstra", (), PersonRole.CHILD)
KEES = KnownPerson(KEES_ID, "Kees Bakker")


class PersonData(TypedDict):
    id: str
    display_name: str
    variants: list[str]
    role: str | None


class KnownData(TypedDict):
    persons: list[PersonData]
    addresses: list[str]
    ibans: list[str]
    customer_numbers: list[str]
    sender_names: list[str]


class LetterData(TypedDict):
    id: str
    kind: str
    ocr_noise: bool
    known: KnownData
    text: str
    planted: dict[str, list[str]]
    strict_only: list[str]
    must_survive: list[str]


@dataclass(frozen=True)
class Letter:
    id: str
    kind: str
    ocr_noise: bool
    known: KnownEntities
    text: str
    planted: dict[str, list[str]]
    strict_only: list[str]
    must_survive: list[str]


def _known(data: KnownData) -> KnownEntities:
    persons = tuple(
        KnownPerson(
            uuid.UUID(person["id"]),
            person["display_name"],
            tuple(person["variants"]),
            PersonRole(person["role"]) if person["role"] else None,
        )
        for person in data["persons"]
    )
    return KnownEntities(
        persons=persons,
        addresses=tuple(data["addresses"]),
        ibans=tuple(data["ibans"]),
        customer_numbers=tuple(data["customer_numbers"]),
        sender_names=tuple(data["sender_names"]),
    )


def load_letters() -> list[Letter]:
    raw: list[LetterData] = json.loads(FIXTURE.read_text(encoding="utf-8"))["letters"]
    return [
        Letter(
            id=item["id"],
            kind=item["kind"],
            ocr_noise=item["ocr_noise"],
            known=_known(item["known"]),
            text=item["text"],
            planted=item["planted"],
            strict_only=item["strict_only"],
            must_survive=item["must_survive"],
        )
        for item in raw
    ]


LETTERS = load_letters()
