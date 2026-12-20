"""Role-specific observations and coverage. No private evidence leaves this module."""

import json
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal

from acme.application import usage
from acme.evaluation.scoring import p95
from acme.projections.finance import buckets

# Selection changes the displayed measures, never the denominator.
TIMING = "elapsed_seconds model_wall_seconds model_intervals human_actions on_time"
MEASURES = {
    "AP": {
        "Work": "completed_by_staff distinct_completed_invoices backlog rework_entries automatic_approvals waiting_party",
        "Timing": TIMING,
    },
    "VP": {
        "Approvals": "step_wait_hours returns sla_covered sla_eligible sla_rate sla_target_hours_by_revision waiting_steps",
        "Timing": TIMING,
    },
    "Auditor": {
        "Evidence": "source_and_validation traced authorization_paths overrides unknown_payments",
        "Quality": "verified_checks defects_by_origin escaped field_denominator adjudicated_feedback verified_extraction_error_reports",
    },
    "IT": {
        "Spend": "monthly_known_usd monthly_unpriced known_usd pending_tokens unpriced unlinked_usd unlinked_calls fees_per_accepted_usd agent_known_usd",
        "Reliability": "distinct_calls tokens missing_token_fields retries dlq p95_ms observed_latencies intake_failures",
    },
    "CFO": {"Timing": TIMING},
}


def filter_measures(result, measure):
    groups = MEASURES["AP" if result["role"] == "AP Manager" else result["role"]]
    result["measures"] = list(groups)
    if measure:
        if measure not in groups:
            raise ValueError
        result["operations"] = {k: result["operations"][k] for k in groups[measure].split()}


def timing(db, histories, calls, end, cutoff):
    spans = defaultdict(list)
    model = []
    waits = defaultdict(list)
    sla = []
    for event, raw in db.execute(
        """select event_id,data from control_log join audit_event on subject=id where area='technical' and event_id<=? order by event_id""",
        (cutoff,),
    ):
        row = json.loads(raw)
        if row.get("status") == "ACTIVE":
            sla.append((event, row["revision"], row["values"]["sla_hours"]))
    for c in calls:
        if c["latency_ms"] is None:
            continue
        t = datetime.fromisoformat(
            db.execute(
                "select recorded_at from audit_event where event_id=?", (c["event_id"],)
            ).fetchone()[0]
        ).timestamp()
        segment = (t, t + c["latency_ms"] / 1000, "active")
        spans[c["invoice_id"]].append(segment)
        model.append(segment)
    totals = Counter()
    decisions = []
    targets = {}
    returns = actions = 0
    for i, h in histories.items():
        stop = end
        previous = None
        opened = h[0]["at"]
        opened_event = h[0]["event"]
        for index, r in enumerate(h):
            f = r["facts"]
            state = f.get("approval", {}).get("state")
            if r["action"] in (
                "verification",
                "response",
                "exception_request",
                "exception_review",
                "clear_security",
                "comment_invoice",
                "edit_amount",
                "decide",
            ):
                actions += 1
            if state == "RETURNED" and previous != "RETURNED":
                returns += 1
            if previous != state:
                if previous in ("WAIT_AP", "WAIT_VP") and r["action"] == "decide":
                    hours = (r["at"] - opened).total_seconds() / 3600
                    waits[previous].append(hours)
                    revision, target = next(
                        ((rev, v) for event, rev, v in reversed(sla) if event <= opened_event),
                        (None, None),
                    )
                    if target:
                        targets[str(revision)] = target
                        decisions.append(hours <= target)
                opened = r["at"]
                opened_event = r["event"]
            previous = state
            if f["workflow"] in ("CLOSED", "SUPERSEDED") or state == "REJECTED":
                stop = r["at"]
                break
            until = h[index + 1]["at"] if index + 1 < len(h) else end
            kind = (
                "unplanned"
                if f["workflow"] in ("AWAITING_AUTHORIZATION", "PENDING_VERIFICATION")
                or f.get("holds")
                or f["payment"] in ("UNKNOWN", "FAILED", "RETRYABLE")
                else "intentional"
                if f["payment"] == "PLANNED"
                else "unknown"
            )
            spans[i].append((r["at"].timestamp(), until.timestamp(), kind))
        totals.update(buckets(h[0]["at"].timestamp(), stop.timestamp(), spans[i]))
    return dict(
        elapsed_seconds=dict(totals),
        model_wall_seconds=buckets(
            min(a for a, b, k in model), max(b for a, b, k in model), model
        )["active"]
        if model
        else None,
        model_intervals=len(model),
        human_actions=actions,
        step_wait_hours=dict(waits),
        returns=returns,
        sla_target_hours_by_revision=targets,
        sla_covered=len(decisions),
        sla_eligible=sum(map(len, waits.values())),
        sla_rate=sum(decisions) / len(decisions) if decisions else None,
    )


def spend(db, histories, ids, start, end, zone, cutoff, global_access, evidence):
    month = end.astimezone(zone).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    all_calls = [
        c
        for i, h in histories.items()
        for v in {r["facts"]["version"] for r in h}
        for c in usage.summary(db, i, v, cutoff)["attempts"]
    ]
    dates = {
        e: datetime.fromisoformat(t)
        for e, t in db.execute(
            "select event_id,recorded_at from audit_event where entity='usage' and event_id<=?",
            (cutoff,),
        )
    }
    for e in evidence:
        if e["kind"] in ("fee", "unlinked_fee"):
            dates[e["event_id"]] = datetime.fromisoformat(e["recorded_at"])
            all_calls.append(
                dict(
                    event_id=e["event_id"],
                    invoice_id=e["invoice_id"],
                    call_id=e["transaction"],
                    fee_usd=Decimal(e["amount_minor"]) / 100,
                    input_tokens=None,
                    output_tokens=None,
                    cause="fixture",
                    latency_ms=None,
                    role="Synthetic",
                )
            )
    calls = [c for c in all_calls if start <= dates[c["event_id"]] <= end]
    monthly = [c for c in all_calls if month <= dates[c["event_id"]] <= end]

    def fees(entries):
        return sum(
            (Decimal(c["fee_usd"]) for c in entries if c["fee_usd"] is not None), Decimal(0)
        )

    pending = dict(db.execute("select call_id,ceiling from allowance"))
    unpriced = sum(c["fee_usd"] is None for c in calls)
    tokens = [c[k] for c in calls for k in ("input_tokens", "output_tokens")]
    latencies = [c["latency_ms"] for c in calls if c["latency_ms"] is not None]
    dlq = sum(
        i in histories
        for (i,) in db.execute(
            "select invoice_id from work where state='DEAD_LETTER' and event_id<=?", (cutoff,)
        )
    )
    daily = defaultdict(list)
    agents = defaultdict(list)
    for call in calls:
        daily[dates[call["event_id"]].astimezone(zone).date().isoformat()].append(call)
        agents[call["role"] or "Unattributed"].append(call)

    def measure(group):
        known_tokens = [
            c["input_tokens"] + c["output_tokens"]
            for c in group
            if c["input_tokens"] is not None and c["output_tokens"] is not None
        ]
        durations = [c["latency_ms"] for c in group if c["latency_ms"] is not None]
        billed = [c for c in group if c["fee_usd"] is not None]
        return dict(
            calls=len(group),
            known_usd=str(fees(group)),
            priced=len(billed),
            mean_usd=str(fees(group) / len(billed)) if billed else None,
            tokens=sum(known_tokens) if len(known_tokens) == len(group) else None,
            mean_tokens=sum(known_tokens) / len(known_tokens) if known_tokens else None,
            token_coverage=len(known_tokens),
            p95_ms=p95(durations),
            observed_latencies=len(durations),
            failed=sum(c.get("status") not in ("Success", "Pending", None) for c in group),
        )

    return dict(
        daily={day: measure(group) for day, group in sorted(daily.items())},
        agents={name: measure(group) for name, group in sorted(agents.items())},
        intake_failures=db.execute(
            """select count(*) from upload_attempt u join snapshot s on s.ref=u.result_ref where u.recorded_at between ? and ? and json_extract(s.facts,'$.intake_outcome')='FAILED' and json_extract(s.facts,'$.event_id')<=?""",
            (start.isoformat(), end.isoformat(), cutoff),
        ).fetchone()[0]
        if global_access
        else None,
        distinct_calls=len(calls),
        tokens=sum(tokens) if None not in tokens else None,
        missing_token_fields=tokens.count(None),
        retries=sum(c["cause"] == "retry" for c in calls),
        dlq=dlq,
        p95_ms=p95(latencies),
        observed_latencies=len(latencies),
        monthly_known_usd=str(fees(monthly)),
        monthly_unpriced=sum(c["fee_usd"] is None for c in monthly),
        known_usd=str(fees(calls)),
        pending_tokens=sum(
            pending.get(c["call_id"], 0)
            for c in all_calls
            if c["input_tokens"] is None or c["output_tokens"] is None
        ),
        unpriced=unpriced,
        unlinked_usd=str(fees(c for c in calls if not c["invoice_id"])),
        unlinked_calls=sum(not c["invoice_id"] for c in calls),
        fees_per_accepted_usd=str(fees(calls) / len(ids)) if ids and not unpriced else None,
        agent_known_usd={
            a: str(fees(c for c in calls if c["role"] == a))
            for a in sorted({c["role"] for c in calls})
        },
    )


def metrics(
    db,
    role,
    histories,
    rows,
    ids,
    entries,
    calls,
    start,
    end,
    zone,
    cutoff,
    summary,
    global_access,
    evidence,
):
    if role == "IT":
        return dict(
            operations=spend(
                db, histories, ids, start, end, zone, cutoff, global_access, evidence
            )
        )
    selected = {i: h for i, h in histories.items() if i in ids}
    stats = timing(db, selected, calls, end, cutoff)
    stats["on_time"] = summary["on_time"]
    if role in ("AP", "AP Manager", "VP"):
        by = Counter()
        backlog = []
        completed = set()
        pending = set()
        for i, kind, opened, closed, opening, closing, closer, action in db.execute("""
            select t.subject,t.kind,t.opened,t.closed,o.event_id,c.event_id,e.actor_id,e.action
            from task t left join task_transition o on t.task_id=o.task_id and o.phase='opened'
            left join task_transition c on t.task_id=c.task_id and c.phase='closed'
            left join audit_event e on e.event_id=c.event_id order by t.opened,t.task_id"""):
            if i not in rows or opened > end.isoformat() or opening and opening > cutoff:
                continue
            if closed and closed <= end.isoformat() and (not closing or closing <= cutoff):
                if closed >= start.isoformat():
                    staff = (
                        closer
                        if action and not action.startswith(("agent.", "payment."))
                        else None
                    )
                    by[staff or "System or unattributed"] += 1
                    completed.add(i)
            else:
                pending.add(i)
                backlog.append(
                    dict(
                        task=kind,
                        hours=(end - datetime.fromisoformat(opened)).total_seconds() / 3600,
                    )
                )
        outstanding = Counter()
        for i, h in histories.items():
            opened_cases = {}
            revisions = {
                (r["facts"]["version"], r["facts"]["row_version"] - 1)
                for r in h
                if r["action"] in ("response", "verification")
            }
            for key, v, rev, at, raw in db.execute(
                "select id,version,revision,recorded,data from case_entry where invoice_id=? order by rowid",
                (i,),
            ):
                if (v, rev) not in revisions:
                    continue
                entry = json.loads(raw)
                if entry["kind"] == "verification":
                    opened_cases[key] = (entry["party"], datetime.fromisoformat(at))
                elif entry["kind"] == "response" and entry["case_id"] in opened_cases:
                    party, began = opened_cases.pop(entry["case_id"])
                    if i in ids:
                        stats["step_wait_hours"].setdefault("External", []).append(
                            (datetime.fromisoformat(at) - began).total_seconds() / 3600
                        )
            if rows[i]["facts"]["workflow"] == "PENDING_VERIFICATION":
                for party, _began in opened_cases.values():
                    outstanding[
                        party if party in ("warehouse", "supplier", "security") else "External"
                    ] += 1
        stats["waiting_party"] = dict(outstanding)
        replaced = {e.get("replaces") for e in entries}
        stats.update(
            completed_by_staff=dict(by),
            distinct_completed_invoices=len(completed),
            backlog=backlog,
            pending_invoices=len(pending),
            rework_entries=sum(
                e.get("rework", False) and e["source_id"] not in replaced for e in entries
            ),
            automatic_approvals=sum(
                rows[i]["facts"].get("approval", {}).get("state") == "AUTO_APPROVED"
                for i in ids
            ),
            waiting_steps=dict(
                Counter(
                    a
                    for r in rows.values()
                    if (a := r["facts"].get("approval", {}).get("state"))
                    in ("WAIT_AP", "WAIT_VP")
                )
            ),
        )
    if role == "Auditor":
        checks = [e for e in entries if e["kind"] == "check"]
        defects = [e for e in checks if e["defect"]]
        facts = [rows[i]["facts"] for i in ids]
        adjudicated = [
            (i, category, cause)
            for i, category, cause in db.execute(
                """
            select f.invoice_id,json_extract(f.data,'$.category'),json_extract(f.data,'$.cause')
            from support f join support v on v.parent=f.id and v.kind='verdict'
            where v.event<=? and v.recorded<=? and json_extract(v.data,'$.verdict')='verified'""",
                (cutoff, end.isoformat()),
            )
            if i in ids
        ]
        stats.update(
            adjudicated_feedback=len(adjudicated),
            verified_extraction_error_reports=sum(
                category == "extraction" and cause == "extraction_error"
                for i, category, cause in adjudicated
            ),
            source_and_validation=sum(
                bool(f.get("document_id") and f.get("validation_ref")) for f in facts
            ),
            traced=sum(bool(f.get("agent")) for f in facts),
            authorization_paths=sum(bool(f.get("approval", {}).get("basis_id")) for f in facts),
            overrides=sum(
                bool(
                    db.execute(
                        """select 1 from case_entry where invoice_id=? and version=? and revision=? and json_extract(data,'$.verdict')='approve'""",
                        (i, r["facts"]["version"], r["facts"]["row_version"] - 1),
                    ).fetchone()
                )
                for i, h in selected.items()
                for r in h
                if r["action"] == "exception_review"
            ),
            verified_checks=len(checks),
            defects_by_origin=dict(Counter(e["defect"] for e in defects)),
            escaped=sum(e["escaped"] for e in defects) if checks else None,
            field_denominator=None,
            unknown_payments=summary["counts"].get("unknown_payment", 0),
        )
    return dict(operations=stats)
