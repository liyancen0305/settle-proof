"""Read-only, event-bound views. Never serialize the underlying workflow snapshot."""

import json
import re
from decimal import Decimal
from typing import Literal

from acme.domain.records import Key, Record


class MissingPin(ValueError):
    pass


class Selection(Record):
    kind: Literal["receipt", "receipt_view"]
    version: int
    cutoff: int | None = None
    run_id: Key | None = None


class ReceiptSnapshot(Record):
    receipt_id: str
    workspace_id: str
    cutoff: int
    timestamp: str
    mode: str
    run_id: str | None
    viewer: str
    provenance: dict
    overview: dict
    source: dict
    validation: dict
    review: dict
    approval: dict
    payment: dict
    processing: dict


def pick(data, keys):
    return {k: data[k] for k in keys.split() if k in data}


STOCK = {"STOCK_SHORT", "STOCK_OK", "ITEM_MISSING", "ZERO_STOCK", "INVALID_QUANTITY"}


def checks(facts):
    for c in facts.get("validation", {}).get("checks", []):
        row = pick(c, "code line severity blocking status cause source snapshot next_actor")
        if c["code"] in STOCK:
            item = c["item"] or ""
            quantity = c["observed"]
            row.update(
                item=item if re.fullmatch(r"[A-Za-z]{1,40}", item) else None,
                requested=quantity if re.fullmatch(r"-?[0-9]{1,19}", str(quantity)) else None,
                available=c["expected"] if c["code"] != "INVALID_QUANTITY" else None,
            )
        yield row


def next_step(payment, approval, holds, agent):
    if payment in ("UNKNOWN", "DISPATCHING"):
        return payment, "IT and AP", "Investigate settlement by lookup"
    if approval == "REJECTED":
        return approval, None, "Retain rejection"
    if "BUDGET_HOLD" in holds:
        return (
            "PENDING_VERIFICATION",
            "AP",
            "Review incomplete · " + agent["missing_action"] + " requires IT budget review",
        )
    if holds:
        return (
            "PENDING_VERIFICATION",
            agent.get("owner") or "AP",
            (
                "Request warehouse verification"
                if STOCK.intersection(holds)
                else "Investigate recorded findings"
            ),
        )
    if approval.startswith("WAIT_"):
        return approval, approval[5:], "Await independent decision"
    if payment != "NOT_CREATED":
        return (
            payment,
            {"PLANNED": "AP", "FAILED": "AP", "RETRYABLE": "AP"}.get(payment),
            {
                "PLANNED": "Resume on target date",
                "RETRYABLE": "Resume after backoff",
                "FAILED": "Investigate failure",
            }.get(payment, "Retain record"),
        )
    return approval, "AP", "Review authorization"


def steps(db, agent):
    if not agent:
        return []
    rows = db.execute(
        """select checkpoint,pass_number,result from stage_result where run_id=? and checkpoint<=?
    order by checkpoint""",
        (agent["run_id"], agent["checkpoint"]),
    )
    result = []
    for checkpoint, number, raw in rows:
        stage = json.loads(raw)
        row = pick(stage, "turn_id at stage role reason correction rebound")
        for key in ("tool", "advice", "proposal"):
            if isinstance(stage.get(key), dict):
                row[key] = pick(
                    stage[key],
                    "id name kind status reference evidence reason_code disposition level amount_minor action read_id locator_id",
                )
        if "tool" in row:
            timing = db.execute(
                "select duration_ns from tool_call where turn_id=?", (row["turn_id"],)
            ).fetchone()
            row["tool"]["duration_ns"] = timing[0] if timing else None
            row["tool"]["result"] = pick(
                stage["tool"].get("result", {}), "snapshot locator_id amount_minor stock codes"
            )
        result.append(dict(checkpoint=checkpoint, pass_number=number, **row))
    return result


def build(db, service, actor, result, selection):
    f = result.snapshot
    event = db.execute(
        "select * from audit_event where event_id=?", (result.event_id,)
    ).fetchone()
    visible = "document_id" in f
    agent = f.get("agent", {})
    run = agent.get("run_id") or (event["run_id"] if visible else None)
    if selection.run_id and selection.run_id != run:
        if selection.kind == "receipt_view":
            raise MissingPin
        raise ValueError
    approval = f.get("approval", dict(state="NOT_STARTED", decisions=[]))
    if service.app.settings.profile != "scenario" and selection.kind == "receipt":
        for decision in approval["decisions"]:
            decision["reason"] = "WITHHELD"
            decision.pop("requested", None)
        if approval.get("state") in ("RETURNED", "REJECTED"):
            approval["reason"] = "WITHHELD"
    pay = f["payment"]
    holds = [
        c if re.fullmatch(r"[A-Z_0-9]{1,96}", c or "") else "WITHHELD"
        for c in f.get("holds", [])
    ]
    state = approval["state"]
    disposition, owner, action = next_step(pay, state, holds, agent)
    if "MISSED_SCHEDULE" in holds:
        owner, action = "AP Manager", "Confirm or adjust missed schedule"
    if state == "WAIT_AP":
        holds.append("MISSING_AP_DECISION")
    if state == "WAIT_VP":
        holds.append("MISSING_VP_DECISION")
    if state == "REJECTED":
        holds.append("REJECTED")
    if state == "NOT_STARTED" and not holds:
        disposition = f["workflow"]
    overview = pick(
        f,
        "invoice_id version row_version supplier amount_minor currency due_date issue_date workflow state",
    )
    overview.update(
        disposition=disposition,
        owner=owner,
        next_action=action,
        reason_codes=holds,
        allowed_actions=["resume"]
        if visible
        and actor == "editor"
        and service.app.settings.profile == "demo"
        and pay not in ("PAID", "FAILED", "CANCELLED")
        and state != "REJECTED"
        else [],
    )
    number = f.get("invoice_number") or ""
    overview["business_number"] = (
        number
        if re.fullmatch(
            r"(?:INV[- ]|SYN-|SP-(?:HIS|PAY)-|DEMO-(?:AP|VP|HANDOFF)-)?[0-9]{1,12}", number
        )
        else None
    )
    source = pick(f, "document_id observations security")
    if visible:
        source["anchors"] = []
        for row in db.execute(
            """select observation_id,field_path,o.pass_number,proposed_id,accepted_id,locator
            from field_observation o join evidence e on e.evidence_id=o.proposed_id
            join json_each(?) j on j.value=o.observation_id order by j.key""",
            (json.dumps(f["observations"]),),
        ):
            anchor = dict(row)
            anchor["locator"] = json.loads(anchor["locator"])
            source["anchors"].append(anchor)
    review = pick(
        agent,
        "last_successful_stage missing_action it_link review_complete review_status reason corrections schema_repairs discrepancy not_reached transport_test payment_allowed",
    )
    review["steps"] = steps(db, agent)
    if approval.get("round_id"):
        review["not_reached"] = []
    if not agent:
        review["reason"] = "NO_COMPLETED_TURN"
    for key in ("initial", "final"):
        if agent.get(key):
            review[key] = pick(
                agent[key],
                "id pass_number amount_minor currency injected actionable action level rules evidence",
            )
    review["critique"] = (
        "NOT_REACHED"
        if not agent or "Reviewer" in agent.get("not_reached", [])
        else agent.get("review_status", "PENDING")
    )
    validation = dict(ref=f.get("validation_ref"), checks=list(checks(f)), holds=list(holds))
    payment = dict(
        state=pay,
        simulated=True,
        **pick(
            f,
            "payment_id attempts target_date last_observation payment_owner schedule investigation",
        ),
    )
    if pay != "PAID" and payment.get("last_observation"):
        payment["last_observation"].pop("provider_ref", None)
    if pay == "PAID" and visible:
        payment["bank_reference"] = f["bank_reference"]
    usage = f.get("usage", {})
    attempts = [a for a in usage.get("attempts", []) if a["run_id"] == run]
    processing = dict(
        provider_calls=len(attempts),
        attempts=[{k: v for k, v in a.items() if k != "provider_ref"} for a in attempts],
        provider_cost_usd=format(sum(Decimal(a["fee_usd"]) for a in attempts), "f")
        if attempts and all(a["fee_usd"] is not None for a in attempts)
        else None,
        cost_reason="NOT_APPLICABLE"
        if event["mode"] == "offline"
        else (
            "COST_UNKNOWN"
            if not attempts or any(a["fee_usd"] is None for a in attempts)
            else None
        ),
    )
    if visible:
        enrich(db, f, event, source, approval, validation, payment, processing)
    if not visible:
        overview["reason_codes"] = []
        source = review = validation = approval = processing = {"status": "WITHHELD"}
        overview.update(
            disposition=f["workflow"], next_action="Request authorized review", owner=None
        )
    if selection.kind == "receipt_view":
        overview["historical"] = bool(
            db.execute(
                "select 1 from invoice where invoice_id=? and (current_version<>? or exists(select 1 from audit_event where invoice_id=? and version=? and event_id>?))",
                (f["invoice_id"], f["version"], f["invoice_id"], f["version"], result.event_id),
            ).fetchone()
        )
        overview["allowed_actions"] = []
        if not visible:
            payment = dict(state=pay, simulated=True, target_date=f.get("target_date"))
        else:
            approval["notes"] = [
                dict(row)
                for row in db.execute(
                    """select actor_id,recorded_at,action,reason from audit_event
                where invoice_id=? and version=? and event_id<=? and action in ('comment_invoice','edit_amount') order by event_id""",
                    (f["invoice_id"], f["version"], result.event_id),
                )
            ]
            approval["decisions"] = [
                pick(d, "step actor_id outcome reason requested recorded_at")
                for d in approval["decisions"]
            ]
    return ReceiptSnapshot(
        receipt_id=result.ref,
        workspace_id=service.workspace_id,
        cutoff=result.event_id,
        timestamp=event["recorded_at"],
        mode=event["mode"],
        viewer=actor,
        run_id=run,
        provenance=dict(
            origin="Synthetic"
            if service.app.settings.profile == "scenario"
            or getattr(service, "synthetic_profile", None)
            else "Case Provided",
            method="Measured",
            policy=approval.get("policy", event["policy"]),
            policy_origin="Assumption",
            actors="Synthetic",
        ),
        overview=overview,
        source=source,
        validation=validation,
        review=review,
        approval=approval,
        payment=payment,
        processing=processing,
    )


def admission(app, item):
    return ReceiptSnapshot(
        receipt_id=item.attempt_id,
        workspace_id=app.workspace_id,
        cutoff=item.event_id,
        timestamp=item.timestamp,
        mode=item.mode,
        viewer="editor",
        run_id=None,
        provenance=dict(origin="Case Provided", method="Measured", rule=item.rule_revision),
        overview=dict(
            invoice_id=None,
            version=None,
            item_id=item.item_id,
            row_version=item.revision,
            disposition=item.classification,
            reason_codes=list(item.reason_codes),
            owner="AP",
            next_action=item.next_action,
            allowed_actions=[],
        ),
        source=dict(document_id=item.document_id, evidence=list(item.evidence)),
        validation=dict(checks=[], status="NOT_REACHED", cause=list(item.reason_codes)),
        review=dict(critique="NOT_REACHED", reason=item.classification),
        approval=dict(state="NOT_STARTED"),
        payment=dict(state="NOT_CREATED"),
        processing=dict(provider_calls=0, provider_cost_usd=None, cost_reason="NOT_APPLICABLE"),
    )


def enrich(db, f, event, source, approval, validation, payment, processing):
    """Use immutable basis and revision-bound records, never current case state."""
    from collections import Counter
    from datetime import datetime

    sub = f["invoice_id"], f["version"]
    report = f.get("validation", {})
    source["fields"] = []
    obs = report.get("observations")
    if obs:
        for line, group in enumerate([obs["header"], *obs["lines"]]):
            for field, values in group.items():
                if field in ("beneficiary", "account", "bank"):
                    continue
                name = (f"Line {line} " if line else "") + field
                for value in values:
                    issues = [
                        c["code"]
                        for c in validation["checks"]
                        if c["status"] == "FAIL"
                        and f"{report['document_id']}:{value['index']}"
                        in (c.get("source") or [])
                    ]
                    source["fields"].append(
                        dict(
                            name=name,
                            index=value["index"],
                            value=value["raw"],
                            issues=issues,
                            primary=bool(issues)
                            or name
                            in ("total", "supplier", "number", "due", "currency", "issue"),
                        )
                    )
    validation["totals"] = dict(Counter(c["status"] for c in validation["checks"]))
    entries = {}
    validation["overrides"] = []
    if db.execute("pragma user_version").fetchone()[0] >= 11:
        for key, actor, at, raw in db.execute(
            "select id,actor,recorded,data from case_entry where invoice_id=? and version=? and revision<? order by rowid",
            (*sub, f["row_version"]),
        ):
            entry = entries[key] = json.loads(raw)
            if entry["kind"] == "verification":
                validation["waiting_party"] = entry["party"]
            if entry.get("verdict") == "approve":
                req = entries[entry["request_id"]]
                code = db.execute(
                    "select code from finding where finding_id=?", (req["finding_id"],)
                ).fetchone()[0]
                validation["overrides"].append(
                    dict(
                        code=code,
                        reviewer=actor,
                        at=at,
                        evidence=req["response_id"],
                        finding=req["finding_id"],
                        reason=entry["reason"],
                    )
                )
    decisions = approval["decisions"]
    editors = [
        row[0]
        for row in db.execute(
            """select distinct created_by from invoice_version
        where invoice_id=? and version between 2 and ? order by created_by""",
            sub,
        )
    ]
    if approval.get("basis_id"):
        bundle = json.loads(
            db.execute(
                "select bundle from authorization_basis where basis_id=?",
                (approval["basis_id"],),
            ).fetchone()[0]
        )
        editors = sorted(set(editors).union(bundle["editors"]))
    people = [d["actor_id"] for d in decisions]
    approval["editors"] = editors
    approval["segregation"] = (
        "failed"
        if len(set(people)) != len(people) or set(people).intersection(editors)
        else "pending"
        if approval["state"].startswith("WAIT_")
        else "passed"
        if people
        else "inapplicable"
    )
    payment.update(pick(report.get("verified", {}).get("payee") or {}, "payee_id suffix"))
    payment["history"] = []
    start = None
    for at, raw in db.execute(
        """select recorded_at,json_extract(facts,'$.last_observation') from audit_event join snapshot on after_ref=ref where audit_event.invoice_id=? and audit_event.version=? and event_id<=? order by event_id""",
        (*sub, event["event_id"]),
    ):
        start = start or at
        if raw:
            row = pick(json.loads(raw), "observed_at source outcome state retry_at")
            if not payment["history"] or row != payment["history"][-1]:
                payment["history"].append(row)
    processing["elapsed_seconds"] = (
        datetime.fromisoformat(event["recorded_at"]) - datetime.fromisoformat(start)
    ).total_seconds()
    processing["human_interventions"] = db.execute(
        """select count(*) from audit_event
        where invoice_id=? and version=? and event_id<=? and action in
        ('verification','response','exception_request','exception_review','clear_security','comment_invoice','edit_amount','decide')""",
        (*sub, event["event_id"]),
    ).fetchone()[0]
    calls = processing["attempts"]
    processing["agents"] = {}
    for role in sorted({a["role"] for a in calls}):
        group = [a for a in calls if a["role"] == role]
        processing["agents"][role] = dict(
            calls=len(group),
            fee_usd=format(sum(Decimal(a["fee_usd"]) for a in group), "f")
            if all(a["fee_usd"] is not None for a in group)
            else None,
        )
    processing["ai_ms"] = (
        sum(a["latency_ms"] for a in calls)
        if calls and all(a["latency_ms"] is not None for a in calls)
        else None
    )
