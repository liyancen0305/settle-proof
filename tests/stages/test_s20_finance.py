from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from test_s03_intake import race, service
from test_s04_validation import snapshot, submit
from test_s09_payment import journal, pay
from test_s11_workspace import run_http
from test_s12_intake import headers, pair, ruling
from test_s13_review import run, stock
from test_s14_receipts import effects
from test_s15_operations import switch
from test_s17_schedule import MON, Worker, clock, do, edit, planned

from acme.application.finance import FinanceEntry, WorkEntry
from acme.application.synchronous import drain, receipt
from acme.domain.economics import cost
from acme.projections.finance import buckets, week_bounds

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def report(a, kind="brief", actor="cfo", **kw):
    return a.query(a.fixture(actor), "workspace", dict(kind=kind, **kw))


def entry(a, i, name, kind, amount=0, actor="manager", key=None, **other):
    fields = dict(
        source_id=name,
        evidence_id="proof-" + name,
        invoice_id=i.invoice_id,
        version=1,
        approved=True,
        verifier="auditor",
        service_date=date(2026, 1, 1),
    )
    cmd = (
        WorkEntry(**fields, minutes=15, role="AP", rework=True, **other)
        if kind == "work"
        else FinanceEntry(
            **fields, kind=kind, transaction="txn-" + name, amount_minor=amount, **other
        )
    )
    return a.execute(
        a.fixture(actor), cmd, snapshot(a, i)["row_version"], key or "key-" + name + actor
    )


def test_t21_backdate(tmp_path):
    a = service(tmp_path)
    i = stock(a)
    run(a, i)
    a.app = replace(a.app, clock=clock("2026-01-03T00:00"))
    assert (
        report(a, "metrics", "editor")["operations"]["elapsed_seconds"]["unplanned"] == 172800
    )
    old = receipt(a, i.invoice_id, 1)
    for name, amount in (("fee", 100), ("infrastructure", 200)):
        assert entry(a, i, name, name, amount)["approved"]
    prior = report(a)
    assert prior["cost"]["approved_minutes"] is None
    before = effects(a)
    assert entry(a, i, "one", "work", actor="cfo").code == "DENIED"
    assert entry(a, i, "one", "work") == entry(a, i, "one", "work")
    c = report(a)["cost"]
    assert c["estimated_total_usd"] is None and c["known_usd"] == "3"
    assert entry(a, i, "two", "work", hourly_minor=4000, replaces="one")["approved"]
    c = report(a)["cost"]
    assert c["estimated_total_usd"] == "13" and c["rework_minutes"] == 15
    assert (
        report(a, cutoff=prior["cutoff"]) == prior
        and receipt(a, i.invoice_id, 1, old.cutoff) == old
    )
    assert effects(a) == (before[0] + 2, *before[1:]) and not journal(a)


@pytest.mark.parametrize(
    "decision,total",
    [("duplicate", 60000), ("distinct", 120000)],
    ids=["duplicate", "distinct"],
)
def test_t26_cash(tmp_path, decision, total):
    a = service(tmp_path)
    i, j = pair(a)
    prior = report(a)
    assert len(prior["disputes"]) == 1 and len(prior["disputes"][0]["alternatives"]) == 2
    assert not any(prior["totals_minor"].values())
    assert (
        a.execute(a.fixture("editor"), ruling(a, i, decision), 1, "rule")["decision"]
        == decision
    )
    assert report(a)["totals_minor"]["due_unscheduled"] == total
    for item in [i] if decision == "duplicate" else [i, j]:
        drain(a, item.invoice_id)
        assert pay(a, snapshot(a, item)).snapshot["payment"] == "PAID"
    assert report(a)["totals_minor"]["settled"] == total and len(journal(a)) == total // 60000
    assert report(a, cutoff=prior["cutoff"]) == prior


def test_t28_loss(tmp_path):
    a = service(tmp_path)
    i = stock(a)
    run(a, i)
    assert report(a)["cost"]["loss"]["realized_minor"] is None
    assert entry(a, i, "over", "error", 20000)["approved"]
    outcomes = race(
        tmp_path,
        lambda app, k: entry(
            app, i, "refund", "recovery", 5000, original="over", key="try" + k
        ),
    )
    assert sorted(getattr(r, "code", "accepted") for r in outcomes) == ["CONFLICT", "accepted"]
    winning = next(k for k, r in enumerate(outcomes) if isinstance(r, dict))
    before = effects(a)
    assert entry(a, i, "refund", "recovery", 5000, original="over", key="try" + str(winning))[
        "approved"
    ]
    assert entry(a, i, "another", "recovery", 15001, original="over").code == "INVALID"
    loss = report(a)["cost"]["loss"]
    assert loss["realized_minor"] == 15000 and loss["prevented_minor"] is None
    assert effects(a) == before and not journal(a)


def test_t13_periods():
    start, end = week_bounds(date(2027, 3, 8), ZoneInfo("America/Chicago"))
    assert (end - start).total_seconds() == 167 * 3600
    assert start == datetime.fromisoformat(
        "2027-03-08T06:00+00:00"
    ) and end == datetime.fromisoformat("2027-03-15T05:00+00:00")
    assert buckets(
        0, 10, [(0, 2, "active"), (2, 5, "unplanned"), (5, 9, "intentional")]
    ) == dict(active=2, unplanned=3, intentional=4, unknown=1)
    assert buckets(0, 12, [(0, 8, "active"), (5, 12, "active")])["active"] == 12


def test_t13_closures(tmp_path):
    ids = list("abcd")
    call = dict(call_id="one", fee_usd="30", status="Timeout")
    args = (
        ids,
        [call, call],
        [dict(source_id=i, minutes=0, hourly_usd=40, invoice_id=i) for i in ids],
        dict.fromkeys(ids, 0),
    )
    assert cost(*args, dict(a="paid", b="rejected"))["unit_cost_usd"] == "15"
    unknown = cost(*args, {})
    assert unknown["known_usd"] == "30" and unknown["unit_cost_usd"] is None
    from test_s08_approval import act, ready

    from acme.application.finance import Check

    a, rejection, state = ready(tmp_path)
    assert report(a)["pending_l3"] == 1
    act(a, state, outcome="reject")
    payment = submit(a, "paid", invoice_number="A431", due_date="2026-01-01")
    drain(a, payment.invoice_id)
    assert pay(a, snapshot(a, payment)).snapshot["payment"] == "PAID"
    open_items = [submit(a, k, invoice_number=k) for k in ("B123", "C678")]
    for index, item in enumerate([rejection, payment, *open_items]):
        assert entry(a, item, "time" + str(index), "work", hourly_minor=2000)["approved"]
        assert entry(a, item, "infra" + str(index), "infrastructure", 250)["approved"]
    prior = report(a)
    assert prior["cost"]["known_usd"] == "30.0" and prior["cost"]["unit_cost_usd"] is None

    def verify(item, outcome, **changes):
        check = Check(
            invoice_id=item.invoice_id,
            version=1,
            source_id="check-" + outcome,
            evidence_id="proof-" + outcome,
            verifier="auditor",
            service_date=date(2026, 1, 1),
            approved=True,
            outcome=outcome,
            **changes,
        )
        return a.execute(
            a.fixture("manager"),
            check,
            snapshot(a, item)["row_version"],
            "verify-" + item.invoice_id,
        )

    assert verify(open_items[0], "paid").code == "INVALID"
    assert verify(payment, "paid")["approved"]
    assert verify(rejection, "rejected", defect="incoming")["approved"]
    current = report(a)["cost"]
    assert current["obligations"] == 4 and Decimal(current["unit_cost_usd"]) == 15
    assert report(a, cutoff=prior["cutoff"]) == prior
    audit = report(a, "metrics", "auditor")["operations"]
    assert audit["verified_checks"] == 2 and audit["defects_by_origin"] == {"incoming": 1}
    assert len(journal(a)) == 1


BASE = dict(
    horizon_months=12,
    duplicate_usd=200000,
    duplicate_pct=40,
    implementation_usd=60000,
    invoices=1000,
    business_growth_pct=20,
)


def test_t13_preview(tmp_path):
    a = service(tmp_path)
    submit(a)
    before = effects(a)

    async def check(c):
        await c.get("/")
        assert (await c.get("/api/v1/brief")).status_code == 403
        for actor in ("it", "manager", "vp", "auditor", "cfo"):
            await switch(c, actor)
            assert (await c.get("/metrics")).status_code == 200
            full = (await c.get("/api/v1/metrics")).json()
            assert full["accepted"] == 1
            for measure in full["measures"]:
                filtered = (await c.get("/api/v1/metrics", params={"measure": measure})).json()
                assert filtered["accepted"] == 1 and filtered["operations"]
                assert all(
                    full["operations"][k] == v for k, v in filtered["operations"].items()
                )
        assert (await c.get("/api/v1/metrics?measure=Spend")).status_code == 422
        assert "Monday Morning Brief" in (await c.get("/")).text
        path = "/api/v1/scenarios/preview"
        assert (await c.post(path, json=BASE)).status_code == 403

        async def preview(**changes):
            return await c.post(path, headers=await headers(c, "preview"), json=BASE | changes)

        b = (await c.get("/api/v1/brief")).json()
        p = (await preview()).json()
        assert (
            p["net_usd"] == "20000"
            and p["break_even_pct"] == "30"
            and p["forecast_invoices"] is None
        )
        p = (
            await preview(
                invoice_growth_pct=20, batch_extra_usd=1, hourly_usd=30, batch_saved_minutes=10
            )
        ).json()
        assert (
            Decimal(p["forecast_invoices"]) == 1200
            and p["batch_net_capacity_usd"] == "4"
            and p["batch_break_even_minutes"] == "2"
        )
        capacity = (
            await preview(
                invoices=100,
                invoice_growth_pct=0,
                batch_extra_usd=1,
                hourly_usd=30,
                batch_saved_minutes=10,
                before_minutes_each=12,
                after_minutes_each=6,
                available_hours=15,
            )
        ).json()
        assert (
            capacity["batch_net_capacity_usd"] == "4"
            and capacity["batch_break_even_minutes"] == "2"
        )
        assert Decimal(capacity["potential_hiring_hours_avoided"]) == 5
        assert (await preview(duplicate_usd=0)).json()["break_even_pct"] is None
        assert (await preview(duplicate_usd=1)).json()["infeasible"]
        bad = await preview(duplicate_pct=1234567)
        assert bad.status_code == 422 and "1234567" not in bad.text
        assert (await c.get("/api/v1/brief")).json() == b
        assert (await c.get(b["detail"][0]["url"])).status_code == 200

    run_http(a, check)
    assert effects(a) == before and not journal(a)


def test_f57_scope(tmp_path):
    a = service(tmp_path)
    i = submit(a)
    with a.stores.write() as db:
        db.execute(
            "insert into revocation select grant_id,revision,?,'withdrawn' from grant_record where actor_id='cfo' and capability='read'",
            (a._now(),),
        )
        db.execute(
            "insert into grant_record values('restricted',1,'cfo','read',?,'2020-01-01',null)",
            (i.invoice_id,),
        )
    old = report(a, limit=1)
    j = submit(a, "other", invoice_number="777", total="777.00")
    assert report(a, limit=1) == old and old["next_cursor"] is None
    assert (
        a.query(a.fixture("cfo"), j.invoice_id, dict(kind="receipt_view", version=1)).code
        == "DENIED"
    )
    with a.stores.write() as db:
        db.execute("insert into revocation values('restricted',1,?,'withdrawn')", (a._now(),))
    assert report(a).code == "DENIED"
    assert (
        a.query(
            a.fixture("cfo"),
            i.invoice_id,
            dict(kind="receipt_view", version=1, cutoff=old["detail"][0]["event"]),
        ).code
        == "DENIED"
    )


@pytest.fixture
def web_service(tmp_path):
    a, i, p = planned(tmp_path, MON, ("2027-01-08",), "2027-01-08T18:00")
    a.app = replace(a.app, clock=clock("2027-01-11T18:00"))
    w = Worker(a)
    p = pay(a, p).snapshot
    assert do(a, "manager", edit(p, MON), p["row_version"])["event_id"]
    job = w.claim()
    assert job and w.process(job).snapshot["payment"] == "PAID"
    return a


def test_f57_history(web_service):
    a = web_service
    b = report(a, week="2027-01-04")
    assert (
        b["period"] == "Historical"
        and b["totals_minor"]["scheduled"] == 2900
        and b["totals_minor"]["settled"] == 0
    )
    assert report(a, week="2027-03-08")["period"] == "Projection"

    async def drill(c):
        import re
        from html import unescape

        await c.get("/")
        await switch(c, "cfo")
        html = (await c.get("/?week=2027-01-04")).text
        card = unescape(re.search(r'href="([^"]+)">Scheduled</a>', html)[1])
        selected = await c.get(card)
        assert (
            selected.status_code == 200
            and "$29.00" in selected.text
            and b["detail"][0]["url"] in selected.text
        )
        historical = await c.get(b["detail"][0]["url"])
        assert "PLANNED" in historical.text and "Historical" in historical.text
        form = await c.get("/simulator")
        assert "Business Simulator" in form.text
        token = (await headers(c, "preview"))["X-CSRF-Token"]
        preview = await c.post(
            "/api/v1/scenarios/preview",
            data=dict(BASE, csrf=token, command_id="form", invoice_growth_pct=""),
            headers={"Origin": str(c.base_url).rstrip("/")},
        )
        assert "20000" in preview.text and "200000" not in str(preview.url)

    run_http(a, drill)
    assert report(a)["totals_minor"]["settled"] == 2900 and len(journal(a)) == 1
    assert (
        receipt(a, b["detail"][0]["invoice_id"], 1, b["detail"][0]["event"]).payment["state"]
        == "PLANNED"
    )


def test_t13_browser(local_site, web_service):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    before = effects(web_service)
    with chromium() as browser, actor_page(browser, local_site, 1300, 900) as page:
        page.get_by_label("Demo user").select_option("cfo")
        page.get_by_role("button", name="Switch user").click()
        for day in ("2027-03-08", "2027-01-04"):
            page.get_by_label("Week containing").fill(day)
            page.get_by_text("Show week").click()
            expect(page.get_by_label("Week containing")).to_have_value(day)
        page.get_by_role("link", name="Decision Receipt").first.click()
        expect(page.locator("main")).to_contain_text("PLANNED")
        page.get_by_role("link", name="Business Simulator").click()
        for k, v in list(BASE.items())[:4]:
            page.locator(f'input[name="{k}"]').fill(str(v))
        page.get_by_text("Preview scenario").click()
        expect(page.locator("main")).to_contain_text("20000")
        assert "200000" not in page.url
    assert effects(web_service) == before


def test_t13_week_edges(tmp_path):
    a = service(tmp_path)
    a.app = replace(a.app, clock=clock("2027-03-08T06:00"))
    i = submit(a, due_date="2027-03-08")
    a.app = replace(a.app, clock=clock("2027-03-15T05:00"))
    submit(a, "second", invoice_number="829", due_date="2027-03-15")
    prior = report(a, week="2027-03-08")
    assert prior["accepted"] == 1 and prior["detail"][0]["invoice_id"] == i.invoice_id
    assert prior["totals_minor"]["due_unscheduled"] == 2900
    assert report(a)["accepted"] == 1 and report(a)["totals_minor"]["due_unscheduled"] == 2900
    assert not journal(a)


def test_f63_upgrade(tmp_path, monkeypatch):
    from test_s13_review import act, override, resume

    from acme.adapters.storage import MIGRATIONS

    with monkeypatch.context() as patch:
        patch.setitem(MIGRATIONS, "app", MIGRATIONS["app"][:15])
        a = service(tmp_path)
        i = stock(a)
        run(a, i)
    a = service(tmp_path)
    old = report(a, "metrics", "editor")
    assert len(old["operations"]["backlog"]) == 1
    override(a, i)
    new = report(a, "metrics", "editor")["operations"]
    assert (
        new["completed_by_staff"] == {"manager": 1} and new["distinct_completed_invoices"] == 1
    )
    assert new["step_wait_hours"] == {"External": [0]}
    assert report(a, "metrics", "auditor")["operations"]["overrides"] == 1
    assert report(a, "metrics", "editor", cutoff=old["cutoff"]) == old

    from test_s16_controls import propose

    assert propose(a, actor="it", area="technical", sla_hours=12)["status"] == "ACTIVE"
    pending = resume(a, i)
    a.app = replace(a.app, clock=clock("2026-01-01T14:00"))
    act(a, pending)
    vp = report(a, "metrics", "vp", measure="Approvals")["operations"]
    assert vp["sla_target_hours_by_revision"] == {"1": 12} and vp["sla_covered"] == 1
    assert vp["step_wait_hours"]["WAIT_AP"] == [14] and vp["sla_rate"] == 0
    after = report(a, "metrics", "editor")["operations"]
    assert (
        after["completed_by_staff"] == {"manager": 1, "approver": 1}
        and after["distinct_completed_invoices"] == 1
    )


def test_f64_unlinked(tmp_path):
    from acme.application.finance import UnallocatedFee

    a = service(tmp_path)
    i = submit(a)
    assert entry(a, i, "fee", "fee", 100)["approved"]
    cmd = UnallocatedFee(
        transaction="unlinked",
        source_id="statement",
        evidence_id="confirmed",
        service_date=date(2026, 1, 1),
        amount_minor=300,
        approved=True,
        verifier="auditor",
    )
    assert a.execute(a.fixture("manager"), cmd, 0, "record")["approved"]
    assert a.execute(a.fixture("manager"), cmd, 0, "again").code == "CONFLICT"
    ops = report(a, "metrics", "it")["operations"]
    assert (
        ops["distinct_calls"] == 2
        and ops["fees_per_accepted_usd"] == "4"
        and ops["unlinked_usd"] == "3"
    )
    assert report(a)["cost"]["known_usd"] == "1" and not journal(a)
    from test_s03_intake import send

    prior = report(a, "metrics", "it")
    assert send(a, b"broken", "broken.pdf", "failure").intake_outcome == "FAILED"
    assert report(a, "metrics", "it")["operations"]["intake_failures"] == 1
    assert report(a, "metrics", "it", cutoff=prior["cutoff"]) == prior


def test_t21_retry(tmp_path):
    import httpx
    from test_s07_grok import extraction, live, packet, response, step

    calls = []

    def handle(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"usage": {"fee_usd": "0.25"}})
        return response(
            extraction(packet(request)[2]), fee_usd="0.75", input_tokens=8, output_tokens=2
        )

    a = live(tmp_path, handle)
    step(a, submit(a))
    before = effects(a)
    ops = report(a, "metrics", "it")["operations"]
    assert ops["distinct_calls"] == len(calls) == 2 and ops["retries"] == 1
    assert ops["monthly_known_usd"] == ops["fees_per_accepted_usd"] == "1.00"
    assert ops["p95_ms"] is not None and ops["pending_tokens"] > 0
    assert report(a)["cost"]["fees_usd"] == "1.00"
    assert effects(a) == before and not journal(a)


def test_f74_exclusions(tmp_path):
    from test_s19_review import Sample, answer, do, get, seed

    a = service(tmp_path / "operating")
    submit(a)
    before = report(a)
    b, i = seed(tmp_path / "pilot")
    do(b, "editor", answer(get(b, i)))
    do(b, "auditor", Sample())
    (judge,) = get(b, "workspace", "vp", "originals")
    do(b, "vp", answer(judge))
    assert get(b, "workspace", "auditor", "assessment_report")["verified"]
    assert report(b).code == "DENIED" and report(a) == before and not journal(a)
    frame = [
        dict(
            stratum="paid",
            population=4,
            sample=2,
            probability=0.5,
            ids=list("abcd"),
            selected=["a", "b"],
        )
    ]
    args = (
        list("abcd"),
        [],
        [dict(source_id=i, invoice_id=i, minutes=0, hourly_usd=10) for i in "abcd"],
        dict.fromkeys("abcd", Decimal(5)),
    )
    c = cost(*args, dict(a="paid", b="incorrect"), frame=frame)
    assert Decimal(c["unit_cost_usd"]) == 10 and c["rate_standard_error"] > 0
    assert cost(*args, dict(a="paid", b="unresolved"), frame=frame)["unit_cost_usd"] is None


def test_t13_cell():
    from acme.evaluation.scoring import cell_cost

    row = dict(
        completed=True,
        calls=[dict(call_id="bill", fee_usd="1", status="failed")],
        infrastructure_usd="2",
        approved_work=[dict(source_id="log", hourly_usd="40", minutes=15)],
        verified_closure="rejected",
    )
    assert cell_cost([row])["unit_cost_usd"] == "13"
    assert cell_cost([dict(row, completed=False)])["unit_cost_usd"] is None
    assert cell_cost([dict(completed=False, calls=[dict(fee_usd=None)])])["missing"] == [
        "Unpriced attempts",
        "Infrastructure allocation",
        "Approved minutes",
    ]
