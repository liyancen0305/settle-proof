from decimal import Decimal, Inexact, InvalidOperation, localcontext
from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt, model_validator


def axis(name, labels):
    return StrEnum(name, {label: label for label in labels.split()})


Intake = axis("Intake", "RECEIVED ACCEPTED LINKED FAILED")
Workflow = axis(
    "Workflow",
    "INGESTED EXTRACTING VALIDATING REVIEWING AWAITING_AUTHORIZATION AUTHORIZED CLOSED PENDING_VERIFICATION SUPERSEDED",
)
Authorization = axis(
    "Authorization",
    "NOT_STARTED AUTO_APPROVED WAIT_AP WAIT_VP APPROVED RETURNED REJECTED INVALIDATED",
)
Payment = axis("Payment", "PLANNED DISPATCHING UNKNOWN RETRYABLE PAID FAILED CANCELLED")
Work = axis("Work", "READY LEASED DONE RETRY_WAIT NEEDS_HUMAN DEAD_LETTER")
NOT_CREATED = "NOT_CREATED"


def usd_minor(value: str | Decimal) -> int:
    if not isinstance(value, (str, Decimal)):
        raise ValueError("decimal USD required")
    with localcontext() as ctx:
        ctx.prec = 28
        ctx.traps[Inexact] = True
        try:
            amount = Decimal(value)
            if not amount.is_finite() or amount.copy_abs() >= Decimal(10) ** 17:
                raise ValueError("out of range")
            cents = int(amount.quantize(Decimal("0.01")) * 100)
        except (InvalidOperation, Inexact) as error:
            raise ValueError("invalid USD precision") from error
    if not -(2**63) <= cents < 2**63:
        raise ValueError("out of range")
    return cents


class Record(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        allow_inf_nan=False,
        revalidate_instances="always",
    )


Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,96}$")]


class Text(Record):
    kind: Literal["TXT"]
    line: PositiveInt
    start: int = Field(ge=0)
    end: PositiveInt

    @model_validator(mode="after")
    def span(self):
        if self.end <= self.start:
            raise ValueError("empty span")
        return self


class Cell(Record):
    kind: Literal["CSV"]
    record: PositiveInt
    column: PositiveInt
    field: str = Field(min_length=1, max_length=256)


class Pointer(Record):
    kind: Literal["JSON"]
    pointer: str = Field(pattern=r"^/([^~]|~[01])*$", max_length=1024)


class Box(Record):
    kind: Literal["PDF"]
    page: PositiveInt
    width: float
    height: float
    rotation: Literal[0, 90, 180, 270]
    bounds: tuple[float, float, float, float]

    @model_validator(mode="after")
    def rectangle(self):
        x, y, right, bottom = self.bounds
        if not (0 <= x < right <= self.width and 0 <= y < bottom <= self.height):
            raise ValueError("outside page")
        return self


class Subject(Record):
    invoice_id: Key
    version: PositiveInt


class Evidence(Subject):
    evidence_id: Key
    locator: Text | Cell | Pointer | Box = Field(discriminator="kind")
    origin: Literal["Case Provided", "Synthetic", "Assumption"]
    method: Literal["Measured", "Estimated"] | None = None
    snapshot: Key
    normalized: str | None
    source_status: Literal["UNTRUSTED"] = "UNTRUSTED"
    run_id: Key | None = None
    pass_number: PositiveInt | None = None
    prior_id: Key | None = None


class Observation(Subject):
    observation_id: Key
    field_path: str = Field(min_length=1, max_length=256)
    pass_number: PositiveInt
    proposed_id: Key
    accepted_id: Key | None


class Finding(Subject):
    finding_id: Key
    code: Key
    severity: Literal["LOW", "MEDIUM", "HIGH"]
    blocking: bool
    evidence_id: Key | None


class Checkpoint(Subject):
    run_id: Key
    owner: Key
    generation: PositiveInt
    expected: int = Field(ge=0)
    stage: Key
    pass_number: PositiveInt
