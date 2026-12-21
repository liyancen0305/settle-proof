"""The model can return one scoped request or advice for its current role."""

import json
import re
from typing import Annotated, Literal, Protocol

from pydantic import AfterValidator, Field, TypeAdapter, model_validator

from acme.documents.readers import unique
from acme.domain.records import Key, Record, Subject


def distinct(items):
    if len(set(items)) != len(items):
        raise ValueError("duplicate")
    return items


Short = Annotated[str, Field(min_length=1, max_length=256, pattern=r"\S")]
Keys = Annotated[list[Key], Field(max_length=64), AfterValidator(distinct)]
Refs = Annotated[Keys, Field(min_length=1)]
Scalar = Short | Annotated[int, Field(ge=-(2**63), lt=2**63)] | None
Role = Literal["Extraction", "Validation", "Approval", "Reviewer"]


class RunContext(Subject):
    run_id: Key
    row_version: int
    inventory: Key
    validation_ref: Key
    digest: Key
    policy: Key
    prompts: dict[Role, Key]
    workflow: str = "workflow-v1"
    mode: Literal["offline", "live"] = "offline"
    pilot: str = "demo"
    arm: str = "four-role"
    role_limit: int = 12
    run_limit: int = 16
    correction_limit: int = 2
    preliminary: int | None = None


class Signal(Record):
    locator_id: Key
    start: int = Field(ge=0, le=10485760)
    end: int = Field(gt=0, le=10485760)


class Advice(Record):
    security: Signal | None = None


class FieldClaim(Record):
    path: Short
    observed_ref: Key | None
    normalized: Scalar
    evidence: Keys
    status: Literal["observed", "candidate", "missing"]

    @model_validator(mode="after")
    def shape(self):
        if self.status == "missing":
            if self.normalized is not None or self.observed_ref or self.evidence:
                raise ValueError
        elif self.observed_ref not in self.evidence or (
            self.status == "observed" and self.normalized is None
        ):
            raise ValueError
        if (
            self.path.split(".")[-1]
            in {
                "total",
                "price",
                "tax",
                "discount",
                "freight",
                "extended",
                "subtotal",
                "quantity",
            }
            and self.normalized is not None
            and type(self.normalized) is not int
        ):
            raise ValueError
        return self


class ExtractionResult(Advice):
    kind: Literal["extraction"]
    fields: list[FieldClaim] = Field(max_length=25000)

    @model_validator(mode="after")
    def paths(self):
        distinct([v.path for v in self.fields])
        if not self.fields and not self.security:
            raise ValueError
        return self


class Suggestion(Record):
    code: Key
    fields: Annotated[list[Short], Field(min_length=1, max_length=32), AfterValidator(distinct)]
    observed: Scalar
    expected: Scalar
    evidence: Refs
    severity: Literal["LOW", "MEDIUM", "HIGH"]
    blocking: bool
    missing: Keys


class ValidationResult(Advice):
    kind: Literal["validation"]
    findings: list[Suggestion] = Field(max_length=64)

    @model_validator(mode="after")
    def duplicates(self):
        distinct([(v.code, tuple(sorted(v.fields))) for v in self.findings])
        return self


class ApprovalProposal(Advice):
    kind: Literal["approval"]
    action: Literal["recommend_approval", "recommend_rejection", "hold"]
    level: Annotated[int, Field(ge=1, le=3)] | None
    rules: Refs
    evidence: Refs
    unresolved: Keys
    justification: Short

    @model_validator(mode="after")
    def level_required(self):
        if (self.level is not None) != (self.action == "recommend_approval"):
            raise ValueError
        return self


class ReviewResult(Advice):
    kind: Literal["review"]
    proposal_id: Key
    disposition: Literal["confirm", "challenge", "unable_to_verify"]
    contested: Short | None
    evidence: Keys
    rule: Key
    reason_code: Key
    next_step: Key
    explanation: Short

    @model_validator(mode="after")
    def supported(self):
        if self.disposition == "challenge" and not self.contested:
            raise ValueError
        if self.disposition != "unable_to_verify" and not self.evidence:
            raise ValueError
        return self


class Empty(Record):
    pass


class Region(Record):
    locator_id: Key


class Item(Record):
    item: Annotated[str, Field(pattern=r"^[\w ()-]{1,96}$")]


class Intent(Record):
    finding_id: Key
    party: Literal["AP", "Vendor", "Warehouse", "IT"]


class ToolRequest(Record):
    kind: Literal["tool"]
    name: Key
    arguments: Empty | Region | Item | Intent
    reason_code: Key


class Source(Record):
    amount_minor: int | None
    locator_id: Key
    snapshot: Key


class Stock(Item):
    stock: int | None
    snapshot: Key


class Candidates(Item):
    candidates: list[str]


class Codes(Record):
    codes: list[str]


class Policy(Record):
    revision: Key
    l1_ceiling: int
    l2_ceiling: int


class Status(Record):
    open: list[Key]


RESULTS = {
    "Extraction": ExtractionResult,
    "Validation": ValidationResult,
    "Approval": ApprovalProposal,
    "Reviewer": ReviewResult,
}
REGISTRY = {
    "get_invoice_source": (Region, Source, set(RESULTS)),
    "lookup_inventory": (Item, Stock, {"Validation", "Reviewer"}),
    "search_similar_items": (Item, Candidates, {"Validation"}),
    "check_duplicate": (Empty, Codes, {"Validation"}),
    "request_human_verification": (Intent, Intent, {"Validation"}),
    "get_policy": (Empty, Policy, {"Approval", "Reviewer"}),
    "get_findings": (Empty, Codes, {"Approval", "Reviewer"}),
    "get_verification_status": (Empty, Status, {"Approval", "Reviewer"}),
}


def advertise(role):
    return {
        name: args.model_json_schema()
        for name, (args, _, roles) in REGISTRY.items()
        if role in roles
    }


class Denied(Exception):
    pass


def parse(role, raw):
    if isinstance(raw, str):
        raw = json.loads(raw, object_pairs_hook=unique)
    if isinstance(raw, Record):
        raw = raw.model_dump()
    if (
        isinstance(raw, dict)
        and raw.get("kind") == "tool"
        and isinstance(raw.get("name"), str)
        and raw["name"] not in advertise(role)
    ):
        raise Denied
    json.dumps(raw, ensure_ascii=False, allow_nan=False).encode()
    if re.search(
        r"password|api[_ -]?key|authorization:|bearer |sk-[a-z0-9_-]{8}|private key|credential|secret|access[_ -]?token|xai-[a-z0-9_-]{8}",
        json.dumps(raw, ensure_ascii=False),
        re.I,
    ):
        raise ValueError
    result = TypeAdapter(
        Annotated[ToolRequest | RESULTS[role], Field(discriminator="kind")]
    ).validate_python(raw)
    if isinstance(result, ToolRequest) and not isinstance(
        result.arguments, REGISTRY[result.name][0]
    ):
        raise ValueError
    return result


class Turn(Record):
    context: RunContext
    expected_revision: int
    turn_id: Key
    role: Role
    pass_number: int
    repair: bool
    tools: dict
    untrusted: dict
    policy: Policy | None


class ModelPort(Protocol):
    def turn(self, packet: Turn) -> object: ...


class ScriptedModel:
    def __init__(self, *responses):
        self.responses = iter(responses)
        self.calls = []

    def turn(self, packet):
        self.calls.append(packet)
        response = next(self.responses)
        return response(packet) if callable(response) else response
