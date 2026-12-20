import json

from acme.application import schedule, validation
from acme.application.payment import OUTSTANDING, observation, summarize
from acme.application.payment_actions import permissions
from acme.application.service import error


def browse(s, actor, cid):
    items = []
    with s.stores.connect() as db, db:
        db.execute("begin")
        now = s._now()
        rights = permissions(db, actor, "*", now)
        paused = db.execute("select paused from dispatch_control").fetchone()[0]
        for p in db.execute("""select p.*,row_version,current_version,due_date,workflow,invoice_number,supplier
            from payment p join invoice using(invoice_id) join invoice_version using(invoice_id,version)
            order by due_date,p.rowid"""):
            i, v, key, state = p["invoice_id"], p["version"], p["payment_id"], p["state"]
            caps = permissions(db, actor, i, now)
            if not any(caps.values()):
                continue
            if (
                not caps["receipt"]
                and state not in OUTSTANDING
                and not db.execute(
                    "select 1 from audit_event where entity='payment' and subject=? and action='payment.lookup'",
                    (key,),
                ).fetchone()
            ):
                continue
            f = dict(due_date=p["due_date"])
            summarize(db, (i, v), f)
            c = f["schedule"]
            today = schedule.local(s, c)
            obs = observation(db, key)
            open_plan = state in ("PLANNED", "RETRYABLE")
            holds = f["holds"]
            if open_plan:
                if paused:
                    holds.append("PAUSED")
                if p["workflow"] != "AUTHORIZED":
                    holds.append("AUTHORIZATION_REQUIRED")
                if validation.open_cases(db, i, v):
                    holds.append("MATCH_REVIEW")
            group = (
                "Settled"
                if state == "PAID"
                else "Unconfirmed"
                if state in OUTSTANDING
                else "Scheduled"
                if open_plan and not holds
                else "On hold"
            )
            timeline = [
                dict(r)
                for r in db.execute(
                    """select event_id,recorded_at,actor_id,action,reason,
                json_extract(facts,'$.attempts') as attempts,
                case when action in ('payment.lookup','payment.submit')
                then json_extract(facts,'$.last_observation.outcome') end as observation
                from audit_event join snapshot on after_ref=ref
                where entity='payment' and subject=? order by event_id""",
                    (key,),
                )
            ]
            row = dict(
                payment_id=key,
                revision=p["row_version"],
                state=state,
                group=group,
                holds=holds,
                attempts=f["attempts"],
                reference=p["bank_reference"],
                timeline=timeline,
                scheduled=c["target"],
                due=p["due_date"],
                paid=obs["settled_at"] if state == "PAID" else None,
                overdue=open_plan and today.isoformat() > p["due_date"],
                simulated=True,
                owner=f.get("payment_owner", "AP"),
                actions=[],
                next_action={
                    "Unconfirmed": "Investigate by original ID",
                    "Settled": "Retain receipt",
                    "Scheduled": "Await eligible dispatch",
                    "On hold": "Review holds with AP",
                }[group],
            )
            if caps["receipt"]:
                row.update(
                    invoice_id=i,
                    version=v,
                    invoice_number=p["invoice_number"],
                    supplier=p["supplier"],
                    amount_minor=p["amount_minor"],
                    schedule=c,
                    proposed=schedule.roll(today, c).isoformat()
                    if c["missed"]
                    else c["target"],
                )
                report = db.execute(
                    """select report from validation_pass v join authorization_basis b on b.validation_ref=v.ref
                    where b.invoice_id=? and b.version=? order by b.rowid desc limit 1""",
                    (i, v),
                ).fetchone()
                if report:
                    row["suffix"] = (
                        (json.loads(report[0]).get("verified") or {}).get("payee") or {}
                    ).get("suffix")
                if c["missed"]:
                    row["next_action"] = "Confirm or adjust missed schedule"
            if p["current_version"] == v:
                if state == "UNKNOWN":
                    row["actions"] = [a for a in ("it_evidence", "ap_disposition") if caps[a]]
                if state in OUTSTANDING and caps["it_evidence"]:
                    row["actions"].append("lookup")
                if state == "PLANNED" and caps["reschedule"] and not row["attempts"]:
                    row["actions"].append("reschedule")
            items.append(row)
    return dict(items=items) if items or any(rights.values()) else error("DENIED", cid)
