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
