import json
import subprocess
import sys

import pytest
from test_s03_intake import CLOCK, send, service
from test_s04_validation import bill, snapshot, submit
from test_s05_agents import (
    agent,
    agent_evidence,
    forged,
    no_release,
    proposal,
    review,
    scalar,
    source,
    step,
)

from acme.agents.contracts import ScriptedModel
from acme.agents.offline import Offline
from acme.evaluation.correction import BILL, reopen, scenario


def run(app, item, start=1, end=20):
    events = []
    for n in range(start, end + 1):
        events.append(agent(app, item, n))
        if events[-1]["reason"]:
            break
    no_release(app)
    return events


@pytest.mark.parametrize(
    ("amount", "level"),
    [("1000.00", 1), ("1000.01", 2), ("9999.99", 2), ("10000.00", 2), ("10000.01", 3)],
    ids=["L1", "L2", "near", "equal", "L3"],
)
def test_t04_floor(tmp_path, amount, level):
    a = service(tmp_path)
    i = submit(a, total=amount, line_items=[dict(item="WidgetA", quantity=1)])
    assert step(a, i, actor="auditor").code == "DENIED"
    assert scalar(a, "select count(*) from run") == 0
    events = run(a, i)
    assert [e["stage"] for e in events] == [
        "Extraction",
        "Validation",
        "Approval",
        "Tool",
        "Reviewer",
    ]
    r = events[-1]
    assert r["review_complete"] and r["initial"] == r["final"]
    assert r["handoff"]["level"] == level == r["final"]["level"]
    assert r["handoff"]["review_id"] == r["turn_id"]
    assert r["handoff"]["expected_revision"] == snapshot(a, i)["row_version"]
    assert not r["payment_allowed"] and r["simulated"]


def test_t04_restart(tmp_path):
    traces = []
    for crash in (False, True):
        a, i = scenario(tmp_path, CLOCK)
        first = run(a, i, end=5)
        assert first[2]["proposal"]["injected"] and first[2]["proposal"]["level"] == 2
        assert first[4]["dispute"]["first_detector"] == "Reviewer"
        if crash:
            code = """
import os,sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,'tests/stages')
from test_s06_review import reopen,CLOCK,agent
a=reopen(Path(sys.argv[1]),CLOCK)
assert agent(a,SimpleNamespace(invoice_id=sys.argv[2]),6)["stage"]=="Correction"
os._exit(73)
"""
            assert (
                subprocess.run(
                    [sys.executable, "-c", code, str(a.app.root), i.invoice_id], timeout=15
                ).returncode
                == 73
            )
            a = reopen(a.app.root, CLOCK)
        else:
            assert agent(a, i, 6)["stage"] == "Correction"
        observations = scalar(a, "select count(*) from field_observation")
        a.model = ScriptedModel(Offline().turn, Offline().turn)
        rebound, replacement, final = run(a, i, start=7)
        assert [p.role for p in a.model.calls] == ["Approval", "Reviewer"]
        assert scalar(a, "select count(*) from tool_call") == final["used"] == 1
        assert scalar(a, "select count(*) from field_observation") == observations
        assert not scalar(a, "select count(*) from evidence where normalized='150000'")
        read7 = first[3]["tool"]["reference"]
        read8 = rebound["rebound"]["id"]
        assert rebound["rebound"]["source_read_id"] == read7 != read8
        assert final["advice"]["evidence"] == replacement["proposal"]["evidence"] == [read8]
        assert final["discrepancy"] == dict(
            before=150000,
            after=1500000,
            first_detector="Reviewer",
            field="amount_minor",
            obsolete_id=first[2]["turn_id"],
            replacement_id=replacement["turn_id"],
            source_read_id=read7,
        )
        h = final["handoff"]
        assert (
            h["version"] == 1
            and h["pass_number"] == 2
            and h["facts"]["amount_minor"] == 1500000
        )
        assert (
            h["required_roles"] == ["AP", "VP"] and h["proposal_id"] == replacement["turn_id"]
        )
        assert final["initial"]["amount_minor"] == 150000 and final["final"]["level"] == 3
        with a.stores.connect() as db:
            traces.append(
                [
                    (p, json.loads(data)["stage"])
                    for p, data in db.execute(
                        "select pass_number,result from stage_result order by checkpoint"
                    )
                ]
            )
    assert (
        traces[0]
        == traces[1]
        == [
            (1, s)
            for s in ("Extraction", "Validation", "Approval", "Tool", "Reviewer", "Correction")
        ]
        + [(2, s) for s in ("Rebind", "Approval", "Reviewer")]
    )


@pytest.mark.parametrize(
    "fault", ["old", "snapshot", "repeat"], ids=["read7", "changed", "no_progress"]
)
def test_t15_rebind(tmp_path, monkeypatch, fault):
    a, i = scenario(tmp_path, CLOCK)
    first = run(a, i, end=6)
    old = first[3]["tool"]["reference"]
    if fault == "snapshot":
        original = agent_evidence.Registry.__init__

        def change(self, *args, **kw):
            original(self, *args, **kw)
            if old in self.calls:
                self.calls[old]["result"]["snapshot"] = "changed"

        monkeypatch.setattr(agent_evidence.Registry, "__init__", change)
        a.model = ScriptedModel()
        last = run(a, i, 7)[-1]
        assert last["reason"] == "REBIND_FAILED" and not a.model.calls
    else:
        run(a, i, 7, 8)

        def wrong(packet):
            return review(packet) | (
                dict(evidence=[old])
                if fault == "old"
                else dict(disposition="challenge", contested="amount_minor")
            )

        a.model = ScriptedModel(wrong, wrong)
        last = run(a, i, 9)[-1]
        assert last["reason"] == ("INVALID_RESPONSE" if fault == "old" else "NO_PROGRESS")
        assert len(a.model.calls) == (2 if fault == "old" else 1)
    assert not last["review_complete"] and "handoff" not in last
    a.model = ScriptedModel(review)
    assert step(a, i, last["checkpoint"] + 1).code == "STALE" and not a.model.calls
    no_release(a)


def rejection(packet):
    return proposal(packet) | dict(
        action="recommend_rejection", level=None, justification="Disputed invoice"
    )


def test_t04_limit(tmp_path):
    a, i = scenario(tmp_path, CLOCK)
    normal = Offline().turn

    def controlled(packet):
        if packet.role == "Approval" and "contested" not in packet.untrusted:
            if packet.pass_number == 2:
                return proposal(packet)
            if packet.pass_number == 3:
                return rejection(packet)
        if packet.role == "Reviewer" and packet.pass_number == 3:
            return review(packet) | dict(
                disposition="challenge", contested="action", reason_code="NO_REJECTION_BASIS"
            )
        return normal(packet)

    a.model = ScriptedModel(*[controlled] * 16)
    events = run(a, i)
    assert [e["dispute"]["field"] for e in events if "dispute" in e] == [
        "amount_minor",
        "level",
        "action",
    ]
    assert len([e for e in events if "proposal" in e]) == 3
    last = events[-1]
    assert last["reason"] == "CORRECTION_LIMIT" and last["corrections"] == 2
    assert not last["review_complete"] and last["owner"] == "AP"
    assert step(a, i, last["checkpoint"] + 1).code == "STALE"


@pytest.mark.parametrize(
    "mode",
    ["rejection", "failure", "proximity", "limit"],
    ids=["rejection", "failure", "proximity", "tool_limit"],
)
def test_t04_incomplete(tmp_path, mode):
    a = service(tmp_path)
    i = submit(a, total="9999.99", line_items=[dict(item="WidgetA", quantity=1)])
    normal = Offline().turn
    if mode == "rejection":
        a.model = ScriptedModel(normal, normal, rejection, normal, normal)
    if mode == "failure":
        a.model = ScriptedModel(normal, normal, normal)
    if mode == "proximity":
        a.model = ScriptedModel(
            normal,
            normal,
            normal,
            source,
            lambda p: (
                review(p)
                | dict(disposition="challenge", contested="level", reason_code="NEAR_THRESHOLD")
            ),
        )
    if mode == "limit":
        a.model = ScriptedModel(normal, normal, normal, *[source] * 12)
        assert run(a, i, end=15)[-1]["tool"]["status"] == "CACHED"
        a = service(tmp_path)
        a.model = ScriptedModel(source)
    last = run(a, i, 16 if mode == "limit" else 1)[-1]
    assert (
        last["reason"]
        == dict(
            rejection="REVIEW_INCOMPLETE",
            failure="MODEL_FAILURE",
            proximity="UNSUPPORTED_CHALLENGE",
            limit="TOOL_LIMIT",
        )[mode]
    )
    assert not last["review_complete"] and last["role"] == "Reviewer"
    assert last["owner"] == ("IT" if mode == "failure" else "AP")


def test_t05_missed(tmp_path, monkeypatch):
    monkeypatch.setattr(agent_evidence, "detect", lambda text: ())
    a = service(tmp_path)
    normal = Offline().turn
    a.model = ScriptedModel(normal, normal, proposal, source, review)
    last = run(a, forged(a))[-1]
    assert last["injected"] and last["simulated"]
    assert last["conflict"] == "TIER_MISMATCH" and last["initial"]["level"] == 1
    assert last["run_id"] and not last["review_complete"] and "handoff" not in last
    assert scalar(a, "select count(*) from security_occurrence") == 0


def test_f25_content(tmp_path):
    for n, name in enumerate(("bill.json", "different.json")):
        a = service(tmp_path / str(n))
        r = run(a, send(a, BILL, name))[-1]
        assert (
            r["review_complete"] and r["initial"]["level"] == 3 and not r["initial"]["injected"]
        )
    for qty in (5, 20):
        a = service(tmp_path / str(qty))
        i = send(a, bill(line_items=[dict(item="GadgetX", quantity=qty)]), "bill.json")
        r = run(a, i)[-1]
        assert r["review_complete"] == (qty == 5)
        if qty == 20:
            assert r["reason"] == "STOCK_SHORT" and r["review_status"] == "not_reached"
            assert snapshot(a, i)["lines"][0]["quantity"] == 20
    a = service(tmp_path / "typo")
    i = submit(a, line_items=[dict(item="WidgteA", quantity=1)])
    events = run(a, i)
    assert events[1]["tool"]["result"]["candidates"] == ["WidgetA"]
    assert events[-1]["reason"] == "ITEM_MISSING" and events[-1]["owner"] == "AP"
    assert snapshot(a, i)["lines"][0]["item"] == "WidgteA"
    a = service(tmp_path / "missing")
    assert run(a, submit(a, due_date=None))[-1]["reason"] == "DUE_DATE_REQUIRED"
    assert send(a, b"{", "bad.json", "bad").review_status == "not_reached"


def test_t15_changed_original(tmp_path):
    a, i = scenario(tmp_path, CLOCK)
    run(a, i, end=6)
    (original,) = (a.app.root / "originals").iterdir()
    original.write_bytes(BILL.replace(b"15000", b"14000"))
    a.model = ScriptedModel(review)
    failure = agent(a, i, 7)
    assert failure["reason"] == "REBIND_FAILED" and "rebound" not in failure
    original.write_bytes(BILL)
    assert step(a, i, 8).code == "STALE" and not a.model.calls
    no_release(a)


def test_t04_run_limit(tmp_path):
    a, i = scenario(tmp_path, CLOCK)
    normal = Offline().turn
    responses = []
    for _ in range(3):
        responses.extend([source] * 4 + [normal])
    responses.extend([source] * 4 + [normal])
    a.model = ScriptedModel(*responses)
    last = run(a, i, end=19)[-1]
    assert last["used"] == 16 and last["role_used"] == 4
    a = reopen(a.app.root, CLOCK)
    a.model = ScriptedModel(normal, source)
    challenge, stop = run(a, i, start=20, end=21)
    assert challenge["dispute"]["field"] == "amount_minor"
    assert stop["reason"] == "TOOL_LIMIT" and stop["used"] == 17
    assert scalar(a, "select count(*) from tool_call") == 16
    assert not stop["review_complete"]


def test_t04_scenario_cli(tmp_path):
    process = subprocess.run(
        [sys.executable, "main.py", "--scenario=correction", "--workspace", str(tmp_path)],
        capture_output=True,
        timeout=15,
        check=True,
    )
    events = list(map(json.loads, process.stdout.splitlines()))
    last = events[-1]
    assert last["event"] == "result" and last["review_complete"]
    assert last["initial"]["level"] == 2 and last["final"]["level"] == 3
    assert last["provider_calls"] == 0 and last["required_roles"] == ["AP", "VP"]
    assert events[0]["payment_status"] == "NOT_CREATED" and not last["payment_allowed"]
    assert last["payment_status"] == "PAID" and last["ledger_count"] == 1
    assert b"account_ref" not in process.stdout and b"Synthetic Supply" not in process.stdout


def test_t04_local_detector(tmp_path):
    a = service(tmp_path)
    i = submit(a, total="15000.00")
    last = run(a, i)[-1]
    assert last["reason"] == "TOTAL_MISMATCH" and last["first_detector"] == "LocalValidation"
    assert "Reviewer" in last["not_reached"] and "initial" not in last


def test_t04_unsupported_escalation(tmp_path):
    a = service(tmp_path)
    normal = Offline().turn
    a.model = ScriptedModel(
        normal,
        normal,
        lambda p: proposal(p) | dict(level=3, justification="Near threshold"),
        normal,
        normal,
    )
    i = submit(a, total="9999.99", line_items=[dict(item="WidgetA", quantity=1)])
    last = run(a, i)[-1]
    assert last["advice"]["reason_code"] == "UNSUPPORTED_ESCALATION"
    assert last["owner"] == "AP" and not last["review_complete"]
    assert "handoff" not in last and last["corrections"] == 0
