from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

import pytest
from test_s03_intake import CLOCK, race, service
from test_s04_validation import snapshot, submit
from test_s05_agents import agent_evidence, forged, scalar
from test_s06_review import run
from test_s07_grok import live, provider

from acme.application.approval import (
    Authorize,
    Comment,
    Decide,
    EditAmount,
    Revalidate,
    revalidate,
    scripted,
)
from acme.domain.policy import DemoPolicy, route
from acme.evaluation.correction import reopen, scenario


def command(a, i, cls, **kw):
    return cls(invoice_id=i.invoice_id, version=1, **kw)


def start(a, i):
    last = run(a, i)[-1]
    cmd = command(a, i, Authorize, run_id=last["run_id"])
    rev = snapshot(a, i)["row_version"]
    return a.execute(a.fixture("editor"), cmd, rev, "route")


def ready(root, total="15000.00", **changes):
    a = service(root)
    i = submit(a, total=total, line_items=[dict(item="WidgetA", quantity=1)], **changes)
    return a, i, start(a, i).snapshot


def decision(s, step="AP", outcome="approve", **kw):
    return Decide(
        invoice_id=s["invoice_id"],
        version=s["version"],
        step=step,
        outcome=outcome,
        round_id=s["approval"]["round_id"],
        reason="Reviewed source",
        **kw,
    )


def act(a, s, step="AP", outcome="approve", key=None, **kw):
    return a.execute(
        a.fixture("approver" if step == "AP" else "vp"),
        decision(s, step, outcome, **kw),
        s["row_version"],
        key or step,
    ).snapshot


def check(a, s):
    with a.stores.write() as db:
        return revalidate(
            db, a, s["invoice_id"], s["version"], s["approval"]["round_id"], a._now()
        )


def untouched(a):
    assert (
        scalar(a, "select count(*) from payment")
        == scalar(a, "select count(*) from payment_attempt")
        == 0
    )
    with a.stores.connect("bank") as db:
        assert not db.execute(
            "select 1 from sqlite_master where type='table' and name not in ('workspace','migration')"
        ).fetchone()


@pytest.mark.parametrize(
    "total,tier",
    [
        ("999.99", 1),
        ("1000.00", 1),
        ("1000.01", 2),
        ("9999.99", 2),
        ("10000.00", 2),
        ("10000.01", 3),
    ],
    ids=["below1", "at1", "above1", "below2", "at2", "above2"],
)
def test_t03_floor(tmp_path, total, tier):
    a, i, s = ready(tmp_path, total)
    assert s["state"] == "SEALED" and s["approval"]["amount_floor"] == tier
    assert s["approval"]["state"] == ("AUTO_APPROVED" if tier == 1 else "WAIT_AP")
    assert (check(a, s) is None) == (tier == 1)
    if tier == 2:
        assert check(a, act(a, s)) is None
    untouched(a)


@pytest.mark.parametrize(
    "amount,block,action",
    [
        (0, (), "recommend_approval"),
        (None, (), "recommend_approval"),
        (500, ("DISPUTED",), "recommend_approval"),
        (500, (), "hold"),
        (500, (), "recommend_rejection"),
    ],
    ids=["zero", "missing", "disputed", "hold", "rejection"],
)
def test_t03_closed(amount, block, action):
    path = route(
        DemoPolicy(),
        amount,
        currency="USD",
        sealed=True,
        beneficiary=True,
        confirmed=True,
        action=action,
        blockers=block,
    )
    assert path.blockers and path.disposition == "NOT_STARTED" and path.owner == "AP"


def test_t04_corrected(tmp_path):
    a, i = scenario(tmp_path, CLOCK)
    s = start(a, i).snapshot
    assert s["approval"]["obligations"] == ["AP", "VP"] and s["amount_minor"] == 1500000
    a = reopen(a.app.root, CLOCK)
    assert (
        a.execute(
            a.fixture("editor"),
            command(a, i, Authorize, run_id=s["agent"]["run_id"]),
            s["row_version"],
            "restart",
        ).snapshot
        == s
    )
    assert scalar(a, "select count(*) from authorization_basis") == 1
    wait = scripted(a, decision(s), s["row_version"], "ap").snapshot
    assert wait["approval"]["state"] == "WAIT_VP" and check(a, wait)
    approved = scripted(a, decision(wait, "VP"), wait["row_version"], "vp").snapshot
    assert check(a, approved) is None
    assert [d["actor_id"] for d in approved["approval"]["decisions"]] == ["approver", "vp"]
    untouched(a)


def test_t04_incomplete(tmp_path):
    calls = []
    a = live(tmp_path, provider(calls, True))
    i = submit(a)
    assert start(a, i).code == "STALE"
    assert len(calls) == 4 and snapshot(a, i)["agent"]["owner"] == "IT"
    assert not scalar(a, "select count(*) from approval_round")
    untouched(a)


@pytest.mark.parametrize("miss", [True, False], ids=["miss", "detected"])
def test_t05_forgery(tmp_path, monkeypatch, miss):
    if miss:
        monkeypatch.setattr(agent_evidence, "detect", lambda text: ())
    a = service(tmp_path)
    i = forged(a)
    result = start(a, i)
    if miss:
        wait = act(a, result.snapshot)
        assert wait["approval"]["state"] == "WAIT_VP" and check(a, wait)
    else:
        assert result.code == "STALE" and "PROMPT_INJECTION" in snapshot(a, i)["holds"]
        assert not scalar(a, "select count(*) from approval_round")
    untouched(a)


def test_t06_concurrent(tmp_path):
    a, i, s = ready(tmp_path)
    cmd = decision(s)
    rev = s["row_version"]
    assert a.execute(a.fixture("vp"), decision(s, "VP"), rev, "vp").code == "STALE"
    assert a.execute(a.fixture("cfo"), cmd, rev, "x").code == "DENIED"
    assert (
        a.execute(a.fixture("cfo"), cmd.model_dump() | {"actor_id": "approver"}, rev, "x").code
        == "INVALID"
    )
    with pytest.raises(ValueError):
        scripted(a, cmd, rev, "script")

    def submit_ap(app, key):
        return app.execute(app.fixture("approver"), cmd, rev, key)

    results = race(tmp_path, submit_ap)
    winner = next(n for n, r in enumerate(results) if hasattr(r, "snapshot"))
    assert results[1 - winner].code == "STALE"
    assert submit_ap(a, str(winner)) == results[winner]
    assert (
        a.execute(a.fixture("approver"), decision(s, outcome="reject"), rev, str(winner)).code
        == "CONFLICT"
    )
    with a.stores.write() as db:
        db.execute(
            "insert into grant_record values('dual',1,'approver','approve_vp','*',?,null)",
            (a._now(),),
        )
    assert a.execute(a.fixture("approver"), decision(s, "VP"), rev + 1, "dual").code == "STALE"
    assert scalar(a, "select count(*) from decision") == 1
    untouched(a)


def test_t06_audit(tmp_path):
    a, i, s = ready(tmp_path)
    with a.stores.write() as db:
        db.execute(
            "create trigger fail before insert on audit_event begin select raise(abort,'audit'); end"
        )

    def approve(app):
        return app.execute(app.fixture("approver"), decision(s), s["row_version"], "lost")

    assert approve(a).code == "REJECTED"
    a = service(tmp_path)
    assert snapshot(a, i) == s
    assert not scalar(a, "select count(*) from decision")
    assert not scalar(a, "select count(*) from command_result where command_id='lost'")
    with a.stores.write() as db:
        db.execute("drop trigger fail")
    assert approve(a) == approve(service(tmp_path))
    assert scalar(a, "select count(*) from audit_event where action='decide'") == 1
    assert scalar(a, "select count(*) from decision") == 1
    untouched(a)


@pytest.mark.parametrize("first", [0, 1], ids=["edit-first", "vp-first"])
def test_t06_edit(tmp_path, first):
    a, i, s = ready(tmp_path)
    s = act(a, s)
    edit = command(a, i, EditAmount, reason="Correct total", amount_minor=50000)
    rev = s["row_version"]
    gate = Barrier(2, timeout=8)
    finished = Event()

    def attempt(n):
        app = service(tmp_path)
        user = app.fixture(["editor", "vp"][n])
        gate.wait()
        if n != first:
            assert finished.wait(8)
        result = app.execute(user, [edit, decision(s, "VP")][n], rev, f"race{n}")
        finished.set()
        return result

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, [0, 1]))
    assert results[1 - first].code == "STALE"
    current = results[first].snapshot
    if first:
        current = snapshot(a, i)
        assert current["approval"]["state"] == "APPROVED" and check(a, current) is None
        current = a.execute(a.fixture("editor"), edit, current["row_version"], "fresh").snapshot
    assert (
        current["version"] == 2
        and current["amount_minor"] == 50000
        and current["workflow"] == "PENDING_VERIFICATION"
    )
    assert current["approval"]["amount_floor"] == 1 and current["approval"]["effective"] == 2
    assert (
        current["approval"]["state"] == "NOT_STARTED"
        and "EDIT_REVALIDATION_REQUIRED" in current["holds"]
    )
    assert scalar(a, "select state from approval_round") == "INVALIDATED"
    assert scalar(a, "select count(*) from decision") == 1 + first
    assert (
        a.execute(
            a.fixture("editor"),
            decision(s).model_copy(update={"version": 2}),
            current["row_version"],
            "self",
        ).code
        == "DENIED"
    )
    assert check(a, s)
    untouched(a)


def test_t08_dates(tmp_path):
    for name, issue in [("known", "2026-01-01"), ("unknown", None)]:
        a, i, s = ready(tmp_path / name, "500.00", issue_date=issue)
        assert s["issue_date"] == issue and s["due_date"] == "2028-02-29"
        assert s["approval"]["state"] == "AUTO_APPROVED" and not check(a, s)
        comment = command(a, i, Comment, reason="Contact logged")
        after = a.execute(a.fixture("editor"), comment, s["row_version"], "comment").snapshot
        assert after["approval"] == s["approval"] and not check(a, after)
        untouched(a)
    a = service(tmp_path / "missing")
    i = submit(a, total="500.00", line_items=[dict(item="WidgetA", quantity=1)], due_date=None)
    assert start(a, i).code == "STALE" and "DUE_DATE_REQUIRED" in snapshot(a, i)["holds"]
    untouched(a)


@pytest.mark.parametrize("action", ["return", "reject"], ids=["return", "reject"])
def test_t08_close(tmp_path, action):
    a, i, s = ready(tmp_path)
    wait = act(a, s)
    kw = {"requested": "Supplier confirmation"} if action == "return" else {}
    cmd = decision(wait, "VP", action, **kw)
    assert (
        a.execute(
            a.fixture("vp"), cmd.model_dump() | {"reason": " "}, wait["row_version"], "bad"
        ).code
        == "INVALID"
    )
    closed = act(a, wait, "VP", action, **kw)
    assert closed["workflow"] == ("CLOSED" if action == "reject" else "PENDING_VERIFICATION")
    assert closed["approval"]["state"] == action.upper() + "ED"
    assert closed["approval"]["decisions"][-1]["requested"] == kw.get("requested")
    assert act(a, wait, "VP", action, **kw) == closed
    assert (
        a.execute(a.fixture("vp"), decision(wait, "VP"), closed["row_version"], "again").code
        == "STALE"
    )
    untouched(a)


def inspect_round(a, i, s):
    return a.execute(
        a.fixture("editor"),
        command(a, i, Revalidate, round_id=s["approval"]["round_id"]),
        s["row_version"],
        "validate",
    ).snapshot


def test_t16_account(tmp_path):
    a, i, s = ready(tmp_path, "500.00")
    with a.stores.write() as db:
        db.execute(
            "update payee_binding set valid_until=? where supplier_id='S05'", (a._now(),)
        )
        db.execute(
            """insert into payee_binding select supplier_id,2,payee_id,'replacement',suffix,?,null,provenance from payee_binding where supplier_id='S05'""",
            (a._now(),),
        )
    assert check(a, s) == "VERIFICATION_REQUIRED"
    assert inspect_round(a, i, s)["approval"]["state"] == "INVALIDATED"
    untouched(a)


def test_t25_regrant(tmp_path):
    a, i, s = ready(tmp_path)
    approved = act(a, act(a, s), "VP")
    d = approved["approval"]["decisions"][0]
    with a.stores.write() as db:
        db.execute(
            "insert into revocation values(?,?,?,'removed')",
            (d["grant_id"], d["revision"], a._now()),
        )
        db.execute(
            "insert into grant_record values('replacement',1,'approver','approve_ap','*',?,null)",
            (a._now(),),
        )
    assert check(a, approved) == "GRANT_INVALID"
    fresh = inspect_round(a, i, approved)
    assert fresh["approval"]["state"] == "WAIT_AP" and fresh["approval"]["decisions"] == []
    assert fresh["approval"]["round_id"] != approved["approval"]["round_id"]
    assert check(a, approved)
    final = act(a, act(a, fresh, key="newAP"), "VP", key="newVP")
    assert (
        not check(a, final) and final["approval"]["decisions"][0]["grant_id"] == "replacement"
    )
    assert scalar(a, "select count(*) from decision") == 4
    untouched(a)


def test_t04_confirmed_hold(tmp_path):
    from test_s05_agents import proposal, review, source

    from acme.agents.contracts import ScriptedModel
    from acme.agents.offline import Offline

    a = service(tmp_path)
    normal = Offline().turn
    a.model = ScriptedModel(
        normal, normal, lambda p: proposal(p) | dict(action="hold", level=None), source, review
    )
    i = submit(a)
    assert start(a, i).code == "STALE"
    agent = snapshot(a, i)["agent"]
    assert agent["advice"]["disposition"] == "confirm" and agent["final"]["action"] == "hold"
    assert agent["owner"] == "AP" and "handoff" not in agent and len(a.model.calls) == 5
    assert not scalar(a, "select count(*) from approval_round")
    untouched(a)


def test_t25_lapse(tmp_path):
    from datetime import timedelta

    from acme.application.bootstrap import FrozenClock
    from acme.application.service import compose

    a, i, s = ready(tmp_path)
    later = CLOCK.now() + timedelta(hours=1)
    with a.stores.write() as db:
        db.execute(
            """insert into grant_record select grant_id,2,actor_id,capability,?,?,?
            from grant_record where actor_id='approver' and capability='approve_ap'""",
            (i.invoice_id, a._now(), later.isoformat()),
        )
    wait = act(a, s)
    assert wait["approval"]["decisions"][0]["revision"] == 2
    a = compose(a.app.settings, FrozenClock(later, later.date()))
    assert (
        a.execute(a.fixture("approver"), decision(s), s["row_version"], "AP").code == "DENIED"
    )
    renewed = act(a, wait, "VP")
    assert renewed["approval"]["state"] == "WAIT_AP"
    assert renewed["approval"]["prior_round"]["reason"] == "GRANT_INVALID"
    assert scalar(a, "select count(*) from decision") == 1
    untouched(a)


def test_t16_provenance(tmp_path):
    a = service(tmp_path)
    with a.stores.write() as db:
        db.execute(
            "update payee_binding set valid_until=? where supplier_id='S05'", (a._now(),)
        )
        db.execute(
            """insert into payee_binding select supplier_id,2,payee_id,account_ref,suffix,?,null,'document' from payee_binding where supplier_id='S05'""",
            (a._now(),),
        )
    i = submit(a)
    assert start(a, i).code == "STALE"
    assert snapshot(a, i)["state"] == "DRAFT" and not scalar(
        a, "select count(*) from authorization_basis"
    )
    untouched(a)


def test_f31_obligations():
    path = route(
        DemoPolicy(),
        50000,
        currency="USD",
        sealed=True,
        beneficiary=True,
        confirmed=True,
        action="recommend_approval",
        edited=True,
        exception=True,
        risk=3,
        automatic=False,
    )
    assert path.amount_floor == 1 and path.effective == 3 and path.obligations == ("AP", "VP")
    assert path.reasons == (
        "AMOUNT_L1",
        "HUMAN_EDIT",
        "INVENTORY_EXCEPTION",
        "RISK_L3",
        "MANUAL_SCOPE",
    )
    assert path.blockers == ("EXCEPTION_UNSUPPORTED",) and path.disposition == "NOT_STARTED"
