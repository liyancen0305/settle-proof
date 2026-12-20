import json
from collections import Counter
from datetime import datetime
from typing import Literal

from pydantic import Field

from acme.application import intake, matches, validation
from acme.application.operations import permitted
from acme.application.service import allowed, error
from acme.domain.records import Record


class Browse(Record):
    kind: Literal["batch", "upload_item", "tasks", "notifications", "match"]
    search: str = Field(default="", max_length=96)
    owner: str = Field(default="", max_length=96)
    priority: Literal["", "High", "Normal"] = ""
    sort: Literal["effective", "assigned"] = "effective"
    warning: Literal["", "Approaching", "Breached", "Overdue invoice"] = ""
    cursor: int = Field(0, ge=0, strict=False)
    limit: int | None = Field(None, ge=1, le=100, strict=False)
    status: Literal["", "Open", "Closed"] = ""


LABELS = {
    "FAILED": "Upload rejected",
    "RECEIVED": "Needs Manual Review",
    "LINKED": "Already received",
    "ACCEPTED": "Accepted",
}
REASONS = {
    "MALFORMED": "Corrupt file or wrong format",
    "FILE_LIMIT": "File exceeds 10 MiB",
    "EMPTY": "Empty file",
    "PAGE_LIMIT": "PDF exceeds 30 pages",
    "UNSUPPORTED": "Unsupported file type",
    "UNRELATED": "Readable correspondence or another document type without a payable invoice",
    "CHECK_REFERENCE": "Reference needs confirmation as an invoice number",
    "CONFLICTING_TYPE": "Invoice and other document signals conflict",
    "MULTIPLE": "More than one possible invoice",
    "NO_TEXT": "No readable text",
    "ENCRYPTED": "Password protected",
    "SOURCE_REQUIRED": "Insufficient evidence of a single invoice",
}


def item_view(db, s, actor, now, row, detail=False):
    key = row["item_id"]
    if not permitted(db, actor, key, now):
        raise PermissionError
    original = row["prior_item_id"]
    if original and not permitted(db, actor, original, now):
        raise PermissionError
    source = intake.item(db, original) if original else row
    invoice = matches.survivor(db, source["invoice_id"]) if source["invoice_id"] else None
    out = row["outcome"]
    category = source["classification"]
    label = LABELS[out]
    if out != "LINKED":
        if category == "NOT_AN_INVOICE":
            label = "Not an Invoice"
        if category == "UNASSESSED":
            label = "Checking file"
    data = dict(
        item_id=key,
        filename=row["name"],
        ordinal=row["ordinal"],
        revision=row["revision"],
        batch_id=row["batch_id"],
        intake_outcome=out,
        classification=category,
        label=label,
        reason_codes=[source["reason"]],
        reason=REASONS.get(source["reason"], source["explanation"]),
        next_action="Open original"
        if original
        else "Upload replacement"
        if out == "FAILED" or source["reason"] in intake.REPLACEMENT
        else "Review document",
        item_url="/upload-items/" + key,
        prior_item_id=original,
        invoice_id=invoice,
        invoice_url=None,
        job_id=None,
        busy=False,
        task_id=None,
        task_url=None,
    )
    if invoice:
        if not permitted(db, actor, invoice, now):
            raise PermissionError
        v, w = db.execute(
            "select current_version,workflow from invoice where invoice_id=?", (invoice,)
        ).fetchone()
        event = db.execute(
            "select facts from audit_event join snapshot on ref=after_ref where audit_event.invoice_id=? and audit_event.version=? order by event_id desc limit 1",
            (invoice, v),
        ).fetchone()
        facts = json.loads(event[0])
        data.update(
            workflow=w,
            version=v,
            invoice_url=f"/invoices/{invoice}/versions/{v}",
            holds=facts.get("holds", []),
            payment=facts["payment"],
        )
        work = db.execute(
            "select * from work where invoice_id=? and version=? order by revision desc limit 1",
            (invoice, v),
        ).fetchone()
        if work:
            busy = work["state"] in ("READY", "LEASED", "RETRY_WAIT") and (
                not work["due"] or work["due"] <= s.app.clock.today().isoformat()
            )
            data.update(job_id=work["event_id"], job_state=work["state"], busy=busy)
        if not original:
            data["next_action"] = "Open invoice"
    task = db.execute(
        "select task_id from task where subject in (?,?) and closed is null order by rowid limit 1",
        (source["item_id"], invoice),
    ).fetchone()
    if task:
        data.update(task_id=task[0], task_url="/tasks/" + task[0])
    data["repairs"] = [
        r[0]
        for r in db.execute(
            "select item_id from batch join upload_item using(batch_id) where parent=? order by batch.rowid",
            (key,),
        )
        if permitted(db, actor, r[0], now)
    ]
    if detail:
        data["evidence"] = intake.refs(source) or (
            [source["document_id"]] if source["document_id"] else []
        )
        data["attempts"] = [
            dict(r)
            for r in db.execute(
                "select attempt_id,attempt_number,action,parent_attempt,reason_code from upload_attempt where item_id=? order by attempt_number",
                (key,),
            )
        ]
        data["replace"] = source["reason"] not in ("CHECK_REFERENCE", "CONFLICTING_TYPE")
        if category == "NEEDS_MANUAL_REVIEW" and not original:
            doc = intake.read_source(db, source["document_id"])
            data["excerpt"] = doc.raw_text[:4000]
            options = []
            for repair in data["repairs"]:
                r = intake.item(db, repair)
                if (
                    r["classification"] == "INVOICE"
                    and r["invoice_id"]
                    and not r["replacement_item_id"]
                ):
                    options.append(
                        dict(
                            item_id=repair,
                            evidence=intake.refs(r) or [r["document_id"]],
                            name=r["name"],
                        )
                    )
            data["options"] = options
    return data


def queue(db, actor, now, q, scope, service):
    from acme.projections import deadlines

    settings = service.app.settings
    tasks = q.kind == "tasks"
    if q.warning and not (tasks and settings.warnings):
        raise ValueError
    config = (
        deadlines.context(db, settings)
        if tasks and (settings.ranking or settings.warnings)
        else None
    )
    rows = []
    for t in db.execute("select * from task"):
        i = t["subject"]
        if not permitted(db, actor, i, now):
            continue
        if scope != "workspace" and t["task_id"] != scope:
            continue
        r = dict(t)
        status = "Closed" if t["closed"] else "Open"
        inv = db.execute(
            "select * from invoice join invoice_version using(invoice_id) where invoice_id=? and version=?",
            (i, t["version"]),
        ).fetchone()
        file = db.execute(
            "select name,email,reason from upload_item left join batch using(batch_id) where item_id=? or invoice_id=? order by upload_item.rowid limit 1",
            (i, i),
        ).fetchone()
        number = inv["invoice_number"] if inv else None
        supplier = inv["supplier"] if inv else None
        due = inv["due_date"] if inv else None
        priority = (
            "High"
            if t["kind"] in ("Compare invoices", "DUPLICATE_SETTLEMENT", "PAID_REVISION")
            or due
            and due <= now[:10]
            else "Normal"
        )
        if (
            q.status
            and status != q.status
            or q.owner
            and q.owner != (t["owner"] or "Unassigned")
            or q.priority
            and priority != q.priority
            or q.search.casefold() not in f"{number or ''} {supplier or ''}".casefold()
        ):
            continue
        wait = datetime.fromisoformat(t["closed"] or now) - datetime.fromisoformat(t["opened"])
        r.update(
            status=status,
            priority=priority,
            deadline=due,
            wait_minutes=int(wait.total_seconds() // 60),
            supplier=supplier,
            number=number,
            filename=file[0] if file else None,
            email=file[1] if file else None,
            priority_reason="Due or overdue" if due and due <= now[:10] else t["kind"],
            invoice_id=i if inv else None,
            business_status=inv["workflow"] if inv else file[2],
            url=f"/invoices/{i}/versions/{t['version']}" if inv else "/upload-items/" + i,
            matches=[
                m
                for m in validation.open_cases(db, i, t["version"])
                if matches.view(db, actor, now, m["case_id"])
            ]
            if inv
            else [],
        )
        if inv and t["kind"] == "Review invoice":
            from acme.application import approval, budget, takeover

            payment = db.execute(
                """select p.payment_id,state,json_extract(data,'$.missed') from payment p
                left join payment_schedule s on s.payment_id=p.payment_id and s.revision=p.schedule_revision
                where p.invoice_id=? and p.version=?""",
                (i, t["version"]),
            ).fetchone()
            if payment and payment[1] in ("UNKNOWN", "DISPATCHING"):
                r["payment_link"] = "/payments?view=Unconfirmed&selected=" + payment[0]
            elif payment and payment[1] == "PLANNED" and payment[2]:
                r["payment_link"] = "/payments?view=On%20hold&selected=" + payment[0]
            if stop := takeover.pending(db, i, t["version"]):
                r["handoff"] = dict(
                    reason=stop["reason"],
                    missing=stop["role"],
                    usage=budget.balance(db, i, service.limits),
                )
            if decision := approval.latest(db, (i, t["version"])):
                r["reasons"] = json.loads(decision["bundle"])["route"]["reasons"]
        if config:
            deadlines.annotate(db, r, now, config, settings)
            if q.warning and q.warning not in r.get("alerts", []):
                continue
        r["history"] = [
            json.loads(x[0])
            for x in db.execute(
                "select facts from audit_event join snapshot on after_ref=ref where entity='task' and subject=? order by event_id",
                (t["task_id"],),
            )
        ]
        if q.kind == "notifications":
            for n in db.execute(
                "select * from notice where task_id=? and recipient=?", (t["task_id"], actor)
            ):
                rows.append(r | dict(notice_id=n["id"], seen=n["seen"], event=n["event"]))
        else:
            rows.append(r)
    order = {"Urgent": 0, "High": 1, "Normal": 2}

    def sort_key(row):
        priority, deadline = row["priority"], row["deadline"]
        if q.sort == "effective" and "effective_priority" in row:
            priority = row["effective_priority"]
            deadline = row.get("latest_start") or deadline
        return order[priority], deadline or "9999", row["task_id"]

    rows.sort(key=sort_key)
    stop = q.cursor + q.limit if q.limit else len(rows)
    return dict(
        ranking=tasks and settings.ranking,
        warnings=tasks and settings.warnings,
        next_cursor=stop if stop < len(rows) else None,
        items=rows[q.cursor : stop] if scope == "workspace" else rows,
        total=len(rows),
        open=sum(r["status"] == "Open" for r in rows),
        invoices=len({r["invoice_id"] for r in rows if r["invoice_id"]}),
    )


def browse(s, actor, scope, filters, cid):
    q = Browse.model_validate(filters)
    now = s._now()
    with s.stores.connect() as db, db:
        db.execute("begin")
        if q.kind == "match":
            return matches.view(db, actor, now, scope) or error("DENIED", cid)
        if q.kind in ("tasks", "notifications"):
            if not allowed(db, actor, "verify", "*", now):
                return error("DENIED", cid)
            result = queue(db, actor, now, q, scope, s)
            return result if scope == "workspace" or result["total"] else error("MISSING", cid)
        try:
            if q.kind == "upload_item":
                row = intake.item(db, scope)
                return item_view(db, s, actor, now, row, True) if row else error("MISSING", cid)
            if not permitted(db, actor, scope, now):
                return error("DENIED", cid)
            items = [
                item_view(db, s, actor, now, r)
                for r in db.execute(
                    "select * from upload_item where batch_id=? order by ordinal", (scope,)
                )
            ]
            if not items:
                return error("MISSING", cid)
            meta = db.execute(
                "select email,parent from batch where batch_id=?", (scope,)
            ).fetchone()
            return dict(
                batch_id=scope,
                items=items,
                total=len(items),
                counts=dict(Counter(r["intake_outcome"] for r in items)),
                busy=any(r["busy"] for r in items),
                email=meta[0] if meta else None,
                parent=meta[1] if meta else None,
            )
        except PermissionError:
            return error("DENIED", cid)
