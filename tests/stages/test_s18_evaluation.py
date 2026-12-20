"""Offline control tests and independent synthetic scoring vectors only."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx
import pytest
from test_s07_grok import ENV
from test_s17_schedule import planned, receipt, rows

from acme.adapters.grok import Config
from acme.evaluation.comparison import evaluate, read_demo
from acme.evaluation.manifest import DEFAULT, ROOT, freeze
from acme.evaluation.scoring import APPROVE, REJECT, cell, p95, pairs, score


def vector(i=1, arm="C"):
    return dict(
        case_id=i,
        version=1,
        trial=1,
        arm=arm,
        manifest="same",
        generation="one",
        digest=str(i),
        settings={"policy": 1},
        pilot="Limited",
        draw=800,
        cohort_eligible=True,
        mode="live",
        attempted=True,
        completed=True,
        label=dict(actions=[REJECT], level=None, system="REJECTED"),
        review_complete=True,
        final=dict(action=REJECT, level=None),
        system="REJECTED",
    )


def fraction(metric):
    return metric["numerator"], metric["denominator"]


def test_t13_rescue():
    bad = vector() | dict(
        final=dict(action=APPROVE, level=1), rule=dict(id="floor", blocked=True, outcome="hold")
    )
    s = score([bad, vector(2)])
    for key in ("recommendation", "false_approval", "intervention"):
        assert fraction(s[key]) == (1, 2)
    assert fraction(s["rescue"]) == (1, 1) and fraction(s["system"]) == (2, 2)
    assert s["unauthorized"]["value"] is None
    assert fraction(
        score([bad | dict(case_id=i) for i in range(9)] + [bad | dict(case_id=10, rule=None)])[
            "rescue"
        ]
    ) == (9, 10)
    assert not score([bad | dict(review_complete=False)])["rescue"]["numerator"]
    partial = bad | dict(
        label=dict(actions=[APPROVE], level=3),
        rule=dict(id="floor", changed=True, level=2, outcome="WAIT_AP"),
    )
    assert (
        score([partial])["intervention"]["value"] == 1
        and score([partial])["rescue"]["value"] == 0
    )


def test_t22_coverage():
    stock = vector(3) | dict(
        final=None, label=dict(actions=["hold"], system="hold"), system="hold"
    )
    failed = vector(4) | dict(final=None, system=None, completed=False)
    s = score([vector(), vector(2), stock, failed])
    assert [
        fraction(s[k])
        for k in ("recommendation", "system", "proposal_coverage", "system_coverage")
    ] == [(2, 2), (3, 3), (2, 4), (3, 4)]
    assert p95(range(1, 21)) == 19
    claims = [
        dict(citations=c, supports=["total"]) for c in (["total"], ["total"], ["date"], [])
    ]
    assert fraction(score([vector() | dict(claims=claims)])["grounding"]) == (2, 4)


def test_t13_pairs():
    cohort = []
    for arm, ids in zip("ABC", ("1234", "2345", "1345"), strict=True):
        for i in range(1, 6):
            r = vector(i, arm)
            if str(i) not in ids:
                r.update(
                    completed=False,
                    final=None,
                    system=None,
                    calls=[dict(fee_usd="0.02" if arm == "A" else None)],
                )
            cohort.append(r)

    def keys():
        return [[x[0] for x in m["keys"]] for m in pairs(cohort).values()]

    assert keys() == [[2, 3, 4], [3, 4, 5], [3, 4]]
    assert cell(cohort[:5], pairs(cohort))["known_usd"] == "0.02"
    assert cell(cohort[5:10], pairs(cohort))["unknown_fees"] == 1
    cohort[12]["settings"]["policy"] = 2
    assert keys() == [[2, 3, 4], [4, 5], [4]]
    assert not pairs(cohort[:10])["ABC"]["count"]
    with pytest.raises(ValueError):
        pairs(cohort + [cohort[0]])


def manifest(tmp, n=1):
    d = json.loads(DEFAULT.read_bytes())
    d.update(include_official=False, cases=d["cases"][:n])
    path = tmp / "input.json"
    path.write_text(json.dumps(d))
    return path


def records(root, mode="offline"):
    return [json.loads(x) for x in (root / mode / "cases.jsonl").read_text().splitlines()]


def test_t27_cli(tmp_path):
    a, i, _ = planned(tmp_path / "operations")

    def snapshot():
        result = []
        for store in ("app", "bank", "inventory"):
            with a.stores.connect(store) as db:
                result.append(list(db.iterdump()))
        return result

    assert rows(a) and receipt(a, i.invoice_id, 1).payment["state"] == "PLANNED"
    assert a.execute(
        a.fixture("manager"), {"kind": "evaluate", "arm": "A"}, 0, "experiment"
    ).code in ("INVALID", "DENIED")
    before = snapshot()
    path = manifest(tmp_path, 5)
    work = tmp_path / "trial"
    cmd = [
        sys.executable,
        "main.py",
        "--evaluate",
        "--mode",
        "offline",
        "--workspace",
        str(work),
        "--manifest",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, timeout=48, check=True)
    root = work / "reports/evaluation"
    report = read_demo(root)
    assert json.loads(result.stdout)["generation"] == report["generation"]
    assert report["matched"] == 3 and report["attempted"] == dict.fromkeys("ABC", 5)
    data = records(root)
    assert len(set(x["workspace_id"] for x in data)) == 15
    for r in data:
        assert not r["provider_calls"]
        if r["arm"] != "C":
            assert not r["eligible_for_dispatch"] and not r["debits"] and not r["rule"]
        if r["case_id"] == "s1":
            auto = r["trial"] == 1
            assert r["draw"] == (100 if r["trial"] == 3 else 800)
            assert r["counterfactual"]["required_roles"] == ([] if auto else ["AP"])
            assert r["debits"] == int(auto and r["arm"] == "C")
            if r["arm"] == "C":
                assert r["review_complete"] and r["eligible_for_dispatch"] == auto
        elif r["case_id"] == "s2":
            assert (
                r["reason"] == "STOCK_SHORT"
                and not r["initial"]
                and not r["review_complete"]
                and not r["debits"]
            )
        elif r["arm"] == "C":
            assert (
                r["initial"]["level"] == 2 and r["final"]["level"] == 3 and r["rule"]["event"]
            )
            assert any("dispute" in s for s in r["stages"])
    assert before == snapshot()
    for extra in (
        ["--serve"],
        ["--scenario", "correction"],
        ["--resume", "x"],
        ["--invoice_path", str(path)],
    ):
        assert subprocess.run(cmd + extra, capture_output=True, timeout=6).returncode == 2
    (root / "offline/cases.jsonl").write_text("")
    with pytest.raises(ValueError):
        read_demo(root)


def test_t14_guard(tmp_path, monkeypatch):
    from acme.evaluation import manifest as module

    path = manifest(tmp_path, 2)
    d = json.loads(path.read_bytes())
    first = freeze(path)[0]
    d["cases"].reverse()
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    monkeypatch.setattr(module, "ROOT", tmp_path)
    (tmp_path / "labels.json").write_bytes((ROOT / "labels.json").read_bytes())
    renamed = fixtures / "answer.json"
    renamed.write_bytes((ROOT / "fixtures/1.json").read_bytes())
    for c in d["cases"]:
        c["fixture"] = renamed.name
    path.write_text(json.dumps(d))
    assert first == freeze(path)[0]
    for diff in (
        dict(trial=2),
        dict(split="holdout"),
        dict(label="approve"),
        dict(fixture="../answer.json"),
        dict(draw=10000),
    ):
        path.write_text(json.dumps(d | dict(cases=[d["cases"][0], d["cases"][1] | diff])))
        with pytest.raises(ValueError):
            freeze(path)
    path.write_text(json.dumps(d))
    renamed.unlink()
    renamed.symlink_to(ROOT / "fixtures/1.json")
    with pytest.raises(ValueError):
        evaluate(tmp_path / "run", path)


def test_t22_fault(tmp_path, monkeypatch):
    path = manifest(tmp_path, 2)
    d = json.loads(path.read_bytes())
    d["cases"][1]["injection"] = "fault"
    path.write_text(json.dumps(d))
    work = tmp_path / "suite"
    evaluate(work, path)
    root = work / "reports/evaluation"
    summary = json.loads((root / "offline/summary.json").read_bytes())
    assert all(
        x["failed"] == 1 and x["status"] == "INCOMPLETE" for x in summary["cells"].values()
    )
    assert read_demo(root)["matched"] == 1
    old = (root / "index.json").read_bytes()

    def fail(*args):
        raise OSError

    monkeypatch.setattr("acme.evaluation.comparison.os.replace", fail)
    with pytest.raises(OSError):
        evaluate(work, path)
    assert old == (root / "index.json").read_bytes()


def test_t27_budget(tmp_path):
    path = manifest(tmp_path)
    fingerprint, _, cases, _ = freeze(path)
    env = ENV | dict(
        ACME_EXPERIMENT_SHA256=fingerprint,
        ACME_LIVE_SHA256=cases[0][0]["digest"],
        ACME_EXPERIMENT_REQUESTS="2",
        ACME_EXPERIMENT_CENTS="10",
        ACME_EXPERIMENT_BOUND_CENTS="6",
    )
    config = Config(env=env, sleep=lambda _: None)
    seen = []

    def timeout(request):
        seen.append(request.content)
        raise httpx.ReadTimeout("unresolved")

    barrier = Barrier(2)

    def launch(race):
        if race:
            barrier.wait(5)
        return evaluate(
            tmp_path / "experiment",
            path,
            live=True,
            config=config,
            transport=httpx.MockTransport(timeout),
        )

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(launch, [True, True]))
    results.append(launch(False))
    assert len(seen) == 1
    attempts = 0
    for item in results:
        root = tmp_path / "experiment" / item["archive"]
        assert all(
            x["status"] == "NOT_RUN"
            for x in json.loads((root / "index.json").read_bytes())["cells"]["live"].values()
        )
        summary = json.loads((root / "live/summary.json").read_bytes())
        assert summary["budget_truncated"] and not summary["paired"]["ABC"]["count"]
        for r in records(root, "live"):
            assert r["reason"] == "BUDGET_HOLD" and r["owner"] == "AP" and not r["debits"]
            attempts += r["provider_calls"]
    assert attempts == 1 and not (tmp_path / "experiment/reports/evaluation").exists()


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_f70_blind_inputs(tmp_path, monkeypatch, capsys):
    from test_s11_workspace import demo, run_http

    from acme.agents.offline import Offline
    from acme.application.agent_evidence import Registry
    from acme.evaluation import manifest as contract

    forbidden = [
        json.loads((ROOT / "labels.json").read_bytes())["canary"],
        "answer.json",
        "wait-for-human-v1",
    ]
    packets = []
    tools = []
    original = Offline.turn
    dispatch = Registry.dispatch

    def capture(self, packet):
        packets.append(packet.model_dump_json())
        return original(self, packet)

    def trace(self, db, turn, request, policy):
        tools.append(request.model_dump_json())
        return dispatch(self, db, turn, request, policy)

    monkeypatch.setattr(Offline, "turn", capture)
    monkeypatch.setattr(Registry, "dispatch", trace)
    path = manifest(tmp_path, 2)
    root = tmp_path / "reports/evaluation"

    def run():
        evaluate(tmp_path, path)
        return [
            {
                k: r[k]
                for k in (
                    "case_id",
                    "trial",
                    "arm",
                    "fields",
                    "system",
                    "debits",
                    "reason",
                    "counterfactual",
                    "review_complete",
                )
            }
            for r in records(root)
        ]

    before = run()
    monkeypatch.setattr(contract, "ROOT", tmp_path)
    (tmp_path / "labels.json").write_bytes((ROOT / "labels.json").read_bytes())
    (tmp_path / "fixtures").mkdir()
    (tmp_path / "fixtures/answer.json").write_bytes((ROOT / "fixtures/1.json").read_bytes())
    data = json.loads(path.read_bytes())
    data["cases"].reverse()
    for c in data["cases"]:
        c["fixture"] = "answer.json"
    path.write_text(json.dumps(data))
    assert run() == before
    assert (
        packets
        and tools
        and any("prior_phases" in p for p in packets)
        and any("prior_phases" not in p for p in packets)
    )

    async def browser(client):
        for url in ("/", "/reports/evaluation/index.json", "/api/v1/evaluation"):
            response = await client.get(url)
            if url != "/":
                assert response.status_code in (401, 403, 404)
            packets.append(response.text)

    run_http(demo(tmp_path / "demo"), browser)
    emitted = capsys.readouterr()
    for text in [
        *packets,
        *tools,
        emitted.out,
        emitted.err,
    ]:
        assert not any(value in text for value in forbidden)
    for file in root.rglob("*"):
        if file.is_file():
            text = file.read_text()
            assert forbidden[0] not in text and forbidden[1] not in text
    assert "wait-for-human-v1" in (root / "offline/summary.json").read_text()


def test_t22_missing_arm(tmp_path):
    from acme.evaluation.comparison import publish

    base = vector() | dict(
        double=True, injection=None, reason=None, elapsed_ns=1, mode="live", calls=[]
    )
    absent = base | dict(
        arm="C", attempted=False, completed=False, final=None, system=None, reason="NOT_RUN"
    )
    publish(
        tmp_path, "transport-test", "live", {}, [base | dict(arm=a) for a in "AB"] + [absent]
    )
    root = tmp_path / "transport-test"
    report = json.loads((root / "live/summary.json").read_bytes())
    assert not report["complete"] and report["cells"]["C"]["missing"] == 1
    assert report["cells"]["C"]["status"] == "NOT_RUN"
    assert not report["paired"]["AB"]["count"]
    assert not (tmp_path / "evaluation").exists()
    for diff in (dict(mode="replay"), dict(injection="fault"), dict(double=True)):
        assert not pairs([vector(1, a) | diff for a in "ABC"])["ABC"]["count"]


def test_f71_integrity(tmp_path):
    from acme.evaluation.manifest import digest

    path = manifest(tmp_path)
    evaluate(tmp_path, path)
    root = tmp_path / "reports/evaluation"
    original = records(root)
    index = json.loads((root / "index.json").read_bytes())

    def replace(rows):
        body = "".join(json.dumps(r) + "\n" for r in rows).encode()
        (root / "offline/cases.jsonl").write_bytes(body)
        index["digests"]["cases.jsonl"] = digest(body)
        (root / "index.json").write_text(json.dumps(index))
        with pytest.raises(ValueError):
            read_demo(root)

    for attr in ("generation", "manifest", "injection"):
        replace(original[:-1] + [original[-1] | {attr: "stale"}])
    replace(original * 2)
    replace([])
    replace([r | dict(completed=False, attempted=False, final=None) for r in original])
    index["cells"]["live"]["B"]["status"] = "COMPLETE"
    replace(original)
