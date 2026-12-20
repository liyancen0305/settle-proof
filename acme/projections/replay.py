"""Closed, self-contained recording format. No storage or runtime capabilities."""

from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from acme.domain.records import Key, Record


class Attempt(Record):
    call_id: Key
    model: str = Field(pattern=r"^[a-zA-Z0-9_-]+(?:[.][a-zA-Z0-9_-]+)*$", max_length=100)
    attempt: int = Field(ge=1, le=3)
    status: Literal[
        "Success", "Invalid", "Denied", "Transient", "Timeout", "Permanent", "Pending"
    ]
    latency_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    fee_source: Literal["Reported", "Estimated", "Unknown"]
    fee_usd: str | None = Field(pattern=r"^[0-9.]+$")


class Artifact(Record):
    invoice_id: Key
    version: int
    run_id: Key
    result: Key
    amount_minor: int | None


class Event(Record):
    sequence: int
    stage: Key
    prompt: Key
    result: Key
    recommendation: Key | None
    verdict: Key | None
    correction: tuple[int, int] | None
    tool: (
        Literal[
            "get_invoice_source",
            "lookup_inventory",
            "search_similar_items",
            "check_duplicate",
            "request_human_verification",
            "get_policy",
            "get_findings",
            "get_verification_status",
        ]
        | None
    )
    request: Key | None
    evidence_id: Key | None
    duration_ns: int | None
    corrections: int
    calls: list[Attempt]


class Manifest(Record):
    invoice_id: Key
    version: int = Field(gt=0)
    run_id: Key
    original_time: str = Field(pattern=r"^[0-9:T.+-]+$")
    policy: Key
    workflow: Literal["agent-v1"]
    schema_version: Literal[1]
    events: list[Event] = Field(min_length=1)
    evidence: dict[Key, Artifact]

    @model_validator(mode="after")
    def ordered(self):
        if datetime.fromisoformat(self.original_time).tzinfo is None:
            raise ValueError
        ids = [c.call_id for e in self.events for c in e.calls]
        if len(set(ids)) != len(ids):
            raise ValueError
        refs = set()
        for n, e in enumerate(self.events, 1):
            if (
                n != e.sequence
                or bool(e.tool) != bool(e.evidence_id)
                or bool(e.tool) != bool(e.request)
            ):
                raise ValueError
            if e.evidence_id:
                refs.add(e.evidence_id)
        if refs != self.evidence.keys() or any(
            (a.invoice_id, a.version, a.run_id) != (self.invoice_id, self.version, self.run_id)
            for a in self.evidence.values()
        ):
            raise ValueError
        return self


def render(raw, invoice, version, run):
    if raw is None:
        return dict(label="Replay unavailable")

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError
        return dict(pairs)

    import json

    json.loads(raw, object_pairs_hook=unique)
    bundle = Manifest.model_validate_json(raw)
    if (bundle.invoice_id, bundle.version, bundle.run_id) != (invoice, version, run):
        raise ValueError
    return dict(label="Historical Replay", **bundle.model_dump())
