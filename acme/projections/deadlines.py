"""Display-only business time, anchored to the original actionable step."""

import json
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from acme.application import controls, schedule, verification


def deadline(start, hours, calendar):
    # Demo uses all civil hours of eligible dates, with no office-hour assumption.
    local = start.astimezone(ZoneInfo(calendar["zone"]))
    left = timedelta(hours=hours)
    while left:
        midnight = (local + schedule.DAY).replace(hour=0, minute=0, second=0, microsecond=0)
        if schedule.eligible(local.date(), calendar):
            if left <= midnight - local:
                return local + left
            left -= midnight - local
        local = midnight


def latest_start(plan, steps, hours, calendar):
    days = (len(steps) * hours + 23) // 24
    return schedule.target(plan, calendar, days)


def context(db, settings):
    rev, policy = controls.effective(db, "technical")
    configs = [c for c in controls.history(db, "business") if c["action"] == "activate"]
    cal = configs[-1]["calendar"] if configs else None
    if not cal and (settings.business_calendar or settings.holidays):
        try:
            cal = schedule.calendar(settings)
        except ValueError:
            pass
    return rev, policy["sla_hours"], cal


def annotate(db, row, now, config, settings):
    if row["closed"]:
        return
    rev, hours, cal = config
    sub = row["invoice_id"], row["version"]
    saved = db.execute(
        """select facts from audit_event a join snapshot s on s.ref=a.after_ref
        where a.invoice_id=? and a.version=? and json_type(facts,'$.workflow')='text'
        order by event_id desc limit 1""",
        sub,
    ).fetchone()
    facts = json.loads(saved[0]) if saved else {}
    plan = facts.get("schedule") or {}
    if plan.get("zone"):
        cal = plan
    target = (
        plan.get("target")
        if plan.get("zone") and facts.get("payment") not in ("CANCELLED", "PAID")
        else None
    )
    approval = facts.get("approval") or {}
    state = approval.get("state")
    steps = list(approval.get("obligations", []))
    if state == "WAIT_VP":
        steps = ["VP"]
    elif state in ("APPROVED", "AUTO_APPROVED"):
        steps = []
    start = row["opened"]
    entries = verification.history(db, sub)
    answered = {e["case_id"] for e in entries if e["kind"] == "response"}
    case = next(
        (
            e
            for e in entries
            if e["kind"] == "verification"
            and e["id"] not in answered
            and e["recorded"] >= start
        ),
        None,
    )
    if case and row["kind"] == "Review invoice":
        start = case["recorded"]
        steps.insert(0, case["party"])
    elif state not in ("WAIT_AP", "WAIT_VP"):
        steps.insert(0, row["kind"])
    urgent = (
        "Payment unconfirmed"
        if facts.get("payment") in ("UNKNOWN", "DISPATCHING")
        else "Security hold"
        if facts.get("security") or "PROMPT_INJECTION" in facts.get("holds", [])
        else ""
    )
    instant = datetime.fromisoformat(now)
    try:
        today = instant.astimezone(ZoneInfo(cal["zone"] if cal else settings.zone)).date()
    except (ZoneInfoNotFoundError, ValueError):
        today = None
        cal = None
    if today and row.get("deadline"):
        day = date.fromisoformat(row["deadline"])
        row["due_flag"] = (
            "Overdue"
            if day < today
            else "Today"
            if day == today
            else "Tomorrow"
            if day == today + timedelta(days=1)
            else ""
        )
        if cal and not plan and state in ("WAIT_AP", "WAIT_VP"):
            policy = controls.effective(db, "business")[1]
            target = schedule.target(day, cal, policy["buffer_days"]).isoformat()
    missing = "Calendar unavailable" if not cal else "SLA unavailable" if not hours else ""
    row.update(
        step_start=start,
        steps=steps,
        sla_revision=rev,
        sla_hours=hours,
        zone=cal["zone"] if cal else None,
    )
    if settings.warnings:
        labels = []
        if not missing:
            due = deadline(datetime.fromisoformat(start), hours, cal)
            row["sla_deadline"] = due.isoformat()
            if instant > due:
                labels.append("Breached")
            elif deadline(instant, 4, cal) >= due:
                labels.append("Approaching")
        if (
            today
            and row["deadline"]
            and row["deadline"] < today.isoformat()
            and facts.get("payment") != "PAID"
        ):
            labels.append("Overdue invoice")
        row.update(alerts=labels, unavailable=missing)
    if settings.ranking:
        reason = missing or ("Schedule unavailable" if not target else "")
        priority = row["priority"]
        if not reason:
            latest = latest_start(date.fromisoformat(target), steps, hours, cal)
            row["latest_start"] = latest.isoformat()
            reason = "Latest start reached" if latest <= today else "Time remaining"
            if latest <= today:
                priority = "High"
        if urgent:
            priority = "Urgent"
            reason = urgent + " · " + reason
        row.update(
            assigned_priority=row["priority"],
            effective_priority=priority,
            ranking_reason=reason,
            scheduled=target,
        )
