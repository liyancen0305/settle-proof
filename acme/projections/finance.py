"""Operating reports from immutable snapshots. Dates in the client's schedule zone."""

import json
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal as D
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from acme.adapters.storage import FIXTURES
from acme.application import usage
from acme.application.finance import records
from acme.application.schedule import DAY, calendar
from acme.application.service import allowed, error
from acme.domain.economics import Scenario, cost


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["brief", "metrics"]
    download: bool = False
    as_of: datetime | None = None
    week: date | None = None
    start: date | None = None
    end: date | None = None
    received: date | None = None
    workflow: str | None = Field(None, pattern="^[A-Z_]{1,50}$")
    measure: str | None = Field(None, max_length=20)
    days: int = Field(30, ge=1, le=366)
    cutoff: int = Field(2**63 - 1, ge=0, lt=2**63)
    bucket: (
        Literal[
            "scheduled",
            "settled",
            "blocked",
            "due_unscheduled",
            "overdue",
            "pending_l3",
            "outstanding",
            "matured",
            "unknown_payment",
            "missing_amount",
            "missing_due",
            "disputed",
            "due_7",
            "due_30",
            "plan_7",
            "plan_30",
            "confirmed",
            "excluded_from_cash",
        ]
        | None
    ) = None
    cursor: int = Field(0, ge=0, lt=2**31)
    limit: int = Field(25, ge=1, le=100)


def midnight(day, zone):
    return datetime.combine(day, time.min, zone).astimezone(UTC)


def week_bounds(day, zone):
    monday = day - DAY * day.weekday()
    return midnight(monday, zone), midnight(monday + 7 * DAY, zone)


def buckets(start, end, intervals):
    """Classify half-open intervals in priority order. Gaps stay unknown."""
    spans = [
        (max(start, a), min(end, b), k)
        for a, b, k in intervals
        if a < b and a < end and b > start
    ]
    points = sorted({start, end, *[t for a, b, k in spans for t in (a, b)]})
    totals = dict.fromkeys(("active", "unplanned", "intentional", "unknown"), 0)
    for a, b in zip(points, points[1:], strict=False):
        group = next(
            (k for k in totals if any(left <= a < r and t == k for left, r, t in spans)),
            "unknown",
        )
        totals[group] += b - a
    return totals


def connected(rows):
    groups = []
    for i, r in rows.items():
        for match in r["facts"].get("matches", []):
            keys = {i, match["case_id"]}
            for group in groups.copy():
                if keys & group:
                    keys.update(group)
                    groups.remove(group)
            groups.append(keys)
    return [sorted(g & rows.keys()) for g in groups]


def detail(i, r, zone, asof):
    f = r["facts"]
    a = f.get("approval", {})
    pay = f["payment"]
    actual = (f.get("last_observation") or {}).get("settled_at")
    settled = (
        datetime.fromisoformat(actual).astimezone(zone).date()
        if actual and pay == "PAID"
        else None
    )
    due = date.fromisoformat(f["due_date"]) if f.get("due_date") else None
    plan = (
        date.fromisoformat(f["target_date"])
        if f.get("target_date")
        and pay in ("PLANNED", "PAID", "RETRYABLE", "UNKNOWN", "DISPATCHING")
        else None
    )
    version = f["version"]
    return dict(
        invoice_id=i,
        version=version,
        receipt_id=r["ref"],
        event=r["event"],
        url=f"/invoices/{i}/versions/{version}/receipt?as_of_event_id={r['event']}",
        amount_minor=f["amount_minor"] if f["currency"] == "USD" else None,
        due=due,
        plan=plan,
        actual=settled,
        payment=pay,
        days_late=(settled - due).days if settled and due else None,
        calendar=(f.get("schedule") or {}).get("calendar"),
        schedule_revision=(f.get("schedule") or {}).get("revision"),
        age_hours=round(max(0, (asof - r["changed"]).total_seconds() / 3600), 2),
        pending_l3=a.get("effective") == 3 and a.get("state") in ("WAIT_AP", "WAIT_VP"),
        blocked=bool(f.get("holds"))
        or f["workflow"] == "PENDING_VERIFICATION"
        or pay == "FAILED",
        issue=a.get("state") if a.get("state") in ("WAIT_AP", "WAIT_VP") else f["workflow"],
        buckets=[],
    )


def cash(rows, start, end, asof, zone):
    today = asof.astimezone(zone).date()
    first, last = start.astimezone(zone).date(), end.astimezone(zone).date()
    groups = connected(rows)
    disputed = {i for g in groups for i in g}
    totals = dict.fromkeys(
        "outstanding pending_l3_amount scheduled settled due_unscheduled overdue blocked due_7 plan_7 due_30 plan_30".split(),
        0,
    )
    counts = Counter()
    details = {}
    matured = []
    for i, r in rows.items():
        f = r["facts"]
        d = detail(i, r, zone, asof)
        paid = d["payment"] == "PAID"
        if not paid and (
            f["workflow"] == "SUPERSEDED" or f.get("approval", {}).get("state") == "REJECTED"
        ):
            continue
        details[i] = d
        due, plan = d["due"], d["plan"]

        def mark(name, d=d):
            d["buckets"].append(name)
            counts[name] += 1
            if name in totals and d["amount_minor"] is not None:
                totals[name] += d["amount_minor"]

        if d["amount_minor"] is None:
            mark("missing_amount")
        if not due:
            mark("missing_due")
        if i in disputed:
            mark("disputed")
        if d["payment"] in ("UNKNOWN", "DISPATCHING"):
            mark("unknown_payment")
            continue
        if i in disputed and not paid:
            continue
        if plan and first <= plan < last:
            mark("scheduled")
            if paid:
                mark("settled")
        if due and first <= due < min(today, last) and (not paid or d["actual"]):
            mark("matured")
            matured.append(paid and d["days_late"] <= 0)
        if paid:
            mark("confirmed")
            continue
        mark("outstanding")
        if d["pending_l3"]:
            mark("pending_l3")
            if d["amount_minor"] is not None:
                totals["pending_l3_amount"] += d["amount_minor"]
        if d["blocked"]:
            mark("blocked")
        if due and first <= due < last and not plan:
            mark("due_unscheduled")
        if due and due < today:
            mark("overdue")
        for n in (7, 30):
            for k, t in (("due", due), ("plan", plan)):
                if t and today <= t < today + n * DAY:
                    mark(f"{k}_{n}")
    for d in details.values():
        for k in ("plan", "due", "actual"):
            if d[k]:
                d[k] = d[k].isoformat()
    return dict(
        totals_minor=totals,
        pending_l3=counts["pending_l3"],
        counts=dict(counts),
        disputes=[
            dict(owner="AP", alternatives=[details[i] for i in g if i in details])
            for g in groups
        ],
        on_time=dict(
            matured=len(matured),
            on_time=sum(matured),
            rate=sum(matured) / len(matured) if matured else None,
            excluded=len(rows) - len(matured),
        ),
    ), list(details.values())


def trend(rows, start, asof, zone):
    periods = []
    for n in range(3, -1, -1):
        first = start.astimezone(zone).date() - timedelta(weeks=n)
        left, right = week_bounds(first, zone)
        summary, _ = cash(rows, left, right, asof, zone)
        obs = summary["on_time"]
        periods.append(
            dict(
                week=first.isoformat(),
                complete=right <= asof + timedelta(microseconds=1),
                **obs,
            )
        )
    eligible = sum(p["matured"] for p in periods)
    hits = sum(p["on_time"] for p in periods)
    return dict(
        periods=periods,
        on_time=hits,
        matured=eligible,
        rate=hits / eligible if eligible else None,
    )


def economics(ids, entries, calls):
    replaced = {e.get("replaces") for e in entries}
    work = [
        dict(
            e, hourly_usd=D(e["hourly_minor"]) / 100 if e["hourly_minor"] is not None else None
        )
        for e in entries
        if e["kind"] == "work_entry" and e["source_id"] not in replaced
    ]
    infra = Counter()
    fees = []
    verified = {}
    for e in entries:
        i = e["invoice_id"]
        if e["kind"] == "infrastructure":
            infra[i] += D(e["amount_minor"]) / 100
        if e["kind"] == "fee":
            fees.append(dict(call_id=e["transaction"], fee_usd=D(e["amount_minor"]) / 100))
        if e["kind"] == "check":
            verified[i] = e["outcome"]
    result = cost(ids, calls + fees, work, infra, verified)
    result.update(
        approved_minutes=sum(e["minutes"] for e in work) if work else None,
        rework_minutes=sum(e["minutes"] for e in work if e["rework"]) if work else None,
        rate_sources=[
            dict(source=e["source_id"], role=e["role"], hourly_minor=e["hourly_minor"])
            for e in work
        ],
    )

    def amount(kind):
        return sum(e["amount_minor"] for e in entries if e["kind"] == kind)

    loss = [e for e in entries if e["kind"] in ("error", "prevention", "recovery")]
    result["loss"] = dict(
        verified_errors=sum(e["kind"] == "error" for e in loss),
        realized_minor=amount("error") - amount("recovery") if amount("error") else None,
        recovered_minor=amount("recovery") if amount("error") else None,
        prevented_minor=amount("prevention") or None,
        evidence=loss,
        coverage="Synthetic verified portions only · N/A without evidence",
    )
    return result


def report(s, actor, scope, filters, cid):
    if (
        scope != "workspace"
        or actor not in FIXTURES
        or s.app.settings.profile not in ("demo", "scenario")
        or s.app.settings.mode == "replay"
    ):
        return error("DENIED", cid)
    role = FIXTURES[actor][0]
    cap = "inspect_jobs" if role == "IT" else "read"
    with s.stores.connect() as db, db:
        db.execute("begin")
        now = s._now()
        scopes = {
            r[0]
            for r in db.execute(
                "select scope from grant_record where actor_id=? and capability=?", (actor, cap)
            )
            if allowed(db, actor, cap, r[0], now)
        }
        if not scopes:
            return error("DENIED", cid)
        if filters["kind"] == "scenario":
            if (
                role != "CFO"
                or "*" not in scopes
                or not allowed(db, actor, "finance", "*", now)
            ):
                return error("DENIED", cid)
            if set(filters) != {"kind", "inputs"}:
                raise ValueError
            return Scenario.model_validate(filters["inputs"]).preview()
        q = Window.model_validate(filters)
        instant = datetime.fromisoformat(now)
        if q.as_of:
            if not q.as_of.tzinfo or q.as_of > instant or q.as_of.year < 1900:
                raise ValueError
            instant = q.as_of.astimezone(UTC)
        zone = ZoneInfo(calendar(s.app.settings)["zone"])
        today = instant.astimezone(zone).date()
        if q.kind == "brief" and ({"days", "measure"} & filters.keys()):
            raise ValueError
        if q.week and (q.kind != "brief" or not 1900 <= q.week.year <= 2200):
            raise ValueError
        if q.kind != "metrics" and (q.workflow or q.received):
            raise ValueError
        if q.start or q.end:
            if (
                not q.start
                or not q.end
                or q.kind != "metrics"
                or q.start > q.end
                or q.end > today
                or q.start.year < 1900
                or (q.end - q.start).days >= 366
            ):
                raise ValueError
        start, end = (
            week_bounds(q.week or today, zone)
            if q.kind == "brief"
            else (
                midnight(q.start or today - DAY * (q.days - 1), zone),
                midnight((q.end or today) + DAY, zone),
            )
        )
        finance = role == "CFO" and allowed(db, actor, "finance", "*", now)
        if q.kind == "brief" and not finance:
            return error("DENIED", cid)
        if role == "Auditor" and not allowed(db, actor, "audit", "*", now):
            return error("DENIED", cid)
        export = (
            finance
            and q.kind == "brief"
            and s.app.settings.exports
            and allowed(db, actor, "export_executive", "*", now)
        )
        if q.download and (
            not export or q.as_of is None or not q.week or "cutoff" not in filters
        ):
            return error("DENIED", cid)
        limit = min(instant, end - timedelta(microseconds=1))
        histories = defaultdict(list)
        cutoff = 0
        for event in db.execute(
            """select e.*,s.facts from audit_event e join snapshot s on s.ref=e.after_ref where e.event_id<=? and e.recorded_at<=? and e.invoice_id is not null order by event_id""",
            (q.cutoff, limit.isoformat()),
        ):
            i = event["invoice_id"]
            if "*" not in scopes and i not in scopes:
                continue
            if role == "Auditor" and not allowed(db, actor, "evidence", i, now):
                continue
            if role == "CFO" and not allowed(db, actor, "finance", i, now):
                continue
            f = json.loads(event["facts"])
            if f.get("invoice_id") != i or "workflow" not in f:
                continue
            cutoff = event["event_id"]
            histories[i].append(
                dict(
                    facts=f,
                    event=cutoff,
                    ref=event["after_ref"],
                    at=datetime.fromisoformat(event["recorded_at"]),
                    action=event["action"],
                    actor=event["actor_id"],
                    policy=event["policy"],
                )
            )
        rows = {}
        for i, h in histories.items():
            prior = None
            for r in h:
                f = r["facts"]
                status = (
                    f["workflow"],
                    f["payment"],
                    f.get("approval", {}).get("state"),
                    f.get("holds"),
                )
                if prior != status:
                    changed = r["at"]
                prior = status
            rows[i] = dict(h[-1], changed=changed)
        evidence = [
            e
            for e in records(db, q.cutoff)
            if (
                e["invoice_id"] in rows
                or e["kind"] == "unlinked_fee"
                and "*" in scopes
                and (finance or role == "IT")
            )
            and e["recorded_at"] <= limit.isoformat()
        ]
        if evidence:
            cutoff = max(cutoff, evidence[-1]["event_id"])
        unlinked = [
            e
            for e in evidence
            if e["kind"] == "unlinked_fee"
            and start <= datetime.fromisoformat(e["recorded_at"]) < end
        ]
        if role == "IT" and "*" in scopes:
            latest_item = db.execute(
                """select coalesce(max(event_id),0) from audit_event where entity='item' and event_id<=? and recorded_at<=?""",
                (q.cutoff, limit.isoformat()),
            ).fetchone()[0]
            cutoff = max(cutoff, latest_item)
        if role == "Auditor":
            cutoff = max(
                [cutoff]
                + [
                    e
                    for e, i in db.execute(
                        "select event,invoice_id from support where kind='verdict' and event<=? and recorded<=?",
                        (q.cutoff, limit.isoformat()),
                    )
                    if i in rows
                ]
            )
        cohort = {i for i, h in histories.items() if start <= h[0]["at"] < end}
        entries = [
            e
            for e in evidence
            if e["invoice_id"] in cohort
            and (
                e["kind"] != "check"
                or e["version"] == rows[e["invoice_id"]]["facts"]["version"]
            )
        ]
        summary, details = cash(rows, start, end, limit, zone)
        if q.kind == "metrics":
            details_by_id = {d["invoice_id"]: d for d in details}
            for i in sorted(cohort - details_by_id.keys()):
                d = detail(i, rows[i], zone, limit)
                for k in ("plan", "due", "actual"):
                    if d[k]:
                        d[k] = d[k].isoformat()
                d["buckets"].append("excluded_from_cash")
                details.append(d)
        for d in details:
            if finance:
                d["team"] = (
                    "VP"
                    if d["issue"] == "WAIT_VP"
                    else "AP and IT"
                    if d["payment"] in ("UNKNOWN", "DISPATCHING")
                    else "AP"
                )
                d["business_number"] = rows[d["invoice_id"]]["facts"].get("invoice_number")
            d["report"] = dict(
                start=start.isoformat(),
                end_exclusive=end.isoformat(),
                zone=zone.key,
                cutoff=cutoff,
                as_of=limit.isoformat(),
                policy=rows[d["invoice_id"]]["policy"],
            )
        result = dict(
            kind=q.kind,
            role=role,
            mode=s.app.settings.mode,
            zone=zone.key,
            start=start.isoformat(),
            end_exclusive=end.isoformat(),
            local_start=start.astimezone(zone).date().isoformat(),
            local_end=end.astimezone(zone).date().isoformat(),
            as_of=limit.isoformat(),
            report_at=instant.isoformat(),
            bucket=q.bucket,
            cutoff=cutoff,
            period="Projection"
            if start > instant
            else "Historical"
            if end <= instant
            else "Current",
            provenance="Measured · scoped demo events · v1 · USD · receipt cohort",
            policies=sorted({r["policy"] for r in rows.values()}),
            accepted=len(cohort),
        )
        calls = [
            c
            for i in sorted(cohort)
            for v in sorted({e["facts"]["version"] for e in histories[i]})
            for c in usage.summary(db, i, v, cutoff)["attempts"]
        ]
        if finance:
            if q.kind == "brief":
                monday = start.astimezone(zone).date()
                result["previous_week"] = (
                    (monday - 7 * DAY).isoformat() if monday.year > 1900 else None
                )
                result["next_week"] = (
                    (monday + 7 * DAY).isoformat() if monday.year < 2200 else None
                )
                # Exclude partial weeks, projections and incomplete initial history.
                prior_start = midnight(monday - 7 * DAY, zone)
                if end <= instant and any(
                    h[0]["at"] <= prior_start for h in histories.values()
                ):
                    previous = {
                        i: items[-1]
                        for i, h in histories.items()
                        if (items := [e for e in h if e["at"] < start])
                    }
                    previous = {i: dict(r, changed=r["at"]) for i, r in previous.items()}
                    prior, _ = cash(
                        previous, prior_start, start, start - timedelta(microseconds=1), zone
                    )
                    if not any(
                        snapshot["counts"].get(key)
                        for snapshot in (prior, summary)
                        for key in (
                            "missing_amount",
                            "missing_due",
                            "unknown_payment",
                            "disputed",
                        )
                    ):
                        result["changes"] = {
                            k: v - prior["totals_minor"][k]
                            for k, v in summary["totals_minor"].items()
                        }
                        if all(x["on_time"]["matured"] for x in (prior, summary)):
                            result["on_time_change"] = 100 * (
                                summary["on_time"]["rate"] - prior["on_time"]["rate"]
                            )
            processed = economics(cohort, entries, calls)
            processed.update(
                unlinked_fees_minor=sum(e["amount_minor"] for e in unlinked),
                unlinked_attempts=len(unlinked),
            )
            if unlinked:
                processed["estimated_total_usd"] = processed["unit_cost_usd"] = None
                processed["missing"].append("Unallocated fees")
                processed["unit_reason"] = ", ".join(processed["missing"])
            processed["fee_sources"] = dict(Counter(c["fee_source"] for c in calls))
            processed["fee_sources"]["Synthetic"] = sum(e["kind"] == "fee" for e in entries)
            processed["price_versions"] = sorted(
                {c["rates"]["effective"] for c in calls if c.get("rates")}
            )
            result.update(summary, cost=processed)
            if export:
                result["export_params"] = dict(
                    week=result["local_start"], as_of=result["report_at"], cutoff=cutoff
                )
                if q.bucket:
                    result["export_params"]["bucket"] = q.bucket
            if s.app.settings.trends and q.kind == "brief":
                result["trend"] = trend(rows, start, limit, zone)
        if q.kind == "metrics":
            from acme.projections.metrics import filter_measures, metrics

            result.update(
                metrics(
                    db,
                    role,
                    histories,
                    rows,
                    cohort,
                    entries,
                    calls,
                    start,
                    limit,
                    zone,
                    cutoff,
                    summary,
                    "*" in scopes,
                    evidence,
                )
            )
            if role == "IT" and not q.as_of and not q.end and "cutoff" not in filters:
                # Job state is mutable. Never populate a historical chart with today's state.
                jobs = Counter(
                    state
                    for i, state in db.execute(
                        """
                    select w.invoice_id,w.state from work w join audit_event a using(event_id)
                    where w.stage='agent_turn' and w.state in ('DONE','DEAD_LETTER') and a.recorded_at>=? and a.recorded_at<=?
                    and w.event_id<=?""",
                        (start.isoformat(), limit.isoformat(), cutoff),
                    )
                    if i in histories
                )
                if jobs:
                    result["operations"]["current_jobs"] = dict(jobs)
            from acme.projections.dashboard import dashboard

            dashboard(
                result,
                histories,
                rows,
                cohort,
                zone,
                s.app.settings.business_calendar or s.app.settings.holidays,
            )
            filter_measures(result, q.measure)
        if role != "IT":
            if not finance:
                details = [d for d in details if d["invoice_id"] in cohort]
            if q.received or q.workflow:
                details = [
                    d
                    for d in details
                    if d["invoice_id"] in cohort
                    and (
                        not q.received
                        or histories[d["invoice_id"]][0]["at"].astimezone(zone).date()
                        == q.received
                    )
                    and (
                        not q.workflow
                        or rows[d["invoice_id"]]["facts"]["workflow"] == q.workflow
                    )
                ]
            if q.bucket:
                details = [d for d in details if q.bucket in d["buckets"]]
            for d in details:
                d["attention"] = bool(
                    set(d["buckets"])
                    - {
                        "outstanding",
                        "matured",
                        "scheduled",
                        "settled",
                        "confirmed",
                        "due_7",
                        "due_30",
                        "plan_7",
                        "plan_30",
                        "excluded_from_cash",
                    }
                )
            details.sort(key=lambda d: (not d["attention"], d["invoice_id"]))
            stop = q.cursor + q.limit
            result.update(
                detail=details[q.cursor : stop],
                total=len(details),
                next_cursor=stop if stop < len(details) else None,
            )
        return result
