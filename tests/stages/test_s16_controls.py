from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_s03_intake import send, service
from test_s04_validation import bill, snapshot, submit
from test_s05_agents import scalar, step
from test_s07_grok import live, provider
from test_s08_approval import act, ready, start
from test_s09_payment import DUE, journal, open_at, pay
from test_s11_workspace import API, Worker, counts, run_http
from test_s12_intake import headers
from test_s15_operations import read, switch

from acme.adapters.storage import opaque
from acme.application.bootstrap import Profile
from acme.application.controls import Change, Pause, Resume, Review
from acme.application.operations import TaskEvent

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def do(a, actor, cmd, rev=0, key=None):
    return a.execute(a.fixture(actor), cmd, rev, key or opaque())


def propose(a, rev=0, actor="manager", area="business", **diff):
    return do(a, actor, Change(area=area, diff=diff, reason="Finance review"), rev)


def verdict(p, **kw):
    return Review(
        proposal_id=p["id"],
        area=p["area"],
        reason="Checked records",
        verdict="approve",
        evidence=p.get("evidence"),
        **kw,
    )


def activate(a, rev=0, **diff):
    p = propose(a, rev, **diff)
    result = do(a, "vp", verdict(p), rev)
    assert result["revision"] == rev + 1
    return result


def test_t19_floor(tmp_path):
    a, i, s = ready(tmp_path)
    p = propose(a, l2_ceiling=10000000)
    assert do(a, "manager", verdict(p)).code == "DENIED"
    assert snapshot(a, i)["approval"] == s["approval"]
    assert do(a, "vp", verdict(p))["status"] == "ACTIVE"
    r = snapshot(a, i)
    assert (
        r["approval"]["effective"] == 3
        and r["approval"]["round_id"] != s["approval"]["round_id"]
    )
    assert act(a, r)["approval"]["state"] == "WAIT_VP"
    new = submit(
        a,
        key="two",
        invoice_number="0089",
        total="15000.00",
        line_items=[dict(item="WidgetA", quantity=1)],
    )
    from test_s05_agents import agent

    from acme.application.approval import Authorize

    for n in range(1, 21):
        event = agent(a, new, n, key="new" + str(n))
        if event["reason"]:
            break
    result = do(
        a,
        "editor",
        Authorize(invoice_id=new.invoice_id, version=1, run_id=event["run_id"]),
        n + 1,
    )
    assert result.snapshot["approval"]["effective"] == 2
    assert propose(a, l2_ceiling=1000000).code == "STALE"
    assert not journal(a)


def test_t11_race(tmp_path):
    a = service(tmp_path)
    proposals = [
        propose(a, actor=name, sample_rate=rate)
        for name, rate in (("manager", 500), ("vp", 1000))
    ]
    gate = Barrier(2)

    def review(pair):
        gate.wait(5)
        return do(a, pair[0], verdict(pair[1]))

    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(review, zip(("vp", "manager"), proposals, strict=True)))
    assert sorted(x["status"] if isinstance(x, dict) else x.code for x in answers) == [
        "ACTIVE",
        "STALE",
    ]
    p = propose(a, 1, buffer_days=3)
    assert do(a, "vp", verdict(p), 1)["status"] == "PENDING_CALENDAR"
    assert read(a, "settings", "manager")["business"]["current"]["buffer_days"] == 0
    assert counts(a)[1:] == (0, 0, 0, 0)


@pytest.mark.parametrize(
    "pilot,cohort,reason",
    [
        ("Limited", "S05", None),
        ("Limited", "S01", "OUTSIDE_COHORT"),
        ("Assisted", "S05", "PILOT_REVIEW"),
    ],
    ids=["inside", "outside", "assisted"],
)
def test_t27_cohort(tmp_path, monkeypatch, pilot, cohort, reason):
    monkeypatch.setattr("acme.application.approval.secrets.randbelow", lambda n: 800)
    a = service(tmp_path)
    activate(a, pilot=pilot, cohort=cohort, sample_rate=500)
    i = submit(a, total="500.00", line_items=[dict(item="WidgetA", quantity=1)])
    s = start(a, i).snapshot
    original = s["approval"]
    assert original["draw"] == 800 and not original["sampled"]
    if reason:
        assert original["state"] == "WAIT_AP" and reason in original["reasons"]
    else:
        assert original["state"] == "AUTO_APPROVED"
        planned = pay(a, s).snapshot
    activate(a, 1, sample_rate=1000)
    now = snapshot(a, i)
    assert (
        now["approval"]["state"] == "WAIT_AP" and "SAMPLE_REVIEW" in now["approval"]["reasons"]
    )
    assert now["approval"]["draw"] == 800
    if reason:
        assert reason in now["approval"]["reasons"]
    else:
        assert now["payment_id"] == planned["payment_id"] and now["attempts"] == 0
        assert pay(a, now).code == "STALE"
    assert not journal(a)


def test_t19_incidents(tmp_path):
    a, i, s = ready(tmp_path, "500.00", due_date="2026-01-02")
    plan = pay(a, s).snapshot
    pause = Pause(reason="Incident one")
    first = do(a, "it", pause, key="first")
    assert first == do(a, "it", pause, key="first") and first["revision"] == 1
    a = open_at(tmp_path, 86400)
    assert Worker(a).claim() is None and pay(a, plan).code == "STALE" and not journal(a)
    request = Resume(reason="Investigated", evidence="ticket-A")
    old = do(a, "it", request, 1)
    assert do(a, "it", verdict(old), 1).code == "DENIED"
    assert do(a, "it_peer", Pause(reason="Incident two"), 1)["revision"] == 2
    assert do(a, "it_peer", verdict(old), 1).code == "STALE"
    current = do(a, "it", request, 2)
    assert (
        do(a, "it_peer", verdict(current).model_copy(update={"evidence": "wrong"}), 2).code
        == "STALE"
    )
    assert do(a, "it_peer", verdict(current), 2)["status"] == "RESUMED"
    assert pay(a, plan).snapshot["payment"] == "PAID"
    assert do(a, "it", pause, 2)["revision"] == 3 and len(journal(a)) == 1
    assert snapshot(a, i)["payment"] == "PAID"
    req = do(a, "it", request, 3)
    with a.stores.write() as db:
        db.execute(
            "insert into revocation select grant_id,revision,?,'removed' from grant_record where actor_id='it_peer' and capability='operate'",
            (a._now(),),
        )
    assert do(a, "it_peer", verdict(req), 3).code == "DENIED"
    assert read(a, "settings")["operate"]["current"]


def test_t11_http(tmp_path):
    a = service(tmp_path)

    async def check(c):
        await c.get("/")

        async def post(path, data, rev=0, key=None):
            return await c.post(
                API + path,
                headers=await headers(c, key or opaque()) | {"If-Match": str(rev)},
                json=data,
            )

        await switch(c, "manager")
        path = "/settings/changes"
        body = dict(area="business", reason="Review")
        for diff in (dict(l1_ceiling=1000000), dict(sample_rate=10001), dict(buffer_days=-1)):
            assert (await post(path, body | dict(diff=diff))).status_code == 422
        assert scalar(a, "select count(*) from control_log") == 0
        payload = body | dict(diff=dict(sample_rate=500))
        pid = (await post(path, payload)).json()["id"]
        assert (
            await post(path + "/" + pid + "/review", body | dict(verdict="approve"))
        ).status_code == 403
        assert "Business configuration" in (await c.get("/settings")).text
        assert set((await c.get(API + "/settings/changes")).json()) == {"business"}
        await switch(c, "it")
        assert (await post(path, payload)).status_code == 403
        pause = "/automation/pause"
        data = dict(reason="Incident")
        for _ in range(2):
            assert (await post(pause, data, key="once")).json()["revision"] == 1
        request = "/automation/resume-requests"
        rid = (await post(request, data | dict(evidence="ok"), 1)).json()["id"]
        assert (await post(pause, data, 1)).json()["revision"] == 2
        await switch(c, "it_peer")
        assert (
            await post(
                request + "/" + rid + "/review",
                data | dict(evidence="ok", verdict="approve"),
                1,
            )
        ).status_code == 412
        assert "Stale revision" in (await c.get("/settings")).text
        assert "Automation paused" in (await c.get("/")).text
        await switch(c, "auditor")
        assert (
            sum(
                e["action"] == "operate.pause"
                for e in (await c.get(API + "/audit")).json()["events"]
            )
            == 2
        )

    run_http(a, check)


def test_t12_shadow(tmp_path):
    a = service(tmp_path, Profile.PILOT)
    result = send(
        a,
        bill(total="500.00", line_items=[dict(item="WidgetA", quantity=1)]),
        "original.json",
        actor="manager",
    )
    assert result["id"] and counts(a) == (0, 0, 0, 0, 0)
    for table in ("invoice", "approval_round", "payment", "work", "task"):
        assert not scalar(a, "select count(*) from " + table)
    assert scalar(a, "select json_array_length(result) from assessment") >= 4

    async def check(c):
        page = await c.get("/")
        assert (
            "Synthetic Supply" in page.text
            and "recommend_approval" not in page.text
            and "Demo user" not in page.text
        )
        url = API + "/assessments/" + result["id"]
        assert set((await c.get(url)).json()) == {
            "original",
            "id",
            "inventory",
            "policy",
            "version",
            "revision",
            "evidence",
        }
        assert (await c.get(url + "/comparison")).status_code in (403, 404)
        for path in (
            "/audit",
            "/ops",
            "/tasks",
            "/invoices",
            "/replays/copied",
            API + "/invoices/copied/versions/1/receipt",
            API + "/session",
        ):
            response = await c.get(path)
            assert response.status_code == 403 and "Synthetic Supply" not in response.text
        assert (await c.post(API + "/demo/session")).status_code == 403

    run_http(a, check)


def test_t27_due_hold(tmp_path):
    from hashlib import sha256

    from test_s07_grok import ENV

    env = ENV | dict(ACME_LIVE_SHA256=sha256(bill(due_date=DUE)).hexdigest())
    calls = []
    a = live(tmp_path, provider(calls), env=env)
    i = submit(a, due_date=DUE)
    for n in range(1, 4):
        step(a, i, n)
    hard = read(a)["budgets"][i.invoice_id]["pending"] + 1
    p = propose(a, actor="it", area="technical", soft=1, hard=hard)
    assert do(a, "it_peer", verdict(p))["status"] == "ACTIVE"
    s = step(a, i, 4).snapshot
    assert s["due_date"] == DUE and s["agent"]["reason"] == "BUDGET_HOLD"
    t = read(a, "tasks", "editor")["items"][0]
    assert t["handoff"]["usage"]["remaining"] == 1
    cmd = TaskEvent(
        task_id=t["task_id"],
        action="handoff",
        case_id="EXT-42",
        reason="Await external disposition",
    )
    assert do(a, "editor", cmd, t["revision"])["case_id"] == "EXT-42"
    activate(a, pilot="Expanded", cohort="all")
    a = live(tmp_path, provider(calls), env=env)
    assert Worker(a).claim() is None and len(calls) == 3
    assert "approval" not in snapshot(a, i) and not scalar(a, "select count(*) from payment")
    assert counts(a)[2:] == (3, 0, 0)


@pytest.fixture
def web_service(tmp_path, request):
    if getattr(request, "param", None) == "blind":
        a = service(tmp_path / "blind", Profile.PILOT)
        assert send(a, bill(), "source.json", actor="manager")["id"]
        return a
    a = service(tmp_path / "browser")
    a.model = None
    assert step(a, submit(a)).snapshot["agent"]["reason"] == "MODEL_UNAVAILABLE"
    return a


def test_f58_browser(local_site, tmp_path, web_service):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    def login(page, name):
        page.get_by_label("Demo user").select_option(name)
        page.get_by_role("button", name="Switch user").click()
        expect(page.locator(".bar")).to_contain_text(name)
        page.goto(local_site + "/settings")

    def action(page, label, reason, **values):
        form = page.locator("form").filter(
            has=page.get_by_role("button", name=label, exact=True)
        )
        form.get_by_label("Reason").fill(reason)
        for field, value in values.items():
            form.get_by_label(field).fill(value)
        form.get_by_role("button", name=label, exact=True).click()

    with chromium() as browser:
        with (
            actor_page(browser, local_site, 1280, 920) as maker,
            actor_page(browser, local_site, 1280, 920) as checker,
        ):
            login(maker, "manager")
            maker.get_by_label("Setting", exact=True).select_option("l2_ceiling")
            action(
                maker, "Propose change", "Revised threshold", **{"Proposed value": "10000000"}
            )
            expect(maker.get_by_text("Approve change")).to_have_count(0)
            login(checker, "vp")
            expect(checker.locator("article").first).to_contain_text("10000000")
            checker.screenshot(path=tmp_path / "policy.png", full_page=True)
            action(checker, "Approve change", "Validated")
            expect(checker.locator("main")).to_contain_text("Effective revision 1")
            login(maker, "it")
            action(maker, "Pause automation", "First outage")
            action(maker, "Request resume", "Restored", **{"Recovery evidence": "ticket-12"})
            login(checker, "it_peer")
            expect(checker.locator("main")).to_contain_text("Review resume")
            action(maker, "Pause automation", "Second outage")
            with checker.expect_response(lambda r: r.url.endswith("/review")) as reply:
                action(checker, "Approve resume", "Verified")
            assert reply.value.status == 412
            checker.goto(local_site + "/settings")
            checker.reload()
            expect(checker.locator("main")).to_contain_text("Automation paused · Revision 2")
            expect(checker.locator("main")).to_contain_text("Stale revision")
            checker.screenshot(path=tmp_path / "pause.png", full_page=True)
        with actor_page(browser, local_site, 1280, 920) as ap:
            ap.goto(local_site + "/tasks")
            action(
                ap, "Record handoff", "Investigating", **{"External case reference": "EXT-19"}
            )
            expect(ap.locator("main")).to_contain_text("EXT-19")
            ap.screenshot(path=tmp_path / "handoff.png", full_page=True)
    assert counts(web_service)[-2:] == (0, 0)


def test_f39_reject(tmp_path):
    a = service(tmp_path)
    a.model = None
    item = submit(a)
    assert step(a, item).snapshot["agent"]["reason"] == "MODEL_UNAVAILABLE"
    task = read(a, "tasks", "editor")["items"][0]
    cmd = TaskEvent(task_id=task["task_id"], action="reject", reason="No verification")
    assert do(a, "manager", cmd, 1).code == "DENIED"
    assert do(a, "editor", cmd, 1)["action"] == "reject"
    assert snapshot(a, item)["workflow"] == "CLOSED"
    assert Worker(a).claim() is None and counts(a)[2:] == (0, 0, 0)


@pytest.mark.parametrize("first", [0, 1], ids=["pause-first", "send-first"])
def test_f42_order(tmp_path, first):
    from threading import Event

    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    planned = pay(a, s, "plan").snapshot
    gate = Barrier(2, timeout=8)
    done = Event()

    def run(index):
        peer = service(tmp_path)
        gate.wait()
        if index != first:
            assert done.wait(8)
        answer = pay(peer, planned) if index else do(peer, "it", Pause(reason="Bank offline"))
        done.set()
        return answer

    with ThreadPoolExecutor(2) as pool:
        pause, dispatch = pool.map(run, [0, 1])
    assert pause["revision"] == 1
    reopened = service(tmp_path)
    if first:
        assert dispatch.snapshot["payment"] == "PAID"
    else:
        assert dispatch.code == "STALE" and pay(reopened, planned).code == "STALE"
    assert (
        len(journal(reopened)) == first
        and snapshot(reopened, i)["payment_id"] == planned["payment_id"]
    )


def test_t25_governed(tmp_path):
    a, i, s = ready(tmp_path, due_date=DUE)
    plan = pay(a, act(a, act(a, s), "VP"), "plan").snapshot
    target = dict(beneficiary="approver", capability="approve_ap")
    assert (
        propose(a, beneficiary="manager", capability="approve_ap", operation="grant").code
        == "DENIED"
    )
    activate(a, **target, operation="revoke")
    activate(a, 1, **target, operation="grant")
    fresh = snapshot(a, i)
    assert fresh["approval"]["state"] == "WAIT_AP" and fresh["approval"]["decisions"] == []
    assert pay(a, fresh).code == "STALE" and not journal(a)
    final = pay(a, act(a, act(a, fresh, key="fresh"), "VP", key="fresh-vp")).snapshot
    assert final["payment"] == "PAID" and final["payment_id"] == plan["payment_id"]
    assert len(journal(a)) == 1


def test_f37_validation(tmp_path):
    a = service(tmp_path)
    assert propose(a, actor="it", area="technical", soft=1000, hard=1000).code == "INVALID"
    assert propose(a, actor="it", area="technical", sla_hours=12)["status"] == "ACTIVE"
    p = propose(a, risk=2)
    assert (
        do(a, "vp", verdict(p).model_copy(update={"verdict": "reject"}))["status"] == "REJECTED"
    )
    assert read(a, "settings", "manager")["business"]["current"]["risk"] == 1
    assert do(a, "vp", verdict(p)).code == "STALE"
    activate(a, risk=3)
    activate(a, 1, risk=1)
    assert read(a, "settings", "manager")["business"]["revision"] == 2
    assert counts(a)[1:] == (0, 0, 0, 0)


def test_f39_restored(tmp_path):
    from test_s15_operations import held

    a, i, r = held(tmp_path)
    t = read(a, "tasks", "editor")["items"][0]
    cmd = TaskEvent(
        task_id=t["task_id"], action="resume_review", reason="Checked reconciliation"
    )
    assert do(a, "editor", cmd, t["revision"]).code == "STALE"
    with a.stores.connect() as db:
        calls = [x[0] for x in db.execute("select call_id from allowance")]
    from acme.application.usage import confirm_no_charge

    for call in calls:
        assert confirm_no_charge(a, call, "confirmed-" + call)
    assert do(a, "editor", cmd, t["revision"])["action"] == "resume_review"
    assert snapshot(a, i)["agent"]["reason"] is None
    for n in (6, 7):
        result = step(a, i, n)
    assert result.snapshot["agent"]["review_complete"]
    assert counts(a)[2:] == (5, 0, 0)


def test_f39_investigation(web_service):
    a = web_service
    task = read(a, "tasks", "editor")["items"][0]
    cmd = TaskEvent(
        task_id=task["task_id"],
        action="external_payment",
        case_id="BANK-99",
        reason="Unconfirmed",
    )
    assert do(a, "editor", cmd, 1)["revision"] == 2
    from acme.agents.offline import Offline

    a.model = Offline()
    assert (
        do(a, "editor", cmd.model_copy(update=dict(action="resume_review")), 2).code == "STALE"
    )
    assert (
        read(a, "session")["settlement_incidents"][0]["incident"] == "EXTERNAL_PAYMENT_REPORTED"
    )
    do(a, "it", Pause(reason="Investigation"))
    req = do(a, "it", Resume(reason="Other cases cleared", evidence="PROBE"), 1)
    assert do(a, "it_peer", verdict(req), 1)["status"] == "RESUMED"
    assert Worker(a).claim() is None and counts(a)[2:] == (0, 0, 0)
    assert read(a, "tasks", "editor")["open"] == 1


def test_f37_upgrade(tmp_path, monkeypatch):
    from acme.adapters.storage import MIGRATIONS

    with monkeypatch.context() as patch:
        patch.setitem(MIGRATIONS, "app", MIGRATIONS["app"][:12])
        a, i, s = ready(tmp_path)
    b = service(tmp_path)
    assert snapshot(b, i)["approval"] == s["approval"]
    activate(b, l2_ceiling=10000000)
    assert snapshot(b, i)["approval"]["versions"] == [0, 1]
    assert not journal(b)


def test_f58_return(tmp_path):
    from test_s11_workspace import ORIGIN

    a, i, s = ready(tmp_path)

    async def check(c):
        await c.get("/")
        await switch(c, "auditor")
        response = await c.get(
            f"/invoices/{i.invoice_id}/versions/1/receipt",
            headers={"Referer": ORIGIN + "/audit?actor=editor&start=2026-01-01"},
        )
        assert response.status_code == 200 and 'action="/audit"' in response.text
        assert (
            'name="actor" value="editor"' in response.text
            and 'name="start" value="2026-01-01"' in response.text
        )
        assert (await c.get(API + "/settings")).status_code == 403

    run_http(a, check)


def test_f38_worker(tmp_path):
    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    plan = pay(a, s, "plan").snapshot
    w = Worker(a)
    lease = w.claim()
    assert lease.job["stage"] == "resume"
    do(a, "it", Pause(reason="Stop"))
    assert w.process(lease).code == "PAUSED" and not journal(a)
    request = do(a, "it", Resume(reason="Checked", evidence="log"), 1)
    assert do(a, "it_peer", verdict(request), 1)["status"] == "RESUMED"
    assert w.process(w.claim()).snapshot["payment_id"] == plan["payment_id"]
    assert len(journal(a)) == 1


@pytest.mark.parametrize("web_service", ["blind"], indirect=True, ids=["original-only"])
def test_t12_browser_blind(web_service, local_site, tmp_path):
    from tools.browser import actor_page, chromium

    with chromium() as browser, actor_page(browser, local_site, 1200, 900) as page:
        text = page.content()
        assert "Synthetic Supply" in text and "recommend_approval" not in text
        assert not page.locator("button,select,input,form").count()
        link = page.locator("a")
        assert link.count() == 1 and link.inner_text() == "Review original"
        assert link.get_attribute("href") == "/assessments/" + scalar(
            web_service, "select id from assessment"
        )
        script = page.locator("script")
        assert script.count() == 1 and script.get_attribute("src") == "/static/assessment.js"
        assert not script.text_content()
        page.screenshot(path=tmp_path / "blind.png")
        for link in (
            "/ops",
            "/invoices",
            "/audit",
            "/replays/copied",
            "/invoices/copied/versions/1/receipt",
        ):
            response = page.goto(local_site + link)
            assert response.status == 403 and "Synthetic Supply" not in response.text()
    assert counts(web_service) == (0, 0, 0, 0, 0)


def test_t27_sample(tmp_path, monkeypatch):
    monkeypatch.setattr("acme.application.approval.secrets.randbelow", lambda n: 100)
    a = service(tmp_path)
    activate(a, pilot="Limited", cohort="S05", sample_rate=500)
    item = submit(a, total="500.00", line_items=[dict(item="WidgetA", quantity=1)])
    s = start(a, item).snapshot
    assert s["approval"]["state"] == "WAIT_AP" and s["approval"]["draw"] == 100
    assert "SAMPLE_REVIEW" in s["approval"]["reasons"]
    activate(a, 1, pilot="Expanded", cohort="all", sample_rate=0)
    reopened = snapshot(a, item)
    assert reopened["approval"]["sampled"]
    assert act(a, reopened)["approval"]["state"] == "APPROVED"
    assert counts(a)[2:] == (0, 0, 0)
