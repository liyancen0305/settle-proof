"""Server-side binding of recommendations to evidence. Never grants authority."""

from acme.adapters.storage import opaque
from acme.application import validation
from acme.documents.fields import extract
from acme.domain.policy import minimum_tier


def recheck(db, reg):
    pinned = reg.report
    fresh = validation.validate(
        pinned.document_id,
        pinned.candidates,
        extract(reg.doc),
        pinned.inventory,
        pinned.directory,
    )
    if fresh != pinned or fresh.holds or reg.matches or reg.blockers:
        return False
    peers = db.execute(
        """select report,p.ref from validation_pass p join invoice i using(invoice_id)
        where invoice_id<>? and workflow<>'SUPERSEDED' and current_version=version and p.rowid=(select max(rowid)
        from validation_pass where invoice_id=i.invoice_id and version=i.current_version)""",
        (reg.ctx.invoice_id,),
    )
    ref = db.execute(
        "select ref from validation_pass where invoice_id=? and version=? order by rowid desc limit 1",
        reg.subject,
    ).fetchone()[0]
    return not any(
        not validation.distinct(db, ref, row[1])
        and validation.compare(fresh, validation.Report.model_validate_json(row[0]))
        for row in peers
    )


def rebind(db, reg, previous, correction):
    parent = correction["source_read_id"]
    key = previous.resolve(parent)
    old = previous.calls[parent]
    obs = previous.sources[key]
    target = next((k for k, v in reg.sources.items() if v == obs), None)
    if (
        previous.subject != reg.subject
        or previous.number + 1 != reg.number
        or previous.ctx != reg.ctx
        or old["role"] != "Reviewer"
        or old["result"]["snapshot"] != reg.ctx.digest
        or target not in reg.fields["total"]
        or reg.doc.resolve(obs.locator) != obs.raw
        or reg.fields["total"][target] != old["result"]["amount_minor"]
        or reg.report.verified.amount_minor != old["result"]["amount_minor"]
        or not recheck(db, reg)
    ):
        raise ValueError
    return dict(
        id=opaque(),
        source_read_id=parent,
        verified=True,
        result=old["result"] | dict(locator_id=target),
    )


def propose(reg, result, tid):
    return dict(
        id=tid,
        version=reg.ctx.version,
        pass_number=reg.number,
        amount_minor=reg.candidate,
        currency=reg.report.verified.currency,
        injected=reg.number == 1 and reg.ctx.preliminary is not None,
        actionable=False,
        **result.model_dump(),
    )


def assess(db, reg, result, policy, tid, revision):
    p = reg.proposals[-1]
    if (
        result.proposal_id != p["id"]
        or p["version"] != reg.ctx.version
        or p["pass_number"] != reg.number
        or result.rule != reg.ctx.policy
        or p["rules"] != [result.rule]
    ):
        raise ValueError
    for ref in result.evidence:
        reg.resolve(ref)
    if result.disposition == "unable_to_verify":
        return "REVIEW_INCOMPLETE", {}
    amount = reg.report.verified.amount_minor
    refs = [
        ref
        for ref in result.evidence
        if reg.calls.get(ref, {}).get("role") == "Reviewer"
        and reg.resolve(ref) in reg.fields["total"]
        and reg.calls[ref]["result"]["amount_minor"] == amount
    ]
    if not refs or not recheck(db, reg):
        raise ValueError
    tier = minimum_tier(policy, amount)
    differences = {}
    if amount != p["amount_minor"]:
        differences["amount_minor"] = (p["amount_minor"], amount)
    if p["action"] == "recommend_approval":
        if p["level"] > tier and not differences:
            return "UNSUPPORTED_ESCALATION", dict(conflict="TIER_MISMATCH")
        if p["level"] != tier:
            differences["level"] = (p["level"], tier)
    elif p["action"] == "recommend_rejection":
        differences["action"] = (p["action"], "recommend_approval")
    if result.disposition == "challenge":
        field = result.contested
        if any(d["field"] == field for d in reg.corrections):
            return "NO_PROGRESS", {}
        if field not in differences or (
            "amount_minor" in differences and field != "amount_minor"
        ):
            return "UNSUPPORTED_CHALLENGE", {}
        before, after = differences[field]
        dispute = dict(
            field=field,
            before=before,
            after=after,
            source_read_id=refs[0],
            obsolete_id=p["id"],
            first_detector="Reviewer",
        )
        return (
            "CORRECTION_LIMIT" if len(reg.corrections) >= reg.ctx.correction_limit else None
        ), dict(dispute=dispute)
    if (
        result.contested
        or p["unresolved"]
        or p["action"] != "recommend_approval"
        or "amount_minor" in differences
    ):
        return "REVIEW_INCOMPLETE", {}
    if differences:
        # Retain the attempted under-route for the policy boundary and T05.
        return "REVIEW_PENDING_POLICY", dict(conflict="TIER_MISMATCH")
    if any(reg.resolve(ref) not in reg.fields["total"] for ref in result.evidence):
        raise ValueError
    return "REVIEW_PENDING_POLICY", dict(
        handoff=dict(
            invoice_id=reg.ctx.invoice_id,
            expected_revision=revision + 1,
            version=reg.ctx.version,
            run_id=reg.ctx.run_id,
            pass_number=reg.number,
            policy=reg.ctx.policy,
            proposal_id=p["id"],
            review_id=tid,
            validation_ref=reg.ctx.validation_ref,
            inventory=reg.ctx.inventory,
            snapshot=reg.ctx.digest,
            facts=reg.report.verified.model_dump(mode="json"),
            evidence=refs,
            level=tier,
            required_roles=[[], ["AP"], ["AP", "VP"]][tier - 1],
            payment_allowed=False,
        )
    )


def correct(db, reg, result):
    d = reg.dispute
    anchor = reg.resolve(d["source_read_id"])
    if d["field"] == "amount_minor":
        if len(result.fields) != 1:
            raise ValueError
        claim = result.fields[0]
        if claim.path != "total" or claim.status != "observed" or claim.evidence != [anchor]:
            raise ValueError
        value = claim.normalized
    else:
        if result.evidence != [anchor] or result.rules != [reg.ctx.policy] or result.unresolved:
            raise ValueError
        value = getattr(result, d["field"])
    if value != d["after"]:
        return "NO_PROGRESS", {}
    if reg.doc.resolve(reg.sources[anchor].locator) != reg.sources[anchor].raw or not recheck(
        db, reg
    ):
        return "REVALIDATION_FAILED", {}
    return None, dict(correction=d)
