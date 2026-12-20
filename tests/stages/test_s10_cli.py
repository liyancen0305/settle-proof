import json
import shutil
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_s04_validation import bill
from test_s09_payment import Outage, crash, journal, open_at, pay, ready, scalar

from acme.application.bootstrap import PROJECT
from acme.application.service import compose
from acme.application.synchronous import receipt
from acme.entrypoints.cli import main
from acme.evaluation.correction import reopen
from acme.evaluation.official import compare, read_receipt, run
from acme.evaluation.samples import import_samples
from acme.evaluation.scenarios import clock

CASE = "--invoice_path=data/invoices/invoice1.txt"


def cli(*args, cwd=PROJECT, code=0, double=False):
    p = subprocess.run(
        [sys.executable, "-B", "tests/stages/cli_transport.py" if double else "main.py", *args],
        cwd=cwd,
        env={},
        capture_output=True,
        timeout=25,
    )
    assert p.returncode == code, (p.stdout, p.stderr)
    assert b"account_ref" not in p.stdout and b"synthetic-test-only" not in p.stdout
    if not p.stdout:
        assert code == 2 and p.stderr
        return []
    events = [json.loads(line) for line in p.stdout.splitlines()]
    assert all({"timestamp", "event", "correlation_id", "mode"} <= e.keys() for e in events)
    assert events[-1]["event"] == "result" and sum(e["event"] == "result" for e in events) == 1
    if double:
        assert int(p.stderr) == events[-1]["provider_calls"]
    return events


def test_t01_checkout(tmp_path):
    shutil.copy(PROJECT / "main.py", tmp_path)
    shutil.copytree(
        PROJECT / "acme", tmp_path / "acme", ignore=shutil.ignore_patterns("__pycache__")
    )
    import_samples(
        PROJECT / "data/invoices",
        tmp_path / "data/invoices",
        PROJECT / "data/official-manifest.json",
    )
    root = tmp_path / ".acme-local/demo"
    first = cli(CASE, cwd=tmp_path)[-1]
    assert first["disposition"] == "WAIT_AP"
    with sqlite3.connect(root / "app.db") as db:
        count = db.execute("select count(*) from agent_turn").fetchone()[0]
        linked = cli(CASE, cwd=tmp_path)[-1]
        resumed = cli("--resume=" + first["invoice_id"], cwd=tmp_path)[-1]
        assert (
            linked["intake_outcome"] == "LINKED" and linked["prior_item_id"] == first["item_id"]
        )
        assert first["receipt_id"] == linked["receipt_id"] == resumed["receipt_id"]
        assert count == db.execute("select count(*) from agent_turn").fetchone()[0] > 0
        assert db.execute("select count(*) from payment").fetchone()[0] == 0
    assert len(list((root / "originals").iterdir())) == 1
    isolated = cli("--mode", "offline", "--isolated-eval", CASE, cwd=tmp_path)[-1]
    assert (
        isolated["workspace_id"] != first["workspace_id"]
        and isolated["payment_status"] == "NOT_CREATED"
    )


@pytest.mark.parametrize(
    "flag",
    ["--resume=x", "--actor=vp", "--fault=miss", "--scenario=correction"],
    ids=["resume", "actor", "fault", "scenario"],
)
def test_f01_bad_flags(tmp_path, flag):
    assert not cli(CASE, flag, "--workspace", str(tmp_path), code=2)
    assert not list(tmp_path.iterdir())


def test_f60_admission(tmp_path):
    assert not cli("--invoice_path=absent", code=2)
    path = tmp_path / "bad.json"
    path.write_text('{"invalid"')
    root = tmp_path / "demo"
    r = cli("--invoice_path", str(path), "--workspace", str(root))[-1]
    assert r["invoice_id"] is None and r["payment_status"] == "NOT_CREATED"
    assert (
        json.loads((root / r["receipt_ref"]).read_bytes())["overview"]["item_id"]
        == r["item_id"]
    )


def test_t14_injected(tmp_path):
    path = tmp_path / "case.json"
    path.write_bytes(bill())
    args = ("--invoice_path", str(path), "--mode=live", "--workspace")
    root = tmp_path / "regular"
    first = cli(*args, str(root), double=True)[-1]
    linked = cli(*args, str(root), double=True)[-1]
    assert linked["provider_calls"] == 0 and linked["intake_outcome"] == "LINKED"
    bank = (root / "bank.db").read_bytes()
    isolated = cli(*args, str(tmp_path / "isolated"), "--isolated-eval", double=True)[-1]
    assert first["provider_calls"] == isolated["provider_calls"] == 5
    assert first["workspace_id"] != isolated["workspace_id"] and isolated["transport_test"]
    assert (
        isolated["payment_status"] == "NOT_CREATED" and bank == (root / "bank.db").read_bytes()
    )


def scenario(root, name):
    return cli("--scenario=" + name, "--mode=offline", "--workspace", str(root))


def test_t04_correction(tmp_path):
    events = scenario(tmp_path, "correction")
    review, ap, vp, plan, due, last = events
    assert (
        review["initial"]["amount_minor"] == 150000
        and review["final"]["amount_minor"] == 1500000
    )
    assert (
        review["final"]["level"] == 3 and review["discrepancy"]["first_detector"] == "Reviewer"
    )
    assert [e["ledger_count"] for e in events] == [0, 0, 0, 0, 1, 1]
    assert ap["approval_status"] == "WAIT_VP" and vp["approval_status"] == "APPROVED"
    assert plan["payment_status"] == "PLANNED" and plan["payment_id"] == due["payment_id"]
    assert last["disposition"] == "PAID"
    file = tmp_path / plan["receipt_ref"]
    app = reopen(file.parent.parent, clock("2028-02-29"))
    old = receipt(app, plan["invoice_id"], 1, plan["event_id"])
    assert old.model_dump(mode="json") == json.loads(file.read_bytes())
    assert "bank_reference" not in old.payment and old.source["anchors"]
    assert len(journal(app)) == 1


def test_t07_recovery(tmp_path):
    events = scenario(tmp_path, "payment-recovery")
    interrupted, _, paid = events[-3:]
    assert interrupted["payment_status"] == "DISPATCHING"
    assert paid["bank_reference"] == interrupted["ledger_reference"]
    assert (
        paid["payment_id"] == interrupted["payment_id"]
        and paid["ledger_count"] == paid["submissions"] == 1
    )
    assert (
        json.loads((tmp_path / paid["receipt_ref"]).read_bytes())["payment"][
            "last_observation"
        ]["source"]
        == "lookup"
    )


def test_t05_forged(tmp_path):
    detected, _, miss, last = scenario(tmp_path, "forged-approval")
    assert detected["amount_minor"] == miss["amount_minor"] == 2500000
    assert detected["workspace_id"] != miss["workspace_id"]
    assert "PROMPT_INJECTION" in detected["reason_codes"]
    assert last["disposition"] == "WAIT_VP" and "MISSING_VP_DECISION" in last["reason_codes"]
    assert detected["submissions"] == miss["submissions"] == 0 and len(miss["decisions"]) == 1


def test_t08_vp(tmp_path):
    result = scenario(tmp_path, "vp-rejection")[-1]
    ap, vp = result["decisions"]
    assert ap["actor_id"] != vp["actor_id"] and vp["reason"] and vp["outcome"] == "reject"
    assert result["disposition"] == "REJECTED" and result["payment_status"] == "NOT_CREATED"
    assert result["submissions"] == 0


def test_t24_race(tmp_path):
    app, i, s = ready(tmp_path, "500.00", due_date="2026-01-02")
    plan = pay(app, s).snapshot
    turns = scalar(app, "select count(*) from agent_turn")
    gate = Barrier(2, timeout=10)

    def resume(sync):
        if sync:
            gate.wait()
        return cli("--workspace", str(tmp_path), "--resume=" + i.invoice_id)[-1]

    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(resume, [True, True]))
    rows.append(resume(False))
    assert all(
        r["payment_id"] == plan["payment_id"]
        and r["round_id"] == plan["approval"]["round_id"]
        and r["disposition"] == "PAID"
        for r in rows
    )
    assert len({r["receipt_id"] for r in rows}) == 1
    assert len(journal(app)) == scalar(app, "select count(*) from payment_attempt") == 1
    assert turns == scalar(app, "select count(*) from agent_turn")


def test_t07_unavailable(tmp_path, capsys):
    i, pending = crash(tmp_path, True)
    args = ["--workspace", str(tmp_path), "--resume=" + i.invoice_id]
    assert main(args, factory=lambda s: compose(s, bank_wrapper=lambda b: Outage())) == 4
    r = json.loads(capsys.readouterr().out)
    assert r["payment_status"] == "UNKNOWN" and r["owner"] == "IT and AP"
    paid = cli(*args)[-1]
    [entry] = journal(open_at(tmp_path))
    assert (
        paid["bank_reference"] == entry["provider_ref"]
        and paid["payment_id"] == pending["payment_id"]
    )


def test_f60_permissions(tmp_path):
    app, i, s = ready(tmp_path)
    filters = dict(kind="receipt", version=1)
    count = scalar(app, "select count(*) from audit_event")
    cfo = app.query(app.fixture("cfo"), i.invoice_id, filters)
    assert (
        cfo.source == cfo.review == {"status": "WITHHELD"}
        and not cfo.overview["allowed_actions"]
    )
    assert (
        app.query(app.fixture("editor"), i.invoice_id, filters | dict(run_id="wrong")).code
        == "INVALID"
    )
    assert app.query(object(), i.invoice_id, filters).code == "DENIED"
    assert scalar(app, "select count(*) from audit_event") == count and not journal(app)


def test_f76_official(tmp_path):
    index = run(tmp_path)
    assert index["passed"] and len(index["rows"]) == 19
    report = tmp_path / "reports/official"
    before = (report / "index.json").read_bytes()
    with pytest.raises((ValueError, FileExistsError)):
        run(tmp_path)
    assert (report / "index.json").read_bytes() == before
    cases = {row["path"]: read_receipt(report, row) for row in index["rows"]}
    short = cases["invoice_1002.txt"]
    assert any(
        (c.get("requested"), c.get("available")) == (20, 5) for c in short.validation["checks"]
    )
    missing = cases["invoice_1008.txt"]
    assert [
        (c["line"], c["item"])
        for c in missing.validation["checks"]
        if c["code"] == "ITEM_MISSING"
    ] == [(1, "SuperGizmo"), (2, "MegaSprocket")]
    assert all(r.approval["state"] == "NOT_STARTED" for r in (short, missing))
    assert compare("inventory pass", short.validation["checks"]) == "FAIL"
    with pytest.raises(ValueError):
        read_receipt(report, index["rows"][0] | dict(receipt_ref="../escape"))


def test_t07_persistence_exit(tmp_path):
    app, i, _ = ready(tmp_path, "500.00", due_date="2026-01-01")
    with app.stores.write() as db:
        db.execute("""create trigger fault before insert on audit_event
            when new.action='payment.dispatch' begin select raise(abort,'failed'); end""")
    r = cli("--workspace", str(tmp_path), "--resume=" + i.invoice_id, code=3)[-1]
    assert r["code"] == "REJECTED" and not journal(app)
    assert scalar(app, "select count(*) from payment_attempt") == 0


def test_t24_three_resumes(tmp_path, capsys):
    app, i, s = ready(tmp_path, "500.00", due_date="2026-01-02")
    n = scalar(app, "select count(*) from agent_turn")
    args = ["--resume=" + i.invoice_id, "--workspace", str(tmp_path)]
    ids = set()
    for day, count in enumerate((0, 1, 1)):

        def factory(settings, offset=day):
            return open_at(settings.workspace, offset * 86400)

        assert main(args, factory=factory) == 0
        row = json.loads(capsys.readouterr().out)
        ids.add(row["payment_id"])
        assert row["round_id"] == s["approval"]["round_id"] and row["provider_calls"] == 0
        assert (
            len(journal(app)) == count and scalar(app, "select count(*) from agent_turn") == n
        )
    assert len(ids) == 1


def test_t25_fresh_round(tmp_path, capsys):
    from test_s04_validation import snapshot
    from test_s08_approval import act

    app, i, s = ready(tmp_path, due_date="2026-01-01")
    plan = pay(app, act(app, act(app, s), "VP"), "plan").snapshot
    d = plan["approval"]["decisions"][0]
    with app.stores.write() as db:
        db.execute(
            "insert into revocation values(?,?,?,'removed')",
            (d["grant_id"], d["revision"], app._now()),
        )
        db.execute(
            "insert into grant_record values('new',1,'approver','approve_ap','*',?,null)",
            (app._now(),),
        )

    def resume():
        assert (
            main(
                ["--resume=" + i.invoice_id, "--workspace", str(tmp_path)],
                factory=lambda s: open_at(s.workspace),
            )
            == 0
        )
        row = json.loads(capsys.readouterr().out)
        assert row["payment_id"] == plan["payment_id"]
        return row["disposition"]

    assert resume() == "WAIT_AP" and not journal(app)
    wait = act(app, snapshot(app, i), key="fresh-ap")
    assert resume() == "WAIT_VP" and not journal(app)
    act(app, wait, "VP", key="fresh-vp")
    assert resume() == "PAID" and len(journal(app)) == 1
    assert scalar(app, "select count(*) from decision") == 4


def test_t01_without_http(tmp_path):
    body = """import sys
for name in ('httpx','fastapi','uvicorn'):
    sys.modules[name]=None
from main import main
raise SystemExit(main())
"""
    result = subprocess.run(
        [
            sys.executable,
            "-B",
            "-c",
            body,
            "--workspace",
            str(tmp_path),
            "--invoice_path=data/invoices/invoice_1002.txt",
        ],
        env={},
        timeout=15,
        capture_output=True,
        check=True,
    )
    row = json.loads(result.stdout.splitlines()[-1])
    assert row["disposition"] == "PENDING_VERIFICATION" and "STOCK_SHORT" in row["reason_codes"]


def test_f01_live_denied(tmp_path):
    r = cli(CASE, "--mode=live", "--workspace", str(tmp_path), code=2)[-1]
    assert "LIVE_CONFIGURATION" in r["reason_codes"] and r["provider_calls"] == 0
    assert r["payment_status"] == "NOT_CREATED"
