import asyncio
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from threading import Barrier

import httpx
import pytest
from test_s04_validation import submit
from test_s07_grok import live

from acme.adapters.storage import MIGRATIONS, Stale
from acme.application.bootstrap import Settings
from acme.application.service import Result, compose
from acme.application.synchronous import drain
from acme.application.work import Worker
from acme.entrypoints.cli import parse_args
from acme.entrypoints.web import COOKIE, create_app
from acme.evaluation.scenarios import clock, decide, prepare, reopen

ORIGIN = "http://127.0.0.1"
API = "/api/v1"


def demo(root):
    return compose(Settings(workspace=root), clock("2026-01-01"))


def advance(a, seconds):
    c = a.app.clock
    a.app = replace(a.app, clock=replace(c, instant=c.now() + timedelta(seconds=seconds)))


def counts(a):
    with a.stores.connect() as db, a.stores.connect("bank") as bank:
        return (
            *[
                db.execute(f"select count(*) from {table}").fetchone()[0]
                for table in ("audit_event", "agent_turn", "call_usage", "payment_attempt")
            ],
            bank.execute("select count(*) from journal").fetchone()[0],
        )


def test_f07_crash_epoch(tmp_path):
    app = demo(tmp_path)
    item = submit(app)
    code = """import os,sys
from pathlib import Path
from acme.application.service import compose,Result
from acme.application.bootstrap import Settings
from acme.application.work import Worker
from acme.evaluation.scenarios import clock
worker=Worker(compose(Settings(workspace=Path(sys.argv[1])),clock('2026-01-01')))
assert isinstance(worker.process(worker.claim()),Result)
assert worker.claim().job['checkpoint']==1
os._exit(71)"""
    assert (
        subprocess.run([sys.executable, "-c", code, str(tmp_path)], timeout=15).returncode == 71
    )
    assert counts(app) == (3, 1, 0, 0, 0)
    barrier = Barrier(2)
    workers = [Worker(app), Worker(demo(tmp_path))]
    assert not workers[0].claim()
    for w in workers:
        advance(w.app, 60)

    def race(w):
        barrier.wait(5)
        return w.claim()

    with ThreadPoolExecutor(2) as pool:
        leases = [lease for lease in pool.map(race, workers) if lease]
    (old,) = leases
    assert old.job["epoch"] == 2
    old.renew()
    advance(old.worker.app, 61)
    with pytest.raises(Stale):
        old.worker.process(old)
    new = old.worker.claim()
    assert new.job["epoch"] == 3
    result = new.worker.process(new)
    assert result.snapshot["agent"]["checkpoint"] == 2
    assert result.snapshot["invoice_id"] == item.invoice_id
    assert counts(app) == (4, 2, 0, 0, 0)


def test_f07_attempt_budget(tmp_path):
    calls = []

    def failure(request):
        calls.append(1)
        return httpx.Response(503, json={})

    a = live(tmp_path, failure, sleep=lambda _: pytest.fail("nested retry"))
    submit(a)
    worker = Worker(a, jitter=lambda: 0)
    for index, delay in enumerate((1, 4, 0), 1):
        lease = worker.claim()
        assert worker.process(lease).code == "UNAVAILABLE"
        assert len(calls) == counts(a)[2] == index
        assert worker.claim() is None
        advance(a, delay)
    with a.stores.connect() as db:
        assert [
            tuple(r)
            for r in db.execute(
                "select attempts,checkpoint,owner,reason from work where state='DEAD_LETTER'"
            )
        ] == [(3, 0, worker.owner, "UNAVAILABLE")]
        assert [
            r[0] for r in db.execute("select attempt from call_usage order by attempt")
        ] == [1, 2, 3]
        assert db.execute("select count(*) from stage_result").fetchone()[0] == 0
    assert counts(a)[-2:] == (0, 0)
    assert len(a.query(a.fixture("it"), "workspace", {"kind": "session"})["dead_letters"]) == 1
    assert "dead_letters" not in a.query(a.fixture("editor"), "workspace", {"kind": "session"})


def test_f07_late_charge_only(tmp_path):
    def late(request):
        advance(a, 61)
        return httpx.Response(503, json={"usage": {"input_tokens": 18}})

    a = live(tmp_path, late)
    submit(a)
    w = Worker(a)
    with pytest.raises(Stale):
        w.process(w.claim())
    with a.stores.connect() as db:
        assert (
            db.execute(
                "select json_extract(usage,'$.input_tokens') from call_outcome"
            ).fetchone()[0]
            == 18
        )
        assert db.execute("select checkpoint from run").fetchone()[0] == 0
        assert db.execute("select count(*) from stage_result").fetchone()[0] == 0
    assert counts(a)[2:] == (1, 0, 0)


def test_f07_upgrade_human(tmp_path, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setitem(MIGRATIONS, "app", MIGRATIONS["app"][:8])
        a = demo(tmp_path)
        for number in ("101", "102", "103"):
            submit(a, number, invoice_number=number, due_date=None)
    a = demo(tmp_path)
    worker = Worker(a)
    for _ in range(20):
        if not (lease := worker.claim()):
            break
        assert isinstance(worker.process(lease), Result)
    before = counts(a)
    for _ in range(3):
        assert worker.claim() is None
    assert before == counts(a)
    with a.stores.connect() as db:
        assert db.execute("select count(*) from heartbeat").fetchone()[0] == 1
        assert [r[0] for r in db.execute("select state from work where state!='DONE'")] == [
            "NEEDS_HUMAN",
            "NEEDS_HUMAN",
            "NEEDS_HUMAN",
        ]
    assert before[-2:] == (0, 0)


def run_http(service, scenario, register=None):
    async def check():
        app = create_app(service, worker=False)
        if register:
            register(app)
        async with httpx.AsyncClient(
            base_url=ORIGIN, transport=httpx.ASGITransport(app=app), trust_env=False
        ) as client:
            await scenario(client)

    async def bounded():
        # Periodic loop deadlines also service thread callbacks on restricted hosts.
        task = asyncio.create_task(check())
        async with asyncio.timeout(12):
            while not task.done():
                await asyncio.wait({task}, timeout=0.02)
            await task

    asyncio.run(bounded())


@pytest.mark.allow_hosts(["127.0.0.1"])
@pytest.mark.parametrize("variant", ["correction", "detected"], ids=["scheduled", "held"])
def test_t12_parity(tmp_path, variant):
    a, item = prepare(tmp_path, variant)
    r = drain(a, item.invoice_id)
    if variant == "correction":
        decide(a, decide(a, r, "AP"), "VP")
        r = drain(a, item.invoice_id)
    reopened = reopen(a.app.root, clock("2026-01-01"))
    before = counts(a)

    async def check(c):
        assert (await c.get("/")).status_code == 200
        url = "/invoices/" + item.invoice_id
        for _ in range(2):
            detail = (await c.get(API + url)).json()
            assert detail == dict(
                r.overview,
                receipt_id=r.receipt_id,
                cutoff=r.cutoff,
                payment=r.payment["state"],
                supplier=detail["supplier"],
                priority=detail["priority"],
            )
            html = (await c.get(url)).text
            assert r.receipt_id in html
            assert "document_id" not in html + str(detail)
        assert (await c.post(API + "/demo/session")).status_code == 403

    run_http(reopened, check)
    assert counts(a) == before


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_t06_session_scope(tmp_path):
    a = demo(tmp_path)
    item = submit(a)
    drain(a, item.invoice_id)
    before = counts(a)

    async def check(c):
        url = "/invoices/" + item.invoice_id
        session = API + "/session"
        switch = API + "/demo/session"
        assert (await c.get(session)).status_code == 401
        assert (await c.get(API + url)).status_code == 401
        home = await c.get("/")
        assert (
            "HttpOnly" in home.headers["set-cookie"]
            and "samesite=strict" in home.headers["set-cookie"].lower()
        )
        old = c.cookies[COOKIE]
        user = (await c.get(session)).json()
        assert "edit" in user["capabilities"]
        headers = {"Origin": ORIGIN, "Idempotency-Key": "switch"}
        body = {"actor": "it"}
        assert (await c.post(switch, json=body, headers=headers)).status_code == 403
        headers["X-CSRF-Token"] = user["csrf"]
        assert (
            await c.post(
                switch, json=body, headers=headers | {"Origin": "http://elsewhere.invalid"}
            )
        ).status_code == 403
        assert (
            await c.post(switch, json=body | {"role": "VP"}, headers=headers)
        ).status_code == 422
        assert (
            await c.post(switch, json={"actor": "supplier"}, headers=headers)
        ).status_code == 403
        assert (
            await c.post(
                switch, json=body, headers={"Origin": ORIGIN, "X-CSRF-Token": user["csrf"]}
            )
        ).status_code == 400
        response = await c.get(API + url)
        assert (
            response.status_code == 200
            and response.headers["cache-control"] == "private, no-store"
        )
        assert (await c.get(API + "/invoices?limit=0")).status_code == 422
        assert (await c.get(API + "/invoices?limit=1")).json()["total"] == 1
        with a.stores.write() as db:
            db.execute(
                "insert into revocation select grant_id,revision,?,'withdrawn' from grant_record where actor_id='editor' and capability='read'",
                (a._now(),),
            )
        assert (await c.get(API + url)).status_code == 404
        result = await c.post(switch, json=body, headers=headers)
        assert result.status_code == 200 and result.json()["csrf"] != user["csrf"]
        fresh = headers | {"X-CSRF-Token": result.json()["csrf"]}
        assert (await c.post(switch, json=body, headers=fresh)).json() == result.json()
        assert (
            await c.post(switch, json={"actor": "manager"}, headers=fresh)
        ).status_code == 409
        assert c.cookies[COOKIE] != old
        assert (await c.get(session, headers={"Cookie": COOKIE + "=" + old})).status_code == 401
        for path in (url, API + url):
            r = await c.get(path)
            assert r.status_code == 404 and item.invoice_id not in r.text
        assert (await c.get(API + "/invoices")).status_code == 403
        settings = await c.get(API + "/settings")
        assert settings.status_code == 200
        assert set(settings.json()) == {"technical", "operate"}
        assert "l2_ceiling" not in settings.text and item.invoice_id not in settings.text
        assert item.invoice_id not in (await c.get("/")).text
        data = {"command_id": "second", "actor": "manager", "csrf": result.json()["csrf"]}
        assert (await c.post(switch, data=data, headers={"Origin": ORIGIN})).status_code == 303
        assert "schedule" in (await c.get(session)).json()["capabilities"]
        assert "dead_letters" not in (await c.get(session)).text

    run_http(a, check)
    assert before == counts(a)
    with a.stores.connect() as db:
        assert db.execute("select count(*) from identity_switch").fetchone()[0] == 2


def test_f08_startup(tmp_path):
    args, settings = parse_args(
        ["--serve", "--port", "8311", "--mode", "offline", "--workspace", str(tmp_path)]
    )
    assert args.port == 8311 and settings.workspace == tmp_path
    with pytest.raises(SystemExit):
        parse_args(["--serve", "--mode", "live"])


@pytest.mark.allow_hosts(["127.0.0.1"])
@pytest.mark.parametrize("width,height", [(1440, 900), (390, 844)], ids=["desktop", "phone"])
def test_f50_navigation(local_site, width, height):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    with chromium() as browser:
        with actor_page(browser, local_site, width, height) as page:
            expect(page.get_by_role("main", name="AP work queue")).to_be_visible()
            page.get_by_role("link", name="Search invoices").click()
            expect(page.get_by_role("main", name="Invoices")).to_be_visible()
            if width == 390:
                menu = page.get_by_role("button", name="Menu")
                menu.click()
                page.get_by_label("Demo user").focus()
                page.keyboard.press("Escape")
                expect(menu).to_be_focused()
                expect(page.get_by_label("Demo user")).to_be_hidden()
                menu.press("Enter")
            selector = page.get_by_label("Demo user")
            selector.focus()
            selector.press("End")
            selector.press("ArrowUp")
            expect(selector).to_have_value("cfo")
            page.get_by_role("button", name="Switch user").press("Enter")
            expect(page.get_by_role("main", name="Financial overview")).to_be_visible()
            expect(page.get_by_role("status")).to_contain_text("cfo")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
            page.go_back()
            expect(page.locator(".bar")).to_contain_text("cfo")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        with actor_page(browser, local_site, width, height) as fresh:
            expect(fresh.locator(".bar")).to_contain_text("editor")


@pytest.mark.parametrize("outage", [False, True], ids=["confirmed", "uncertain"])
def test_t07_dispatch_expiry(tmp_path, outage):
    a = demo(tmp_path)
    item = submit(a)
    plan = drain(a, item.invoice_id)
    worker = Worker(a)
    assert worker.claim() is None
    a.app = replace(a.app, clock=clock(plan.payment["target_date"]))
    before = counts(a)

    class Late:
        def submit(self, key, fields):
            result = a.ledger.submit(key, fields)
            advance(a, 60)
            return result

        def lookup(self, key):
            return None if outage else a.ledger.lookup(key)

    a.bank = Late()
    with pytest.raises(Stale):
        worker.process(worker.claim())
    replacement = Worker(a)
    lease = replacement.claim()
    assert lease.job["stage"] == "recover"
    recovered = replacement.process(lease).snapshot
    assert recovered["payment"] == ("UNKNOWN" if outage else "PAID")
    assert recovered["payment_id"] == plan.payment["payment_id"]
    assert recovered["last_observation"]["source"] == "lookup"
    assert replacement.claim() is None
    assert counts(a)[1:] == (*before[1:3], 1, 1)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_f08_edit_adapter(tmp_path):
    from fastapi import Request

    from acme.application.approval import Comment
    from acme.entrypoints.web import execute

    a = demo(tmp_path)
    item = submit(a)
    r = drain(a, item.invoice_id)
    before = counts(a)

    def register(app):
        @app.post("/probe")
        async def probe(request: Request):
            return await execute(
                request, a, app.state.session(request), Comment, lambda body: body
            )

    async def check(c):
        await c.get("/")
        csrf = (await c.get(API + "/session")).json()["csrf"]
        headers = {"Origin": ORIGIN, "X-CSRF-Token": csrf, "Idempotency-Key": "first"}
        payload = dict(invoice_id=item.invoice_id, version=1, reason="Checked")
        assert (await c.post("/probe", headers=headers, json=payload)).status_code == 400
        headers["If-Match"] = str(r.overview["row_version"])
        for _ in range(2):
            response = await c.post("/probe", headers=headers, json=payload)
            assert response.status_code == 200
            assert response.json()["row_version"] == r.overview["row_version"] + 1
        assert (
            await c.post("/probe", headers=headers, json=payload | {"reason": "Changed"})
        ).status_code == 409
        assert (
            await c.post(
                "/probe", headers=headers | {"Idempotency-Key": "second"}, json=payload
            )
        ).status_code == 412
        with a.stores.write() as db:
            db.execute(
                "insert into revocation select grant_id,revision,?,'withdrawn' from grant_record where actor_id='editor' and capability='contact'",
                (a._now(),),
            )
        assert (await c.post("/probe", headers=headers, json=payload)).status_code == 403

    run_http(a, check, register)
    assert counts(a) == (before[0] + 1, *before[1:])


def test_f07_live_replacement_of_offline_turn(tmp_path):
    from threading import Event

    a = demo(tmp_path)
    item = submit(a)
    original = a.model
    started = Event()
    release = Event()

    class Slow:
        def turn(self, packet):
            started.set()
            assert release.wait(8)
            return original.turn(packet)

    a.model = Slow()
    w = Worker(a)
    with ThreadPoolExecutor(1) as pool:
        late = pool.submit(w.process, w.claim())
        try:
            assert started.wait(5)
            advance(a, 61)
            b = demo(tmp_path)
            advance(b, 61)
            replacement = Worker(b)
            result = replacement.process(replacement.claim())
            assert result.snapshot["invoice_id"] == item.invoice_id
        finally:
            release.set()
        assert late.result(timeout=5).code == "STALE"
    assert counts(a) == (3, 1, 0, 0, 0)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_t12_scope_before_pagination(tmp_path):
    a = demo(tmp_path)
    visible = submit(a)
    hidden = submit(a, "second", invoice_number="0008")
    with a.stores.write() as db:
        db.execute(
            "insert into revocation select grant_id,revision,?,'scoped' from grant_record where actor_id='cfo' and capability='read'",
            (a._now(),),
        )
        db.execute(
            "insert into grant_record values('limited',1,'cfo','read',?,?,null)",
            (visible.invoice_id, a._now()),
        )
    before = counts(a)

    async def check(c):
        await c.get("/")
        user = (await c.get(API + "/session")).json()
        result = await c.post(
            API + "/demo/session",
            headers={
                "Origin": ORIGIN,
                "Idempotency-Key": "scope",
                "X-CSRF-Token": user["csrf"],
            },
            json={"actor": "cfo"},
        )
        assert result.status_code == 200
        page = await c.get(API + "/invoices?limit=1")
        assert page.json()["total"] == 1 and page.json()["cursor"] is None
        assert page.json()["items"][0]["invoice_id"] == visible.invoice_id
        assert (await c.get(API + "/invoices/" + hidden.invoice_id)).status_code == 404
        raw = page.text + (await c.get("/")).text
        for forbidden in [
            hidden.invoice_id,
            visible.document_id,
            "validation_ref",
            "agent_turn",
            "payment_id",
        ]:
            assert forbidden not in raw

    run_http(a, check)
    assert counts(a) == before
