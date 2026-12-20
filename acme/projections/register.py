"""Role-filtered invoice register, with the same selection for CSV and HTML."""

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from acme.adapters.storage import FIXTURES
from acme.application.service import allowed, error


class Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", str_max_length=96)
    kind: Literal["register"]
    number: str = ""
    supplier: str = ""
    minimum: Decimal | None = Field(None, ge=0, max_digits=16, decimal_places=2)
    maximum: Decimal | None = Field(None, ge=0, max_digits=16, decimal_places=2)
    start: date | None = None
    end: date | None = None
    assigned: str = ""
    level: Literal["1", "2", "3"] | None = None
    approval: str = ""
    payment: str = ""
    priority: str = ""
    shortcut: str = ""
    sort: Literal[
        "invoice_number",
        "supplier",
        "amount_minor",
        "priority",
        "due_date",
        "approval",
        "payment",
    ] = "due_date"
    direction: Literal["asc", "desc"] = "asc"
    cursor: int = Field(0, ge=0, lt=2**31)
    limit: int = Field(25, gt=0, le=100)
    download: bool = False


def register(s, actor, filters, cid):
    q = Selection.model_validate(filters)
    role = FIXTURES.get(actor, ("",))[0]
    if role not in ("CFO", "Auditor"):
        return error("DENIED", cid)
    finance = role == "CFO"
    caps = ("read", "finance") if finance else ("read", "audit", "evidence")
    shortcuts = (
        ("High-Value Invoices", "Overdue", "Blocked", "Due This Week", "Unscheduled Payments")
        if finance
        else (
            "Manually Modified",
            "Override Approved",
            "AI Self-Corrected",
            "Rejected",
            "Automatically Approved",
        )
    )
    if q.shortcut and q.shortcut not in shortcuts:
        raise ValueError
    if (
        q.start
        and q.end
        and q.start > q.end
        or q.minimum is not None
        and q.maximum is not None
        and q.minimum > q.maximum
    ):
        raise ValueError
    rows = []
    with s.stores.connect() as db, db:
        db.execute("begin")
        now = s._now()
        today = s.app.clock.now().astimezone(ZoneInfo(s.app.settings.zone)).date()
        first = today - timedelta(days=today.weekday())
        can_export = s.app.settings.exports and allowed(
            db, actor, "export_executive" if finance else "export_audit", "*", now
        )
        if q.download and not can_export:
            return error("DENIED", cid)
        # One current business snapshot per invoice. Never include evidence payloads.
        grants = {
            cap: {
                r[0]
                for r in db.execute(
                    "select distinct scope from grant_record where actor_id=? and capability=?",
                    (actor, cap),
                )
                if allowed(db, actor, cap, r[0], now)
            }
            for cap in caps
        }
        if not all(grants.values()):
            return error("DENIED", cid)
        for i, event, raw, owner, override, modified in db.execute("""
            with latest as (select a.invoice_id,max(a.event_id) as event_id
            from audit_event a join invoice i on i.invoice_id=a.invoice_id and i.current_version=a.version
            join snapshot s on s.ref=a.after_ref where json_type(s.facts,'$.workflow')='text' group by a.invoice_id),
            owners as (select subject,min(owner) owner from task where closed is null group by subject),
            overrides as (select distinct invoice_id from case_entry where json_extract(data,'$.verdict')='approve')
            select l.invoice_id,l.event_id,s.facts,o.owner,v.invoice_id,
            exists(select 1 from audit_event m where m.invoice_id=l.invoice_id and m.action='edit_amount')
            from latest l join audit_event a using(event_id) join snapshot s on s.ref=a.after_ref
            left join owners o on o.subject=l.invoice_id left join overrides v on v.invoice_id=l.invoice_id order by l.invoice_id"""):
            if any("*" not in g and i not in g for g in grants.values()):
                continue
            f = json.loads(raw)
            a = f.get("approval") or {}
            due = date.fromisoformat(f["due_date"]) if f.get("due_date") else None
            amount = f.get("amount_minor")
            state = a.get("state", "NOT_STARTED")
            pay = f["payment"]
            active = pay != "PAID" and state != "REJECTED" and f["workflow"] != "SUPERSEDED"
            late = bool(active and due and due < today)
            blocked = bool(
                f.get("holds") or f["workflow"] == "PENDING_VERIFICATION" or pay == "FAILED"
            )
            flags = (
                (
                    a.get("effective") == 3,
                    late,
                    active and blocked,
                    active and due and first <= due < first + timedelta(days=7),
                    active and pay == "NOT_CREATED",
                )
                if finance
                else (
                    bool(modified),
                    bool(override),
                    bool((f.get("agent") or {}).get("corrections")),
                    state == "REJECTED",
                    state == "AUTO_APPROVED",
                )
            )
            if q.shortcut and not flags[shortcuts.index(q.shortcut)]:
                continue
            if q.start and (not due or due < q.start) or q.end and (not due or due > q.end):
                continue
            if (
                q.minimum is not None
                and (amount is None or amount < q.minimum * 100)
                or q.maximum is not None
                and (amount is None or amount > q.maximum * 100)
            ):
                continue
            priority = (
                "Urgent"
                if pay in ("UNKNOWN", "DISPATCHING") or f.get("security")
                else "High"
                if late
                else "Normal"
                if due
                else "Not assessed"
            )
            row = dict(
                invoice_number=f.get("invoice_number"),
                supplier=f.get("supplier"),
                amount_minor=amount,
                priority=priority,
                due_date=f.get("due_date"),
                approval=state,
                payment=pay,
                assigned=owner or "Unassigned",
                level=a.get("effective"),
                scheduled=f.get("target_date"),
                invoice_id=i,
                version=f["version"],
                event=event,
            )
            if (
                q.number.casefold() not in (row["invoice_number"] or "").casefold()
                or q.supplier.casefold() not in (row["supplier"] or "").casefold()
            ):
                continue
            if any(
                getattr(q, k) and getattr(q, k).casefold() != str(row[k]).casefold()
                for k in ("level", "approval", "payment", "priority", "assigned")
            ):
                continue
            rows.append(row)
    known = [r for r in rows if r[q.sort] is not None]
    known.sort(key=lambda r: r[q.sort], reverse=q.direction == "desc")
    rows = known + [r for r in rows if r[q.sort] is None]
    stop = q.cursor + q.limit
    return dict(
        items=rows if q.download else rows[q.cursor : stop],
        total=len(rows),
        cursor=stop if stop < len(rows) else None,
        shortcuts=shortcuts,
        export=can_export,
    )
