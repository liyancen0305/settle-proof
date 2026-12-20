"""Read-only guidance for a scoped, current invoice snapshot."""

from acme.application import matches, validation, verification
from acme.application.operations import permitted
from acme.application.service import allowed
from acme.projections import deadlines
from acme.projections.verification import eligible

SUPPLIERS = {
    "SUPPLIER_REQUIRED": "Supplier could not be matched to a verified supplier",
    "PAYEE_VERIFICATION_REQUIRED": "No unique verified payee for this supplier",
}
MESSAGES = {
    **SUPPLIERS,
    "LINES_REQUIRED": "Invoice line items could not be verified",
    "DUE_DATE_REQUIRED": "Due date needs confirmation",
    "INVALID_CALENDAR_DATE": "Invalid calendar date",
    "ITEM_MISSING": "Inventory item not found",
    "PROMPT_INJECTION": "Suspicious instructions in source",
    "INVENTORY": "Inventory verification incomplete",
    "TOTAL_COMPARISON": "Total comparison incomplete",
}


def task_priority(kind, due, now):
    return (
        "High"
        if kind in ("Compare invoices", "DUPLICATE_SETTLEMENT", "PAID_REVISION")
        or due
        and due <= now[:10]
        else "Normal"
    )


def rank(row):
    return (
        {"Urgent": 0, "High": 1, "Normal": 2}.get(row["rank"], 3),
        row.get("due_date", row["deadline"]) or "9999",
        row.get("task_id", row["invoice_id"]),
    )


def describe(db, service, actor, now, f, row, detail):
    i, v = f["invoice_id"], f["version"]
    sub = i, v
    auth = f.get("approval") or {}
    agent = f.get("agent") or {}
    report = f.get("validation") or {}
    state = auth.get("state", "NOT_STARTED")
    stage = f["workflow"]
    step = eligible(db, actor, now, sub) if stage == "AWAITING_AUTHORIZATION" else None
    current = state[5:] if state in ("WAIT_AP", "WAIT_VP") else None
    path = f"/invoices/{i}/versions/{v}"
    can_verify = permitted(db, actor, i, now)
    header = report.get("candidates", {}).get("header", {})

    def source(field):
        values = header.get(field, [])
        return values[0]["raw"] if len(values) == 1 else None

    number = f.get("invoice_number") or source("number")
    if number:
        row["business_number"] = number
    row["supplier"] = row["supplier"] or source("supplier")
    codes = list(dict.fromkeys([*f.get("holds", []), *auth.get("blockers", [])]))
    checks = {c["code"]: c for c in report.get("checks", []) if c["blocking"]}
    if not current and stage == "PENDING_VERIFICATION":
        codes = list(dict.fromkeys([*checks, *codes]))
    codes.sort(key=lambda c: 0 if c in SUPPLIERS else 1 if c in checks else 2)
    reasons = []
    for code in codes:
        check = checks.get(code, {})
        if code in ("STOCK_SHORT", "ZERO_STOCK") and check:
            reasons.append(
                f"{check['item']} · requested {check['observed']}, available {check['expected']}"
            )
        else:
            reasons.append(MESSAGES.get(code, code.replace("_", " ").capitalize()))
    payment = row["payment"]
    status = stage.replace("_", " ").title()
    title = status
    action = "View progress"
    dest = path + "#progress"
    instruction = "Follow the recorded processing events."
    blocked = False
    if stage == "SUPERSEDED":
        action, dest = "Open current version", f"/invoices/{i}"
    elif (
        state == "REJECTED"
        or payment != "NOT_CREATED"
        or state in ("APPROVED", "AUTO_APPROVED")
    ):
        status = (payment if payment != "NOT_CREATED" else state).replace("_", " ").title()
        title = "Approval history"
        action, dest = "View receipt", path + f"/receipt?as_of_event_id={row['cutoff']}"
        instruction = row["next_action"]
    elif current:
        status = f"Ready for {current} approval"
        dest = path + "#eligibility"
        if step:
            title = "Ready for your approval"
            action = "Review & Approve"
            instruction = "Check the source and amount before deciding."
        else:
            title = "Waiting for another approver"
            action = "View approval history"
            excluded = db.execute(
                "select 1 from editor_exclusion join invoice using(canonical_id) where invoice_id=? and actor_id=?",
                (i, actor),
            ).fetchone()
            instruction = (
                "You edited this invoice. Another authorized reviewer must approve it."
                if excluded
                else "Waiting for AP approval before VP review"
                if current == "AP" and allowed(db, actor, "approve_vp", i, now)
                else f"Waiting for an independent {current} approver. You cannot act on this step."
            )
    elif codes or stage == "PENDING_VERIFICATION" or state in ("RETURNED", "INVALIDATED"):
        blocked = True
        title = "Approval blocked"
        status = (
            "Needs verification" if state not in ("RETURNED", "INVALIDATED") else state.title()
        )
        action, dest = "View findings", path + "#findings"
        instruction = "AP must resolve recorded findings and revalidate the invoice."
        if not reasons:
            reasons.append("Verification incomplete · review recorded findings")
        if SUPPLIERS.keys() & set(codes):
            action = "Verify supplier" if can_verify else "View findings"
            instruction = "AP must confirm the supplier and payee against trusted records and obtain corrected evidence."
        elif any(
            c in codes
            for c in ("ITEM_MISSING", "STOCK_SHORT", "ZERO_STOCK", "STOCK_UNAVAILABLE")
        ):
            action = "Review inventory"
            instruction = "AP must verify quantities with the warehouse."
        elif "DUE_DATE_REQUIRED" in codes:
            action = "Confirm due date" if can_verify else "View findings"
            instruction = "AP must obtain a confirmed due date and corrected evidence."
        if can_verify:
            entries = verification.history(db, sub)
            answered = {e["case_id"] for e in entries if e["kind"] == "response"}
            waiting = next(
                (
                    e
                    for e in reversed(entries)
                    if e["kind"] == "verification" and e["id"] not in answered
                ),
                None,
            )
            if waiting and stage == "PENDING_VERIFICATION":
                action, dest = "View verification request", path + "#verification"
                instruction = f"Waiting on {waiting['party']}. AP must review the response before this can proceed."
            for case in validation.open_cases(db, i, v):
                if matches.view(db, actor, now, case["case_id"]):
                    action, dest = "Compare invoices", "/matches/" + case["case_id"]
                    instruction = "AP must resolve the possible duplicate."
                    break
    else:
        title = "Review in progress"
    task_rows = []
    settings = service.app.settings
    for task in db.execute(
        "select * from task where subject=? and version=? and closed is null", sub
    ):
        t = dict(
            task,
            invoice_id=i,
            deadline=row["due_date"],
            priority=task_priority(task["kind"], row["due_date"], now),
        )
        deadlines.annotate(db, t, now, deadlines.context(db, settings), settings)
        t.update(
            rank=t.get("effective_priority", t["priority"]),
            deadline=t.get("latest_start") or t["deadline"],
        )
        task_rows.append(t)
    task = min(task_rows, key=lambda t: (rank(t), t["task_id"]), default={})
    email = (
        db.execute(
            "select email from upload_item join batch using(batch_id) where invoice_id=? order by upload_item.rowid limit 1",
            (i,),
        ).fetchone()
        if can_verify
        else None
    )
    review = agent.get("review_status") or "Not reached"
    if agent.get("corrections"):
        review += f" · {agent['corrections']} corrected"
    progress = agent.get("stage") if not auth and not blocked else None
    if (
        not agent
        and not auth
        and stage in ("INGESTED", "EXTRACTING", "VALIDATING", "REVIEWING")
    ):
        review = "Not recorded"
    if task and task.get("ranking_reason") in (
        "Calendar unavailable",
        "Schedule unavailable",
        "SLA unavailable",
    ):
        task["ranking_reason"] = (
            (
                "Due or overdue"
                if task["deadline"] and task["deadline"] <= now[:10]
                else task["kind"]
            )
            + " · "
            + task["ranking_reason"]
        )
    if not settings.ranking:
        task["rank"] = "Not assessed"
    row.update(
        open_work=bool(
            task_rows
            or current
            or blocked
            or stage in ("INGESTED", "EXTRACTING", "VALIDATING", "REVIEWING")
        ),
        has_task=bool(task),
        task_id=task.get("task_id", i),
        warnings=task.get("alerts", []),
        due_flag=task.get("due_flag", ""),
        ready=bool(step),
        step=step,
        required=current,
        blocked=blocked,
        status=status,
        panel=title,
        guidance=instruction,
        action=action,
        destination=dest,
        reasons=reasons,
        clear=bool(
            report and not reasons and (current or state in ("APPROVED", "AUTO_APPROVED"))
        ),
        verified=bool(f.get("supplier_id") and not SUPPLIERS.keys() & set(codes)),
        validation="Not recorded"
        if not report
        else "Findings recorded"
        if checks
        else "Checked",
        review=review,
        progress=progress
        or ("Validation" if blocked else "Authorization" if current else "Processed"),
        assigned=task.get("owner") or "Unassigned",
        rank=task.get("rank", "Not assessed"),
        deadline=task.get("deadline") or row["due_date"],
        priority_reason=" · ".join(task.get("alerts", []))
        or task.get("ranking_reason")
        or task.get("kind"),
        email=email[0] if email else None,
    )
    if row["next_action"] == "Investigate recorded findings":
        row["next_action"] = action
    if detail:
        row["events"] = [
            dict(e)
            for e in db.execute(
                "select event_id,action from audit_event where invoice_id=? and version=? order by event_id",
                sub,
            )
        ]
