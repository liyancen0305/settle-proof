import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest
from test_s03_intake import counts, race, send, service

from acme.adapters.storage import MIGRATIONS
from acme.application.validation import guard, pin
from acme.domain.validation import Report, derived_minor, money
from acme.evaluation.samples import attestations, verify

MANIFEST = Path("data/official-manifest.json")
FILES = json.loads(MANIFEST.read_bytes())
SEED = {"WidgetA": 15, "WidgetB": 10, "GadgetX": 5, "FakeItem": 0}


def bill(**changes):
    data = dict(
        invoice_number="0007",
        vendor="Synthetic Supply",
        due_date="2028-02-29",
        currency="USD",
        total="29.00",
        tax="2",
        discount="1",
        freight="3",
        line_items=[dict(item="WidgetA", quantity=2, unit_price="12.50")],
    )
    data.update(changes)
    return json.dumps({k: v for k, v in data.items() if v is not None}).encode()


def snapshot(app, item, **filters):
    return app.query(
        app.fixture("auditor"), item.invoice_id, {"version": 1, **filters}
    ).snapshot


def read(app, item):
    return Report.model_validate_json(json.dumps(snapshot(app, item)["validation"]))


def stock(app):
    with app.stores.connect("inventory") as db:
        return dict(db.execute("select * from inventory"))


def submit(app, key="one", **changes):
    return send(app, bill(**changes), "bill.json", key)


@pytest.mark.parametrize("row", FILES["files"], ids=[r["path"] for r in FILES["files"]])
def test_f76_official(tmp_path, row):
    assert FILES["source_revision"] is None
    name = row["path"]
    data = verify(Path(FILES["root"]), attestations(MANIFEST))[name]
    app = service(tmp_path)
    item = send(app, data, name)
    assert item.intake_outcome == "ACCEPTED"
    r = read(app, item)
    assert r.verified.invoice_number == row["business_number"]
    assert r.verified.lines and all(
        c.source and c.snapshot == r.inventory.ref for c in r.checks
    )
    doc = app.query(app.fixture("auditor"), item.item_id, {"kind": "source"})
    for group in (r.observations.header, *r.observations.lines):
        for readings in group.values():
            for field in readings:
                assert field.raw in doc.resolve(doc.source_map[field.index].locator)
    checks = [
        c
        for c in r.checks
        if c.code
        in ("STOCK_OK", "ITEM_MISSING", "STOCK_SHORT", "ZERO_STOCK", "INVALID_QUANTITY")
    ]
    assert [c.line for c in sorted(checks, key=lambda c: c.line)] == list(
        range(1, len(r.verified.lines) + 1)
    )
    match row["expected_check"]:
        case "inventory pass":
            assert all(c.code == "STOCK_OK" and not c.blocking for c in checks)
        case "GadgetX requested 20, available 5":
            assert [(c.code, c.item, c.observed, c.expected) for c in checks] == [
                ("STOCK_SHORT", "GadgetX", 20, 5)
            ]
        case "FakeItem zero stock":
            assert checks[0].code == "ZERO_STOCK" and checks[0].expected == 0
        case "missing SuperGizmo and MegaSprocket" | "missing WidgetC":
            expected = (
                {"WidgetC"} if name == "invoice_1016.json" else {"SuperGizmo", "MegaSprocket"}
            )
            assert {c.item for c in checks if c.code == "ITEM_MISSING"} == expected
            assert all(r.inventory.stock[k] is None for k in expected)
        case "negative quantity before aggregation":
            assert any(c.code == "INVALID_QUANTITY" and c.observed == "-5" for c in checks)
        case None:
            assert checks
        case _:
            pytest.fail("uncovered expectation")
    assert stock(app) == SEED and counts(app)[-2:] == (0, 0)


def test_t08_totals(tmp_path):
    app = service(tmp_path)
    first = submit(app)
    assert first.holds == ()
    r = read(app, first)
    assert r.verified.amount_minor == 2900 and r.verified.invoice_number == "0007"
    assert {"TOTAL_MATCH", "STOCK_OK", "QUANTITY_OK"} <= {c.code for c in r.checks}
    assert r.verified.issue_date is None
    assert submit(app, "dated", invoice_number="08", date="2026-01-01").holds == ()
    for key, due in (("absent", None), ("invalid", "2026-02-29"), ("locale", "02/28/2026")):
        assert (
            "DUE_DATE_REQUIRED"
            in submit(app, key, invoice_number=key, due_date=due, payment_terms="net 30").holds
        )
    missing = submit(
        app, "optional", invoice_number="09", line_items=[dict(item="WidgetA", quantity=2)]
    )
    assert not missing.holds
    assert any(
        c.code == "TOTAL_COMPARISON" and c.status == "NOT_REACHED" and c.cause
        for c in read(app, missing).checks
    )
    assert derived_minor(Decimal("1.005")) == 101
    assert money("92233720368547758.07") == 2**63 - 1


@pytest.mark.parametrize(
    "amount",
    [
        "$0",
        "-$1",
        "1.001",
        "1.005",
        "1,00",
        "1,000",
        "NaN",
        "Infinity",
        "92233720368547758.08",
        True,
    ],
    ids=[
        "zero",
        "credit",
        "subcent",
        "half",
        "comma",
        "ambiguous",
        "nan",
        "infinite",
        "overflow",
        "bool",
    ],
)
def test_t08_invalid(tmp_path, amount):
    app = service(tmp_path)
    item = submit(app, total=amount)
    assert "INVALID_TOTAL" in item.holds and snapshot(app, item)["amount_minor"] is None
    assert counts(app)[-2:] == (0, 0)


@pytest.mark.parametrize(
    "scenario", ["expired", "overlap", "conflict"], ids=["zero", "two", "other"]
)
def test_t16_binding(tmp_path, scenario):
    app = service(tmp_path)
    with app.stores.write() as db:
        if scenario == "expired":
            db.execute(
                "update payee_binding set valid_until=? where supplier_id='S05'", (app._now(),)
            )
        if scenario == "overlap":
            db.execute(
                """insert into payee_binding select supplier_id,2,payee_id,'other',suffix,valid_from,null,provenance from payee_binding where supplier_id='S05'"""
            )
    item = submit(app, beneficiary="other" if scenario == "conflict" else None)
    assert (
        "PAYEE_VERIFICATION_REQUIRED" in item.holds and read(app, item).verified.payee is None
    )
    assert counts(app)[-2:] == (0, 0)


def test_t02_reopen(tmp_path):
    app = service(tmp_path)
    data = bill(vendor="Unknown", due_date=None, line_items=[dict(item="GadgetX", quantity=20)])
    first = send(app, data, "bill.json")
    assert {"PAYEE_VERIFICATION_REQUIRED", "DUE_DATE_REQUIRED", "STOCK_SHORT"} <= set(
        first.holds
    )
    with app.stores.connect("inventory") as db:
        db.execute("update inventory set stock=8 where item='GadgetX'")
    app = service(tmp_path)
    repeat = send(app, data, "bill.json", "again")
    assert repeat.intake_outcome == "LINKED" and repeat.invoice_id == first.invoice_id
    r = read(app, first)
    assert r.inventory.stock == {"GadgetX": 5}
    assert pin(app, r.observations).stock == {"GadgetX": 8}
    assert any(
        c.code == "STOCK_SHORT" and (c.observed, c.expected) == (20, 5) for c in r.checks
    )
    assert snapshot(app, first)["workflow"] == "PENDING_VERIFICATION"
    assert (
        "validation"
        not in app.query(app.fixture("cfo"), first.invoice_id, {"version": 1}).snapshot
    )
    assert send(app, data, "bill.json", "forbidden", "auditor").code == "DENIED"
    assert counts(app) == (2, 2, 1, 0, 1, 0, 0)


def test_f13_aggregate(tmp_path):
    app = service(tmp_path)
    item = submit(
        app,
        line_items=[dict(item="GadgetX", quantity=q) for q in (3, 3, -1, True, "1.5")]
        + [dict(item="WidgteA", quantity=1)],
    )
    r = read(app, item)
    assert [(c.line, c.observed, c.expected) for c in r.checks if c.code == "STOCK_SHORT"] == [
        (1, 6, 5),
        (2, 6, 5),
    ]
    assert [c.line for c in r.checks if c.code == "INVALID_QUANTITY"] == [3, 4, 5]
    assert r.verified.lines[-1].item == "WidgteA" and "ITEM_MISSING" in item.holds
    assert any(c.code == "SPELLING_CANDIDATE" and c.expected == "WidgetA" for c in r.checks)
    assert stock(app) == SEED


def test_f13_outage(tmp_path):
    app = service(tmp_path)
    with app.stores.connect("inventory") as db:
        db.execute("alter table inventory rename to offline")
    item = submit(app)
    assert item.holds == ("INVENTORY_UNAVAILABLE",)
    assert any(c.next_actor == "IT" and c.cause and c.blocking for c in read(app, item).checks)


@pytest.mark.parametrize("revision", [False, True], ids=["exact", "revision"])
def test_t09_pair(tmp_path, revision):
    code = "POTENTIAL_REVISION" if revision else "EXACT_BUSINESS_MATCH"
    items = race(
        tmp_path,
        lambda app, key: send(
            app,
            bill(total="28.99" if revision and key == "1" else "29.00") + b" " * int(key),
            "invoice.json",
            key,
        ),
    )
    app = service(tmp_path)
    assert len({i.invoice_id for i in items}) == 2
    if revision:
        assert any(
            c.code == "TOTAL_MISMATCH" and (c.observed, c.expected) == (2899, 2900)
            for c in read(app, items[1]).checks
        )
    with app.stores.write() as db:
        for item in items:
            assert (
                guard(db, item.invoice_id, 1, app._now(), lambda *_: pytest.fail("reopened"))[
                    0
                ]["code"]
                == code
            )
        assert db.execute("select count(*) from comparison").fetchone()[0] == 1
        assert db.execute("select count(distinct canonical_id) from invoice").fetchone()[0] == 2
        assert (
            db.execute("select count(*) from audit_event where action=?", (code,)).fetchone()[0]
            == 1
        )
    for item in items:
        facts = snapshot(app, item)
        assert code in facts["holds"] and facts["workflow"] == "PENDING_VERIFICATION"
    assert not submit(app, "other", invoice_number="0008").holds
    assert counts(app) == (3, 3, 3, 0, 3, 0, 0)


def test_f03_upgrade(tmp_path, monkeypatch):
    with monkeypatch.context() as m:
        for store in ("app", "inventory"):
            m.setitem(MIGRATIONS, store, MIGRATIONS[store][:-1])
        previous = service(tmp_path)
    app = service(tmp_path)
    assert app.workspace_id == previous.workspace_id and stock(app) == SEED
    with app.stores.connect("inventory") as db:
        for bad in (-1, 1.5, None):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("insert into inventory values('invalid',?)", (bad,))


def test_f04_recheck_history(tmp_path):
    from test_s03_intake import CLOCK, Settings

    from acme.application.intake import read_source
    from acme.application.service import Command, Handler, compose
    from acme.application.validation import assess, commit_pass, report

    app = service(tmp_path)
    first = submit(app)
    original = read(app, first)
    with app.stores.connect() as db:
        cutoff = db.execute("select max(event_id) from audit_event").fetchone()[0]

    def recheck(db, cmd, actor):
        parsed = read_source(db, first.document_id)
        proposed = original.observations
        if cmd.reason == "disputed":
            proposed = proposed.model_copy(update={"header": {}})
        result = assess(db, first.document_id, parsed, proposed, original.inventory, app._now())
        commit_pass(
            db,
            first.invoice_id,
            1,
            result,
            app._now(),
            lambda *_: pytest.fail("unexpected pair"),
        )

    app = compose(
        Settings(workspace=tmp_path),
        CLOCK,
        handlers={"recheck": Handler(Command, "verify", recheck)},
    )
    cmd = dict(kind="recheck", invoice_id=first.invoice_id, version=1, reason="disputed")
    assert app.execute(app.fixture("auditor"), cmd, 1, "deny").code == "DENIED"
    editor = app.fixture("editor")
    disputed = app.execute(editor, cmd, 1, "second")
    assert disputed.snapshot["holds"] == ["CANDIDATE_CONFLICT"]
    assert app.execute(editor, cmd, 1, "stale").code == "STALE"
    clean = app.execute(editor, dict(cmd, reason="reread"), 2, "third")
    assert not clean.snapshot["holds"] and clean.snapshot["state"] == "DRAFT"
    app = service(tmp_path)
    assert snapshot(app, first, cutoff=cutoff)["validation_ref"] == first.validation_ref
    assert snapshot(app, first, cutoff=disputed.event_id) == disputed.snapshot
    with app.stores.connect() as db:
        assert db.execute("select count(*) from validation_pass").fetchone()[0] == 3
        assert report(db, disputed.snapshot["validation_ref"]).holds == ("CANDIDATE_CONFLICT",)
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("delete from validation_pass")
    assert counts(app)[-2:] == (0, 0)


def test_f12_alias_currency_unit(tmp_path):
    app = service(tmp_path)
    first = submit(app, vendor=None, supplier_id="S05", currency=None, total="$29.00")
    r = read(app, first)
    assert r.verified.supplier == "Synthetic Supply" and r.verified.payee.revision == 1
    assert any(c.code == "USD_ASSUMPTION" for c in r.checks)
    bad = submit(
        app,
        "unsupported",
        supplier_id="S01",
        currency="EUR",
        line_items=[dict(item="WidgetA", quantity=2, unit="kg")],
    )
    assert {"PAYEE_VERIFICATION_REQUIRED", "UNSUPPORTED_UNIT", "CURRENCY_REQUIRED"} <= set(
        bad.holds
    )
    assert snapshot(app, bad)["amount_minor"] is None
