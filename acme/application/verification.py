"""Append-only verification records. A response never changes a finding."""

import json
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import Field

from acme.adapters.storage import Stale, opaque
from acme.application.batches import validate_email
from acme.application.service import Command, grant
from acme.domain.records import Key

Text = Annotated[str, Field(max_length=500, pattern=r"\S")]
STOCK = ("STOCK_SHORT", "ZERO_STOCK")


class Open(Command):
    kind: Literal["verification"] = "verification"
    reason: Text
    party: Text


class Response(Open):
    kind: Literal["response"] = "response"
    case_id: Key
    person: Text
    contacted: Text
    evidence: Text
    channel: Literal["email", "phone", "in_person"]
    email_url: Text | None = None
    unsolicited: bool = False


class Resolve(Command):
    kind: Literal["clear_security"] = "clear_security"
    reason: Text
    finding_id: Key
    occurrence_id: Key
    evidence_id: Key
    response_id: Key


class ExceptionRequest(Command):
    kind: Literal["exception_request"] = "exception_request"
    reason: Text
    finding_id: Key
    response_id: Key
    expires: Text


class Review(Command):
    kind: Literal["exception_review"] = "exception_review"
    reason: Text
    request_id: Key
    verdict: Literal["approve", "reject", "withdraw"]


MODELS = (Open, Response, Resolve, ExceptionRequest, Review)


def history(db, subject):
    return [
        dict(json.loads(r["data"]), id=r["id"], actor=r["actor"], recorded=r["recorded"])
        for r in db.execute(
            "select * from case_entry where invoice_id=? and version=? order by rowid", subject
        )
    ]


def save(db, cmd, actor, now, rev, **extra):
    db.execute(
        "insert into case_entry values(?,?,?,?,?,?,?)",
        (
            opaque(),
            cmd.invoice_id,
            cmd.version,
            actor,
            now,
            rev,
            json.dumps(cmd.model_dump() | extra),
        ),
    )


def instant(s):
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        raise ValueError
    return dt.astimezone(UTC)


def valid(service, request, response, now):
    period = getattr(service, "exception_days", None)
    return (
        period
        and response["channel"] in getattr(service, "exception_channels", ())
        and response["party"].casefold() == "warehouse"
        and instant(now)
        < instant(request["expires"])
        <= instant(response["contacted"]) + timedelta(days=period)
    )


def exceptions(db, service, subject, now):
    if db.execute("pragma user_version").fetchone()[0] < 11:
        return []
    entries = {e["id"]: e for e in history(db, subject)}
    result = []
    for (fid,) in db.execute(
        "select finding_id from finding where invoice_id=? and version=? and disposition='EXCEPTION' and active=0 order by rowid",
        subject,
    ):
        request = next(
            e
            for e in reversed(entries.values())
            if e.get("finding_id") == fid and e["kind"] == "exception_request"
        )
        review = next(
            e for e in reversed(entries.values()) if e.get("request_id") == request["id"]
        )
        g = grant(
            db, review["actor"], "exception", subject[0], now, review["authority"]["grant_id"]
        )
        if (
            not g
            or dict(g) != review["authority"]
            or review["verdict"] != "approve"
            or not valid(service, request, entries[request["response_id"]], now)
        ):
            raise Stale
        result.append(review)
    return result


def effective(db, subject, holds):
    cleared = {
        r[0]
        for r in db.execute(
            "select code from finding where invoice_id=? and version=? and disposition='EXCEPTION' and active=0",
            subject,
        )
    }
    active = {
        r[0]
        for r in db.execute(
            "select code from finding where invoice_id=? and version=? and active=1", subject
        )
    }
    return tuple(h for h in holds if h not in cleared - active)


def apply(db, service, cmd, actor, now, rev):
    sub = (cmd.invoice_id, cmd.version)
    if not db.execute(
        "select 1 from invoice where invoice_id=? and workflow='PENDING_VERIFICATION'", sub[:1]
    ).fetchone():
        raise Stale
    entries = history(db, sub)

    def find(kind, key):
        for e in entries:
            if e["id"] == key and e["kind"] == kind:
                return e
        raise Stale

    extra = {}
    clear = None
    if isinstance(cmd, Response):
        case = find("verification", cmd.case_id)
        if cmd.party != case["party"] or instant(cmd.contacted) > instant(now):
            raise ValueError
        validate_email(cmd.email_url)
    elif isinstance(cmd, Resolve):
        find("response", cmd.response_id)
        occurrence = db.execute(
            "select * from security_occurrence where invoice_id=? and version=? and finding_id=? and occurrence_id=? and evidence_id=?",
            (*sub, cmd.finding_id, cmd.occurrence_id, cmd.evidence_id),
        ).fetchone()
        from acme.application.intake import MissingSource, verify_original

        doc = db.execute(
            "select document_id from invoice_version where invoice_id=? and version=?", sub
        ).fetchone()[0]
        try:
            verify_original(db, service.app.root, doc)
        except MissingSource:
            raise Stale from None
        if not occurrence:
            raise Stale
        extra["occurrence"] = dict(occurrence)
        clear = (cmd.finding_id, "SECURITY_VERIFIED", "PROMPT_INJECTION")
        pending, canonical = db.execute(
            "select pending,canonical_id from obligation_control join invoice using(canonical_id) where invoice_id=?",
            sub[:1],
        ).fetchone()
        db.execute(
            "update obligation_control set pending=? where canonical_id=?",
            (
                json.dumps(
                    [p for p in json.loads(pending) if p.get("finding_id") != cmd.finding_id]
                ),
                canonical,
            ),
        )
    elif isinstance(cmd, ExceptionRequest):
        find("response", cmd.response_id)
        if any(
            e["kind"] == "exception_request"
            and e["finding_id"] == cmd.finding_id
            and not any(r.get("request_id") == e["id"] for r in entries)
            and instant(e["expires"]) > instant(now)
            for e in entries
        ):
            raise Stale
        if instant(cmd.expires) <= instant(now):
            raise ValueError
        if not db.execute(
            "select 1 from finding where invoice_id=? and version=? and finding_id=? and active and code in ('STOCK_SHORT','ZERO_STOCK')",
            (*sub, cmd.finding_id),
        ).fetchone():
            raise Stale
    elif isinstance(cmd, Review):
        request = find("exception_request", cmd.request_id)
        response = find("response", request["response_id"])
        if any(e.get("request_id") == cmd.request_id for e in entries):
            raise Stale
        if cmd.verdict == "withdraw":
            if actor != request["actor"]:
                raise Stale
        else:
            if actor in (request["actor"], response["actor"]):
                raise Stale
            extra["authority"] = dict(grant(db, actor, "exception", cmd.invoice_id, now))
            if cmd.verdict == "approve":
                if not valid(service, request, response, now):
                    raise Stale
                clear = (request["finding_id"], "EXCEPTION", None)
    if clear:
        fid, disposition, code = clear
        row = db.execute(
            "select code from finding where invoice_id=? and version=? and finding_id=? and active",
            (*sub, fid),
        ).fetchone()
        if not row or (row[0] != code if code else row[0] not in STOCK):
            raise Stale
        db.execute(
            "update finding set active=0,disposition=? where finding_id=?", (disposition, fid)
        )
        if not db.execute(
            "select 1 from finding where invoice_id=? and version=? and active and code=?",
            (*sub, row[0]),
        ).fetchone():
            db.execute(
                "update agent_state set reason=null where invoice_id=? and version=? and reason=?",
                (*sub, row[0]),
            )
    save(db, cmd, actor, now, rev, **extra)
