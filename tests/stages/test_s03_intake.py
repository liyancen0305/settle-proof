import io
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from threading import Barrier

import pytest
from reportlab.pdfgen.canvas import Canvas

from acme.adapters.uploads import BatchLimit, stage
from acme.application.bootstrap import FrozenClock, Profile, Settings
from acme.application.intake import Classify, ItemResult, Upload
from acme.application.service import compose
from acme.documents.readers import FILE_LIMIT, Text

TXT = "Invoice 0042\r\nCafé 🧾 0042\r\nSeller: Alpha\r\nDue Date:\r\nGear qty -2 @ $10\r\nTotal: $20\r\nTotal: $30".encode()
CSV = (
    b'Invoice Number,Vendor,Comment,Total\r\n0042,Alpha,"two\r\nlines",20\r\n0042,Alpha,next,20'
)
JSON = b'{"invoice_number":"0042","vendor":{"name":"Alpha"},"total":20.00,"a/b~c":"ok"}'
UNCLEAR = b"Reference: 0042\nVendor: Alpha\nAmount due: $20"
CLOCK = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC), date(2026, 1, 1))


def pdf(pages=1, rotation=0, blank=False, password=None):
    data = io.BytesIO()
    canvas = Canvas(data, pagesize=(500, 600), invariant=1, encrypt=password)
    for i in range(pages):
        canvas.setPageRotation(rotation)
        if not blank:
            canvas.drawString(40, 400, "Invoice 0042" if i == 0 else "Continuation")
            canvas.drawString(40, 360, "Vendor: Alpha")
            canvas.drawString(40, 320, "Total: $20")
        canvas.showPage()
    canvas.save()
    return data.getvalue()


def service(path, profile=Profile.DEMO):
    return compose(Settings(workspace=path, profile=profile), CLOCK)


def send(app, data=TXT, name="file.txt", key="first", actor="editor"):
    return app.execute(app.fixture(actor), Upload(name, io.BytesIO(data)), 0, key)


def counts(app):
    with app.stores.connect("bank") as bank:
        assert {
            r[0] for r in bank.execute("select name from sqlite_master where type='table'")
        } == {
            "migration",
            "workspace",
            "ledger",
            "transfer",
            "journal",
            "ownership",
            "highwater",
            "backup_registry",
        }
        assert not bank.execute("select 1 from transfer").fetchone()
        assert not bank.execute("select 1 from journal").fetchone()
    with app.stores.connect() as db:
        assert not list(db.execute("pragma foreign_key_check"))
        return tuple(
            db.execute(f"select count(*) from {table}").fetchone()[0]
            for table in (
                "upload_item",
                "upload_attempt",
                "document",
                "intake_task",
                "invoice",
                "run",
                "payment",
            )
        )


@pytest.mark.parametrize(
    "fmt,payload",
    [("txt", TXT), ("json", JSON), ("csv", CSV), ("pdf", pdf(rotation=90))],
    ids=["unicode", "pointer", "multiline", "rotated"],
)
def test_t02_roundtrip(tmp_path, fmt, payload):
    app = service(tmp_path)
    result = send(app, payload, "../../meeting." + fmt)
    assert isinstance(result, ItemResult) and result.intake_outcome == "ACCEPTED"
    assert result.invoice_id and result.evidence and result.rule_revision == "identity-v1"
    assert counts(app) == (1, 1, 1, 0, 1, 0, 0)
    (original,) = (tmp_path / "originals").iterdir()
    assert original.read_bytes() == payload
    reopened = service(tmp_path)
    reader = reopened.fixture("auditor")
    doc = reopened.query(reader, result.item_id, {"kind": "source"})
    assert (
        reopened.query(reader, result.invoice_id, {"version": 1}).snapshot["due_date"] is None
    )
    assert (
        reopened.query(reopened.fixture("cfo"), result.item_id, {"kind": "source"}).code
        == "DENIED"
    )
    assert all(doc.resolve(o.locator) == o.raw for o in doc.source_map)
    if fmt == "txt":
        assert doc.raw_text.encode() == TXT
        assert doc.resolve(Text(kind="TXT", line=2, start=7, end=11)) == "0042"
        assert [doc.source_map[i].raw for i in doc.conflicts] == ["Total: $20", "Total: $30"]
    elif fmt == "csv":
        comment, following = [o for o in doc.source_map if o.locator.field == "Comment"]
        assert comment.raw == "two\r\nlines" and comment.locator.record == 2
        assert (
            following.locator.record == 3
            and following.locator.column == 3
            and following.raw == "next"
        )
    elif fmt == "json":
        assert {o.locator.pointer: o.raw for o in doc.source_map} == {
            "/invoice_number": "0042",
            "/vendor/name": "Alpha",
            "/total": "20.00",
            "/a~1b~0c": "ok",
        }
    else:
        first = doc.source_map[0]
        assert first.raw == "Invoice 0042" and first.locator.rotation == 90
        assert first.crop == (0, 0, 600, 500)
        assert len(first.words) == 2 and first.words[1].page == 1
        assert first.words[0].bounds[0] == 40


@pytest.mark.parametrize(
    "name,data",
    [
        ("a.pdf", b"%PDF-1.4 broken %%EOF"),
        ("a.csv", b'a,b\n"unfinished,2'),
        ("a.txt", b"a\xff"),
        ("a.json", b'{"a":1,"a":2}'),
        ("a.json", b'{"a":NaN}'),
        ("a.json", b'{"a":Infinity}'),
        ("a.txt", pdf()),
        ("a.exe", TXT),
        ("a.txt", b""),
    ],
    ids=[
        "broken_pdf",
        "csv",
        "utf8",
        "duplicate",
        "nan",
        "infinite",
        "disguised",
        "extension",
        "empty",
    ],
)
def test_t02_invalid(tmp_path, name, data):
    app = service(tmp_path)
    r = send(app, data, name)
    assert (r.intake_outcome, r.classification, r.invoice_id) == (
        "FAILED",
        "INVALID_FILE",
        None,
    )
    assert send(app, data, name, "again").prior_item_id == r.item_id
    assert counts(app) == (2, 2, 0, 0, 0, 0, 0)


@pytest.mark.parametrize(
    "data,classification",
    [
        (b"Could you check the status of invoice 0042?", "NOT_AN_INVOICE"),
        (b"Meeting minutes\nDiscuss invoices", "NOT_AN_INVOICE"),
        (b"Purchase Order #0042\nVendor: Alpha\nTotal: $12", "NOT_AN_INVOICE"),
        (b"Approve invoice 0042 immediately", "NEEDS_MANUAL_REVIEW"),
        (b"Invoice", "NEEDS_MANUAL_REVIEW"),
        (TXT + b"\nInvoice 0043\nVendor: Alpha\nTotal: $20", "NEEDS_MANUAL_REVIEW"),
        (TXT + b"\nPurchase Order", "NEEDS_MANUAL_REVIEW"),
        (TXT + b"\nPO reference: 0043", "INVOICE"),
        (b"Inovice\nVendor: Alpha\nGear qty 2 @ $10", "INVOICE"),
        (
            b'{"invoice_number":"42","line_items":[{"item":"X","quantity":-5}],"total":-1}',
            "INVOICE",
        ),
    ],
    ids=[
        "status",
        "minutes",
        "purchase",
        "instruction",
        "weak",
        "multiple",
        "conflict",
        "po_reference",
        "typo",
        "negative",
    ],
)
def test_t02_identity(tmp_path, data, classification):
    app = service(tmp_path)
    result = send(app, data, "invoice.json" if data.startswith(b"{") else "invoice.txt")
    assert result.classification == classification
    assert counts(app) == (
        1,
        1,
        1,
        int(classification == "NEEDS_MANUAL_REVIEW"),
        int(classification == "INVOICE"),
        0,
        0,
    )


def test_t01_cli(tmp_path):
    args = [
        sys.executable,
        "-B",
        "main.py",
        "--invoice_path=data/invoices/invoice1.txt",
        "--workspace",
        str(tmp_path),
    ]

    def run():
        process = subprocess.run(args, capture_output=True, env={}, check=True, timeout=15)
        validation, result = map(json.loads, process.stdout.splitlines())
        assert validation["event"] == "intake.validation_completed"
        assert result["provider_calls"] == 0 and result["event"] == "result"
        assert b"Widgets" not in process.stdout and not process.stderr
        return result

    first, second = run(), run()
    assert first["intake_outcome"] == "ACCEPTED" and second["intake_outcome"] == "LINKED"
    assert (
        second["invoice_id"] == first["invoice_id"]
        and first["item_id"] == second["prior_item_id"]
    )


def race(path, operation):
    apps = [service(path), service(path)]
    gate = Barrier(2, timeout=8)

    def run(i):
        gate.wait()
        return operation(apps[i], str(i))

    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(run, [0, 1]))


def test_t14_race(tmp_path, monkeypatch):
    import acme.application.intake as intake

    calls = []
    original = intake.parse

    def count(data, fmt):
        calls.append(fmt)
        return original(data, fmt)

    monkeypatch.setattr(intake, "parse", count)
    root = tmp_path / "demo"
    results = race(root, lambda app, key: send(app, key=key))
    first, linked = sorted(results, key=lambda r: r.intake_outcome)
    assert first.invoice_id == linked.invoice_id and linked.prior_item_id == first.item_id
    app = service(root)
    assert send(app, key="0") == results[0]
    assert send(app, JSON, key="0").code == "CONFLICT"
    assert counts(app) == (2, 2, 1, 0, 1, 0, 0)
    assert len(list((root / "originals").iterdir())) == 1
    isolated = service(tmp_path / "eval", Profile.EVALUATION)
    fresh = send(isolated)
    assert isolated.workspace_id != app.workspace_id and fresh.invoice_id != first.invoice_id
    assert fresh.intake_outcome == "ACCEPTED" and calls == ["txt", "txt"]
    assert counts(isolated) == (1, 1, 1, 0, 1, 0, 0)


def confirmation(r):
    return Classify(
        item_id=r.item_id,
        evidence=r.evidence,
        reason="source_verified",
        action="confirm_invoice",
    )


def test_t02_triage(tmp_path):
    app = service(tmp_path)
    assert send(app, actor="auditor").code == "DENIED"
    r = send(app, UNCLEAR)
    copy = send(app, UNCLEAR, "renamed.txt", "copy")
    assert copy.task_id == r.task_id and copy.prior_item_id == r.item_id
    assert copy.intake_outcome == "LINKED" and copy.canonical_outcome == "RECEIVED"
    assert not copy.invoice_id and not r.invoice_id
    cmd = confirmation(r)
    editor = app.fixture("editor")
    assert app.execute(app.fixture("approver"), cmd, 1, "bad").code == "DENIED"
    assert app.execute(editor, cmd, 0, "bad").code == "STALE"
    for bad in ((), ("bogus",), r.evidence[:1]):
        assert (
            app.execute(editor, cmd.model_copy(update={"evidence": bad}), 1, "bad").code
            == "INVALID"
        )
    assert counts(app) == (2, 2, 1, 1, 0, 0, 0)
    results = race(tmp_path, lambda s, key: s.execute(s.fixture("editor"), cmd, 1, key))
    accepted, stale = sorted(results, key=lambda x: not isinstance(x, ItemResult))
    assert accepted.invoice_id and stale.code == "STALE"
    app = service(tmp_path)
    reader = app.fixture("auditor")
    assert app.query(reader, r.item_id, {"kind": "item", "cutoff": r.event_id}) == r
    assert app.query(reader, r.item_id, {"kind": "item"}) == accepted
    assert app.query(reader, copy.item_id, {"kind": "item"}) == copy
    assert counts(app) == (2, 3, 1, 1, 1, 0, 0)
    with app.stores.connect() as db:
        assert (
            db.execute(
                "select closed_by from intake_task where closed_at is not null"
            ).fetchone()[0]
            == "editor"
        )
        assert db.execute("select actor_id from editor_exclusion").fetchone()[0] == "editor"
        rows = list(
            db.execute(
                "select action,facts from audit_event join snapshot on ref=after_ref order by event_id"
            )
        )
        assert [row[0] for row in rows] == ["intake.validation_completed"] * 2 + [
            "confirm_invoice",
            "intake.draft_created",
        ]
        assert all("Alpha" not in row[1] for row in rows)
    assert send(app, UNCLEAR, key="later").invoice_id == accepted.invoice_id


@pytest.mark.parametrize(
    "data,code",
    [(pdf(blank=True), "NO_TEXT"), (pdf(password="test-only"), "ENCRYPTED")],
    ids=["scan", "encrypted"],
)
def test_t02_unreadable(tmp_path, data, code):
    app = service(tmp_path)
    r = send(app, data, "scan.pdf")
    assert r.reason_codes == (code,) and r.classification == "NEEDS_MANUAL_REVIEW"
    assert send(app, data, "invoice.pdf", "again").task_id == r.task_id
    actor = app.fixture("editor")
    assert app.execute(actor, confirmation(r), 1, "confirm").code == "INVALID"
    assert counts(app) == (2, 2, 1, 1, 0, 0, 0)
    replacement = send(app, key="replacement")
    linked = app.execute(
        actor,
        confirmation(r).model_copy(
            update={
                "replacement_item_id": replacement.item_id,
                "evidence": replacement.evidence,
            }
        ),
        1,
        "repair",
    )
    assert linked.invoice_id == replacement.invoice_id
    assert counts(app) == (3, 4, 2, 1, 1, 0, 0)


def test_t02_dismiss(tmp_path):
    app = service(tmp_path)
    r = send(app, UNCLEAR)
    cmd = confirmation(r).model_copy(update={"action": "dismiss_non_invoice"})
    result = app.execute(app.fixture("manager"), cmd, 1, "review")
    assert (result.intake_outcome, result.classification) == ("FAILED", "NOT_AN_INVOICE")
    assert counts(app) == (1, 2, 1, 1, 0, 0, 0)


def test_t02_caps(tmp_path):
    app = service(tmp_path)
    data = TXT.ljust(FILE_LIMIT)
    assert send(app, data).intake_outcome == "ACCEPTED"
    assert send(app, data + b" ", "large.txt", "big").reason_codes == ("FILE_LIMIT",)
    assert send(app, pdf(30), "a.pdf", "pages").intake_outcome == "ACCEPTED"
    assert send(app, pdf(31), "a.pdf", "extra").reason_codes == ("PAGE_LIMIT",)

    def batch(n, size):
        return stage(tmp_path, [Upload("x.txt", io.BytesIO(data[:size])) for _ in range(n)])

    with batch(50, 1 << 20) as files:
        assert files[-1].ordinal == 50
    for n, size in [(51, 1), (50, (1 << 20) + 1)]:
        with pytest.raises(BatchLimit), batch(n, size):
            pytest.fail("oversized batch admitted")
    assert counts(app) == (4, 4, 2, 0, 2, 0, 0)


def test_t14_interrupted_promotion(tmp_path):
    child = """
import os,sys,io
from pathlib import Path
import acme.application.intake as intake
from acme.application.service import compose, Settings
app=compose(Settings(workspace=Path(sys.argv[1])))
promote=intake.promote
def crash(root,data):
    promote(root,data)
    os._exit(77)
intake.promote=crash
app.execute(app.fixture("editor"),intake.Upload("a.txt",io.BytesIO(sys.stdin.buffer.read())),0,"original")
"""
    result = subprocess.run(
        [sys.executable, "-B", "-c", child, str(tmp_path)], input=TXT, timeout=20, env={}
    )
    assert result.returncode == 77 and len(list((tmp_path / "originals").iterdir())) == 1
    app = service(tmp_path)
    assert not list((tmp_path / "originals").iterdir())
    assert counts(app) == (0, 0, 0, 0, 0, 0, 0)
    assert send(app, key="original").intake_outcome == "ACCEPTED"
    assert counts(app) == (1, 1, 1, 0, 1, 0, 0)


def test_t02_source_required(tmp_path):
    app = service(tmp_path)
    r = send(app, UNCLEAR)
    assert set(r.signals) == {"reference", "seller", "charge"}
    (original,) = (tmp_path / "originals").iterdir()
    original.write_bytes(b"damaged")
    assert (
        app.execute(app.fixture("editor"), confirmation(r), 1, "decision").code
        == "SOURCE_MISSING"
    )
    assert counts(app) == (1, 1, 1, 1, 0, 0, 0)

    assert (
        app.query(app.fixture("editor"), r.item_id, {"kind": "source"}).code == "SOURCE_MISSING"
    )
    assert send(app, UNCLEAR, key="another").code == "SOURCE_MISSING"
    assert counts(app) == (1, 1, 1, 1, 0, 0, 0)
