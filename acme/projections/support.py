"""Allowlisted operational and audit projections."""

import json
from collections import Counter
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from acme.application import budget, support, usage
from acme.application.service import allowed, error
from acme.domain.records import Key
from acme.projections.replay import Attempt, Manifest, render


class Query(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["health", "audit", "run_trace", "replay", "feedback"]
    download: bool = False
    cutoff: int = Field(2**63 - 1, ge=0, lt=2**63)
    as_of: datetime | None = None
    cursor: int = Field(0, ge=0)
    limit: int = Field(50, ge=1, le=200)
    invoice_id: Key | None = None
    version: int | None = Field(default=None, gt=0, lt=2**63)
    actor: Key | None = None
    action: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]{1,96}$")
    start: date | None = None
    end: date | None = None
    run_id: Key | None = None


def trace(db, run):
    ctx = json.loads(
        db.execute("select context from agent_state where run_id=?", (run,)).fetchone()[0]
    )
    ids = {k: ctx[k] for k in ("invoice_id", "version", "run_id")}
    calls = usage.summary(db, ctx["invoice_id"], ctx["version"], 2**63 - 1)["attempts"]
    events = []
    evidence = {}
    for t in db.execute(
        """select a.*,b.request,c.reference,c.status,c.result,c.duration_ns,s.result as stage_result
    from agent_turn a left join tool_reservation b using(turn_id) left join tool_call c using(turn_id)
    left join stage_result s on s.run_id=a.run_id and json_extract(s.result,'$.turn_id')=a.turn_id
    where a.run_id=? order by a.rowid""",
        (run,),
    ):
        if not events:
            start = t["started"]
        stage = json.loads(t["stage_result"] or "{}")
        request = json.loads(t["request"]) if t["reference"] else {}
        if ref := t["reference"]:
            evidence[ref] = dict(
                **ids,
                result=t["status"],
                amount_minor=json.loads(t["result"]).get("amount_minor"),
            )
        records = [
            {k: c[k] for k in Attempt.model_fields}
            for c in calls
            if c["turn_id"] == t["turn_id"]
        ]
        events.append(
            dict(
                sequence=len(events) + 1,
                stage=t["role"],
                prompt=ctx["prompts"][t["role"]],
                result=stage.get("reason")
                or stage.get("stage")
                or (records[-1]["status"] if records else "Uncommitted"),
                recommendation=(stage.get("advice") or {}).get("action"),
                verdict=(stage.get("advice") or {}).get("disposition"),
                correction=(stage["correction"]["before"], stage["correction"]["after"])
                if stage.get("correction")
                else None,
                tool=request.get("name"),
                request=request.get("reason_code"),
                evidence_id=ref,
                duration_ns=t["duration_ns"],
                corrections=stage.get("corrections", 0),
                calls=records,
            )
        )
    if not events:
        raise ValueError
    return Manifest(
        **ids,
        policy=ctx["policy"],
        original_time=start,
        workflow="agent-v1",
        schema_version=1,
        events=events,
        evidence=evidence,
    ).model_dump(mode="json")


def health(db, s, now, actor):
    def age(at):
        return (
            max(
                0,
                int((datetime.fromisoformat(now) - datetime.fromisoformat(at)).total_seconds()),
            )
            if at
            else None
        )

    seen = db.execute("select max(seen) from heartbeat").fetchone()[0]
    worker = (
        ("missing" if not seen or age(seen) > 60 else "active")
        if s.worker_expected
        else "synchronous"
    )
    jobs = []
    groups = {}
    ready = []
    for w in db.execute("""select w.event_id,w.state,w.available,w.due,e.recorded_at,w.reason
        from work w join audit_event e using(event_id) order by w.event_id"""):
        if (
            w["state"] in ("READY", "RETRY_WAIT")
            and w["available"] <= s.app.clock.now().timestamp()
            and (not w["due"] or w["due"] <= s.app.clock.today().isoformat())
        ):
            ready.append(age(w["recorded_at"]))
        if w["state"] != "DEAD_LETTER" and w["reason"] not in (
            "BUDGET_HOLD",
            "STORAGE_FAILURE",
        ):
            continue
        j = support.job_info(db, w["event_id"])
        job = {
            k: j[k]
            for k in (
                "event_id",
                "stage",
                "attempts",
                "checkpoint",
                "reason",
                "repair_id",
                "invoice_id",
                "version",
                "row_version",
                "linked_run",
            )
        }
        link = db.execute(
            "select state,attempts from support join work on event=event_id where id=?",
            (j["repair_id"],),
        ).fetchone()
        stop = support.blocked(j) or (
            None
            if allowed(db, actor, "recover", j["invoice_id"], now)
            else "Recovery access required"
        )
        last = db.execute(
            """select json_extract(result,'$.stage') from stage_result
        where run_id=? and checkpoint<=? and json_extract(result,'$.reason') is null order by checkpoint desc limit 1""",
            (j["linked_run"], j["checkpoint"]),
        ).fetchone()
        job.update(
            last_stage=last[0] if last else None,
            blocked=stop,
            repair=dict(link) if link else None,
            budget=budget.balance(db, j["invoice_id"], s.limits),
        )
        jobs.append(job)
        if not link and j["revision"] == j["row_version"]:
            g = groups.setdefault(
                w["reason"],
                dict(count=0, oldest=0, owner="AP" if w["reason"] == "BUDGET_HOLD" else "IT"),
            )
            g["count"] += 1
            g["oldest"] = max(age(w["recorded_at"]), g["oldest"])
    last = db.execute("""select r.run_id,json_extract(s.result,'$.at') as at from run r join stage_result s using(run_id)
    where json_extract(s.result,'$.review_complete')=1 order by s.rowid desc limit 1""").fetchone()
    monthly = []
    failures = 0
    for inv, v in db.execute(
        "select distinct invoice_id,version from audit_event where entity='usage'"
    ):
        for c in usage.summary(db, inv, v, 2**63 - 1)["attempts"]:
            failures += c["status"] not in ("Success", "Pending")
            if (
                db.execute(
                    "select recorded_at from audit_event where event_id=?", (c["event_id"],)
                ).fetchone()[0][:7]
                == now[:7]
            ):
                monthly.append(c)
    payments = Counter(
        r[0]
        for r in db.execute(
            "select state from payment where state in ('UNKNOWN','DISPATCHING','RETRYABLE','PLANNED')"
        )
    )
    return dict(
        worker=worker,
        heartbeat=seen,
        heartbeat_age=age(seen),
        ready=len(ready),
        oldest=max(ready, default=None),
        last_success=dict(last) if last else None,
        outstanding=sum(payments.values()),
        investigations=[
            dict(r)
            for r in db.execute(
                "select payment_id,invoice_id,version,row_version,state from payment join invoice using(invoice_id) where state in ('UNKNOWN','DISPATCHING')"
            )
            if allowed(db, actor, "query_bank", r["invoice_id"], now)
        ],
        unknown=payments["UNKNOWN"],
        payments=dict(payments),
        model_failures=failures,
        groups=groups,
        jobs=jobs,
        monthly=dict(
            month=now[:7],
            enforced=False,
            known_usd=str(
                sum((Decimal(c["fee_usd"]) for c in monthly if c["fee_usd"]), Decimal(0))
            ),
            sources=dict(Counter(c["fee_source"] for c in monthly)),
            unknown=sum(c["fee_usd"] is None for c in monthly),
        ),
        budgets={
            i: budget.balance(db, i, s.limits)
            for (i,) in db.execute("select distinct invoice_id from allowance")
        },
    )


def browse(s, actor, scope, filters, cid):
    q = Query.model_validate(filters)
    if scope != "workspace" or s.app.settings.profile != "demo":
        return error("DENIED", cid)
    with s.stores.connect() as db, db:
        db.execute("begin")
        now = s._now()

        def has(cap, inv="*"):
            return allowed(db, actor, cap, inv, now)

        if q.kind == "health" and has("inspect_jobs"):
            return health(db, s, now, actor)
        if q.kind == "audit":
            if q.start and q.end and q.end < q.start:
                raise ValueError
            if not has("audit", q.invoice_id or "*"):
                return error("DENIED", cid)
            export = (
                s.app.settings.exports
                and actor == "auditor"
                and has("export_audit")
                and has("read", q.invoice_id or "*")
                and has("evidence", q.invoice_id or "*")
            )
            if q.download and (not export or not q.as_of or "cutoff" not in filters):
                return error("DENIED", cid)
            instant = datetime.fromisoformat(now)
            if q.as_of and (not q.as_of.tzinfo or q.as_of > instant):
                raise ValueError
            at = (q.as_of or instant).astimezone(instant.tzinfo).isoformat()
            events = []
            for e in db.execute(
                """select event_id,invoice_id,version,actor_id,action,recorded_at,mode from audit_event
            where (invoice_id is not null or entity='controls') and entity not in ('support','usage') and mode in ('offline','live') and event_id<=? and recorded_at<=? order by event_id desc""",
                (q.cutoff, at),
            ):
                inv = e["invoice_id"]
                if not has("read", inv) or not has("audit", inv) or not has("evidence", inv):
                    continue
                day = date.fromisoformat(e["recorded_at"][:10])
                if (
                    q.start
                    and day < q.start
                    or q.end
                    and q.end < day
                    or q.invoice_id
                    and inv != q.invoice_id
                    or q.version
                    and q.version != e["version"]
                    or q.actor
                    and q.actor != e["actor_id"]
                    or q.action
                    and q.action != e["action"]
                ):
                    continue
                events.append(dict(e))
            cutoff = events[0]["event_id"] if events else 0
            params = q.model_dump(
                mode="json", exclude_none=True, exclude={"kind", "download", "cursor", "limit"}
            ) | dict(cutoff=cutoff, as_of=at)
            stop = q.cursor + q.limit
            return dict(
                events=events if q.download else events[q.cursor : stop],
                total=len(events),
                params=params,
                export=export,
                provenance="Scoped business events v1",
                zone="UTC",
                next_params=params | dict(cursor=stop, limit=q.limit)
                if stop < len(events)
                else None,
            )
        if q.kind in ("run_trace", "replay"):
            cap = "inspect_jobs" if q.kind == "run_trace" else "audit"
            if not db.execute(
                "select 1 from grant_record where actor_id=? and capability=?", (actor, cap)
            ).fetchone():
                return error("DENIED", cid)
            row = db.execute(
                "select invoice_id,version from agent_state where run_id=?", (q.run_id,)
            ).fetchone()
            if (
                not row
                or q.invoice_id
                and row[0] != q.invoice_id
                or q.version
                and row[1] != q.version
            ):
                return error("MISSING", cid)
            inv, v = row
            if q.kind == "run_trace" and has("inspect_jobs", inv):
                data = trace(db, q.run_id)
                for artifact in data["evidence"].values():
                    artifact["amount_minor"] = None
                for event in data["events"]:
                    event["correction"] = None
                return data
            if q.kind == "replay" and all(has(c, inv) for c in ("read", "audit", "evidence")):
                raw = db.execute(
                    "select manifest from recording join vetted using(run_id) where run_id=? and author<>reviewer",
                    (q.run_id,),
                ).fetchone()
                return render(raw[0] if raw else None, inv, v, q.run_id)
        if q.kind == "feedback" and q.invoice_id:
            inv = q.invoice_id

            def ok(cat, judge=False):
                return support.eligible(db, actor, now, inv, cat, judge)

            categories = [c for c in ("decision", "extraction", "technical") if ok(c)]
            if categories or ok("decision", True):
                rows = []
                for f in db.execute(
                    """select f.*,v.data verdict,v.actor reviewer from support f left join support v
                    on v.parent=f.id and v.kind='verdict' where f.kind='feedback' and f.invoice_id=?""",
                    (inv,),
                ):
                    data = json.loads(f["data"])
                    cat = data["category"]
                    if ok(cat) or ok(cat, True):
                        rows.append(
                            dict(
                                dict(f),
                                data=data,
                                can_judge=actor != f["actor"]
                                and ok(cat, True)
                                and not f["verdict"],
                            )
                        )
                info = db.execute(
                    "select row_version,current_version from invoice where invoice_id=?", (inv,)
                ).fetchone()
                if not info:
                    return error("MISSING", cid)
                ref = db.execute(
                    "select event_id,run_id from audit_event where invoice_id=? and version=? and entity='run' order by event_id desc limit 1",
                    (inv, info[1]),
                ).fetchone()
                return dict(
                    items=rows,
                    categories=categories,
                    revision=info[0],
                    version=info[1],
                    invoice_id=inv,
                    ref=dict(ref) if ref else None,
                )
    return error("DENIED", cid)
