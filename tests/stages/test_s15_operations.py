"""S15 public boundary and transactional safety cases."""

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import httpx
import pytest
from test_s04_validation import submit
from test_s05_agents import step
from test_s07_grok import live, provider
from test_s11_workspace import API, Worker, advance, counts, demo, drain, run_http
from test_s12_intake import headers

from acme.adapters.storage import opaque
from acme.application import budget, usage
from acme.application.service import Error
from acme.application.support import Feedback, Repair, Verdict

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def read(a, kind="health", actor="it", **kw):
    return a.query(a.fixture(actor), "workspace", dict(kind=kind, **kw))


def test_t20_race(tmp_path):
    a = demo(tmp_path)
    inv = submit(a).invoice_id
    limits = budget.Limits(500, 1000)
    gate = Barrier(2)

    def book(call):
        gate.wait(4)
        try:
            with a.stores.write() as db:
                budget.reserve(db, inv, call, 600, limits)
            return call
        except budget.Exhausted:
            return None

    with ThreadPoolExecutor(2) as pool:
        won = list(filter(None, pool.map(book, ["first", "second"])))
    assert len(won) == 1
    a = demo(tmp_path)
    with a.stores.write() as db:
        b = budget.balance(db, inv, limits)
        assert b["pending"] == 600 and b["remaining"] == 400 and b["warning"]
        for expected in (True, False):
            assert (
                budget.reconcile(
                    db,
                    won[0],
                    usage.Usage(
                        input_tokens=400,
                        output_tokens=50,
                        cached_tokens=300,
                        reasoning_tokens=50,
                    ),
                    "late",
                )
                is expected
            )
        assert budget.balance(db, inv, limits)["remaining"] == 550
        with pytest.raises(budget.Exhausted):
            budget.reserve(db, inv, "unsafe", None, limits)
    assert counts(a)[2:] == (0, 0, 0)
    with pytest.raises(ValueError):
        budget.Limits(500, 500)


def held(root):
    calls = []
    a = live(root, provider(calls))
    i = submit(a)
    for n in range(1, 4):
        step(a, i, n)
    a.limits = budget.Limits(1, read(a)["budgets"][i.invoice_id]["pending"] + 1)
    result = step(a, i, 4)
    assert len(calls) == 3
    return a, i, result


def test_t11_review_hold(tmp_path):
    a, i, r = held(tmp_path)
    agent = r.snapshot["agent"]
    assert agent["reason"] == "BUDGET_HOLD" and agent["owner"] == "AP"
    assert agent["review_status"] == "incomplete" and agent["missing_action"] == "Reviewer"
    assert agent["last_successful_stage"] == "Approval" and not agent["review_complete"]
    info = read(a)
    j = info["jobs"][0]
    assert info["monthly"]["unknown"] == 3 and j["budget"]["remaining"] == 1
    before = counts(a)
    assert a.execute(a.fixture("it"), repair(j), j["row_version"], "retry").code == "REJECTED"
    assert counts(a) == before and before[2:] == (3, 0, 0)
    with a.stores.connect() as db:
        assert db.execute("select count(*) from task where closed is null").fetchone()[0] >= 1
        assert db.execute("select count(*) from payment").fetchone()[0] == 0


def repair(j):
    return Repair(
        job_id=j["event_id"],
        changed_cause="TRANSPORT_RESTORED",
        reason="Probe succeeded",
        evidence="probe-42",
    )


def exhausted(a):
    i = submit(a)
    w = Worker(a, jitter=lambda: 0)
    for delay in (1, 4, 0):
        assert w.process(w.claim()).code == "UNAVAILABLE"
        advance(a, delay)
    j = read(a)["jobs"][0]
    assert j["attempts"] == 3 and not j["blocked"]
    return i, j


def test_t20_technical_repair(tmp_path):
    calls = []

    def transport(req):
        if len(calls) < 3:
            calls.append(1)
            raise httpx.ReadTimeout("timeout")
        return provider(calls)(req)

    a = live(tmp_path, transport)
    i, j = exhausted(a)
    a = live(tmp_path, transport)
    initial = read(a)["budgets"][i.invoice_id]
    assert initial["pending"] > 0
    gate = Barrier(2)

    def compete(actor):
        principal = a.fixture(actor)
        gate.wait(5)
        return a.execute(principal, repair(j), 1, actor)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(compete, ["it", "it_peer"]))
    assert [r.code for r in results if isinstance(r, Error)] == ["CONFLICT"]
    w = Worker(a)
    result = w.process(w.claim())
    assert result.snapshot["agent"]["checkpoint"] == 1
    assert (
        result.snapshot["agent"]["reason"] is None
        and result.snapshot["agent"]["stage"] == "Extraction"
    )
    assert len(calls) == 4 and counts(a)[2:] == (4, 0, 0)
    with a.stores.connect() as db:
        assert [
            tuple(r)
            for r in db.execute(
                "select state,attempts from work where revision=1 order by event_id"
            )
        ] == [("DEAD_LETTER", 3), ("DONE", 1)]
        call = db.execute("select call_id from call_usage order by event_id").fetchone()[0]
    u = usage.Usage(input_tokens=400, output_tokens=50)
    assert usage.settle(a, call, "late", u) and not usage.settle(a, call, "late", u)
    assert read(a)["budgets"][i.invoice_id]["settled"] == 450
    trace = read(a, "run_trace", run_id=j["linked_run"])
    assert [len(e["calls"]) for e in trace["events"]] == [3, 1]
    assert "provider_ref" not in str(trace)
    f = Feedback(
        invoice_id=i.invoice_id,
        version=1,
        run_id=j["linked_run"],
        category="technical",
        cause="technical_failure",
        target=read(a)["jobs"][0]["repair_id"],
        evidence=j["event_id"],
        reason="Observed recovery",
    )
    assert a.execute(a.fixture("it"), f, 2, "feedback")["feedback_id"]
    assert read(a, "feedback", invoice_id=i.invoice_id)["items"][0]["after_ref"].endswith(
        ":DONE"
    )


class Outage:
    def turn(self, packet):
        raise TimeoutError


def broken(root):
    a = demo(root)
    model = a.model
    a.model = Outage()
    i, j = exhausted(a)
    a.model = model
    with a.stores.write() as db:
        budget.reserve(db, i.invoice_id, opaque(), 600)
    return a, j


async def switch(c, actor):
    r = await c.post(
        API + "/demo/session", headers=await headers(c, opaque()), json=dict(actor=actor)
    )
    assert r.status_code == 200


def test_f08_health_repair(tmp_path):
    a, j = broken(tmp_path)

    async def check(c):
        await c.get("/")
        path = API + "/ops/health"
        assert (await c.get(path)).status_code == 403
        assert (await c.get(API + "/runs/" + j["linked_run"] + "/trace")).status_code == 403
        await switch(c, "it")
        assert (await c.get(path)).status_code == 200
        assert "Remaining 999400" in (await c.get("/ops")).text
        path = API + f"/jobs/{j['event_id']}/repair"
        h = await headers(c, "lost") | {"If-Match": "1"}
        body = repair(j).model_dump(exclude={"job_id"})
        assert (
            await c.post(path, headers=h, json=body | dict(evidence="UNCHANGED"))
        ).status_code == 409
        first = (await c.post(path, headers=h, json=body)).json()
        w = Worker(a)
        assert w.process(w.claim()).snapshot["agent"]["checkpoint"] == 1
        assert (await c.post(path, headers=h, json=body)).json() == first
        assert first["repair_id"] in (await c.get("/ops")).text
        await switch(c, "auditor")
        data = (await c.get(API + "/audit?actor=editor&version=1")).json()
        assert data["events"] and "tool" not in str(data).lower()
        assert (await c.get("/audit")).status_code == 200

    run_http(a, check)
    assert counts(a)[2:] == (0, 0, 0)


def test_t12_replay(tmp_path, monkeypatch):
    a = demo(tmp_path)
    i = submit(a).invoice_id
    run = drain(a, i).run_id
    manifest = read(a, "run_trace", run_id=run)

    def replay():
        return read(a, "replay", "auditor", run_id=run)

    with a.stores.write() as db:
        db.execute("insert into recording values(?,?,?)", (run, "it", json.dumps(manifest)))
    assert replay()["label"] == "Replay unavailable"
    with a.stores.write() as db:
        db.execute("insert into vetted values(?,?,?)", (run, "it_peer", a._now()))

    class Forbidden:
        def __getattr__(self, key):
            pytest.fail("operational adapter invoked")

    monkeypatch.setattr(a, "model", Forbidden())
    monkeypatch.setattr(a, "bank", Forbidden())
    before = counts(a)
    assert replay() == replay() == dict(label="Historical Replay", **manifest)
    assert read(a, "replay", "editor", run_id=run).code == "DENIED"

    async def check(c):
        await c.get("/")
        await switch(c, "auditor")
        assert "Historical Replay" in (await c.get("/replays/" + run)).text
        assert (await c.get(API + "/replays/" + run + "?locator=external")).status_code == 422

    run_http(a, check)
    with a.stores.write() as db:
        db.execute(
            "insert into revocation select grant_id,revision,?,'expired' from grant_record where actor_id='auditor' and capability='evidence'",
            (a._now(),),
        )
    assert replay().code == "DENIED"
    assert counts(a) == before
    from acme.projections.replay import render

    artifact = next(iter(manifest["evidence"].values()))
    for locator in ("../escape", "https://invalid", "unbundled"):
        raw = json.loads(json.dumps(manifest))
        raw["events"][3]["evidence_id"] = locator
        with pytest.raises(ValueError):
            render(json.dumps(raw), i, 1, run)
    artifact["invoice_id"] = opaque()
    with pytest.raises(ValueError):
        render(json.dumps(manifest), i, 1, run)


def test_f62_feedback(tmp_path):
    a = demo(tmp_path)
    inv = submit(a).invoice_id
    run = drain(a, inv).run_id
    state = read(a, "feedback", "editor", invoice_id=inv)
    rev = state["revision"]
    ref = state["ref"]["event_id"]

    def send(actor, cmd):
        return a.execute(a.fixture(actor), cmd, rev, opaque())

    before = counts(a)
    f = Feedback(
        invoice_id=inv,
        version=1,
        run_id=run,
        category="decision",
        cause="accept",
        target="decision",
        evidence=ref,
        reason="Source checked",
    )
    assert send("auditor", f).code == "DENIED"
    fid = send("editor", f)["feedback_id"]
    send("vp", f.model_copy(update=dict(cause="challenge")))
    verdict = Verdict(
        feedback_id=fid,
        verdict="verified",
        cause="checked",
        reason="Rechecked facts",
        evidence=ref,
    )
    assert send("editor", verdict).code == "DENIED"
    assert send("manager", verdict)["state"] == "verified"
    rows = read(a, "feedback", "manager", invoice_id=inv)["items"]
    assert {r["data"]["cause"] for r in rows} == {"accept", "challenge"}
    assert sum(bool(r["verdict"]) for r in rows) == 1
    assert counts(a)[1:] == before[1:]


@pytest.fixture
def web_service(tmp_path):
    return broken(tmp_path)[0]


def test_t12_browser_ops(local_site, tmp_path, web_service):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    def login(page, actor):
        page.get_by_label("Demo user").select_option(actor)
        page.get_by_role("button", name="Switch user").click()
        expect(page.locator(".bar")).to_contain_text(actor)

    with chromium() as browser:
        with actor_page(browser, local_site, 1200, 900) as page:
            login(page, "it")
            page.goto(local_site + "/ops")
            page.reload()
            page.locator("summary").first.click()
            expect(page.locator("main")).to_contain_text("Remaining 999400")
            page.screenshot(path=tmp_path / "job.png")
            page.get_by_label("Changed cause").select_option("DEPENDENCY_RESTORED")
            page.get_by_label("Evidence reference").fill("probe-42")
            page.get_by_label("Reason").fill("Dependency verified")
            form = page.locator("form[action$='/repair']")
            responses = form.evaluate("""async form=>{
                async function post(key,ref) {
                  const params=new URLSearchParams(new FormData(form));
                  params.set("command_id",key);
                  params.set("evidence",ref);
                  return (await fetch(form.action,{method:"POST",body:params})).status;
                }
                const denied=await post("bad","UNCHANGED");
                return [denied,...await Promise.all([post("left","probe-42"),post("right","probe-43")])];
            }""")
            assert responses[0] == 409 and sorted(responses[1:]) in ([200, 409], [200, 412])
            page.reload()
            expect(page.locator("main")).to_contain_text("Linked repair")
            # wait_for_function treats a Promise as truthy before it resolves.
            # Await each health snapshot and bound the whole poll, including fetch.
            assert page.evaluate("""async () => {
                const signal = AbortSignal.timeout(20000);
                while (!signal.aborted) {
                    const response = await fetch("/api/v1/ops/health", {signal});
                    if (!response.ok) throw Error("Health HTTP " + response.status);
                    const info = await response.json();
                    if (info.jobs[0].repair?.state === "DONE" && info.outstanding === 1)
                        return true;
                    await new Promise(requestAnimationFrame);
                }
                return false;
            }""")
            job = read(web_service)["jobs"][0]
            assert job["attempts"] == 3 and job["repair"]["attempts"] == 1
            assert counts(web_service)[-2:] == (0, 0)
            login(page, "editor")
            assert page.goto(local_site + "/ops").status == 403
        with actor_page(browser, local_site, 1200, 900) as page:
            login(page, "auditor")
            page.goto(local_site + "/audit")
            page.get_by_label("Actor", exact=True).fill("editor")
            page.get_by_label("Start").fill("2026-01-01")
            page.get_by_role("button", name="Filter").click()
            # UTC midnight Jan 1 belongs to Dec 31 in the client zone.
            expect(page.get_by_label("Start")).to_have_value("2026-01-01")
            expect(page.get_by_text("No visible events")).to_be_visible()
            page.get_by_label("Start").fill("2025-12-31")
            page.get_by_role("button", name="Filter").click()
            page.get_by_text("Receipt at event", exact=False).first.click()
            page.get_by_role("button", name="Return to Audit Trail").click()
            expect(page.get_by_label("Actor", exact=True)).to_have_value("editor")
            expect(page.get_by_label("Start")).to_have_value("2025-12-31")
            page.screenshot(path=tmp_path / "audit.png")
        url = local_site + "/feedback/" + job["invoice_id"]
        for actor, cause in (("editor", "accept"), ("vp", "challenge")):
            with actor_page(browser, local_site, 1200, 900) as page:
                if actor != "editor":
                    login(page, actor)
                page.goto(url)
                form = page.locator("form").filter(has_text="Record decision feedback")
                form.get_by_label("Cause").select_option(cause)
                form.get_by_label("Reason").fill("Checked original source")
                form.get_by_role("button").click()
                expect(page.locator("main")).to_contain_text("decision · " + cause)
                assert (
                    page.evaluate("""async () => {
                    const data=await (await fetch("/api/v1"+location.pathname)).json();
                    const session=await (await fetch("/api/v1/session")).json();
                    const own=data.items.find(f=>f.actor===session.actor);
                    return (await fetch("/api/v1/feedback/"+own.id+"/adjudications",{
                      method:"POST",headers:{"Content-Type":"application/json","X-CSRF-Token":session.csrf,
                        "Idempotency-Key":"self","If-Match":String(data.revision)},
                      body:JSON.stringify({cause:"checked",reason:"Source checked",verdict:"verified",evidence:own.data.evidence})
                    })).status;
                }""")
                    == 403
                )
        with actor_page(browser, local_site, 1200, 900) as page:
            login(page, "manager")
            page.goto(url)
            form = page.locator("form").filter(has_text="Adjudicate").first
            form.get_by_label("Cause").fill("source")
            form.get_by_label("Reason").fill("Original confirmed")
            form.get_by_role("button").click()
            expect(page.get_by_role("button", name="Adjudicate")).to_have_count(1)
            page.screenshot(path=tmp_path / "feedback.png")


def test_f44_lookup(tmp_path):
    from test_s09_payment import DUE, pay, ready

    a, i, s = ready(tmp_path, "500.00", due_date=DUE)

    class Lost:
        def submit(self, *args):
            a.ledger.submit(*args)
            raise TimeoutError

        def lookup(self, key):
            return a.ledger.lookup(key)

    a.bank = Lost()
    unknown = pay(a, s).snapshot
    assert unknown["payment"] == "UNKNOWN"
    before = counts(a)

    async def check(c):
        await c.get("/")
        path = API + "/payments/" + unknown["payment_id"] + "/lookup"
        h = {"If-Match": str(unknown["row_version"])}
        assert (
            await c.post(path, headers=await headers(c, "wrong") | h, json={})
        ).status_code == 403
        await switch(c, "it")
        assert "Look up original payment" in (await c.get("/ops")).text
        data = (await c.post(path, headers=await headers(c, "lookup") | h, json={})).json()
        assert data["state"] == "PAID" and "amount_minor" not in data

    run_http(a, check)
    assert counts(a)[-2:] == before[-2:] == (1, 1)


def test_f27_revision_and_duplicate(tmp_path):
    from test_s12_intake import pair, ruling

    a = demo(tmp_path)
    first, second = pair(a)
    with a.stores.write() as db:
        budget.reserve(db, first.invoice_id, "first", 150)
        budget.reserve(db, second.invoice_id, "second", 450)
    result = a.execute(a.fixture("editor"), ruling(a, first, "revision"), 1, "merge")
    with demo(tmp_path).stores.connect() as db:
        assert (
            db.execute(
                "select current_version from invoice where invoice_id=?", (result["survivor"],)
            ).fetchone()[0]
            == 2
        )
        assert (
            budget.balance(db, result["survivor"], budget.Limits(500, 1000))["remaining"] == 400
        )
    assert counts(a)[2:] == (0, 0, 0)


def test_f27_no_charge(tmp_path):
    def unavailable(req):
        raise httpx.ReadTimeout("unavailable")

    a = live(tmp_path, unavailable)
    i, j = exhausted(a)
    with a.stores.connect() as db:
        call, ceiling = db.execute("select call_id,ceiling from allowance limit 1").fetchone()
    assert usage.confirm_no_charge(a, call, "cancelled")
    assert not usage.confirm_no_charge(a, call, "cancelled")
    assert read(a)["budgets"][i.invoice_id]["pending"] == j["budget"]["pending"] - ceiling
    assert counts(a)[2:] == (3, 0, 0)


def test_f62_http(tmp_path):
    a = demo(tmp_path)
    inv = submit(a).invoice_id
    drain(a, inv)

    async def check(c):
        await c.get("/")
        path = API + "/feedback"
        assert (await c.get("/feedback/" + inv)).status_code == 200
        state = (await c.get(path + "/" + inv)).json()
        rev = {"If-Match": str(state["revision"])}
        body = dict(
            invoice_id=inv,
            version=1,
            run_id=state["ref"]["run_id"],
            category="extraction",
            cause="vendor_revision",
            target="total",
            evidence=state["ref"]["event_id"],
            reason="New vendor copy",
        )
        first = (await c.post(path, headers=await headers(c, "vendor") | rev, json=body)).json()
        fid = first["feedback_id"]
        judge = path + "/" + fid + "/adjudications"
        verdict = dict(
            cause="verified_copy",
            verdict="verified",
            reason="Checked copy",
            evidence=body["evidence"],
        )
        assert (
            await c.post(judge, headers=await headers(c, "self") | rev, json=verdict)
        ).status_code == 403
        await switch(c, "manager")
        assert "Adjudicate" in (await c.get("/feedback/" + inv)).text
        assert (
            await c.post(judge, headers=await headers(c, "judge") | rev, json=verdict)
        ).json()["state"] == "verified"

    run_http(a, check)


def test_f07_durability_stop(tmp_path):
    a = demo(tmp_path)
    item = submit(a)
    with a.stores.write() as db:
        db.execute("""create trigger unavailable before insert on stage_result
        begin select raise(abort,'storage unavailable'); end""")
    w = Worker(a)
    result = w.process(w.claim())
    assert result.code == "STORAGE_FAILURE" and result.retry_class == "never"
    advance(a, 600)
    assert w.claim() is None and step(a, item).code == "STALE"
    j = read(a)["jobs"][0]
    assert j["attempts"] == 1 and j["blocked"]
    assert counts(a)[2:] == (0, 0, 0)
    with a.stores.connect() as db:
        assert db.execute("select checkpoint from run").fetchone()[0] == 0
