import multiprocessing
import sqlite3
from datetime import UTC, date, datetime
from typing import Literal

import pytest
from pydantic import PositiveInt

from acme.adapters.storage import MIGRATIONS, Stores, append_record, opaque
from acme.application.bootstrap import FrozenClock, Settings
from acme.application.service import Command, Handler, Result, allowed, compose
from acme.domain.records import Checkpoint, Evidence, Finding, Observation, Text, usd_minor

NOW = "2026-01-02T00:00:00+00:00"


class Observe(Command):
    kind: Literal["observe"]
    reason: Literal["SOURCE_CHECK"]
    cents: PositiveInt
    checkpoint: int
    generation: PositiveInt


def observe(db, cmd, actor):
    key = opaque()
    subject = dict(invoice_id=cmd.invoice_id, version=cmd.version)
    append_record(
        db,
        Evidence(
            **subject,
            evidence_id=key,
            locator=Text(kind="TXT", line=1, start=0, end=3),
            snapshot="sample",
            origin="Synthetic",
            method="Measured",
            normalized=str(cmd.cents),
            run_id="run",
            pass_number=cmd.checkpoint + 1,
        ),
    )
    append_record(
        db,
        Observation(
            **subject,
            observation_id=opaque(),
            field_path="total",
            pass_number=cmd.checkpoint + 1,
            proposed_id=key,
            accepted_id=key,
        ),
    )
    db.execute(
        "update invoice_version set amount_minor=? where invoice_id=? and version=?",
        (cmd.cents, cmd.invoice_id, cmd.version),
    )
    return Checkpoint(
        **subject,
        owner="cli",
        run_id="run",
        generation=cmd.generation,
        expected=cmd.checkpoint,
        stage="observe",
        pass_number=cmd.checkpoint + 1,
    )


def service(path, day=2):
    clock = FrozenClock(datetime(2026, 1, day, tzinfo=UTC), date(2026, 1, day))
    return compose(
        Settings(workspace=path), clock, handlers={"observe": Handler(Observe, "edit", observe)}
    )


def seed(path):
    app = service(path)
    with app.stores.write() as db:
        db.execute("insert into document values('doc',?,'object','text/plain',3)", ("a" * 64,))
        db.execute(
            "insert into upload_item(item_id,batch_id,ordinal,name,document_id,outcome,reason,invoice_id) values('item','batch',1,'bad',null,'FAILED','FORMAT',null)"
        )
        db.execute(
            "insert into obligation_control(canonical_id,policy) values('canonical','demo-policy-v1')"
        )
        db.execute("insert into invoice values('inv','canonical',1,7,'INGESTED',?)", (NOW,))
        db.execute("""insert into invoice_version(invoice_id,version,document_id,created_by,reason,invoice_number)
            values('inv',1,'doc','manager','fixture','0001')""")
        db.execute("insert into line_item values('inv',1,1,'part',1,null)")
        db.execute(
            "insert into run(run_id,invoice_id,version,owner,generation,checkpoint) values('run','inv',1,'cli',1,0)"
        )
    return app


def payload(**kwargs):
    return dict(
        dict(
            kind="observe",
            invoice_id="inv",
            version=1,
            reason="SOURCE_CHECK",
            cents=125,
            checkpoint=0,
            generation=1,
        ),
        **kwargs,
    )


def counts(app):
    with app.stores.connect("bank") as db:
        assert {
            r[0] for r in db.execute("select name from sqlite_master where type='table'")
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
        assert not db.execute("select 1 from transfer").fetchone()
        assert not db.execute("select 1 from journal").fetchone()
    with app.stores.connect() as db:
        assert not db.execute("pragma foreign_key_check").fetchall()
        return [
            db.execute(f"select count(*) from {name}").fetchone()[0]
            for name in "audit_event command_result stage_result evidence field_observation editor_exclusion snapshot payment payment_attempt".split()
        ] + list(
            db.execute(
                "select row_version,amount_minor,checkpoint from invoice join invoice_version using(invoice_id) join run using(invoice_id)"
            ).fetchone()
        )


EMPTY = [0] * 9 + [7, None, 0]
ONCE = [1, 1, 1, 1, 1, 1, 2, 0, 0, 8, 125, 1]


def revoke(db, cap):
    db.execute(
        """insert into revocation select grant_id,revision,?,'removed' from grant_record
       where actor_id='editor' and capability=?""",
        (NOW, cap),
    )


def test_t06_lost_response(tmp_path):
    app = seed(tmp_path)
    first = app.execute(app.fixture("editor"), payload(), 7, "K")
    assert isinstance(first, Result) and first.snapshot["payment"] == "NOT_CREATED"
    assert first.snapshot["row_version"] == 8 and first.snapshot["invoice_number"] == "0001"
    reopened = service(tmp_path)
    assert reopened.workspace_id == app.workspace_id
    actor = reopened.fixture("editor")
    assert reopened.execute(actor, dict(reversed(payload().items())), 7, "K") == first
    assert reopened.execute(actor, payload(cents=126), 7, "K").code == "CONFLICT"
    assert reopened.execute(actor, payload(), 8, "K").code == "CONFLICT"
    assert reopened.execute(actor, payload(), 7, "fresh").code == "STALE"
    assert reopened.execute(actor, payload(version=2), 8, "other").code == "STALE"
    with app.stores.write() as db:
        revoke(db, "evidence")
    redacted = reopened.execute(actor, payload(), 7, "K")
    assert redacted.ref == first.ref and "document_id" not in redacted.snapshot
    with app.stores.write() as db:
        revoke(db, "edit")
    app = service(tmp_path)
    denied = app.execute(app.fixture("editor"), payload(), 7, "K")
    assert denied.code == "DENIED" and first.ref not in repr(denied)
    assert counts(app) == ONCE


def test_t06_spoof_scope(tmp_path):
    app = seed(tmp_path)
    for actor in ("editor", app.fixture("it"), app.fixture("cfo"), app.fixture("vp")):
        denied = app.execute(actor, payload(), 7, "X")
        assert denied.code == "DENIED" and denied.next_action and denied.correlation_id
    bad = app.execute(app.fixture("cfo"), payload(actor="private-value"), 7, "X")
    assert bad.code == "INVALID" and "private-value" not in repr(bad)
    assert app.query(app.fixture("it"), "inv", {"version": 1}).code == "DENIED"
    with app.stores.write() as db:
        assert db.execute("select count(*) from denial").fetchone()[0] == 5
        revoke(db, "edit")
        db.execute(
            "insert into grant_record values('scope',1,'editor','edit','other',?,null)", (NOW,)
        )
        db.execute(
            "insert into grant_record values('expired',1,'editor','edit','inv','2025',?)",
            (NOW,),
        )
        db.execute(
            "insert into grant_record values('future',1,'editor','edit','inv','2027',null)"
        )
    assert app.execute(app.fixture("editor"), payload(), 7, "Y").code == "DENIED"
    assert counts(app) == EMPTY


def test_t06_history(tmp_path):
    app = seed(tmp_path)
    first = app.execute(app.fixture("editor"), payload(), 7, "A")
    app = service(tmp_path, 1)
    second = app.execute(app.fixture("editor"), payload(cents=199, checkpoint=1), 8, "B")
    app = service(tmp_path)
    auditor = app.fixture("auditor")
    assert app.query(auditor, "inv", dict(version=1, cutoff=first.event_id)) == first
    assert app.query(auditor, "inv", dict(version=1)) == second
    assert second.snapshot["amount_minor"] == 199 and first.snapshot["amount_minor"] == 125
    assert len(second.snapshot["observations"]) == 2
    with app.stores.write() as db:
        a, b = db.execute("select * from audit_event order by event_id")
        assert a["recorded_at"] > b["recorded_at"] and a["actor_id"] == "editor"
        assert b["before_ref"] and b["after_ref"] == second.ref
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("delete from audit_event")
        db.execute(
            "insert into revocation select grant_id,revision,?,'removed' from grant_record where actor_id='auditor'",
            (NOW,),
        )
    assert app.query(auditor, "inv", dict(version=1, cutoff=first.event_id)).code == "DENIED"


def test_t06_seal_and_exclusion(tmp_path):
    app = seed(tmp_path)
    assert isinstance(app.execute(app.fixture("editor"), payload(), 7, "A"), Result)
    with app.stores.write() as db:
        db.execute("update invoice_version set state='SEALED'")
        for sql in (
            "update invoice_version set amount_minor=1",
            "delete from line_item",
            "update line_item set quantity=2",
            "insert into line_item values('inv',1,2,'part',2,null)",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql)
    assert app.execute(app.fixture("editor"), payload(checkpoint=1), 8, "B").code == "REJECTED"
    assert counts(app) == ONCE
    with app.stores.write() as db:
        db.execute("""insert into invoice_version(invoice_id,version,document_id,created_by,reason,prior_version)
        values('inv',2,'doc','manager','correction',1)""")
        db.execute("update invoice set current_version=2,row_version=9")
        ref = db.execute("select evidence_id from evidence").fetchone()[0]
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "insert into field_observation values('cross','inv',2,'total',1,?,null)", (ref,)
            )
        append_record(
            db,
            Finding(
                invoice_id="inv",
                version=1,
                finding_id="flag",
                code="INJECTION",
                severity="HIGH",
                blocking=True,
                evidence_id=ref,
            ),
        )
        for offset in (0, 1):
            db.execute(
                "insert into security_occurrence values(?,'inv',1,'flag',?,'digest',?,3,'instruction')",
                (opaque(), ref, offset),
            )
        assert db.execute("select count(*) from security_occurrence").fetchone()[0] == 2
    with service(tmp_path).stores.connect() as db:
        assert not allowed(db, "editor", "approve_ap", "inv", NOW)
        assert allowed(db, "approver", "approve_ap", "inv", NOW)
        assert (
            db.execute("select amount_minor from invoice_version where version=1").fetchone()[0]
            == 125
        )


def test_t24_rollback(tmp_path):
    app = seed(tmp_path)
    principal = app.fixture("editor")
    for cmd in (payload(checkpoint=1), payload(generation=2)):
        assert app.execute(principal, cmd, 7, "K").code == "STALE"
        assert counts(app) == EMPTY
    with app.stores.write() as db:
        db.execute("""create trigger audit_failure before insert on audit_event
        when (select checkpoint from run)=1 begin select raise(abort,'private-value'); end;""")
    result = app.execute(principal, payload(), 7, "K")
    assert result.code == "REJECTED" and "private-value" not in repr(result)
    assert counts(service(tmp_path)) == EMPTY


def test_t16_constraints(tmp_path):
    app = seed(tmp_path)
    assert (
        app.execute(app.fixture("editor"), payload(), 7, "K").snapshot["payment"]
        == "NOT_CREATED"
    )
    with app.stores.write() as db:
        assert db.execute("pragma foreign_keys").fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("insert into line_item values('orphan',1,1,'item',1,null)")
        sql = "insert into payment values('p','inv',1,?,?,'USD','payee','opaque',1,?,null)"
        for args in [
            ("false", 1, "PLANNED"),
            ("canonical", 1, None),
            ("canonical", 1, "NOT_CREATED"),
            ("canonical", 0, "PLANNED"),
            ("canonical", 1.1, "PLANNED"),
        ]:
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(sql, args)
        db.execute(sql, ("canonical", 125, "PLANNED"))
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("update payment set account_ref='changed'")
        for pair in [(None, 1), ("absent", 1), ("p", 0), ("p", None)]:
            with pytest.raises(sqlite3.IntegrityError):
                db.execute("insert into payment_attempt values('id',?,?,'lookup','now')", pair)
    assert counts(app)[7:9] == [1, 0]


def test_t16_money():
    assert usd_minor("1.23000") == 123
    for value in ("0.001", "1.23000000000000000000000000000001", 1.25, "NaN"):
        with pytest.raises(ValueError):
            usd_minor(value)


def contender(path, barrier, key, output):
    app = service(path)
    principal = app.fixture("editor")
    barrier.wait(timeout=10)
    result = app.execute(principal, payload(), 7, key)
    output.put("OK" if isinstance(result, Result) else result.code)


def holder(path, ready, release):
    with Stores(path).lock():
        ready.set()
        release.wait(20)


def cleanup(children):
    for child in children:
        if child.is_alive():
            child.kill()
        if child.pid:
            child.join(5)
            assert not child.is_alive()


def test_t06_process_race(tmp_path):
    app = seed(tmp_path)
    ctx = multiprocessing.get_context("spawn")
    barrier = ctx.Barrier(2)
    output = ctx.Queue()
    children = [
        ctx.Process(target=contender, args=(tmp_path, barrier, key, output))
        for key in ("A", "B")
    ]
    try:
        for child in children:
            child.start()
        for child in children:
            child.join(15)
            assert child.exitcode == 0
        assert sorted(output.get(timeout=2) for _ in children) == ["OK", "STALE"]
    finally:
        cleanup(children)
        output.close()
    assert counts(app) == ONCE


def test_t06_crash_lock(tmp_path):
    app = seed(tmp_path)
    ctx = multiprocessing.get_context("spawn")
    ready = ctx.Event()
    release = ctx.Event()
    child = ctx.Process(target=holder, args=(tmp_path, ready, release))
    try:
        child.start()
        assert ready.wait(10)
        with pytest.raises(TimeoutError), app.stores.lock(timeout=0):
            pytest.fail("lock bypassed")
    finally:
        cleanup([child])
    with app.stores.lock(timeout=0):
        assert child.exitcode < 0


def test_t06_migrations(tmp_path, monkeypatch):
    original = MIGRATIONS["app"]
    monkeypatch.setitem(MIGRATIONS, "app", original[:1])
    old = service(tmp_path)
    monkeypatch.setitem(MIGRATIONS, "app", original)
    app = seed(tmp_path)
    assert app.workspace_id == old.workspace_id
    monkeypatch.setitem(
        MIGRATIONS, "app", (*original, "create table probe(id integer); invalid;")
    )
    with pytest.raises(sqlite3.Error):
        service(tmp_path)
    with app.stores.write() as db:
        assert not db.execute("select 1 from sqlite_master where name='probe'").fetchone()
        assert db.execute("pragma user_version").fetchone()[0] == len(original)
        db.execute("pragma user_version=999")
    with pytest.raises(ValueError, match="schema"):
        service(tmp_path)


def test_t06_missing_store(tmp_path):
    app = seed(tmp_path)
    app.app.bank_db.unlink()
    with pytest.raises(ValueError, match="incomplete"):
        service(tmp_path)
    assert not app.app.bank_db.exists()


def test_t06_closed_surface(tmp_path):
    seeded = seed(tmp_path)
    app = compose(seeded.app.settings, seeded.app.clock)
    for action in ("observe", "approve", "pay", "intake"):
        assert (
            app.execute(app.fixture("editor"), payload(kind=action), 7, "K").code == "INVALID"
        )
    assert counts(app) == EMPTY
    assert seeded.execute(app.fixture("editor"), payload(), 7, "K").code == "DENIED"


def test_t06_successor(tmp_path):
    app = seed(tmp_path)
    actor = app.fixture("editor")
    first = app.execute(actor, payload(), 7, "A")
    with app.stores.write() as db:
        db.execute("update invoice_version set state='SEALED'")

    class Replace(Command):
        kind: Literal["replace"]
        reason: Literal["SOURCE_CHECK"]
        cents: PositiveInt

    def replace(db, cmd, actor):
        db.execute(
            """insert into invoice_version(invoice_id,version,document_id,amount_minor,created_by,reason,prior_version)
            values(?,2,'doc',?,?,?,1)""",
            (cmd.invoice_id, cmd.cents, actor, cmd.reason),
        )
        db.execute("update invoice set current_version=2 where invoice_id=?", (cmd.invoice_id,))

    app = compose(
        app.app.settings, app.app.clock, handlers={"replace": Handler(Replace, "edit", replace)}
    )
    actor = app.fixture("manager")
    replacement = Replace(
        kind="replace", reason="SOURCE_CHECK", invoice_id="inv", version=1, cents=200
    )
    second = app.execute(actor, replacement, 8, "B")
    assert second.snapshot["version"] == 2 and second.snapshot["row_version"] == 9
    assert app.query(actor, "inv", {"version": 2}) == second
    assert app.execute(actor, replacement, 9, "C").code == "STALE"
    app = service(tmp_path)
    assert app.query(app.fixture("auditor"), "inv", {"version": 1}) == first
    assert app.execute(app.fixture("editor"), payload(), 7, "A") == first
    with app.stores.connect() as db:
        assert db.execute("select count(*) from editor_exclusion").fetchone()[0] == 2


def test_t06_preinvoice(tmp_path):
    app = service(tmp_path)
    with app.stores.write() as db:
        db.execute(
            "insert into document(document_id,digest,storage_key,media_type,size_bytes) values('source',?,'key','text/plain',1)",
            ("a" * 64,),
        )
        db.execute("""insert into upload_item(item_id,batch_id,ordinal,name,document_id,outcome,reason)
          values('one','b',1,'unknown','source','FAILED','UNKNOWN'),('two','b',2,'empty',null,'FAILED','EMPTY')""")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "insert into document(document_id,digest,storage_key,media_type,size_bytes) values('copy',?,'key2','text/plain',1)",
                ("a" * 64,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "insert into upload_item(item_id,batch_id,ordinal,name,outcome) values('three','b',1,'unknown','RECEIVED')"
            )
    with service(tmp_path).stores.connect() as db:
        assert tuple(
            db.execute(
                "select count(*),count(document_id),count(invoice_id) from upload_item"
            ).fetchone()
        ) == (2, 1, 0)
        assert db.execute("select count(*) from invoice").fetchone()[0] == 0


def test_t06_identity_pairs(tmp_path):
    app = seed(tmp_path)
    with pytest.raises(sqlite3.IntegrityError), app.stores.write() as db:
        db.execute("update invoice set current_version=2")
    with app.stores.write() as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("insert into line_item values('inv',1,1,'other',1,null)")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("update grant_record set capability='approve_vp'")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("delete from policy_revision")
    assert counts(app) == EMPTY


def test_t06_provenance(tmp_path):
    app = seed(tmp_path)
    assert isinstance(app.execute(app.fixture("editor"), payload(), 7, "K"), Result)
    with service(tmp_path).stores.connect() as db:
        row = db.execute("""select origin,method,source_status,locator,snapshot,normalized from field_observation o
            join evidence e on e.evidence_id=o.accepted_id where e.evidence_id=o.proposed_id""").fetchone()
        assert tuple(row) == (
            "Synthetic",
            "Measured",
            "UNTRUSTED",
            '{"kind":"TXT","line":1,"start":0,"end":3}',
            "sample",
            "125",
        )
    with pytest.raises(ValueError):
        Evidence.model_validate(
            dict(
                invoice_id="inv",
                version=1,
                evidence_id="bad",
                locator={"kind": "path", "file": "untrusted"},
                origin="Synthetic",
                snapshot="sample",
                normalized=None,
            )
        )
