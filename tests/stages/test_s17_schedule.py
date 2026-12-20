from dataclasses import replace
from datetime import datetime

import pytest
from test_s03_intake import service
from test_s04_validation import snapshot, submit
from test_s05_agents import scalar
from test_s08_approval import act, ready, start
from test_s09_payment import DUE, journal, pay, settled
from test_s11_workspace import API, Worker, counts, run_http
from test_s12_intake import headers, mixed, pair
from test_s13_review import override, reply, resume, run, stock, view
from test_s15_operations import switch
from test_s16_controls import do, propose, verdict

from acme.adapters.storage import Stale, opaque
from acme.application.bootstrap import FrozenClock, Settings
from acme.application.controls import Activate, Pause, effective
from acme.application.operations import TaskEvent
from acme.application.payment_actions import Reschedule
from acme.application.service import compose
from acme.application.support import Lookup
from acme.application.synchronous import receipt

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])
MON = "2027-01-11"
FRI = "2027-01-08"
THU = "2027-01-07"


def clock(at):
    now = datetime.fromisoformat(at + "+00:00")
    return FrozenClock(now, now.date())


def buffer(a):
    p = propose(a, buffer_days=1)
    assert do(a, "vp", verdict(p))["status"] == "PENDING_CALENDAR"
    cmd = Activate(proposal_id=p["id"], reason="Calendar verified")
    assert do(a, "editor", cmd).code == "DENIED"
    with a.stores.connect() as db:
        assert effective(db, "business")[1]["buffer_days"] == 0
    before = counts(a)
    result = do(a, "manager", cmd, key="activate")
    assert result["revision"] == 1 and result == do(a, "manager", cmd, key="activate")
    assert do(a, "manager", cmd).code == "STALE"
    assert counts(a) == (before[0] + 1, *before[1:])
    return result


def planned(root, due=MON, holidays=(), at="2027-01-05T18:00"):
    a = compose(Settings(workspace=root, holidays=holidays), clock(at))
    buffer(a)
    i = submit(a, due_date=due)
    return a, i, pay(a, start(a, i).snapshot).snapshot


def rows(a, actor="manager"):
    return a.query(a.fixture(actor), "workspace", {"kind": "payments"})["items"]


@pytest.mark.parametrize(
    "due,holidays,target",
    [(MON, (), FRI), (MON, (FRI,), THU), ("2027-01-10", (FRI,), "2027-01-06")],
    ids=["weekday", "holiday", "sunday"],
)
def test_t10_calendar(tmp_path, due, holidays, target):
    a, i, p = planned(tmp_path, due, holidays)
    assert p["target_date"] == target and p["schedule"]["buffer_days"] == 1
    b = compose(Settings(workspace=tmp_path), clock(target + "T05:59"))
    assert rows(b)[0]["scheduled"] == target and not Worker(b).claim()
    assert not journal(a)
    b.app = replace(b.app, clock=clock(target + "T06:00"))
    w = Worker(b)
    settled(b, w.process(w.claim()).snapshot)


def edit(p, day=MON):
    return Reschedule(payment_id=p["payment_id"], new_date=day, reason="Verified timing")


def test_t10_missed(tmp_path):
    a, i, p = planned(tmp_path, MON, (FRI,), FRI + "T18:00")
    old = receipt(a, i.invoice_id, 1)
    assert old.payment["target_date"] == THU and old.payment["suffix"]
    r = rows(a)[0]
    assert r["group"] == "On hold" and not r["overdue"] and r["proposed"] == MON
    assert do(a, "manager", edit(p, FRI), p["row_version"]).code == "INVALID"
    a.app = replace(a.app, clock=clock(MON + "T18:00"))
    assert not Worker(a).claim() and not journal(a)
    p = pay(a, p).snapshot
    assert "MISSED_SCHEDULE" in p["holds"] and not p["attempts"]
    change = do(a, "manager", edit(p), p["row_version"])
    new = receipt(a, i.invoice_id, 1, change["event_id"])
    assert (
        new.payment["target_date"] == MON
        and new.payment["schedule"]["changes"][0]["previous"] == THU
    )
    assert receipt(a, i.invoice_id, 1, old.cutoff).payment == old.payment
    w = Worker(a)
    settled(a, w.process(w.claim()).snapshot)
    assert do(a, "manager", edit(p), snapshot(a, i)["row_version"]).code == "STALE"


def test_f08_routes(tmp_path):
    a, i, p = planned(tmp_path)
    path = "/payments/" + p["payment_id"] + "/reschedule"

    async def check(c):
        await c.get("/")
        assert p["payment_id"] in (await c.get("/payments")).text
        rev = {"If-Match": str(p["row_version"])}
        body = dict(new_date=MON, reason="Verified")
        assert (
            await c.post(API + path, headers=await headers(c, "deny") | rev, json=body)
        ).status_code == 403
        await switch(c, "manager")
        h = await headers(c, "change") | rev
        assert (
            await c.post(API + path, headers=h, json=body | dict(reason=" "))
        ).status_code == 422
        before = counts(a)
        res = await c.post(API + path, headers=h, json=body)
        assert res.status_code == 200, res.text
        assert (await c.post(API + path, headers=h, json=body)).json() == res.json()
        assert (
            await c.post(API + path, headers=await headers(c, "stale") | rev, json=body)
        ).status_code == 412
        assert counts(a) == (before[0] + 1, *before[1:])
        data = (await c.get(API + "/payments")).json()["items"][0]
        assert data["scheduled"] == MON and data["schedule"]["revision"] == 2
        page = (await c.get("/payments?selected=" + p["payment_id"])).text
        assert page.count('class="date-change"') == 1 and "account_ref" not in page
        assert scalar(a, "select count(*) from work where state='READY'") == 1

    run_http(a, check)


def lost(a, s):
    class Lost:
        def submit(self, *args):
            a.ledger.submit(*args)
            raise TimeoutError

        def lookup(self, key):
            return None

    a.bank = Lost()
    return pay(a, s).snapshot


def test_f47_joint(tmp_path):
    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    p = lost(a, s)
    assert p["payment"] == "UNKNOWN"
    do(a, "it", Pause(reason="Incident"))
    path = API + "/payments/" + p["payment_id"]

    async def check(c):
        await c.get("/")

        async def post(route, status=200, **data):
            h = await headers(c, opaque()) | {"If-Match": str(snapshot(a, i)["row_version"])}
            r = await c.post(path + "/" + route, headers=h, json=data)
            assert r.status_code == status, r.text

        assert p["payment_id"] in (await c.get("/notifications")).text
        await post("investigations", 422, verdict="PAID")
        await switch(c, "it")
        page = (await c.get("/payments?view=Unconfirmed&selected=" + p["payment_id"])).text
        assert "Payment unconfirmed · Do not retry" in page and "Record IT evidence" in page
        assert "Record AP disposition" not in page and "account_ref" not in page
        await post("lookup", 422, state="PAID")
        await post("lookup")
        assert rows(a)[0]["state"] == "UNKNOWN"
        await post("investigations", 403, kind="ap_disposition", reason="Wrong role")
        await post("investigations", kind="it_evidence", reason="Transport timeout")
        await switch(c, "editor")
        await post("investigations", kind="ap_disposition", reason="Confirmed identity")

    run_http(a, check)
    notes = snapshot(a, i)["investigation"]
    assert [n["actor"] for n in notes] == ["it", "editor"]
    assert rows(a)[0]["state"] == "UNKNOWN"
    a.bank = a.ledger
    assert (
        do(a, "it", Lookup(payment_id=p["payment_id"]), snapshot(a, i)["row_version"])["state"]
        == "PAID"
    )
    settled(a, snapshot(a, i))
    assert receipt(a, i.invoice_id, 1).payment["investigation"] == notes
    assert counts(a)[-2:] == (1, 1)


@pytest.mark.parametrize("first", [0, 1], ids=["manager", "bank"])
def test_f42_lease(tmp_path, first):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event

    a, i, s = ready(tmp_path, "500.00", due_date=DUE)
    p = pay(a, s, "plan").snapshot
    w = Worker(a)
    leased = w.claim()
    peer = service(tmp_path)
    gate = Barrier(2, timeout=10)
    done = Event()

    def compete(index):
        gate.wait()
        if index != first:
            assert done.wait(10)
        try:
            if index:
                return w.process(leased)
            return do(peer, "manager", edit(p), p["row_version"])
        except Stale:
            return "expired"
        finally:
            done.set()

    with ThreadPoolExecutor(2) as pool:
        result, dispatch = pool.map(compete, [0, 1])
    assert counts(a)[-2:] == (first, first)
    if first:
        assert result.code == "STALE"
        settled(a, dispatch.snapshot)
    else:
        assert result["target_date"] == MON and dispatch == "expired" and not w.claim()


def test_t10_batch(tmp_path, monkeypatch):
    a = service(tmp_path / "batch")
    run_http(a, mixed)
    a.sample_rate = 500
    monkeypatch.setattr("acme.application.approval.secrets.randbelow", lambda n: 100)
    i = submit(a)
    assert start(a, i).snapshot["approval"]["sampled"]
    a = service(tmp_path / "batch")
    assert snapshot(a, i)["approval"]["sampled"] and scalar(a, "select draw from sample") == 100
    first, second = pair(a)
    assert snapshot(a, first)["matches"] and snapshot(a, second)["matches"]
    assert not journal(a)
    b = service(tmp_path / "follow")
    item = stock(b)
    run(b, item)
    reply(b, item)
    for action in ("follow_up", "transfer"):
        data = view(b, item)
        task = data["task"]
        extra = (
            dict(case_id=data["case"]["id"], party="warehouse")
            if action == "follow_up"
            else dict(staff_id="manager")
        )
        result = do(
            b,
            "manager" if action == "transfer" else "editor",
            TaskEvent(task_id=task["task_id"], action=action, reason="Logged", **extra),
            task["revision"],
        )
        assert result["revision"] == task["revision"] + 1
    assert view(b, item, "manager")["task"]["owner"] == "manager"
    assert scalar(b, "select count(*) from audit_event where action='task.follow_up'") == 1
    assert not journal(b)


def test_t10_l3(tmp_path):
    a = service(tmp_path)
    i = stock(a, total="15000.00", due_date="2026-01-02")
    run(a, i)
    assert not override(a, i)["holds"]
    s = resume(a, i)
    assert s["approval"]["effective"] == 3
    waiting = act(a, s)
    assert waiting["approval"]["state"] == "WAIT_VP"
    approved = act(a, waiting, "VP")
    assert [d["actor_id"] for d in approved["approval"]["decisions"]] == ["approver", "vp"]
    p = pay(a, approved).snapshot
    change = do(a, "manager", edit(p, DUE), p["row_version"])
    assert change["payment_id"] == p["payment_id"]
    updated = snapshot(a, i)
    assert updated["approval"] == approved["approval"] and not journal(a)
    settled(a, pay(a, updated).snapshot)


def test_f37_upgrade(tmp_path, monkeypatch):
    from acme.adapters.storage import MIGRATIONS

    with monkeypatch.context() as patch:
        patch.setitem(MIGRATIONS, "app", MIGRATIONS["app"][:13])
        a, i, s = ready(tmp_path, "500.00", due_date=DUE)
        p = pay(a, s, "plan").snapshot
    b = service(tmp_path)
    buffer(b)
    assert rows(b)[0]["scheduled"] == DUE
    settled(b, pay(b, p).snapshot)


@pytest.fixture
def browser_plan(web_service, request):
    a = web_service
    at = "2027-01-05T18:00"
    mode = request.param
    if mode == "missed":
        at = FRI + "T18:00"
    a.app = replace(
        a.app,
        clock=clock(at),
        settings=replace(a.app.settings, holidays=(FRI,) if mode == "missed" else ()),
    )
    if mode != "unknown":
        buffer(a)
    i = submit(a, due_date=DUE if mode == "unknown" else MON)
    s = start(a, i).snapshot
    return mode, lost(a, s) if mode == "unknown" else pay(a, s).snapshot


def login(page, origin, actor, view, key):
    from playwright.sync_api import expect

    page.get_by_label("Demo user").select_option(actor)
    page.get_by_role("button", name="Switch user").click()
    expect(page.locator(".bar")).to_contain_text(actor)
    page.goto(origin + "/payments?view=" + view + "&selected=" + key)


@pytest.mark.parametrize(
    "browser_plan", ["future", "missed"], indirect=True, ids=["future", "missed"]
)
def test_f54_browser(browser_plan, local_site, web_service, tmp_path):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    mode, p = browser_plan
    key = p["payment_id"]
    with chromium() as browser, actor_page(browser, local_site, 1280, 920) as page:
        login(
            page, local_site, "manager", "Scheduled" if mode == "future" else "On%20hold", key
        )
        field = page.get_by_label("Proposed local date")
        if mode == "missed":
            expect(field).to_have_value(MON)
            web_service.app = replace(web_service.app, clock=clock(MON + "T18:00"))
            page.reload()
            expect(page.locator("#detail")).to_contain_text("Missed schedule")
            assert not journal(web_service)
            page.screenshot(path=tmp_path / "missed.png")
            return
        field.fill(MON)
        page.get_by_label("Reason").fill("Verified timing")
        form = page.locator("#detail form")
        payload = form.evaluate("f => Object.fromEntries(new FormData(f))")
        path = local_site + API + "/payments/" + key + "/reschedule"
        page.get_by_role("button", name="Change scheduled date").click()
        expect(page.locator(".date-change")).to_have_count(1)
        before = counts(web_service)
        response = page.request.post(
            path, headers={"Origin": local_site}, form=payload, max_redirects=0
        )
        assert response.status == 303 and counts(web_service) == before
        assert scalar(web_service, "select count(*) from work where state='READY'") == 1
        page.reload()
        expect(page.locator("#detail")).to_contain_text(key)
        expect(page.locator(".date-change")).to_contain_text(MON)
        page.get_by_role("link", name="Decision Receipt").click()
        page.get_by_role("link", name="Return to Payments").click()
        expect(page.locator(".date-change")).to_have_count(1)
        assert not journal(web_service)
        page.screenshot(path=tmp_path / "schedule.png")


@pytest.mark.parametrize("browser_plan", ["unknown"], indirect=True, ids=["timeout"])
def test_f47_browser(browser_plan, local_site, web_service, tmp_path):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    _, p = browser_plan
    key = p["payment_id"]
    with (
        chromium() as browser,
        actor_page(browser, local_site, 1280, 920) as it,
        actor_page(browser, local_site, 1280, 920) as ap,
    ):
        login(it, local_site, "it", "Unconfirmed", key)
        expect(it.locator("#detail")).to_contain_text("Payment unconfirmed · Do not retry")
        expect(it.get_by_role("button", name="Retry")).to_have_count(0)
        it.get_by_label("IT evidence").fill("Timeout confirmed")
        data = it.locator("#detail form").first.evaluate(
            "f => Object.fromEntries(new FormData(f))"
        )
        forged = it.request.post(
            local_site + API + "/payments/" + key + "/investigations",
            headers={"Origin": local_site},
            form=data | {"verdict": "PAID"},
        )
        assert forged.status == 422 and rows(web_service)[0]["state"] == "UNKNOWN"
        it.get_by_role("button", name="Record IT evidence").click()
        expect(it.locator("ol")).to_contain_text("Timeout confirmed")
        login(ap, local_site, "editor", "Unconfirmed", key)
        ap.get_by_label("AP disposition").fill("Matched invoice")
        ap.get_by_role("button", name="Record AP disposition").click()
        expect(ap.locator("ol")).to_contain_text("Matched invoice")
        it.reload()
        it.screenshot(path=tmp_path / "joint.png")
        web_service.bank = web_service.ledger
        it.get_by_role("button", name="Look up original payment").click()
        expect(it.locator("#detail")).to_contain_text(journal(web_service)[0]["provider_ref"])
        assert counts(web_service)[-2:] == (1, 1)


def test_f37_http(tmp_path):
    a = service(tmp_path)
    p = propose(a, buffer_days=1)
    cmd = Activate(proposal_id=p["id"], reason="Verified")
    assert do(a, "manager", cmd).code == "STALE"
    assert do(a, "vp", verdict(p))["status"] == "PENDING_CALENDAR"

    async def check(c):
        await c.get("/")
        await switch(c, "manager")
        path = API + "/settings/changes/" + p["id"] + "/activate"
        assert "Activate reviewed buffer" in (await c.get("/settings")).text
        h = await headers(c, "activate") | {"If-Match": "0"}
        body = {"reason": "Calendar reviewed"}
        assert (
            await c.post(path, headers=h, json=body | {"buffer_days": 2})
        ).status_code == 422
        assert (await c.post(path, headers=h, json=body)).json()["revision"] == 1
        assert "Activate reviewed buffer" not in (await c.get("/settings")).text

    run_http(a, check)
    assert counts(a) == (3, 0, 0, 0, 0)


@pytest.mark.parametrize(
    "fault",
    ["maker", "checker", "calendar", "revision"],
    ids=["maker", "checker", "calendar", "revision"],
)
def test_f37_guard(tmp_path, fault):
    a = service(tmp_path)
    p = propose(a, buffer_days=1)
    review = do(a, "vp", verdict(p))
    if fault in ("maker", "checker"):
        party = p if fault == "maker" else review
        with a.stores.write() as db:
            db.execute(
                "insert into revocation values(?,?,?,?)",
                (party["grant_id"], party["grant_revision"], a._now(), "Expired"),
            )
    elif fault == "calendar":
        a.app = replace(a.app, settings=replace(a.app.settings, holidays=("2027-02-30",)))
    else:
        do(a, "vp", verdict(propose(a, risk=2)))
    before = counts(a)
    result = do(a, "manager", Activate(proposal_id=p["id"], reason="Reviewed"))
    assert result.code == {"calendar": "INVALID", "revision": "STALE"}.get(fault, "DENIED")
    assert counts(a) == before
    with a.stores.connect() as db:
        assert effective(db, "business")[1]["buffer_days"] == 0
