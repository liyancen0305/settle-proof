"""A confirmed amount correction may cite a newly ingested, held supplier invoice."""

from acme.adapters.storage import Stale
from acme.application import validation
from acme.application.intake import MissingSource, read_source, verify_original
from acme.application.service import allowed, freeze


def correction(db, service, cmd, actor, now, record):
    peer = cmd.source_invoice
    subject = (cmd.invoice_id, cmd.version)
    if not all(
        allowed(db, actor, c, peer, now) for c in ("read", "evidence", "edit", "verify")
    ):
        raise Stale
    cases = validation.open_cases(db, *subject)
    if (
        len(cases) != 1
        or cases != validation.open_cases(db, peer, 1)
        or cases[0]["code"] != "POTENTIAL_REVISION"
    ):
        raise Stale
    row = db.execute(
        """select p.ref,v.document_id from invoice i join invoice_version v using(invoice_id)
        join validation_pass p using(invoice_id,version)
        join invoice_version old on old.invoice_id=? and old.version=?
        where i.invoice_id=? and i.row_version=? and i.current_version=1 and v.version=1
        and v.state='DRAFT' and i.workflow='PENDING_VERIFICATION'
        and v.supplier_id=old.supplier_id and v.invoice_number=old.invoice_number
        and v.amount_minor=? and v.amount_minor<>old.amount_minor
        and not exists(select 1 from run where invoice_id=i.invoice_id)
        and not exists(select 1 from payment where invoice_id=i.invoice_id)
        and not exists(select 1 from editor_exclusion where canonical_id=i.canonical_id)
        order by p.rowid desc limit 1""",
        (*subject, peer, cmd.source_revision, cmd.amount_minor),
    ).fetchone()
    if not row:
        raise Stale
    ref, doc = row
    try:
        verify_original(db, service.app.root, doc)
    except MissingSource:
        raise Stale from None
    prior = validation.report(db, ref)
    report = validation.assess(
        db, doc, read_source(db, doc), prior.candidates, prior.inventory, now
    )
    if report.holds or report.verified != prior.verified:
        raise Stale
    before = freeze(db, peer)
    db.execute("update match_case set state='RESOLVED' where case_id=?", (cases[0]["case_id"],))
    db.execute(
        "update invoice set workflow='SUPERSEDED',row_version=row_version+1 where invoice_id=?",
        (peer,),
    )
    record(peer, 1, "revision.source", before, freeze(db, peer))
    return report


def validate_successor(db, cmd, report, now):
    def reject_peer(*args):
        raise Stale

    validation.commit_pass(db, cmd.invoice_id, cmd.version + 1, report, now, reject_peer)


def check_amount(db, service, cmd, now):
    """Retain a conflicting human amount as a candidate only."""
    from acme.documents.fields import Reading, extract

    doc = db.execute(
        "select document_id from invoice_version where invoice_id=? and version=?",
        (cmd.invoice_id, cmd.version),
    ).fetchone()[0]
    try:
        verify_original(db, service.app.root, doc)
    except MissingSource:
        raise Stale from None
    parsed = read_source(db, doc)
    fields = extract(parsed)
    readings = fields.header.get("total", ())
    if len(readings) != 1:
        raise Stale
    inventory = validation.pin(service, fields)
    fresh = validation.assess(db, doc, parsed, fields, inventory, now)
    if fresh.verified.amount_minor != cmd.amount_minor:
        raw = f"{cmd.amount_minor // 100}.{cmd.amount_minor % 100:02d}"
        changed = fields.model_copy(
            update={
                "header": fields.header
                | {"total": (Reading(index=readings[0].index, raw=raw),)}
            }
        )
        fresh = validation.assess(db, doc, parsed, changed, inventory, now)
    return fresh
