import json
import multiprocessing
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier, Event

import pytest
from test_s03_intake import CLOCK, Settings, race, service
from test_s04_validation import snapshot, submit
from test_s05_agents import agent_evidence, forged, scalar
from test_s08_approval import act, ready, start

from acme.adapters.bank import Payload
from acme.adapters.storage import opaque
from acme.application.approval import EditAmount
from acme.application.bootstrap import FrozenClock
from acme.application.payment import Transfer
from acme.application.service import compose

DUE = "2026-01-01"


def open_at(root, seconds=0, **kw):
    now = CLOCK.now() + timedelta(seconds=seconds)
    return compose(Settings(workspace=root), FrozenClock(now, now.date()), **kw)


def pay(a, s, kind="resume", key=None, actor="manager"):
    return a.execute(
        a.fixture(actor),
        Transfer(kind=kind, invoice_id=s["invoice_id"], version=s["version"]),
        s["row_version"],
        key or opaque(),
    )


def journal(a):
    with a.stores.connect("bank") as db:
        return [dict(r) for r in db.execute("select * from journal order by sequence")]


def settled(a, s):
    [row] = [r for r in journal(a) if r["outcome"] == "PAID"]
    assert s["payment"] == "PAID" and row["payment_id"] == s["payment_id"]
    assert row["provider_ref"] == s["bank_reference"] == s["last_observation"]["provider_ref"]
    assert row["recorded_at"] == s["last_observation"]["settled_at"]
    with a.stores.connect() as db:
        p = db.execute(
            "select * from payment where payment_id=?", (row["payment_id"],)
        ).fetchone()
        assert json.loads(row["payload"]) == {k: p[k] for k in Payload.model_fields}
        assert not db.execute("pragma foreign_key_check").fetchall()


def test_t24_resume(tmp_path):
    a, i, s = ready(tmp_path, "500.00", due_date="2026-01-02")
    calls = scalar(a, "select count(*) from agent_turn")
    assert pay(a, s, actor="it").code == "DENIED"
    assert pay(a, s, actor="cfo").code == "DENIED"
    assert not scalar(a, "select count(*) from payment")
    first = pay(a, s, key="future")
    assert first == pay(a, s, key="future")
    assert pay(a, s, "dispatch", "future").code == "CONFLICT"
    planned = first.snapshot
    assert planned["payment"] == "PLANNED" and not journal(a)
    for day in (1, 2):
        a = open_at(tmp_path, 86400 * day)
        s = pay(a, planned).snapshot
        assert s["payment_id"] == planned["payment_id"] and s["approval"] == planned["approval"]
        assert scalar(a, "select count(*) from agent_turn") == calls
        assert s["attempts"] == 1
        settled(a, s)
        planned = s
    assert scalar(a, "select count(*) from audit_event where action='payment.dispatch'") == 1


@pytest.mark.parametrize(
    "case",
    ["detected", "miss", "missing", "rejected"],
    ids=["detected", "miss", "missing", "rejected"],
)
def test_t05_t08_closed(tmp_path, monkeypatch, case):
    a = service(tmp_path)
    if case == "miss":
        monkeypatch.setattr(agent_evidence, "detect", lambda text: ())
    if case == "rejected":
        a, i, s = ready(tmp_path, due_date=DUE)
        s = act(a, act(a, s), "VP", "reject")
        assert s["approval"]["reason"] == "Reviewed source"
    else:
        i = submit(a, due_date=None) if case == "missing" else forged(a)
        start(a, i)
        s = snapshot(a, i)
        if case == "miss":
            s = act(a, s)
    assert pay(a, s, "dispatch").code == "STALE"
    assert not journal(a) and not scalar(a, "select count(*) from payment_attempt")


def test_f43_concurrent(tmp_path):
    a = service(tmp_path)
    fields = dict(
        invoice_id="invoice",
        version=1,
        amount_minor=50000,
        currency="USD",
        payee_id="payee",
        account_ref="account",
    )
    results = race(tmp_path, lambda app, k: app.bank.submit("same", fields))
    assert results[0] == results[1] == a.bank.lookup("same")
    for k, v in dict(
        amount_minor=1, version=2, currency="EUR", account_ref="other", payee_id="other"
    ).items():
        with pytest.raises(ValueError):
            a.bank.submit("same", fields | {k: v})
    assert len(journal(a)) == 1


def test_f40_race(tmp_path):
    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    plans = race(tmp_path, lambda app, k: pay(app, s, "plan", k).snapshot)
    assert plans[0] == plans[1]
    results = race(tmp_path, lambda app, k: pay(app, plans[0], "dispatch", "send" + k).snapshot)
    assert results[0] == results[1] and results[0]["attempts"] == 1
    settled(a, results[0])


class Block:
    def __init__(self, ledger, after, signal):
        self.ledger, self.after, self.signal = ledger, after, signal

    def submit(self, *args):
        if self.after:
            self.ledger.submit(*args)
        self.signal.send(True)
        if not Event().wait(15):
            raise TimeoutError
        raise AssertionError


def child(root, s, after, signal):
    a = open_at(root, bank_wrapper=lambda b: Block(b, after, signal))
    pay(a, s)


def crash(root, after):
    a, i, s = ready(root, "500.00", due_date=DUE)
    ctx = multiprocessing.get_context("spawn")
    parent, pipe = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=child, args=(root, s, after, pipe))
    try:
        proc.start()
        assert parent.poll(12) and parent.recv()
        pending = snapshot(a, i)
        assert pending["payment"] == "DISPATCHING" and pending["attempts"] == 1
        assert len(journal(a)) == int(after)
        with pytest.raises(TimeoutError), a.stores.lock(timeout=0):
            pytest.fail("live lock broken")
    finally:
        if proc.pid:
            proc.kill()
            proc.join(5)
            assert not proc.is_alive()
        parent.close()
        pipe.close()
    return i, pending


class Outage:
    def lookup(self, key):
        raise TimeoutError

    def submit(self, *args):
        pytest.fail("unexpected send")


@pytest.mark.parametrize("after", [False, True], ids=["before-bank", "after-bank"])
def test_t07_crash(tmp_path, after):
    i, pending = crash(tmp_path, after)
    a = open_at(tmp_path, bank_wrapper=lambda b: Outage())
    frozen = snapshot(a, i)
    assert frozen["payment"] == "UNKNOWN" and frozen["last_observation"]["source"] == "lookup"
    assert pay(a, frozen, "lookup").snapshot["payment"] == "UNKNOWN"

    class LookupOnly(Outage):
        def __init__(self, bank):
            self.lookup = bank.lookup

    a = open_at(tmp_path, bank_wrapper=LookupOnly)
    assert (
        scalar(a, "select count(*) from payment")
        == scalar(a, "select count(*) from approval_round")
        == 1
    )
    s = snapshot(a, i)
    assert s["approval"] == pending["approval"] and s["payment_id"] == pending["payment_id"]
    assert s["attempts"] == 1 and len(journal(a)) == int(after)
    if after:
        settled(a, s)
    else:
        assert pay(a, s).snapshot["payment"] == "UNKNOWN" and not journal(a)


@pytest.mark.parametrize("late", [False, True], ids=["before", "after"])
def test_t07_persistence(tmp_path, late):
    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    action = "payment.submit" if late else "payment.dispatch"
    with a.stores.write() as db:
        db.execute(
            f"create trigger fault before insert on audit_event when new.action='{action}' begin select raise(abort,'failed'); end"
        )
    assert pay(a, s, key="interrupted").code == "REJECTED"
    assert len(journal(a)) == scalar(a, "select count(*) from payment_attempt") == int(late)
    if late:
        assert snapshot(a, i)["payment"] == "DISPATCHING"
        assert pay(a, s, "plan", "interrupted").code == "CONFLICT"
        a = service(tmp_path)
        settled(a, snapshot(a, i))
        assert snapshot(a, i)["last_observation"]["source"] == "lookup"
    else:
        assert snapshot(a, i) == s


@pytest.mark.parametrize("late", [False, True], ids=["before", "after"])
def test_f42_owner(tmp_path, late):
    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    a = open_at(tmp_path, owner=lambda db, subject, now: late and not journal(a))
    assert pay(a, s).code == "STALE"
    assert len(journal(a)) == int(late)
    if late:
        assert snapshot(a, i)["payment"] == "DISPATCHING"
        b = service(tmp_path)
        settled(b, snapshot(b, i))
        assert pay(a, s).code == "STALE"
        assert scalar(b, "select count(*) from payment_observation") == 1


def decline(b):
    return replace(b, decide=lambda: "DECLINED")


@pytest.mark.parametrize("timeout", [False, True], ids=["definitive", "timeout"])
def test_f45_limits(tmp_path, timeout):
    a, i, s = ready(tmp_path, "500.00", due_date=DUE)

    def transient(b):
        return replace(b, decide=lambda: "RETRYABLE")

    for n, seconds in enumerate([0, 60, 180], 1):
        a = open_at(
            tmp_path,
            seconds,
            bank_wrapper=transient if n < 3 or not timeout else lambda b: OutageOnSend(),
        )
        s = pay(a, s).snapshot
        assert s["attempts"] == n
        if n < 3:
            assert s["payment"] == "RETRYABLE" and s["last_observation"]["retry_at"]
            a = open_at(tmp_path, seconds + 60 * n - 1)
            s = pay(a, s).snapshot
            assert len(journal(a)) == n
    expected = "UNKNOWN" if timeout else "FAILED"
    assert s["payment"] == expected
    a = open_at(tmp_path, 1000)
    assert pay(a, snapshot(a, i)).snapshot["payment"] == expected
    assert scalar(a, "select count(*) from payment_attempt") == 3
    assert len(journal(a)) == 3 - int(timeout) and all(
        r["payment_id"] == s["payment_id"] for r in journal(a)
    )


class OutageOnSend:
    def submit(self, *args):
        raise TimeoutError


@pytest.mark.parametrize("case", ["none", "two", "changed"], ids=["none", "two", "same-suffix"])
def test_t16_binding(tmp_path, case):
    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    s = pay(a, s, "plan").snapshot
    with a.stores.write() as db:
        if case != "two":
            db.execute(
                "update payee_binding set valid_until=? where supplier_id='S05'", (a._now(),)
            )
        if case != "none":
            db.execute(
                "insert into payee_binding select supplier_id,2,payee_id,'other',suffix,?,null,provenance from payee_binding where supplier_id='S05'",
                (a._now(),),
            )
    assert pay(a, s).snapshot["approval"]["state"] == "INVALIDATED"
    assert not journal(a)


def test_t16_constraints(tmp_path):
    a, i, s = ready(tmp_path, "500.00")
    with a.stores.write() as db:
        canonical = db.execute("select canonical_id from invoice").fetchone()[0]
        for identity, state in [(canonical, None), ("false", "PLANNED")]:
            with pytest.raises(sqlite3.IntegrityError):
                db.execute(
                    "insert into payment values('bad',?,1,?,1,'USD','p','a',1,?,null)",
                    (i.invoice_id, identity, state),
                )
        assert not db.execute("select 1 from payment").fetchone()


def test_t25_grants(tmp_path):
    a, i, s = ready(tmp_path, due_date=DUE)
    p = pay(a, act(a, act(a, s), "VP"), "plan").snapshot
    d = p["approval"]["decisions"][0]
    with a.stores.write() as db:
        db.execute(
            "insert into revocation values(?,?,?,'removed')",
            (d["grant_id"], d["revision"], a._now()),
        )
        db.execute(
            "insert into grant_record values('new',1,'approver','approve_ap','*',?,null)",
            (a._now(),),
        )
    fresh = pay(a, p).snapshot
    assert fresh["approval"]["state"] == "WAIT_AP" and not journal(a)
    wait = act(a, fresh, key="again")
    assert pay(a, wait).code == "STALE" and not journal(a)
    paid = pay(a, act(a, wait, "VP", key="vp2")).snapshot
    assert (
        paid["payment_id"] == p["payment_id"]
        and scalar(a, "select count(*) from decision") == 4
    )
    settled(a, paid)


def edit(a, s, **kw):
    cmd = EditAmount(
        invoice_id=s["invoice_id"],
        version=1,
        amount_minor=600000,
        reason="Correct amount to 6000 USD",
        **kw,
    )
    return a.execute(a.fixture("editor"), cmd, s["row_version"], opaque())


def authorized(root):
    a, i, s = ready(root, "5000.00", due_date=DUE)
    return a, i, pay(a, act(a, s), "plan").snapshot


@pytest.mark.parametrize(
    "state", ["PAID", "UNKNOWN", "DISPATCHING"], ids=["paid", "unknown", "dispatching"]
)
def test_t09_freeze(tmp_path, state):
    a, i, s = authorized(tmp_path)
    if state == "UNKNOWN":
        a = open_at(tmp_path, bank_wrapper=lambda b: OutageOnSend())
    if state == "DISPATCHING":
        a = open_at(tmp_path, owner=lambda *args: not journal(a))
    pay(a, s)
    before = snapshot(a, i)
    after = edit(a, before).snapshot
    assert (
        after["payment"] == state and after["version"] == 1 and after["amount_minor"] == 500000
    )
    assert ("PAID_REVISION" if state == "PAID" else "UNRESOLVED_REVISION") in after["holds"]
    assert (
        after["payment_id"] == s["payment_id"]
        and scalar(a, "select count(*) from invoice_version") == 1
    )
    assert len(journal(a)) == int(state != "UNKNOWN")


@pytest.mark.parametrize("failed", [False, True], ids=["cancelled", "declined"])
def test_t09_successor(tmp_path, failed):
    from acme.application.approval import Authorize
    from acme.application.coordinator import AgentTurn

    a, i, p = authorized(tmp_path)
    if failed:
        a = open_at(tmp_path, bank_wrapper=decline)
        f = pay(a, p).snapshot
        assert pay(a, f).snapshot["payment"] == "FAILED" and len(journal(a)) == 1
        a = service(tmp_path)
    peer = submit(
        a,
        "corrected",
        total="6000.00",
        due_date=DUE,
        line_items=[dict(item="WidgetA", quantity=1)],
    )
    old = snapshot(a, i)
    assert old["matches"]
    s = edit(
        a, old, source_invoice=peer.invoice_id, source_revision=snapshot(a, peer)["row_version"]
    ).snapshot
    assert snapshot(a, i)["payment"] == ("FAILED" if failed else "CANCELLED")
    assert s["version"] == 2 and s["amount_minor"] == 600000 and pay(a, s).code == "STALE"
    for _ in range(12):
        s = a.execute(
            a.fixture("editor"),
            AgentTurn(invoice_id=i.invoice_id, version=2),
            s["row_version"],
            opaque(),
        ).snapshot
        if s["agent"]["reason"]:
            break
    cmd = Authorize(invoice_id=i.invoice_id, version=2, run_id=s["agent"]["run_id"])
    s = a.execute(a.fixture("editor"), cmd, s["row_version"], opaque()).snapshot
    assert s["approval"]["state"] == "WAIT_AP" and pay(a, s).code == "STALE"
    final = pay(a, act(a, s, key="second")).snapshot
    assert final["payment_id"] != p["payment_id"] and final["amount_minor"] == 600000
    settled(a, final)


@pytest.mark.parametrize("first", [0, 1], ids=["edit-first", "send-first"])
def test_t09_race(tmp_path, first):
    a, i, s = authorized(tmp_path)
    gate = Barrier(2, timeout=8)
    finished = Event()

    def compete(n):
        app = service(tmp_path)
        gate.wait()
        if n != first:
            assert finished.wait(8)
        result = (edit if n == 0 else pay)(app, s)
        finished.set()
        return result

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(compete, [0, 1]))
    assert results[1 - first].code == "STALE"
    if first:
        final = edit(a, results[1].snapshot).snapshot
        assert "PAID_REVISION" in final["holds"]
        settled(a, final)
    else:
        assert results[0].snapshot["version"] == 2 and not journal(a)
        assert scalar(a, "select state from payment") == "CANCELLED"


def test_f42_pause_and_copy(tmp_path):
    from shutil import copytree

    root = tmp_path / "original"
    a, i, s = ready(root, "500.00", due_date=DUE)
    p = pay(a, s, "plan").snapshot
    with a.stores.write() as db:
        db.execute("update dispatch_control set paused=1")
    assert pay(a, p).code == "STALE" and not journal(a)
    assert not scalar(a, "select count(*) from payment_attempt")
    with a.stores.write() as db:
        db.execute("update dispatch_control set paused=0")
    duplicate = copytree(root, tmp_path / "copy")
    with pytest.raises(ValueError, match="reconciliation"):
        service(duplicate)
    settled(a, pay(a, p).snapshot)
    with a.stores.write() as db:
        db.execute("update dispatch_control set paused=1")
    settled(a, pay(a, p).snapshot)


def test_f44_contradiction(tmp_path):
    class Contradictory:
        def __init__(self, b):
            self.b = b

        def submit(self, *args):
            return self.b.submit(*args) | {"provider_ref": "different"}

        def lookup(self, key):
            return self.b.lookup(key) | {"payload": "{}"}

    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    a = open_at(tmp_path, bank_wrapper=Contradictory)
    unknown = pay(a, s).snapshot
    assert unknown["payment"] == "UNKNOWN" and not unknown["bank_reference"]
    still = pay(a, unknown, "recover").snapshot
    assert still["payment"] == "UNKNOWN" and still["attempts"] == 1
    assert scalar(a, "select count(*) from payment_observation") == 2
    a = service(tmp_path)
    settled(a, snapshot(a, i))


def test_f40_upgrade(tmp_path, monkeypatch):
    from acme.adapters.storage import MIGRATIONS

    with monkeypatch.context() as patch:
        patch.setitem(MIGRATIONS, "app", MIGRATIONS["app"][:7])
        patch.setitem(MIGRATIONS, "bank", MIGRATIONS["bank"][:1])
        from test_s05_agents import agent

        from acme.application.approval import Authorize

        a = service(tmp_path)
        i = submit(
            a, total="500.00", due_date=DUE, line_items=[dict(item="WidgetA", quantity=1)]
        )
        for step in range(1, 12):
            event = agent(a, i, step)
            if event["reason"]:
                break
        cmd = Authorize(invoice_id=i.invoice_id, version=1, run_id=event["run_id"])
        s = a.execute(
            a.fixture("editor"), cmd, snapshot(a, i)["row_version"], "approve"
        ).snapshot
        with a.stores.connect("bank") as db:
            assert db.execute("pragma user_version").fetchone()[0] == 1
    b = service(tmp_path)
    assert b.workspace_id == a.workspace_id and snapshot(b, i) == s
    settled(b, pay(b, s).snapshot)
    with b.stores.connect() as db:
        assert {
            r[0] for r in db.execute("select name from sqlite_master where type='index'")
        } >= {"payment_per_version", "payment_attempt_once", "one_open_or_paid_obligation"}


def test_f42_lock_timeout(tmp_path):
    from acme.adapters.storage import Stores

    class Impatient(Stores):
        def lock(self, timeout=0):
            return super().lock(timeout)

    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    b = open_at(tmp_path, repository=Impatient)
    with a.stores.lock():
        assert pay(b, s).code == "UNAVAILABLE"
    assert not journal(a) and snapshot(a, i) == s


def test_f45_retry_success(tmp_path):
    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    calls = []

    class Count:
        def __init__(self, b):
            self.bank = b

        def submit(self, key, fields):
            calls.append((key, fields))
            return self.bank.submit(key, fields)

    a = open_at(tmp_path, bank_wrapper=lambda b: Count(replace(b, decide=lambda: "RETRYABLE")))
    first = pay(a, s).snapshot
    assert first["payment"] == "RETRYABLE"
    a = open_at(tmp_path, 59, bank_wrapper=Count)
    waiting = pay(a, first).snapshot
    assert len(calls) == 1 and waiting["attempts"] == 1
    a = open_at(tmp_path, 60, bank_wrapper=Count)
    result = pay(a, waiting, key="retry")
    assert result == pay(a, waiting, key="retry")
    assert result.snapshot["attempts"] == 2 and len(calls) == 2 and calls[0] == calls[1]
    settled(a, result.snapshot)


def test_f42_nonoperational(tmp_path):
    from acme.application.bootstrap import Mode, Profile

    for n, settings in enumerate(
        (
            Settings(profile=Profile.EVALUATION, workspace=tmp_path / "evaluation"),
            Settings(profile=Profile.PILOT, workspace=tmp_path / "pilot"),
            Settings(mode=Mode.REPLAY, workspace=tmp_path / "replay"),
        )
    ):
        a = compose(settings, CLOCK)
        assert not hasattr(a, "bank")
        assert pay(a, dict(invoice_id=f"scope{n}", version=1, row_version=0)).code == "DENIED"
        assert not journal(a)
