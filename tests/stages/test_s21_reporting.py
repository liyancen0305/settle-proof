import csv
import io
import re
from dataclasses import replace
from datetime import date, datetime
from html import unescape
from zoneinfo import ZoneInfo

import pytest
from test_s03_intake import service
from test_s04_validation import snapshot, submit
from test_s09_payment import journal, pay
from test_s11_workspace import run_http
from test_s12_intake import drain
from test_s13_review import FORGED, do, run, stock, view
from test_s14_receipts import effects
from test_s15_operations import switch
from test_s16_controls import propose
from test_s17_schedule import Worker, clock, planned
from test_s20_finance import report

from acme.application.bootstrap import Profile
from acme.application.operations import TaskEvent
from acme.application.verification import Open
from acme.entrypoints.exports import serialize
from acme.projections.deadlines import latest_start
from acme.projections.finance import trend

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def flags(a, **kw):
    a.app = replace(a.app, settings=replace(a.app.settings, **kw))


def tasks(a, **kw):
    return report(a, "tasks", "editor", status="Open", **kw)["items"]


@pytest.mark.parametrize(
    "holidays,day", [((), 6), (("2027-01-07",), 5)], ids=["ordinary", "thursday"]
)
def test_t10_buffer(tmp_path, holidays, day):
    a, i, p = planned(tmp_path, holidays=holidays, at="2027-01-11T18:00")
    c = p["schedule"]
    assert c["due_date"] == "2027-01-11" and c["target"] == "2027-01-08"
    assert latest_start(date.fromisoformat(c["target"]), ["AP", "VP"], 24, c) == date(
        2027, 1, day
    )
    assert propose(a, actor="it", area="technical", sla_hours=48)["revision"] == 1
    held = pay(a, p).snapshot
    assert held["payment"] == "PLANNED" and "MISSED_SCHEDULE" in held["holds"]
    before = effects(a)
    (task,) = tasks(a)
    assert task["scheduled"] == c["target"] and task["latest_start"] == f"2027-01-{day:02}"
    assert task["steps"] == ["Review invoice"] and task["effective_priority"] == "High"
    flags(a, ranking=False, warnings=False, trends=False, exports=False)
    assert "latest_start" not in tasks(a)[0]
    assert snapshot(a, i) == held and effects(a) == before and not journal(a)


def waiting(a):
    flags(a, business_calendar=True)
    a.app = replace(a.app, clock=clock("2027-01-05T18:00"))
    assert propose(a, actor="it", area="technical", sla_hours=8)["revision"] == 1
    i = stock(a, due_date="2027-01-05")
    run(a, i)
    do(a, i, Open, party="warehouse")
    a.app = replace(a.app, clock=clock("2027-01-06T18:00"))
    return i


def test_t10_timer(tmp_path):
    a = service(tmp_path)
    i = waiting(a)
    (first,) = tasks(a, warning="Breached")
    assert first["alerts"] == ["Breached", "Overdue invoice"]
    assert first["sla_deadline"] == "2027-01-05T20:00:00-06:00"
    data = view(a, i)
    for n, (action, actor, extra) in enumerate(
        [
            ("claim", "editor", {}),
            ("follow_up", "editor", dict(case_id=data["case"]["id"], party="warehouse")),
            ("reassign", "manager", dict(staff_id="manager")),
        ]
    ):
        task = tasks(a)[0]
        cmd = TaskEvent(task_id=task["task_id"], action=action, reason="Checked", **extra)
        assert (
            a.execute(a.fixture(actor), cmd, task["revision"], f"log-{n}")["revision"]
            == task["revision"] + 1
        )
        (after,) = tasks(a, warning="Breached")
        assert (
            after["sla_deadline"] == first["sla_deadline"]
            and after["step_start"] == data["case"]["recorded"]
        )
    assert after["owner"] == "manager"
    assert propose(a, rev=1, actor="it", area="technical", sla_hours=27)["revision"] == 2
    (updated,) = tasks(a, warning="Approaching")
    assert updated["sla_revision"] == 2 and updated["step_start"] == first["step_start"]
    flags(a, business_calendar=False)
    assert tasks(a)[0]["unavailable"] == "Calendar unavailable"
    assert not journal(a)


def test_t10_order(tmp_path):
    a = service(tmp_path)
    for n, num in enumerate(["12345", "23456", "34567", "45678"]):
        i = submit(
            a,
            num,
            invoice_number=num,
            due_date="2025-12-31" if not n else "2027-01-10",
            note=FORGED if n == 1 else "",
            line_items=[dict(item="GadgetX", quantity=20)],
        )
        drain(a, i.invoice_id)
    before = effects(a)
    ranked = tasks(a)
    assert (
        ranked[0]["effective_priority"] == "Urgent"
        and ranked[0]["assigned_priority"] == "Normal"
    )
    assert ranked[1]["number"] == "12345"
    assert ranked[2]["task_id"] < ranked[3]["task_id"]
    assert tasks(a, sort="assigned")[0]["number"] == "12345"
    assert tasks(a, limit=2) + tasks(a, limit=2, cursor=2) == ranked
    flags(a, ranking=False, warnings=False, trends=False, exports=False)
    baseline = tasks(a)
    assert baseline[0]["number"] == "12345" and "alerts" not in baseline[0]
    flags(a, warnings=True)
    assert [t["task_id"] for t in tasks(a)] == [t["task_id"] for t in baseline]
    assert effects(a) == before and not journal(a)


def parse(body):
    return list(csv.DictReader(io.StringIO(body, newline="")))


def link(response, name):
    assert response.status_code == 200
    return unescape(re.search(f'href="(/exports/{name}.csv[^"]+)"', response.text)[1])


def test_t12_cells():
    vendor = '\t=1+1, "quoted"\nline'
    body = serialize(
        ["supplier", "amount"], [dict(supplier=vendor, amount=-103, private="PRIVATE")]
    )
    assert parse(body) == [dict(supplier="'" + vendor, amount="-103")] and "PRIVATE" not in body


def test_t12_pages(tmp_path):
    a = service(tmp_path)

    def add(n):
        return submit(
            a,
            str(n),
            invoice_number=str(n * 1123),
            vendor='=1+1, "quoted"\nline',
            note="PRIVATE",
        )

    for n in range(1, 6):
        assert add(n).invoice_id

    async def check(c):
        await c.get("/")
        await switch(c, "auditor")
        path = "/audit?action=intake.draft_created&limit=2"
        page = await c.get(path)
        url = link(page, "audit")
        assert "Next events" in page.text
        assert page.text.count("Receipt at event") == 2
        assert add(6).invoice_id
        before = effects(a)
        response = await c.get(url)
        assert response.headers["cache-control"] == "private, no-store"
        assert 'filename="acme-audit.csv"' in response.headers["content-disposition"]
        rows = parse(response.text)
        assert len(rows) == len({r["event_id"] for r in rows}) == 5
        assert all(r["action"] == "intake.draft_created" for r in rows)
        ids = [int(r["event_id"]) for r in rows]
        assert ids == sorted(ids, reverse=True) and all(
            int(r["cutoff"]) == ids[0] for r in rows
        )
        assert all(r["zone"] == "UTC" and r["action_filter"] == r["action"] for r in rows)
        assert not any(
            k in response.content for k in [b"PRIVATE", b"1+1", b"http", b"account", b"trace"]
        )
        assert (await c.get(url + "&row=1")).status_code == 422
        assert (await c.get(url.replace("audit.csv", "trace.csv"))).status_code == 403
        flags(a, exports=False)
        denied = await c.get(url)
        assert denied.status_code == 403 and "event_id," not in denied.text
        flags(a, exports=True)
        with a.stores.write() as db:
            db.execute(
                "insert into revocation select grant_id,revision,?,'withdrawn' from grant_record where capability='export_audit'",
                (a._now(),),
            )
        assert (await c.get(url)).status_code == 403
        assert effects(a) == before and not journal(a)

    run_http(a, check)


def test_t12_executive(tmp_path):
    a, i, p = planned(tmp_path / "demo")

    async def check(c):
        await c.get("/")
        await switch(c, "cfo")
        page = await c.get("/?week=2027-01-04")
        url = link(page, "executive")
        assert "No eligible outcomes" in page.text
        a.app = replace(a.app, clock=clock("2027-01-11T18:00"))
        w = Worker(a)
        assert w.process(w.claim()).snapshot["payment"] == "PAID"
        before = effects(a)
        response = await c.get(url)
        (row,) = parse(response.text)
        assert (
            row["scheduled"] == "2900"
            and row["settled"] == "0"
            and row["estimated_total_usd"] == "N/A"
        )
        assert i.invoice_id not in response.text and "receipt" not in row
        await switch(c, "editor")
        assert (await c.get(url)).status_code == 403
        await switch(c, "cfo")
        with a.stores.write() as db:
            db.execute(
                "insert into revocation select grant_id,revision,?,'withdrawn' from grant_record where capability='export_executive'",
                (a._now(),),
            )
        assert (await c.get(url)).status_code == 403 and "export_params" not in report(a)
        assert effects(a) == before and len(journal(a)) == 1

    run_http(a, check)
    pilot = service(tmp_path / "blind", Profile.PILOT)
    assert report(pilot, "audit", "vp", download=True).code == "DENIED"


def test_t13_weighted():
    zone = ZoneInfo("America/Chicago")
    at = datetime(2027, 2, 1, tzinfo=zone)
    rows = {}
    for day, hits, count in [(4, 1, 2), (11, 9, 10), (25, 0, 3)]:
        due = f"2027-01-{day:02d}"
        for j in range(count):
            f = dict(
                version=1,
                workflow="CLOSED" if j < hits else "AUTHORIZED",
                due_date=due,
                currency="USD",
                amount_minor=100,
                payment="PAID" if j < hits else "PLANNED",
                last_observation=dict(settled_at=due + "T18:00:00+00:00"),
            )
            rows[str(len(rows))] = dict(facts=f, ref="r", event=j, changed=at)
        t = trend(rows, datetime(2027, 1, 25, tzinfo=zone), at, zone)
        if day == 11:
            assert t["rate"] == 10 / 12
    assert [p["rate"] for p in t["periods"]] == [0.5, 0.9, None, 0]
    assert all(p["complete"] for p in t["periods"])


@pytest.fixture
def web_service(tmp_path):
    a = service(tmp_path)
    waiting(a)
    return a


def test_t12_browser(local_site, web_service):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    a = web_service
    before = effects(a)
    flags(a, ranking=False, trends=False, exports=False)
    with chromium() as browser:
        with actor_page(browser, local_site, 1300, 900) as page:
            page.goto(local_site + "/tasks?status=Open&warning=Breached")
            alert = page.get_by_role("link", name=re.compile("Breached"))
            expect(alert).to_be_visible()
            page.get_by_role("link", name="Review invoice", exact=True).focus()
            page.keyboard.press("Tab")
            expect(alert).to_be_focused()
            page.keyboard.press("Enter")
            page.get_by_text("Back to tasks").click()
            expect(page.locator("select[name=warning]")).to_have_value("Breached")
            expect(page.locator("select[name=status]")).to_have_value("Open")
            flags(a, warnings=False, ranking=True)
            page.goto(local_site + "/tasks")
            expect(page.locator("main")).to_contain_text("Ranking v1")
            expect(page.get_by_label("Warning")).to_have_count(0)
            page.locator("select[name=sort]").select_option("assigned")
            page.get_by_role("button", name="Filter").click()
            page.get_by_text("Task details", exact=True).click()
            page.get_by_text("Back to tasks").click()
            expect(page.locator("select[name=sort]")).to_have_value("assigned")
            flags(a, ranking=False)
            page.goto(local_site + "/tasks")
            expect(page.locator("main")).not_to_contain_text("Ranking v1")
        for actor, name in [("cfo", "executive"), ("auditor", "audit")]:
            with actor_page(browser, local_site, 1300, 900, java_script_enabled=False) as page:
                page.get_by_label("Demo user").select_option(actor)
                page.get_by_role("button", name="Switch user").click()
                if actor == "cfo":
                    flags(a, ranking=False, trends=True)
                    page.goto(local_site)
                    expect(page.locator("meter")).to_have_attribute("value", "0")
                    expect(
                        page.locator("tr").filter(has=page.locator("meter"))
                    ).to_contain_text("0/1")
                    expect(page.locator("tbody")).to_contain_text("N/A")
                flags(a, trends=False, exports=True)
                page.goto(local_site + ("/audit?limit=2" if actor == "auditor" else "/"))
                expect(page.locator("meter")).to_have_count(0)
                with page.expect_download() as pending:
                    page.get_by_text(f"Download {name} CSV").click()
                data = parse(pending.value.path().read_text())
                if actor == "cfo":
                    assert data[0]["overdue"] == "2900"
                else:
                    assert len(data) == report(a, "audit", "auditor")["total"] > 2
                flags(a, exports=False)
                page.reload()
                expect(page.get_by_text(f"Download {name} CSV")).to_have_count(0)
    assert effects(a) == before and not journal(a)


def test_t12_scoped_upgrade(tmp_path, monkeypatch):
    from acme.adapters.storage import MIGRATIONS

    with monkeypatch.context() as patch:
        patch.setitem(MIGRATIONS, "app", MIGRATIONS["app"][:16])
        a = service(tmp_path)
        visible = submit(a, due_date="2025-12-30")
        assert "export_params" not in report(a)
    a = service(tmp_path)
    with a.stores.write() as db:
        db.execute(
            "insert into revocation select grant_id,revision,?,'scope' from grant_record where actor_id='cfo' and capability='read'",
            (a._now(),),
        )
        db.execute(
            "insert into grant_record values('one',1,'cfo','read',?,?,null)",
            (visible.invoice_id, a._now()),
        )
    before = report(a)
    assert "export_params" in before and before["trend"]["matured"] == 1
    hidden = submit(a, "hidden", invoice_number="8866", due_date="2025-12-01", total="777.00")
    assert hidden.invoice_id and report(a) == before

    async def check(c):
        await c.get("/")
        await switch(c, "cfo")
        page = await c.get("/")
        url = link(page, "executive")
        data = await c.get(url)
        assert data.status_code == 200 and parse(data.text)[0]["overdue"] == "2900"
        for marker in ["2025-12-01", hidden.invoice_id, "777.00"]:
            assert marker not in page.text and marker not in data.text
        with a.stores.write() as db:
            db.execute("insert into revocation values('one',1,?,'expired')", (a._now(),))
        assert (await c.get(url)).status_code == 403

    run_http(a, check)


def test_t10_unknown(tmp_path):
    from test_s12_intake import OutageOnSend, bill600, open_at

    a = service(tmp_path)
    i = bill600(a, "INV-1001")
    a = open_at(tmp_path, bank_wrapper=lambda b: OutageOnSend())
    drain(a, i.invoice_id)
    assert snapshot(a, i)["payment"] == "UNKNOWN"
    before = effects(a)
    (row,) = tasks(a)
    assert (
        row["effective_priority"] == "Urgent" and "Payment unconfirmed" in row["ranking_reason"]
    )
    assert tasks(a) == [row] and effects(a) == before and not journal(a)
