"""Presentation series from the financial report's exact grant and cutoff selection."""

from collections import Counter
from decimal import Decimal


def ratio(n, d):
    return f"{n / d:.1%} · {n:,}/{d:,}" if d else "Unavailable"


def usd(value):
    return f"${Decimal(value):,.2f}" if value is not None else "Incomplete"


def dashboard(result, histories, rows, cohort, zone, calendar_ready):
    role = result["role"]
    stats = result["operations"]
    count = len(cohort)
    daily = Counter()
    states = Counter()
    elapsed = []
    human = edits = 0
    for i in sorted(cohort):
        history = histories[i]
        first = history[0]["at"]
        daily[first.astimezone(zone).date().isoformat()] += 1
        states[rows[i]["facts"]["workflow"]] += 1
        actions = {e["action"] for e in history}
        human += bool(
            actions & {"decide", "edit_amount", "verification", "response", "exception_review"}
        )
        edits += "edit_amount" in actions
        for e in history:
            facts = e["facts"]
            if (
                facts["workflow"] in ("CLOSED", "SUPERSEDED")
                or facts.get("approval", {}).get("state") == "REJECTED"
            ):
                elapsed.append((e["at"] - first).total_seconds())
                break
    cards = {}
    series = {
        "Received by date · invoices": dict(sorted(daily.items())),
        "Current status · invoices": dict(states),
    }
    if role in ("AP", "AP Manager", "VP"):
        waits = stats["step_wait_hours"].get("WAIT_VP", [])
        sla = (
            f"{stats['sla_rate']:.1%} · {stats['sla_covered']}/{stats['sla_eligible']} covered"
            if stats["sla_rate"] is not None and calendar_ready
            else "Unavailable"
        )
        if role == "VP":
            pending = [
                r["facts"]
                for r in rows.values()
                if r["facts"].get("approval", {}).get("state") == "WAIT_VP"
            ]
            cards = {
                "Awaiting VP": len(pending),
                "Pending USD": usd(sum(f["amount_minor"] for f in pending) / Decimal(100))
                if all(f.get("amount_minor") is not None for f in pending)
                else "Incomplete",
                "VP decisions": len(waits),
                "Mean VP wait": f"{sum(waits) / len(waits):.1f} h" if waits else "Unavailable",
                "All steps · SLA": sla,
            }
            series["Pending by step"] = stats["waiting_steps"]
        else:
            cards = {
                "Invoices Received": count,
                "Tasks Completed": sum(stats["completed_by_staff"].values()),
                "Pending Invoices": stats["pending_invoices"],
                "Avg. Processing Time": f"{sum(elapsed) / len(elapsed) / 60:.1f} min · n={len(elapsed)}"
                if elapsed
                else "Unavailable",
                "SLA Compliance": sla,
            }
            series["Tasks completed by staff"] = stats["completed_by_staff"]
            series["Open tasks by stage"] = dict(Counter(r["task"] for r in stats["backlog"]))
            series["Elapsed time · seconds"] = stats["elapsed_seconds"]
            stats["automation_and_quality"] = {
                "automatic": ratio(stats["automatic_approvals"], count),
                "human intervention": ratio(human, count),
                "amount rework": ratio(edits, count),
                "actions per invoice": round(stats["human_actions"] / count, 2)
                if count
                else None,
            }
    elif role == "IT":
        jobs = stats.get("current_jobs", {})
        done = jobs.get("DONE", 0)
        cards = {
            "Processing success": ratio(done, done + jobs.get("DEAD_LETTER", 0)),
            "AI cost / invoice": usd(stats["fees_per_accepted_usd"])
            if stats["distinct_calls"]
            else "No calls",
            "Tokens": stats["tokens"] if stats["distinct_calls"] else None,
            "P95 latency · ms": stats["p95_ms"],
            "Exhausted jobs": stats["dlq"],
        }
        series = {
            "Daily known spend · USD": {k: v["known_usd"] for k, v in stats["daily"].items()},
            "Daily tokens · complete days": {
                k: v["tokens"] for k, v in stats["daily"].items() if v["tokens"] is not None
            },
            "Known fees by agent · USD": stats["agent_known_usd"],
            "Calls by condition": {
                "Retries": stats["retries"],
                "Unpriced": stats["unpriced"],
                "Unlinked": stats["unlinked_calls"],
            },
        }
    elif role == "Auditor":
        cards = {
            "Approved overrides": stats["overrides"],
            "Amount corrections": edits,
            "Authorization basis": ratio(stats["authorization_paths"], count),
            "Source and validation": ratio(stats["source_and_validation"], count),
            "Trace coverage": ratio(stats["traced"], count),
        }
        series["Verified defects by origin"] = stats["defects_by_origin"]
    elif role == "CFO" and "cost" in result:
        cost = result["cost"]
        total = cost["estimated_total_usd"]
        loss = cost["loss"]["realized_minor"]
        payments = result["on_time"]
        cards = {
            "Estimated processing cost": usd(total),
            "Cost / accepted": usd(
                Decimal(total) / count if total is not None and count else None
            ),
            "Verified realized loss": usd(Decimal(loss) / 100 if loss is not None else None),
            "Blocked exposure": usd(Decimal(result["totals_minor"]["blocked"]) / 100),
            "On time": ratio(payments["on_time"], payments["matured"]),
        }
    result.update(cards=cards, series=series)
