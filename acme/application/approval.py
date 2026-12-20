"""Trusted policy and decision transitions inside Service.execute's locked transaction."""

import json
import secrets
from dataclasses import asdict
from typing import Literal

from pydantic import Field, model_validator

from acme.adapters.storage import Stale, opaque
from acme.agents.contracts import ReviewResult, RunContext
from acme.application import review, validation, verification
from acme.application.agent_evidence import Registry
from acme.application.bootstrap import Profile
from acme.application.coordinator import interruptions, load
from acme.application.intake import MissingSource, verify_original
from acme.application.service import Command, grant, project
from acme.domain.policy import route
from acme.domain.records import Key
from acme.domain.validation import resolve_payee


class Authorize(Command):
    kind: Literal["authorize"] = "authorize"
    reason: Literal["POLICY_CHECK"] = "POLICY_CHECK"
    run_id: Key


class Revalidate(Command):
    kind: Literal["revalidate"] = "revalidate"
    reason: Literal["AUTHORITY_CHECK"] = "AUTHORITY_CHECK"
    round_id: Key


class Decide(Command):
    evidence_ids: list[Key] | None = None
    kind: Literal["decide"] = "decide"
    step: Literal["AP", "VP"]
    round_id: Key
    outcome: Literal["approve", "reject", "return"]
    reason: str = Field(min_length=1, max_length=500, pattern=r"\S")
    requested: str | None = Field(default=None, max_length=500, pattern=r"\S")

    @model_validator(mode="after")
    def request_reason(self):
        if (self.outcome == "return") != bool(self.requested):
            raise ValueError
        return self


class EditAmount(Command):
    evidence_ids: list[Key] | None = None
    kind: Literal["edit_amount"] = "edit_amount"
    amount_minor: int = Field(gt=0, lt=2**63)
    source_invoice: Key | None = None
    source_revision: int | None = Field(default=None, gt=0, lt=2**63)
    reason: str = Field(min_length=1, max_length=500, pattern=r"\S")


class Comment(Command):
    kind: Literal["comment_invoice"] = "comment_invoice"
    reason: str = Field(min_length=1, max_length=500, pattern=r"\S")


MODELS = {
    m.model_fields["kind"].default: m
    for m in (Authorize, Revalidate, Decide, EditAmount, Comment, *verification.MODELS)
}


def capability(cmd):
    if isinstance(cmd, verification.Review) and cmd.verdict != "withdraw":
        return "exception"
    if isinstance(cmd, Decide):
        return "approve_" + cmd.step.lower()
    if isinstance(cmd, EditAmount):
        return "edit"
    return "contact" if isinstance(cmd, Comment) else "verify"


def latest(db, subject):
    return db.execute(
        """select * from approval_round r join authorization_basis b using(basis_id)
    where invoice_id=? and version=? order by r.rowid desc limit 1""",
        subject,
    ).fetchone()


def decisions(db, rid):
    return [
        dict(r)
        for r in db.execute("select * from decision where round_id=? order by rowid", (rid,))
    ]


def summarize(db, subject, facts):
    if db.execute("pragma user_version").fetchone()[0] < 7:
        return
    r = latest(db, subject)
    if not r:
        if (
            subject[1] > 1
            and db.execute(
                """select 1 from finding where invoice_id=? and version=?
            and active=1 and code='EDIT_REVALIDATION_REQUIRED'""",
                subject,
            ).fetchone()
        ):
            from acme.domain.policy import DemoPolicy

            path = route(
                DemoPolicy(),
                facts["amount_minor"],
                currency=facts["currency"],
                sealed=False,
                beneficiary=False,
                confirmed=False,
                action=None,
                edited=True,
                blockers=("EDIT_REVALIDATION_REQUIRED",),
            )
            facts["holds"] = list(path.blockers)
            facts["approval"] = asdict(path) | dict(state="NOT_STARTED", decisions=[])
            prior = latest(db, (subject[0], subject[1] - 1))
            if prior:
                facts["approval"]["prior_round"] = {
                    k: prior[k] for k in ("round_id", "basis_id", "reason", "state")
                }
        return
    bundle = json.loads(r["bundle"])
    state = r["state"]
    facts["approval"] = bundle["route"] | dict(
        round_id=r["round_id"],
        basis_id=r["basis_id"],
        state=state,
        reason=r["reason"],
        decisions=decisions(db, r["round_id"]),
        owner={"WAIT_AP": "AP", "WAIT_VP": "VP", "RETURNED": "AP", "INVALIDATED": "AP"}.get(
            state
        ),
        simulated=True,
    )
    prior = db.execute(
        """select round_id,basis_id,state,reason from approval_round r join authorization_basis using(basis_id)
        where invoice_id=? and version=? and round_id<>? order by r.rowid desc limit 1""",
        (*subject, r["round_id"]),
    ).fetchone()
    if prior:
        facts["approval"]["prior_round"] = dict(prior)
    facts["holds"] = [h for h in facts.get("holds", []) if h != "REVIEW_PENDING_POLICY"]
    if state in ("RETURNED", "INVALIDATED"):
        facts["holds"].append(r["reason"])


def existing(db, cmd, actor, now):
    r = latest(db, (cmd.invoice_id, cmd.version))
    if r and r["run_id"] == cmd.run_id:
        event = db.execute(
            """select after_ref,event_id from audit_event join invoice using(invoice_id)
           where invoice_id=? and version=? and current_version=version order by event_id desc limit 1""",
            (cmd.invoice_id, cmd.version),
        ).fetchone()
        if not event:
            raise Stale
        return project(db, actor, now, *event)


def bundle_for(db, service, subject, run_id, now):
    from acme.application.takeover import blocked

    if blocked(db, subject[0]):
        raise Stale
    state = load(db, run_id)
    if not state or (state["invoice_id"], state["version"]) != subject:
        raise Stale
    ctx = RunContext.model_validate_json(state["context"])
    policy = service.app.settings.policy
    row = db.execute(
        """select v.*,canonical_id,pending,policy,digest from invoice i join invoice_version v using(invoice_id)
    join obligation_control using(canonical_id) join document using(document_id)
    where invoice_id=? and version=? and version=current_version and state='SEALED'""",
        subject,
    ).fetchone()
    if (
        not row
        or ctx.run_id != run_id
        or (ctx.invoice_id, ctx.version) != subject
        or ctx.digest != row["digest"]
    ):
        raise Stale
    if (
        ctx.policy != policy.revision
        or row["policy"] != ctx.policy
        or json.loads(row["pending"])
        or ctx.mode != service.app.settings.mode
        or ctx.pilot != "demo"
        or ctx.arm != "four-role"
        or service.app.settings.profile not in (Profile.DEMO, Profile.SCENARIO)
        or json.loads(
            db.execute(
                "select facts from policy_revision where revision=?", (ctx.policy,)
            ).fetchone()[0]
        )
        != asdict(policy)
    ):
        raise Stale
    verify_original(db, service.app.root, row["document_id"])
    ref = db.execute(
        "select ref from validation_pass where invoice_id=? and version=? order by rowid desc limit 1",
        subject,
    ).fetchone()
    if not ref or ref[0] != ctx.validation_ref or state["validation_ref"] != ref[0]:
        raise Stale
    reg = Registry(db, ctx, state["pass_number"])
    if not reg.events or not reg.proposals:
        raise Stale
    event = reg.events[-1]
    h = event.get("handoff")
    if (
        not h
        or not event["review_complete"]
        or event["stage"] != "Reviewer"
        or state["checkpoint"] != len(reg.events)
        or state["reason"] != "REVIEW_PENDING_POLICY"
        or event["final"] != reg.proposals[-1]
        or h["proposal_id"] in event["obsolete_proposal_ids"]
    ):
        raise Stale
    if not db.execute(
        """select 1 from agent_turn where run_id=? and turn_id=? and pass_number=?
        and role='Reviewer' and checkpoint=?""",
        (run_id, event["turn_id"], reg.number, state["checkpoint"] - 1),
    ).fetchone():
        raise Stale
    proposal = event["final"]
    if not any(reg.resolve(ref) in reg.fields["total"] for ref in proposal["evidence"]):
        raise Stale
    critique = ReviewResult.model_validate(event["advice"])
    _, details = review.assess(
        db,
        reg,
        critique,
        policy,
        event["turn_id"],
        ctx.row_version
        + interruptions(db, ctx, h["expected_revision"])
        + state["checkpoint"]
        - 1,
    )
    if (
        details.get("handoff") != h
        or critique.disposition != "confirm"
        or reg.report.document_id != row["document_id"]
        or ctx.inventory != reg.report.inventory.ref
    ):
        raise Stale
    f = h["facts"]
    lines = [
        dict(r)
        for r in db.execute(
            "select item,quantity,unit_price_minor from line_item where invoice_id=? and version=? order by ordinal",
            subject,
        )
    ]
    if lines != f["lines"] or any(
        row[k] != f[k]
        for k in (
            "supplier_id",
            "supplier",
            "invoice_number",
            "amount_minor",
            "currency",
            "due_date",
            "issue_date",
        )
    ):
        raise Stale
    header = reg.report.observations.header
    sid, binding = resolve_payee(validation.directory(db, header, now), header)
    if (
        not binding
        or binding.provenance != "Synthetic-v1"
        or sid != row["supplier_id"]
        or binding != reg.report.verified.payee
    ):
        raise Stale
    editors = [
        r[0]
        for r in db.execute(
            "select actor_id from editor_exclusion where canonical_id=? order by actor_id",
            (row["canonical_id"],),
        )
    ]
    exceptions = verification.exceptions(db, service, subject, now)
    from acme.application.controls import authority_revision
    from acme.application.controls import policy as applicable

    rules = applicable(db, row["canonical_id"])
    thresholds = (
        tuple(min(rule[k] for rule in rules) for k in ("l1_ceiling", "l2_ceiling"))
        if rules
        else None
    )
    path = route(
        policy,
        thresholds=thresholds,
        risk=max(
            (max(p["risk"], p["exception_floor"] if exceptions else 1) for p in rules),
            default=1,
        ),
        cents=row["amount_minor"],
        currency=row["currency"],
        sealed=True,
        beneficiary=True,
        confirmed=True,
        action=event["final"]["action"],
        edited=bool(editors),
        exception=bool(exceptions),
        verified_exception=bool(exceptions),
    )
    if path.blockers or not row["due_date"]:
        raise Stale
    route_data = asdict(path)
    if rules:
        revision = authority_revision(db)
        route_data.update(
            policy=f"business-v{revision}",
            versions=list(range(revision - len(rules) + 1, revision + 1)),
            automation_scope=rules[-1]["pilot"],
        )
    if (
        path.disposition == "AUTO_APPROVED"
        and db.execute("pragma user_version").fetchone()[0] >= 11
    ):
        if type(service.sample_rate) is not int or not 0 <= service.sample_rate <= 10000:
            raise Stale
        rate = max([service.sample_rate] + [p["sample_rate"] for p in rules])
        sample = db.execute(
            "select draw,rate from sample where invoice_id=? and version=?", subject
        ).fetchone()
        if not sample:
            sample = (secrets.randbelow(10000), rate)
            db.execute("insert into sample values(?,?,?,?)", (*subject, *sample))
        draw, original = sample
        prior = db.execute(
            "select max(rate) from scrutiny where invoice_id=? and version=?", subject
        ).fetchone()[0]
        if draw < rate and draw >= original and prior is None:
            db.execute("insert into scrutiny values(?,?,?)", (*subject, rate))
            prior = rate
        route_data.update(
            draw=draw, rate=original, sampled=draw < original or prior is not None
        )
        if rules:
            route_data["effective_rate"] = rate
        extra = []
        for p in rules:
            if p["pilot"] == "Assisted":
                extra.append("PILOT_REVIEW")
            if (
                p["pilot"] in ("Limited", "Expanded")
                and p["cohort"] != row["supplier_id"]
                and not (p["pilot"] == "Expanded" and p["cohort"] == "all")
            ):
                extra.append("OUTSIDE_COHORT")
        if (
            db.execute("pragma user_version").fetchone()[0] >= 13
            and db.execute(
                """with recursive family(id) as (select ? union select b.canonical_id from family
        join invoice a on a.canonical_id=id join ruling r on a.invoice_id in (r.survivor,r.retired)
        join invoice b on b.invoice_id in (r.survivor,r.retired))
        select 1 from family join invoice on canonical_id=id join sample using(invoice_id)
        left join scrutiny using(invoice_id,version) where sample.draw<sample.rate or scrutiny.rate is not null""",
                (row["canonical_id"],),
            ).fetchone()
        ):
            route_data["sampled"] = True
        if route_data["sampled"]:
            extra.append("SAMPLE_REVIEW")
        if extra:
            route_data.update(
                disposition="WAIT_AP",
                obligations=("AP",),
                owner="AP",
                reasons=(*path.reasons, *dict.fromkeys(extra)),
            )
    return dict(
        canonical_id=row["canonical_id"],
        handoff=h,
        review=event["advice"],
        proposal=event["final"],
        mode=ctx.mode,
        pilot=rules[-1]["pilot"] if rules else ctx.pilot,
        exceptions=exceptions,
        editors=editors,
        route=route_data,
    )


def open_round(db, bundle, now):
    path = bundle["route"]
    h = bundle["handoff"]
    bid = opaque()
    db.execute(
        "insert into authorization_basis values(?,?,?,?,?,?,?)",
        (
            bid,
            h["invoice_id"],
            h["version"],
            h["run_id"],
            h["validation_ref"],
            h["policy"],
            json.dumps(bundle),
        ),
    )
    db.execute(
        "insert into approval_round values(?,?,?,?,null,?)",
        (opaque(), bid, path["effective"], path["disposition"], now),
    )
    workflow(db, h["invoice_id"], path["disposition"])


def workflow(db, invoice, state):
    target = {
        "APPROVED": "AUTHORIZED",
        "AUTO_APPROVED": "AUTHORIZED",
        "WAIT_AP": "AWAITING_AUTHORIZATION",
        "WAIT_VP": "AWAITING_AUTHORIZATION",
        "REJECTED": "CLOSED",
    }.get(state, "PENDING_VERIFICATION")
    db.execute("update invoice set workflow=? where invoice_id=?", (target, invoice))


def revalidate(db, service, invoice, version, round_id, now, *, for_decision=False):
    """Under the eligibility lock return None only for a usable round. Default requires full approval."""
    r = latest(db, (invoice, version))
    if (
        not r
        or r["round_id"] != round_id
        or r["state"]
        not in (("WAIT_AP", "WAIT_VP") if for_decision else ("AUTO_APPROVED", "APPROVED"))
    ):
        return "ROUND_INELIGIBLE"
    workflow_name = "AWAITING_AUTHORIZATION" if for_decision else "AUTHORIZED"
    if not db.execute(
        "select 1 from invoice where invoice_id=? and current_version=? and workflow=?",
        (invoice, version, workflow_name),
    ).fetchone():
        return "WORKFLOW_CHANGED"
    if json.loads(r["bundle"])["exceptions"]:
        try:
            verification.exceptions(db, service, (invoice, version), now)
        except Stale:
            return "EXCEPTION_INVALID"
    try:
        current = bundle_for(db, service, (invoice, version), r["run_id"], now)
    except (Stale, MissingSource, ValueError, KeyError, IndexError):
        return "VERIFICATION_REQUIRED"
    # Pre-sampling stores gain a durable draw on first use. Compare all original basis fields.
    if (
        current["route"].get("sampled") is False
        and "draw" not in json.loads(r["bundle"])["route"]
    ):
        for field in ("draw", "rate", "sampled"):
            del current["route"][field]
    if json.dumps(current) != r["bundle"] or r["level"] != current["route"]["effective"]:
        prior = json.loads(r["bundle"])
        if (
            r["state"] == "AUTO_APPROVED"
            and current["route"].get("sampled")
            and json.dumps(current | {"route": prior["route"]}) == r["bundle"]
        ):
            return "SAMPLE_REQUIRED"
        return "BASIS_CHANGED"
    steps = current["route"]["obligations"]
    records = decisions(db, round_id)
    expected = {(): "AUTO_APPROVED", ("AP",): "APPROVED", ("AP", "VP"): "APPROVED"}
    if tuple(d["step"] for d in records) != steps[: len(records)]:
        return "STEP_MISMATCH"
    status = expected[steps] if len(records) == len(steps) else "WAIT_" + steps[len(records)]
    if status != r["state"]:
        return "STEP_MISMATCH"
    for d in records:
        g = grant(
            db,
            d["actor_id"],
            "approve_" + d["step"].lower(),
            invoice,
            now,
            grant_id=d["grant_id"],
        )
        if (
            not g
            or d["outcome"] != "approve"
            or not g["valid_from"] <= d["recorded_at"] <= now
            or any(d[k] != g[k] for k in ("revision", "scope", "valid_from", "valid_until"))
        ):
            return "GRANT_INVALID"
    return None


def invalidate(db, service, r, problem, now):
    transition(db, r, "INVALIDATED", problem)
    subject = (r["invoice_id"], r["version"])
    if problem == "GRANT_INVALID":
        open_round(db, json.loads(r["bundle"]), now)
    elif problem == "SAMPLE_REQUIRED":
        open_round(db, bundle_for(db, service, subject, r["run_id"], now), now)
    elif problem == "EXCEPTION_INVALID":
        db.execute(
            "update finding set active=1,disposition=null where invoice_id=? and version=? and disposition='EXCEPTION'",
            subject,
        )


def transition(db, r, state, reason):
    db.execute(
        "update approval_round set state=?,reason=? where round_id=?",
        (state, reason, r["round_id"]),
    )
    workflow(db, r["invoice_id"], state)


def apply(db, service, cmd, actor, now, revision, record):
    subject = (cmd.invoice_id, cmd.version)
    r = latest(db, subject)
    if isinstance(cmd, verification.MODELS):
        verification.apply(db, service, cmd, actor, now, revision)
        if (
            r
            and r["state"] == "INVALIDATED"
            and r["reason"] == "EXCEPTION_INVALID"
            and isinstance(cmd, verification.Review)
            and cmd.verdict == "approve"
            and not db.execute(
                "select 1 from finding where invoice_id=? and version=? and active and blocking",
                subject,
            ).fetchone()
        ):
            open_round(db, bundle_for(db, service, subject, r["run_id"], now), now)
        return None, None
    if isinstance(cmd, (Decide, EditAmount)) and cmd.evidence_ids is not None:
        if not cmd.evidence_ids or any(
            not db.execute(
                "select 1 from evidence where invoice_id=? and version=? and evidence_id=?",
                (*subject, e),
            ).fetchone()
            for e in cmd.evidence_ids
        ):
            raise ValueError
        if isinstance(cmd, EditAmount):
            verification.save(db, cmd, actor, now, revision)
    if isinstance(cmd, Authorize):
        if (
            r
            or db.execute(
                "update invoice_version set state='SEALED' where invoice_id=? and version=? and state='DRAFT'",
                subject,
            ).rowcount
            != 1
        ):
            raise Stale
        try:
            bundle = bundle_for(db, service, subject, cmd.run_id, now)
        except MissingSource:
            raise Stale from None
        if bundle["handoff"]["expected_revision"] != revision:
            raise Stale
        open_round(db, bundle, now)
        return cmd.run_id, None
    if not r:
        raise Stale
    run = r["run_id"]
    if isinstance(cmd, Comment):
        return run, None
    from acme.application import payment

    if isinstance(cmd, EditAmount):
        from acme.application import revision as revisions
        from acme.application.service import freeze

        if (cmd.source_invoice is None) != (
            cmd.source_revision is None
        ) or cmd.source_invoice == cmd.invoice_id:
            raise Stale
        previous = freeze(db, cmd.invoice_id)
        if r["state"] == "REJECTED":
            raise Stale
        if problem := payment.supersede(db, cmd):
            return run, problem
        if r["state"] not in ("RETURNED", "INVALIDATED"):
            transition(db, r, "INVALIDATED", "MATERIAL_EDIT")
        report = (
            revisions.correction(db, service, cmd, actor, now, record)
            if cmd.source_invoice
            else revisions.check_amount(db, service, cmd, now)
            if cmd.evidence_ids
            else None
        )
        record(
            cmd.invoice_id,
            cmd.version,
            "revision.retired",
            previous,
            freeze(db, cmd.invoice_id),
        )
        db.execute(
            """insert into invoice_version select invoice_id,version+1,coalesce(?,document_id),'DRAFT',
        supplier_id,supplier,invoice_number,?,currency,issue_date,due_date,?,?,version
        from invoice_version where invoice_id=? and version=?""",
            (
                report.document_id if report else None,
                cmd.amount_minor,
                actor,
                cmd.reason,
                *subject,
            ),
        )
        db.execute(
            """insert into line_item select invoice_id,version+1,ordinal,item,quantity,unit_price_minor
        from line_item where invoice_id=? and version=?""",
            subject,
        )
        db.execute(
            "update invoice set current_version=current_version+1,workflow='PENDING_VERIFICATION' where invoice_id=?",
            (cmd.invoice_id,),
        )
        if report:
            revisions.validate_successor(db, cmd, report, now)
            if report.verified.amount_minor == cmd.amount_minor:
                return None, None
        db.execute(
            """insert into finding(finding_id,invoice_id,version,code,severity,blocking)
        values(?,?,?,'EDIT_REVALIDATION_REQUIRED','HIGH',1)""",
            (opaque(), cmd.invoice_id, cmd.version + 1),
        )
        return None, None
    p = payment.current(db, subject)
    if (
        r["state"] in ("REJECTED", "INVALIDATED")
        or p
        and p["state"] in (*payment.OUTSTANDING, "PAID", "FAILED", "CANCELLED")
    ):
        raise Stale
    if r["round_id"] != cmd.round_id or r["state"] == "RETURNED":
        raise Stale
    waiting = r["state"] in ("WAIT_AP", "WAIT_VP")
    if isinstance(cmd, Decide) and (
        r["state"] != "WAIT_" + cmd.step
        or any(d["actor_id"] == actor for d in decisions(db, cmd.round_id))
    ):
        raise Stale
    problem = revalidate(db, service, *subject, cmd.round_id, now, for_decision=waiting)
    if problem:
        invalidate(db, service, r, problem, now)
        return run, problem
    if isinstance(cmd, Revalidate):
        return run, None
    if cmd.evidence_ids:
        verification.save(db, cmd, actor, now, revision)
    g = grant(db, actor, capability(cmd), cmd.invoice_id, now)
    db.execute(
        "insert into decision values(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            cmd.round_id,
            cmd.step,
            actor,
            g["grant_id"],
            g["revision"],
            g["scope"],
            g["valid_from"],
            g["valid_until"],
            cmd.outcome,
            cmd.reason,
            cmd.requested,
            now,
            revision,
        ),
    )
    target = {
        "reject": "REJECTED",
        "return": "RETURNED",
        "approve": "WAIT_VP" if cmd.step == "AP" and r["level"] == 3 else "APPROVED",
    }
    transition(db, r, target[cmd.outcome], cmd.reason)
    return run, None


def scripted(service, cmd, revision, key):
    if service.app.settings.profile != Profile.SCENARIO or not isinstance(cmd, Decide):
        raise ValueError("isolated decision required")
    return service.execute(
        service.fixture({"AP": "approver", "VP": "vp"}[cmd.step]), cmd, revision, key
    )
