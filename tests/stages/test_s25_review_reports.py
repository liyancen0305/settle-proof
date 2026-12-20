"""Read-only export and preview contracts for the reviewer demo."""

from io import BytesIO

import pdfplumber
import pytest
from test_s11_workspace import run_http
from test_s14_receipts import effects
from test_s15_operations import switch
from test_s17_schedule import planned
from test_s21_reporting import link

from acme.domain.economics import Scenario


def test_example_return():
    r = Scenario(
        horizon_months=12,
        duplicate_usd=1200000,
        duplicate_pct=20,
        implementation_usd=40000,
        incremental_operations_usd=20000,
    ).preview()
    assert (r["gross_usd"], r["net_usd"], r["roi_pct"], r["break_even_pct"]) == (
        "240000",
        "180000",
        "300",
        "5",
    )


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_scoped_pdf(tmp_path):
    service, _, _ = planned(tmp_path / "demo")
    before = effects(service)

    async def verify(client):
        await client.get("/")
        for actor, path, name, title in (
            ("cfo", "/?week=2027-01-04", "executive", "Executive Report"),
            ("auditor", "/audit", "audit", "Invoice Audit Report"),
        ):
            await switch(client, actor)
            assert (await client.get("/invoices?limit=1")).status_code == 200
            assert (await client.get("/exports/invoices.csv")).status_code == 200
            url = link(await client.get(path), name).replace(".csv", ".pdf")
            response = await client.get(url)
            assert response.status_code == 200
            with pdfplumber.open(BytesIO(response.content)) as pdf:
                assert pdf.pages
                for page in pdf.pages:
                    text = page.extract_text()
                    assert title in text and "Event cutoff" in text
                    assert all(
                        0 < c["x0"] < c["x1"] < page.width
                        and 0 < c["top"] < c["bottom"] < page.height
                        for c in page.chars
                    )
            await switch(client, "editor")
            assert (await client.get(url)).status_code == 403
            assert (await client.get("/simulator")).status_code == 403

    run_http(service, verify)
    assert before == effects(service)


def test_exhausted_claim(tmp_path):
    from test_s15_operations import broken, read

    from acme.application.support import Claim

    service, job = broken(tmp_path)
    command = Claim(job_id=job["event_id"])

    def execute(actor):
        return service.execute(
            service.fixture(actor), command, job["row_version"], "claim-" + actor
        )

    assert execute("manager").code == "DENIED"
    assert execute("it")["owner"] == "it"
    assert execute("it")["state"] == "claimed"
    assert execute("it_peer").code == "CONFLICT"
    assert read(service)["jobs"][0]["assignee"] == "it"


@pytest.mark.parametrize(
    "rate,draw,selected",
    [(0, 0, False), (1000, 999, True), (1000, 1000, False), (10000, 9999, True)],
)
def test_review_before_sampling(tmp_path, monkeypatch, rate, draw, selected):
    from test_s16_controls import activate, scalar, service, snapshot, start, submit

    monkeypatch.setattr("acme.application.approval.secrets.randbelow", lambda n: draw)
    s = service(tmp_path)
    activate(s, pilot="Limited", cohort="S05", sample_rate=rate)
    item = submit(s, total="500.00", line_items=[dict(item="WidgetA", quantity=1)])
    facts = start(s, item).snapshot
    assert facts["agent"]["review_complete"]
    assert scalar(
        s, "select max(event_id) from audit_event where action='agent.Reviewer'"
    ) < scalar(s, "select min(event_id) from audit_event where action='authorize'")
    assert facts["approval"]["sampled"] is selected
    assert facts["approval"]["state"] == ("WAIT_AP" if selected else "AUTO_APPROVED")
    assert scalar(s, "select count(*) from payment_attempt") == 0
    again = service(tmp_path)
    assert scalar(again, "select draw from sample") == draw
    assert snapshot(again, item)["approval"]["sampled"] is selected


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_offline_probe(tmp_path):
    import httpx
    from test_s03_intake import service
    from test_s12_intake import headers

    s = service(tmp_path)
    calls = []

    def probe(request):
        calls.append(request)
        assert not request.content and "Authorization" not in request.headers
        if len(calls) > 1:
            raise httpx.ReadTimeout("unavailable")
        return httpx.Response(200)

    async def verify(c):
        path = "/api/v1/settings/connection"
        await c.get("/")

        async def post(key):
            return await c.post(path, json=dict(confirm="yes"), headers=await headers(c, key))

        await switch(c, "it")
        assert (await post("no")).status_code == 403
        s.diagnostic_transport = httpx.MockTransport(probe)
        first = (await post("first")).json()
        assert first["success"] and first == (await post("first")).json()
        assert (await post("second")).json() == dict(
            status="Timed out", success=first["success"]
        )
        await switch(c, "editor")
        assert (await post("other")).status_code == 403

    run_http(s, verify)
    assert len(calls) == 2


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_review_access_and_currency(tmp_path):
    from test_s08_approval import ready
    from test_s12_intake import headers
    from test_s13_review import view

    from acme.adapters.storage import opaque

    s, item, facts = ready(tmp_path)

    async def verify(c):
        await c.get("/")
        for actor in ("approver", "manager", "vp", "auditor", "it", "it_peer", "editor"):
            await switch(c, actor)
            assert (await c.get("/simulator")).status_code == 403
            assert (
                await c.post(
                    "/api/v1/scenarios/preview", json={}, headers=await headers(c, opaque())
                )
            ).status_code == 403
            if actor != "auditor":
                assert (await c.get("/exports/invoices.csv")).status_code == 403
        row = next(r for r in view(s, item)["rows"] if r["name"] == "total")

        async def edit(amount):
            return await c.post(
                "/api/v1/invoices/" + item.invoice_id + "/revisions",
                headers=await headers(c, opaque()) | {"If-Match": str(facts["row_version"])},
                json=dict(
                    amount_usd=amount,
                    version=1,
                    evidence_ids=[row["id"]],
                    reason="Check source amount",
                ),
            )

        for value in ("0", "0.00", "0.001", "NaN", "Infinity", "-1", "1e4", "1,000", 2500):
            assert (await edit(value)).status_code == 422
        assert (await edit("2500.00")).status_code == 200
        updated = s.query(
            s.fixture("editor"), item.invoice_id, dict(kind="verification", version=2)
        )["f"]
        assert updated["edit"]["amount_minor"] == 250000
        assert updated["amount_minor"] == facts["amount_minor"]
        assert (await edit("10.00")).status_code == 412

    run_http(s, verify)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_display_percent_and_money(tmp_path):
    from test_s03_intake import service
    from test_s12_intake import headers

    from acme.adapters.storage import opaque

    s = service(tmp_path)

    async def verify(c):
        await c.get("/")
        await switch(c, "manager")

        async def change(name, value):
            h = await headers(c, opaque())
            return await c.post(
                "/api/v1/settings/changes",
                headers={"Origin": h["Origin"]},
                data=dict(
                    command_id=h["Idempotency-Key"],
                    csrf=h["X-CSRF-Token"],
                    revision="0",
                    area="business",
                    reason="Check business inputs",
                    display="scaled",
                    field=name,
                    value=value,
                ),
                follow_redirects=False,
            )

        for name, value in (
            ("sample_rate", "100.01"),
            ("sample_rate", "0.001"),
            ("l2_ceiling", "1e6"),
            ("l2_ceiling", "1000.001"),
        ):
            assert (await change(name, value)).status_code == 422
        for name, value, expected in (
            ("sample_rate", "10", 1000),
            ("l2_ceiling", "100000.00", 10000000),
        ):
            assert (await change(name, value)).status_code == 303
            section = (await c.get("/api/v1/settings")).json()["business"]
            assert section["history"][-1]["diff"][name] == expected
            assert section["current"][name] != expected

    run_http(s, verify)
