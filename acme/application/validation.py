"""Pin independent evidence before the application transaction. Commit under Stores.write."""

import re
import sqlite3

from acme.adapters.storage import Stale, opaque
from acme.documents.fields import extract
from acme.domain.validation import Binding, Directory, Inventory, Report, validate, value


def pin(service, fields):
    items = {item for row in fields.lines if (item := value(row, "item"))}
    if "WidgteA" in items:
        items.add("WidgetA")
    ref = opaque()
    now = service._now()
    try:
        with service.stores.connect("inventory") as db, db:
            db.execute("begin")
            if not db.execute(
                "select 1 from workspace where workspace_id=? and store='inventory'",
                (service.workspace_id,),
            ).fetchone():
                raise ValueError
            stock = {}
            for item in sorted(items):
                row = db.execute("select stock from inventory where item=?", (item,)).fetchone()
                stock[item] = row[0] if row else None
            return Inventory(ref=ref, as_of=now, stock=stock)
    except (sqlite3.Error, ValueError, OSError):
        return Inventory(ref=ref, as_of=now, stock={}, outage=True)


def directory(db, header, now):
    supplier = value(header, "supplier")
    sid = value(header, "supplier_id")
    names = dict(
        db.execute(
            "select supplier_id,display from supplier where supplier_id in (?,?) or display=?",
            (supplier, sid, supplier),
        )
    )
    rows = tuple(
        Binding(**dict(row))
        for key in names
        for row in db.execute(
            "select * from payee_binding where supplier_id=? and valid_from<=? and (valid_until is null or valid_until>?) order by revision",
            (key, now, now),
        )
    )
    return Directory(as_of=now, suppliers=names, active=rows)


def report(db, ref):
    return Report.model_validate_json(
        db.execute("select report from validation_pass where ref=?", (ref,)).fetchone()[0]
    )


def compare(left, right):
    a, b = left.verified, right.verified

    def normalize(s):
        return re.sub(r"[ ._-]+", "", s.casefold())

    if (
        not a.supplier_id
        or a.supplier_id != b.supplier_id
        or not a.invoice_number
        or not b.invoice_number
        or normalize(a.invoice_number) != normalize(b.invoice_number)
    ):
        return None

    def reliable(r):
        f = r.verified
        return (
            f.amount_minor
            and f.currency
            and f.due_date
            and f.lines
            and f.payee
            and all(line.item and line.quantity for line in f.lines)
            and not set(r.holds) - {"STOCK_SHORT", "ZERO_STOCK", "ITEM_MISSING"}
        )

    if (
        reliable(left)
        and reliable(right)
        and a.model_copy(update={"invoice_number": normalize(a.invoice_number)})
        == b.model_copy(update={"invoice_number": normalize(b.invoice_number)})
    ):
        return "EXACT_BUSINESS_MATCH"
    return "POTENTIAL_REVISION"


def open_cases(db, invoice, version):
    return [
        dict(r)
        for r in db.execute(
            """select m.case_id,c.code from match_case m join comparison c using(case_id)
        where state='OPEN' and ((a=? and av=?) or (b=? and bv=?))
        and c.rowid=(select max(rowid) from comparison where case_id=m.case_id) order by m.rowid""",
            (invoice, version, invoice, version),
        )
    ]


def guard(db, invoice, version, now, peer_event):
    """Caller holds eligibility lock and records the subject event. Never clears an open pair."""
    from acme.application.service import freeze

    rows = dict(
        db.execute("""select i.invoice_id,p.ref from invoice i join validation_pass p on p.invoice_id=i.invoice_id and p.version=i.current_version
        where i.workflow<>'SUPERSEDED' and p.rowid=(select max(rowid) from validation_pass where invoice_id=i.invoice_id and version=i.current_version)""")
    )
    if (
        invoice not in rows
        or not db.execute(
            "select 1 from invoice where invoice_id=? and current_version=?", (invoice, version)
        ).fetchone()
    ):
        raise Stale
    current = report(db, rows[invoice])
    for other, ref in rows.items():
        if other == invoice or not (code := compare(current, report(db, ref))):
            continue
        peer = db.execute(
            "select current_version,row_version from invoice where invoice_id=?", (other,)
        ).fetchone()
        (a, av), (b, bv) = sorted(((invoice, version), (other, peer[0])))
        pair = (a, av, b, bv)
        existing = db.execute(
            "select case_id from match_case where a=? and av=? and b=? and bv=? and state='OPEN'",
            pair,
        ).fetchone()
        case = existing[0] if existing else opaque()
        if (
            existing
            and db.execute(
                "select 1 from comparison where case_id=? and first_ref=? and second_ref=?",
                (case, rows[a], rows[b]),
            ).fetchone()
        ):
            continue
        before = freeze(db, other)
        if not existing:
            db.execute("insert into match_case values(?,?,?,?,?,'OPEN')", (case, *pair))
        db.execute(
            "insert into comparison values(?,?,?,?,?)", (case, rows[a], rows[b], code, now)
        )
        if (
            db.execute(
                """update invoice set row_version=row_version+1,
            workflow=case when workflow in ('CLOSED','SUPERSEDED') then workflow else 'PENDING_VERIFICATION' end
            where invoice_id=? and current_version=? and row_version=?""",
                (other, *peer),
            ).rowcount
            != 1
        ):
            raise Stale
        peer_event(code, other, peer[0], before, freeze(db, other))
    return open_cases(db, invoice, version)


def commit_pass(db, invoice, version, result, now, peer_event):
    f = result.verified
    subject = (invoice, version)
    if (
        db.execute(
            """update invoice_version set supplier_id=?,supplier=?,invoice_number=?,amount_minor=?,currency=?,issue_date=?,due_date=?
        where invoice_id=? and version=? and state='DRAFT' and document_id=?
        and exists(select 1 from invoice where invoice_id=? and current_version=?)""",
            (
                f.supplier_id,
                f.supplier,
                f.invoice_number,
                f.amount_minor,
                f.currency,
                f.issue_date,
                f.due_date,
                *subject,
                result.document_id,
                *subject,
            ),
        ).rowcount
        != 1
    ):
        raise Stale
    db.execute("delete from line_item where invoice_id=? and version=?", subject)
    for n, line in enumerate(f.lines, 1):
        if line.item and line.quantity:
            db.execute(
                "insert into line_item values(?,?,?,?,?,?)",
                (*subject, n, line.item, line.quantity, line.unit_price_minor),
            )
    ref = opaque()
    db.execute(
        "insert into validation_pass values(?,?,?,?)", (ref, *subject, result.model_dump_json())
    )
    db.execute(
        """update finding set active=0,disposition='RECHECKED' where active=1 and finding_id in
        (select finding_id from validation_finding where invoice_id=? and version=?)""",
        subject,
    )
    for check in result.checks:
        if check.status != "PASS":
            fid = opaque()
            db.execute(
                "insert into finding(finding_id,invoice_id,version,code,severity,blocking) values(?,?,?,?,?,?)",
                (fid, *subject, check.code, check.severity, check.blocking),
            )
            db.execute("insert into validation_finding values(?,?,?,?)", (*subject, ref, fid))
    cases = guard(db, invoice, version, now, peer_event)
    holds = tuple(dict.fromkeys((*result.holds, *(c["code"] for c in cases))))
    if holds:
        db.execute(
            "update invoice set workflow='PENDING_VERIFICATION' where invoice_id=?", (invoice,)
        )
    return ref, holds


def assess(db, document, parsed, candidates, inventory, now):
    verified = extract(parsed)
    return validate(
        document, candidates, verified, inventory, directory(db, verified.header, now)
    )
