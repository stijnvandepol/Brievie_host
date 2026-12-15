"""What the AI is asked to return for a letter (spec section 10).

The field names in the JSON are Dutch: that works better on Dutch letters. They
are aliases; the code uses the English names, and validation turns the values
into the English codes of the models.
"""

from typing import cast

from pydantic import BaseModel, ConfigDict, Field

from apps.pipeline.choices import Choice, ExtractionRequest


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SenderOut(_Model):
    name: str | None = Field(alias="naam")
    quote: str | None = Field(alias="bron")
    confidence: float = Field(alias="zekerheid")


class SourcedDate(_Model):
    # YYYY-MM-DD
    value: str | None = Field(alias="waarde")
    quote: str | None = Field(alias="bron")
    confidence: float = Field(alias="zekerheid")


class ActionOut(_Model):
    type: str
    description: str = Field(alias="omschrijving")
    deadline: SourcedDate


class SourcedText(_Model):
    # Empty strings, not null, when the letter does not print it: a nullable property is a
    # union type, and strict structured output limits how many a schema may have.
    value: str = Field(default="", alias="waarde")
    quote: str = Field(default="", alias="bron")


class InvoiceOut(_Model):
    number: str | None = Field(alias="nummer")
    due_date: str | None = Field(alias="vervaldatum")
    amount_incl: str | None = Field(alias="bedrag_incl")
    quote: str | None = Field(alias="bron")
    confidence: float = Field(alias="zekerheid")
    # Payment details (spec S 8.1), each with its own quote. Absent in answers of before
    # they were asked.
    iban: SourcedText = Field(default_factory=SourcedText, alias="iban")
    payee: SourcedText = Field(default_factory=SourcedText, alias="begunstigde")
    payment_reference: SourcedText = Field(default_factory=SourcedText, alias="betalingskenmerk")


class AddresseePick(_Model):
    # An alias from the request's list of persons: P1, P2, ...
    id: str
    quote: str | None = Field(alias="bron")
    confidence: float = Field(alias="zekerheid")


class NewNameOut(_Model):
    # A name the letter is addressed to that is not in the list of persons.
    name: str = Field(alias="naam")
    quote: str | None = Field(alias="bron")
    confidence: float = Field(alias="zekerheid")


class LabelPick(_Model):
    # An alias from the request's list of labels: L1, L2, ...
    id: str
    confidence: float = Field(alias="zekerheid")


class ExtractionPayload(_Model):
    sender: SenderOut = Field(alias="afzender")
    document_type: str = Field(alias="documenttype")
    letter_date: SourcedDate = Field(alias="dagtekening")
    summary: str = Field(alias="samenvatting_b1")
    actions: list[ActionOut] = Field(alias="acties")
    invoice: InvoiceOut | None = Field(alias="factuur")
    # Who the letter is for when that is nobody in the list (Mensen, Besluit B3): only ever
    # a proposal. Absent in answers of before it was asked.
    new_persons: list[NewNameOut] = Field(default_factory=list, alias="nieuwe_personen")
    # Absent when the request had no list to choose from (and in 1b answers).
    addressees: list[AddresseePick] = Field(default_factory=list, alias="op_naam_van")
    labels: list[LabelPick] = Field(default_factory=list, alias="labels")


def json_schema(request: ExtractionRequest | None = None) -> dict[str, object]:
    """The JSON schema sent as `response_format`, by alias and without references.

    Strict structured output (Mistral, Ollama) wants every object closed, every
    property required and no `$ref`. A list to choose from becomes a property whose
    `id` is an enum of exactly this request's aliases; without a list the property
    is left out.
    """
    schema = ExtractionPayload.model_json_schema(by_alias=True)
    definitions = cast(dict[str, object], schema.pop("$defs", {}))
    result = cast(dict[str, object], _inline(schema, definitions))
    properties = cast(dict[str, dict[str, object]], result["properties"])
    required = cast(list[str], result["required"])
    properties["nieuwe_personen"].pop("default", None)
    # Strict output: every property required and no defaults, also in the invoice's
    # payment details (the defaults are only for answers of before they were asked).
    _drop_defaults(properties["factuur"])
    lists: dict[str, tuple[Choice, ...]] = {
        "op_naam_van": request.persons if request else (),
        "labels": request.labels if request else (),
    }
    for name, choices in lists.items():
        if not choices:
            del properties[name]
            required.remove(name)
            continue
        properties[name].pop("default", None)
        items = cast(dict[str, dict[str, dict[str, object]]], properties[name]["items"])
        items["properties"]["id"]["enum"] = [choice.alias for choice in choices]
    return result


def _drop_defaults(node: object) -> None:
    if isinstance(node, list):
        for item in node:
            _drop_defaults(item)
    elif isinstance(node, dict):
        node.pop("default", None)
        for value in node.values():
            _drop_defaults(value)


def _inline(node: object, definitions: dict[str, object]) -> object:
    if isinstance(node, list):
        return [_inline(item, definitions) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        name = str(node["$ref"]).rsplit("/", 1)[-1]
        return _inline(definitions[name], definitions)
    result = {key: _inline(value, definitions) for key, value in node.items() if key != "title"}
    if result.get("type") == "object":
        result["additionalProperties"] = False
        result["required"] = list(cast(dict[str, object], result["properties"]))
    return result
