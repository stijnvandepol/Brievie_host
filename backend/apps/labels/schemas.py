from uuid import UUID

from ninja import Field, Schema

from apps.common.schemas import InputSchema


class LabelOut(Schema):
    id: UUID
    name: str
    # One of grey, blue, teal, green, yellow, orange, red, purple; show an unknown one as grey.
    color: str
    # The preset label's stable key (`zorg`, `bank`, ...); empty for an own label.
    system_key: str
    # Documents that have this label.
    document_count: int
    # The department the label belongs to (offered to its members and admins only);
    # null for a label for everyone.
    department_id: UUID | None = None
    # The label's own retention term in years (1 to 30); null: none. A letter with the label is
    # kept at least that long (spec S 9.1).
    retention_years: int | None = None
    # "Nooit naar AI": a letter with this label when its reading starts is not sent to an AI
    # service; it is read as with AI off.
    never_to_ai: bool = False


class LabelIn(InputSchema):
    name: str = Field(min_length=1, max_length=50)
    # One of grey, blue, teal, green, yellow, orange, red, purple.
    color: str = "grey"
    # A label of this department (admins and its leads); null for everyone.
    department_id: UUID | None = None
    # Admins only (403 `forbidden`); 1 to 30 (422 `retention_years_invalid`).
    retention_years: int | None = None
    # "Nooit naar AI" (see `LabelOut`). Absent: off.
    never_to_ai: bool | None = None


class LabelUpdateIn(InputSchema):
    name: str = Field(min_length=1, max_length=50)
    # One of grey, blue, teal, green, yellow, orange, red, purple; empty keeps the colour.
    color: str = ""
    # Left out: the label keeps its department. Sent: the label moves (null: for
    # everyone); admins and leads of the departments concerned.
    department_id: UUID | None = None
    # Admins only: the label's own retention term in years (1 to 30; 422
    # `retention_years_invalid`). Left out: unchanged; `clear_retention_years`: none.
    retention_years: int | None = None
    clear_retention_years: bool | None = None
    # "Nooit naar AI" (see `LabelOut`). Left out: unchanged.
    never_to_ai: bool | None = None
