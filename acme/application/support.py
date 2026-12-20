"""IT intervention and independent feedback. No financial transition authority."""

import json
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field

from acme.adapters.storage import opaque
from acme.application import operations
from acme.application.service import Request, allowed, error
from acme.domain.records import Key, Record

Reason = Annotated[str, Field(min_length=4, max_length=300, pattern=r"\S")]
Number = Annotated[int, Field(gt=0, lt=2**63)]


class Created(dict):
    """Marks only a newly committed command result for HTTP status selection."""


class Lookup(Record):
    payment_id: Key


class Claim(Record):
    job_id: Number


class Repair(Record):
    job_id: Number
    changed_cause: Literal["DEPENDENCY_RESTORED", "TRANSPORT_RESTORED"]
    evidence: Key
    reason: Reason


class Feedback(Record):
    invoice_id: Key
    version: Annotated[int, Field(strict=False, gt=0, lt=2**63)]
    run_id: Key
    category: Literal["extraction", "decision", "technical"]
    cause: Literal[
        "extraction_error",
        "vendor_revision",
        "accept",
        "challenge",
        "alternative",
        "technical_failure",
    ]
    target: Key
    evidence: Annotated[int, Field(strict=False, gt=0, lt=2**63)]
    reason: Reason


class Verdict(Record):
    feedback_id: Key
    verdict: Literal["verified", "disputed", "inconclusive"]
    cause: Key
    evidence: Annotated[int, Field(strict=False, gt=0, lt=2**63)]
    reason: Reason


class Recording(Record):
    run_id: Key
    action: Literal["export", "review"]


COMMANDS = (Claim, Repair, Feedback, Verdict, Recording)


def eligible(db, actor, now, invoice, category, judge=False):
    def has(cap):
        return allowed(db, actor, cap, invoice, now)

    if category == "technical":
        return has("inspect_jobs") and has("recover")
    return (
        has("read")
        and has("evidence")
        and (
            has("exception")
            if judge
            else has("edit")
            if category == "extraction"
            else has("approve_ap") or has("approve_vp")
        )
    )


def job_info(db, job_id):
    return db.execute(
        """select w.*,i.row_version,i.current_version,coalesce(w.run_id,a.run_id) as linked_run,
    r.checkpoint as committed,a.reason as stop,s.id as repair_id
    from work w join invoice i using(invoice_id)
    left join agent_state a on a.invoice_id=w.invoice_id and a.version=w.version
    and (w.run_id=a.run_id or w.run_id is null)
    left join run r on a.run_id=r.run_id
    left join support s on s.parent=cast(w.event_id as text) and s.kind='repair'
    where w.event_id=? order by a.rowid desc limit 1""",
        (job_id,),
    ).fetchone()


def blocked(j):
    if j["repair_id"]:
        return "Repair already linked"
    if (
        j["state"] != "DEAD_LETTER"
        or j["reason"] != "UNAVAILABLE"
        or j["stage"] != "agent_turn"
        or j["attempts"] != 3
    ):
        return "Only exhausted transient agent operations can be repaired"
    if (
        j["stop"]
        or j["current_version"] != j["version"]
        or j["revision"] != j["row_version"]
        or j["committed"] != j["checkpoint"]
    ):
        return "Checkpoint changed or held"


def execute(s, actor, cmd, rev, key, cid):
    Request(command_id=key, expected_revision=rev)
    digest = sha256(f"{type(cmd).__name__}:{cmd.model_dump_json()}:{rev}".encode()).hexdigest()
    if s.app.settings.profile != "demo" or s.app.settings.mode not in ("live", "offline"):
        return error("DENIED", cid)
    with s.stores.write() as db:
        now = s._now()
        parent = None
        if isinstance(cmd, (Repair, Claim)):
            j = job_info(db, cmd.job_id)
            if not j:
                return error("MISSING", cid)
            inv, v, run = j["invoice_id"], j["version"], j["linked_run"]
            kind, category, parent = (
                "claim" if isinstance(cmd, Claim) else "repair",
                "technical",
                str(cmd.job_id),
            )
        elif isinstance(cmd, Verdict):
            f = db.execute(
                "select * from support where kind='feedback' and id=?", (cmd.feedback_id,)
            ).fetchone()
            if not f or f["actor"] == actor:
                return error("DENIED", cid)
            inv, v, run = f["invoice_id"], f["version"], f["run_id"]
            kind, category, parent = (
                "verdict",
                json.loads(f["data"])["category"],
                cmd.feedback_id,
            )
        elif isinstance(cmd, Recording):
            row = db.execute(
                "select invoice_id,version from agent_state where run_id=?", (cmd.run_id,)
            ).fetchone()
            if not row:
                return error("MISSING", cid)
            inv, v = row
            run = parent = cmd.run_id
            kind, category = cmd.action, "technical"
        else:
            inv, v, run = cmd.invoice_id, cmd.version, cmd.run_id
            kind, category = "feedback", cmd.category
        if not eligible(db, actor, now, inv, category, kind == "verdict"):
            return error("DENIED", cid)
        if prior := operations.replay(db, actor, key, digest, cid):
            return prior
        i = db.execute(
            "select row_version,current_version from invoice where invoice_id=?", (inv,)
        ).fetchone()
        if not i or i[0] != rev:
            return error("STALE", cid)
        if (
            parent
            and db.execute(
                "select 1 from support where kind=? and parent=?", (kind, parent)
            ).fetchone()
        ):
            return error("CONFLICT", cid)
        if not db.execute(
            "select 1 from agent_state where invoice_id=? and version=? and run_id=?",
            (inv, v, run),
        ).fetchone():
            return error("MISSING", cid)
        id_ = opaque()
        result = dict(
            invoice_id=inv,
            command_id=key,
            revision=rev,
            state="recorded",
            allowed_actions=[],
            id=id_,
        )
        before = after = run
        if kind == "claim":
            if blocked(j):
                return error("REJECTED", cid)
            result.update(state="claimed", owner=actor)
        elif kind == "repair":
            if (
                blocked(j)
                or cmd.evidence.upper() in (j["reason"], "UNCHANGED", cmd.changed_cause)
                or len(cmd.evidence) < 5
                or cmd.reason.strip().upper() in ("UNCHANGED", j["reason"])
                or db.execute(
                    "select 1 from support where kind='repair' and run_id=? and json_extract(data,'$.evidence')=?",
                    (run, cmd.evidence),
                ).fetchone()
            ):
                return error("REJECTED", cid)
            before, after = parent, id_
            result.update(repair_id=id_, state="READY")
        elif kind in ("review", "export"):
            from acme.projections.support import trace

            manifest = trace(db, run)
            if kind == "export":
                if (
                    s.app.settings.mode != "live"
                    or s.model.transport is not None
                    or not any(e["calls"] for e in manifest["events"])
                    or db.execute(
                        "select 1 from audit_event where entity='usage' and run_id=? and provenance!='Measured'",
                        (run,),
                    ).fetchone()
                ):
                    return error("REJECTED", cid)
                db.execute(
                    "insert into recording values(?,?,?)", (run, actor, json.dumps(manifest))
                )
            else:
                prior = db.execute(
                    "select author,manifest from recording where run_id=?", (run,)
                ).fetchone()
                if not prior or prior[0] == actor or json.loads(prior[1]) != manifest:
                    return error("DENIED", cid)
                db.execute("insert into vetted values(?,?,?)", (run, actor, now))
        else:
            if kind == "feedback":
                valid = {
                    "extraction": ("extraction_error", "vendor_revision"),
                    "decision": ("accept", "challenge", "alternative"),
                    "technical": ("technical_failure",),
                }
                if cmd.cause not in valid[category]:
                    return error("INVALID", cid)
                result.update(feedback_id=id_, state="unverified")
            if category == "technical":
                job = job_info(db, cmd.evidence)
                if not job or job["linked_run"] != run or job["state"] != "DEAD_LETTER":
                    return error("INVALID", cid)
                repair = job["repair_id"]
                if kind == "feedback" and cmd.target != (repair or str(cmd.evidence)):
                    return error("INVALID", cid)
                outcome = db.execute(
                    "select state from work join support on event=event_id where id=?",
                    (repair,),
                ).fetchone()
                before, after = (
                    str(cmd.evidence),
                    f"{repair}:{outcome[0]}" if outcome else "DEAD_LETTER",
                )
            else:
                event = db.execute(
                    """select before_ref,after_ref from audit_event
                where invoice_id=? and version=? and run_id=? and event_id=? and entity='run'""",
                    (inv, v, run, cmd.evidence),
                ).fetchone()
                if not event:
                    return error("INVALID", cid)
                before, after = event
                if kind == "feedback" and (
                    category == "decision"
                    and cmd.target != "decision"
                    or category == "extraction"
                    and cmd.target
                    not in ("total", "supplier", "number", "due_date", "quantity", "issue_date")
                ):
                    return error("INVALID", cid)
            if kind == "verdict":
                result.update(feedback_id=parent, state=cmd.verdict)
        event = operations.save(
            db, s, actor, key, cid, digest, "support", id_, "support." + kind, kind, result
        )
        db.execute(
            "insert into support values(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                id_,
                event,
                kind,
                actor,
                inv,
                v,
                run,
                now,
                before,
                after,
                cmd.model_dump_json(),
                parent,
            ),
        )
        if kind == "repair":
            db.execute(
                """insert into work(event_id,invoice_id,version,revision,stage,checkpoint,run_id,state,operation)
            values(?,?,?,?,'agent_turn',?,?,'READY',?)""",
                (event, inv, v, rev, j["checkpoint"], run, event),
            )
        return Created(result)
