"""Scoped, current web projections. No source or trace fields cross this boundary."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from acme.adapters.storage import FIXTURES
from acme.application.service import allowed, error, project
from acme.domain.records import Key, Workflow
from acme.projections.receipt import Selection, build

DESTINATIONS = {
    "Home": (None, "/"),
    "Invoices": ("read", "/invoices"),
    "Tasks": ("verify", "/tasks"),
    "Notifications": ("verify", "/notifications"),
    "Approvals": ("approve_ap", "/approvals"),
    "Payments": ("schedule", None),
    "Metrics": ("read", "/metrics"),
    "Business Simulator": ("read", "/simulator"),
    "Audit Trail": ("audit", "/audit"),
    "IT Home": ("inspect_jobs", "/ops"),
    "Settings": ("configure", None),
}


class Browse(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    kind: Literal["session", "invoices", "detail"]
    order: Literal["priority_due", "priority", "due"] = "priority_due"
    assigned: str | None = Field(default=None, max_length=96)
    warning: Literal["Breached", "Approaching", "Overdue invoice"] | None = None
    presentation: bool = False
    focus: Literal["ready", "verify", "high"] | None = None
    cursor: int = Field(default=0, ge=0, lt=2**31)
    limit: int = Field(default=25, ge=1, le=100)
    number: str | None = Field(default=None, min_length=1, max_length=96)
    supplier: str | None = Field(default=None, min_length=1, max_length=96)
    owner: str | None = Field(default=None, min_length=1, max_length=96)
    priority: Literal["held", "routine", "High", "Normal", "Urgent"] | None = None
    state: Workflow | None = None
    invoice_id: Key | None = None


def workspace(service, actor, filters, cid):
    q = Browse.model_validate(filters)
    if actor not in FIXTURES:
        return error("DENIED", cid)
    with service.stores.connect() as db, db:
        db.execute("begin")
        now = service._now()
        caps = sorted(
            {
                cap
                for cap, scope in db.execute(
                    "select capability,scope from grant_record where actor_id=?", (actor,)
                )
                if allowed(db, actor, cap, scope, now)
            }
        )
        if q.kind == "session":
            result = dict(
                actor=actor,
                role=FIXTURES[actor][0],
                capabilities=caps,
                mode=service.app.settings.mode,
                profile=service.app.settings.profile,
                paused=bool(db.execute("select paused from dispatch_control").fetchone()[0]),
                navigation={
                    name: url
                    for name, (cap, url) in DESTINATIONS.items()
                    if url
                    and (not cap or cap in caps or name == "Approvals" and "approve_vp" in caps)
                },
                allowed_actions=["switch"] if service.app.settings.profile == "demo" else [],
            )
            from acme.application.controls import effective, history

            role = result["role"]
            nav = {"Home": "/"}
            if role in ("AP", "AP Manager", "VP") and "read" in caps:
                nav["Completed Tasks"] = "/completed"
            if role in ("CFO", "Auditor") and "read" in caps:
                nav["Invoices"] = "/invoices"
            if "audit" in caps:
                nav["Audit Trail"] = "/audit"
            if "read" in caps or "inspect_jobs" in caps:
                nav["Metrics"] = "/metrics"
            if "evidence" in caps and role != "IT":
                nav["Payments"] = "/payments"
            if role == "CFO" and all(
                allowed(db, actor, c, "*", now) for c in ("finance", "read")
            ):
                nav["Business Simulator"] = "/simulator"
            result["navigation"] = nav
            result["synthetic"] = getattr(service, "synthetic_profile", None)
            result["pause_revision"] = effective(db, "operate")[0]
            result["pilot"] = effective(db, "business")[1]["pilot"]
            if set(caps) & {"business", "technical", "operate"}:
                result["navigation"]["Settings"] = "/settings"
            if result["paused"] and "operate" in caps:
                result["incident"] = next(
                    (
                        r["reason"]
                        for r in reversed(history(db, "operate"))
                        if r["action"] == "pause"
                    ),
                    "Legacy pause · Investigate before resume",
                )
            if allowed(db, actor, "inspect_jobs", "*", now):
                result["settlement_incidents"] = [
                    dict(row)
                    for row in db.execute(
                        "select case_id,incident,recorded from ruling where incident is not null order by recorded,case_id"
                    )
                ]
                result["settlement_incidents"].extend(
                    dict(case_id=r[0], incident="EXTERNAL_PAYMENT_REPORTED", recorded=r[1])
                    for r in db.execute(
                        "select reference,recorded from takeover where action='external_payment'"
                    )
                )
                result["dead_letters"] = [
                    dict(r)
                    for r in db.execute(
                        "select event_id,stage,reason,owner,checkpoint,attempts from work where state='DEAD_LETTER' order by event_id"
                    )
                ]
            return result
        if q.kind == "detail" and not q.invoice_id:
            raise ValueError
        if q.kind == "invoices" and "read" not in caps:
            return error("DENIED", cid)
        from acme.projections.worklist import describe, rank

        counts = dict(ready=0, verify=0, high=0)
        items = []
        total = held = waiting_vp = planned = 0
        for invoice, version in db.execute(
            """select invoice_id,current_version from invoice
           where (? is null or invoice_id=?) order by received_at desc,invoice_id""",
            (q.invoice_id, q.invoice_id),
        ):
            if not allowed(db, actor, "read", invoice, now):
                continue
            event = db.execute(
                """select after_ref,event_id from audit_event where invoice_id=? and version=? order by event_id desc limit 1""",
                (invoice, version),
            ).fetchone()
            if not event:
                continue
            result = project(db, actor, now, *event)
            r = build(db, service, actor, result, Selection(kind="receipt", version=version))
            row = dict(
                r.overview,
                receipt_id=r.receipt_id,
                cutoff=r.cutoff,
                payment=r.payment["state"],
                allowed_actions=[],
            )
            row["supplier"] = result.snapshot.get("supplier")
            row["priority"] = "held" if row["workflow"] == "PENDING_VERIFICATION" else "routine"
            if (
                (q.kind == "invoices" or q.presentation)
                and "document_id" in result.snapshot
                and service.app.settings.profile != "pilot"
            ):
                describe(db, service, actor, now, result.snapshot, row, q.kind == "detail")
            if q.kind == "detail":
                return row
            if (
                q.presentation
                and "open_work" in row
                and FIXTURES[actor][0] in ("AP", "AP Manager", "VP")
                and not row["open_work"]
            ):
                continue
            flags = dict(
                ready=row.get("ready", False),
                verify=row.get("blocked", False),
                high=row.get("rank") in ("High", "Urgent"),
            )
            for key, value in flags.items():
                counts[key] += value
            if q.warning and q.warning not in row.get("warnings", []):
                continue
            if q.assigned and q.assigned.casefold() != row.get("assigned", "").casefold():
                continue
            if q.focus and not flags[q.focus]:
                continue
            if any(
                value and value.casefold() not in str(row.get(k) or "").casefold()
                for k, value in (
                    ("business_number", q.number),
                    ("supplier", q.supplier),
                    ("owner", q.owner),
                )
            ):
                continue
            if (
                q.state
                and row["workflow"] != q.state
                or q.priority
                and q.priority not in (row["priority"], row.get("rank"))
            ):
                continue
            items.append(row)
            total += 1
            held += row["priority"] == "held"
            waiting_vp += row["disposition"] == "WAIT_VP"
            planned += row["payment"] == "PLANNED"
        if q.kind == "detail":
            return error("MISSING", cid)

        def sort_key(row):
            level, day, key = (
                rank(row)
                if "rank" in row
                else (4, row["due_date"] or "9999", row["invoice_id"])
            )
            return (0 if q.order == "due" else level, "" if q.order == "priority" else day, key)

        items.sort(key=sort_key)
        return dict(
            counts=counts,
            items=items[q.cursor : q.cursor + q.limit],
            total=total,
            held=held,
            waiting_vp=waiting_vp,
            planned=planned,
            cursor=q.cursor + q.limit if total > q.cursor + q.limit else None,
        )
