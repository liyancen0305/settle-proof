"""Demo-only approved synthetic evidence. Never writes an invoice or a payment."""

import json
from datetime import date
from hashlib import sha256
from typing import Literal

from pydantic import Field

from acme.application import operations
from acme.application.service import Request, allowed, error
from acme.domain.records import Key, Record


class Evidence(Record):
    source_id: Key
    invoice_id: Key
    version: int = Field(gt=0, lt=2**63)
    service_date: date
    approved: Literal[True]
    evidence_id: Key
    verifier: Key
    source: Literal["Synthetic"] = "Synthetic"


class WorkEntry(Evidence):
    kind: Literal["work_entry"] = "work_entry"
    role: Literal["AP", "AP Manager", "VP", "IT", "Auditor"]
    minutes: int = Field(ge=0, le=1440)
    rework: bool
    hourly_minor: int | None = Field(None, ge=0, le=10**8)
    replaces: Key | None = None


class FinanceEntry(Evidence):
    kind: Literal["error", "recovery", "prevention", "infrastructure", "fee"]
    transaction: Key
    amount_minor: int = Field(ge=0, lt=2**63)
    currency: Literal["USD"] = "USD"
    original: Key | None = None
    basis: Key | None = None


class Check(Evidence):
    kind: Literal["check"] = "check"
    outcome: Literal["paid", "rejected", "incorrect", "unresolved"]
    defect: Literal["incoming", "processing"] | None = None
    escaped: bool = False


class UnallocatedFee(Record):
    kind: Literal["unlinked_fee"] = "unlinked_fee"
    invoice_id: None = None
    version: None = None
    source_id: Key
    evidence_id: Key
    transaction: Key
    service_date: date
    amount_minor: int = Field(ge=0, lt=2**63)
    currency: Literal["USD"] = "USD"
    source: Literal["Synthetic"] = "Synthetic"
    approved: Literal[True]
    verifier: Key


TYPES = (WorkEntry, FinanceEntry, Check, UnallocatedFee)


def records(db, cutoff):
    for event, recorded, raw in db.execute(
        """select event_id,recorded_at,facts from audit_event join snapshot on after_ref=ref where entity='synthetic_finance' and event_id<=? order by event_id""",
        (cutoff,),
    ):
        yield dict(json.loads(raw), event_id=event, recorded_at=recorded)


def execute(s, actor, cmd, rev, key, cid):
    Request(command_id=key, expected_revision=rev)
    cmd = type(cmd).model_validate(cmd)
    digest = sha256((cmd.model_dump_json() + str(rev)).encode()).hexdigest()
    with s.stores.write() as db:
        now = s._now()
        if (
            s.app.settings.profile != "demo"
            or s.app.settings.mode != "offline"
            or not all(
                allowed(db, actor, c, cmd.invoice_id or "*", now)
                for c in ("exception", "read", "evidence")
            )
        ):
            return error("DENIED", cid)
        prior = operations.replay(db, actor, key, digest, cid)
        if prior is not None:
            return prior
        row = db.execute(
            "select current_version,row_version from invoice where invoice_id=?",
            (cmd.invoice_id,),
        ).fetchone()
        if isinstance(cmd, UnallocatedFee):
            if rev:
                return error("STALE", cid)
        elif not row or tuple(row) != (cmd.version, rev):
            return error("STALE", cid)
        if (
            cmd.service_date.isoformat() > now[:10]
            or cmd.verifier == actor
            or not allowed(db, cmd.verifier, "audit", cmd.invoice_id or "*", now)
        ):
            raise ValueError
        history = list(records(db, 2**63 - 1))
        if any(
            e["source_id"] == cmd.source_id or e["evidence_id"] == cmd.evidence_id
            for e in history
        ):
            return error("CONFLICT", cid)
        local = [
            e
            for e in history
            if (e["invoice_id"], e["version"]) == (cmd.invoice_id, cmd.version)
        ]
        if isinstance(cmd, WorkEntry) and cmd.replaces:
            if not any(
                e["kind"] == "work_entry" and e["source_id"] == cmd.replaces for e in local
            ) or any(e.get("replaces") == cmd.replaces for e in local):
                raise ValueError
        if isinstance(cmd, (FinanceEntry, UnallocatedFee)):
            if any(e.get("transaction") == cmd.transaction for e in history):
                return error("CONFLICT", cid)
        if isinstance(cmd, FinanceEntry):
            if cmd.kind in ("error", "prevention", "recovery") and not cmd.amount_minor:
                raise ValueError
            if cmd.kind == "infrastructure" and any(e["kind"] == cmd.kind for e in local):
                raise ValueError
            if cmd.kind == "prevention" and not cmd.basis:
                raise ValueError
            if cmd.kind == "recovery":
                original = next(
                    (
                        e
                        for e in local
                        if e["kind"] == "error" and e["source_id"] == cmd.original
                    ),
                    None,
                )
                if (
                    not original
                    or original["service_date"] > cmd.service_date.isoformat()
                    or cmd.amount_minor
                    + sum(e["amount_minor"] for e in local if e.get("original") == cmd.original)
                    > original["amount_minor"]
                ):
                    raise ValueError
            elif cmd.original:
                raise ValueError
        if isinstance(cmd, Check):
            f = json.loads(
                db.execute(
                    "select facts from audit_event join snapshot on after_ref=ref where audit_event.invoice_id=? and audit_event.version=? order by event_id desc limit 1",
                    (cmd.invoice_id, cmd.version),
                ).fetchone()[0]
            )
            if (
                cmd.outcome == "paid"
                and f["payment"] != "PAID"
                or cmd.outcome == "rejected"
                and f.get("approval", {}).get("state") != "REJECTED"
                or cmd.escaped
                and not cmd.defect
            ):
                raise ValueError
            if any(e["kind"] == "check" for e in local):
                raise ValueError
        result = cmd.model_dump(mode="json") | dict(approved_by=actor)
        operations.save(
            db,
            s,
            actor,
            key,
            cid,
            digest,
            "synthetic_finance",
            cmd.source_id,
            cmd.kind,
            "Approved fixture",
            result,
        )
        return result
