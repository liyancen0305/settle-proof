"""AP disposition of unfinished mandatory reviews."""

import json

from acme.adapters.storage import Stale, opaque
from acme.application import budget
from acme.application.service import allowed, freeze

ACTIONS = (
    "handoff",
    "external_payment",
    "manual_recommendation",
    "evidence",
    "reject",
    "resume_review",
)
STOPS = ("MODEL_FAILURE", "MODEL_UNAVAILABLE", "LIVE_CONFIGURATION", "BUDGET_HOLD")


def pending(db, i, v):
    row = db.execute(
        """select reason,role,run_id from agent_state where invoice_id=? and version=? order by rowid desc limit 1""",
        (i, v),
    ).fetchone()
    return row if row and row["reason"] in STOPS else None


def blocked(db, i):
    if db.execute("pragma user_version").fetchone()[0] < 13:
        return False
    return bool(
        db.execute(
            """with recursive family(id) as (select canonical_id from invoice where invoice_id=? union select b.canonical_id from family
    join invoice a on a.canonical_id=id join ruling r on a.invoice_id in (r.survivor,r.retired)
    join invoice b on b.invoice_id in (r.survivor,r.retired))
    select 1 from family join invoice on canonical_id=id join takeover using(invoice_id)
    where action in ('handoff','external_payment','reject')""",
            (i,),
        ).fetchone()
    )


def apply(db, s, cmd, task, actor, key, cid, now):
    from acme.application.operations import audit

    i, v = task["subject"], task["version"]
    stop = pending(db, i, v)
    if not stop or task["kind"] != "Review invoice":
        raise Stale
    if cmd.action == "reject" and not allowed(db, actor, "approve_ap", i, now):
        return s._deny(db, actor, cid)
    if cmd.action in ("handoff", "external_payment") and not cmd.case_id:
        raise ValueError
    if cmd.action == "resume_review":
        if (
            s.model is None
            or blocked(db, i)
            or db.execute("select paused from dispatch_control").fetchone()[0]
        ):
            raise Stale
        if stop["reason"] == "BUDGET_HOLD":
            needed = db.execute(
                "select json_extract(result,'$.required_tokens') from stage_result where run_id=? order by rowid desc limit 1",
                (stop["run_id"],),
            ).fetchone()[0]
            if not needed or budget.balance(db, i, s.limits)["remaining"] < needed:
                raise Stale
    before = freeze(db, i)
    db.execute(
        "insert into takeover values(?,?,?,?,?,?)", (i, v, cmd.action, cmd.case_id, actor, now)
    )
    if cmd.action in ("reject", "resume_review"):
        state = "CLOSED" if cmd.action == "reject" else "REVIEWING"
        revision = db.execute(
            "update invoice set workflow=?,row_version=row_version+1 where invoice_id=? and current_version=? and workflow='PENDING_VERIFICATION' returning row_version",
            (state, i, v),
        ).fetchone()
        if not revision:
            raise Stale
        if cmd.action == "resume_review":
            db.execute(
                "insert into case_entry values(?,?,?,?,?,?,?)",
                (
                    opaque(),
                    i,
                    v,
                    actor,
                    now,
                    revision[0] - 1,
                    json.dumps(dict(kind="resume_review", reason=cmd.reason)),
                ),
            )
            db.execute("update agent_state set reason=null where run_id=?", (stop["run_id"],))
        audit(
            db,
            s,
            actor,
            key,
            cid,
            "invoice",
            i,
            "review." + cmd.action,
            cmd.reason,
            freeze(db, i),
            i,
            v,
            before,
        )
