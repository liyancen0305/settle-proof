import re
from html import unescape

import pytest
from test_s11_workspace import counts, run_http
from test_s13_review import headers, override, resume, run, service, stock

from acme.application.synchronous import drain, receipt
from acme.evaluation.scenarios import clock, decide, prepare, reopen

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def scheduled(root):
    app, item = prepare(root, "correction")
    invoice = item.invoice_id
    reviewed = drain(app, invoice)
    decide(app, decide(app, reviewed, "AP"), "VP")
    return app, drain(app, invoice)


def url(r):
    return f"/invoices/{r.overview['invoice_id']}/versions/1/receipt?run_id={r.run_id}&as_of_event_id={r.cutoff}"


def effects(a):
    with a.stores.connect() as db:
        return counts(a) + tuple(
            db.execute(f"select count(*) from {table}").fetchone()[0]
            for table in ("decision", "work", "call_outcome", "stage_result")
        )


def test_t12_cutoff(tmp_path):
    a, plan = scheduled(tmp_path)
    assert plan.cutoff == 15 and plan.processing["human_interventions"] == 2
    invoice = plan.overview["invoice_id"]
    assert receipt(a, invoice, 1, 12).processing["human_interventions"] == 0

    async def check(c):
        await c.get("/")
        for r in cases:
            for _ in range(2):
                data = (await c.get("/api/v1" + url(r))).json()
                assert data["payment"] == r.payment and data["review"] == r.review
                html = (await c.get(url(r))).text
                assert html.count("<h2>") == 7 and "Required L3" in html
                assert "Draft $1,500.00" in html and "Verified $15,000.00" in html
                assert "Staff ID approver" in html and "Staff ID vp" in html
                assert "account_ref" not in html + str(data)
                if r.payment["state"] == "PLANNED":
                    assert "Actual —" in html and "bank_reference" not in str(data)
                    if len(cases) > 1:
                        assert "Historical" in html and cases[1].payment[
                            "bank_reference"
                        ] not in html + str(data)
                    preview = unescape(re.search(r'data-preview="([^"]+field=total)"', html)[1])
                    assert (await c.get(preview)).json()["value"] == "15000.00"
                    assert (await c.get(preview.replace(r.run_id, "wrong"))).status_code == 404
                else:
                    assert "Actual 2028-02-29" in html and r.payment["bank_reference"] in html
        for target in (
            url(plan).replace(plan.run_id, "wrong"),
            url(plan).replace("versions/1", "versions/2"),
            url(plan).replace("=15", "=100"),
        ):
            assert (await c.get("/api/v1" + target)).status_code == 404

    cases = [plan]
    before = effects(a)
    run_http(a, check)
    assert effects(a) == before and before[4] == 0
    a = reopen(a.app.root, clock(plan.payment["target_date"]))
    cases.append(drain(a, invoice))
    before = effects(a)
    run_http(a, check)
    assert effects(a) == before and before[4] == 1


def test_t10_exception(tmp_path):
    a = service(tmp_path)
    i = stock(a)
    run(a, i)
    old = receipt(a, i.invoice_id, 1)
    override(a, i)
    resume(a, i)
    new = receipt(a, i.invoice_id, 1)
    assert new.validation["overrides"][0]["reviewer"] == "manager"
    assert receipt(a, i.invoice_id, 1, old.cutoff) == old

    async def check(c):
        await c.get("/")
        html = (await c.get(url(old))).text
        assert "STOCK_SHORT" in html and "Override Approved" not in html
        assert "Override Approved" in (await c.get(url(new))).text

    run_http(a, check)
    assert counts(a)[4] == 0


def test_t12_scope(tmp_path):
    a = service(tmp_path)
    i = stock(a)
    run(a, i)
    r = receipt(a, i.invoice_id, 1)
    path = url(r).split("?")[0]

    async def check(c):
        assert (await c.get(path)).status_code == 401
        await c.get("/")
        assert (await c.get(path + "/trace")).status_code == 404
        assert (await c.get(path + "?comparison=1")).status_code == 422
        preview = unescape(re.search(r'data-preview="([^"]+)"', (await c.get(path)).text)[1])
        assert (
            await c.post(
                "/api/v1/demo/session",
                headers=await headers(c, "switch"),
                json=dict(actor="cfo"),
            )
        ).status_code == 200
        for prefix in ("", "/api/v1"):
            result = await c.get(prefix + path)
            assert result.status_code == 200
            for secret in (
                "data-preview",
                "/source/",
                "/evidence/",
                r.run_id,
                "STOCK_SHORT",
                "AI Decision History",
                "account_ref",
            ):
                assert secret not in result.text
        assert (await c.get(preview)).status_code == 403
        with a.stores.write() as db:
            db.execute(
                "insert into revocation select grant_id,revision,?,'withdrawn' from grant_record where actor_id='cfo' and capability='read'",
                (a._now(),),
            )
        assert (await c.get(path)).status_code == 403

    run_http(a, check)


@pytest.fixture
def web_service(tmp_path):
    a, r = scheduled(tmp_path)
    a.plan = r
    return a


@pytest.mark.parametrize("width", [1280, 375], ids=["desktop", "phone"])
def test_t12_browser(web_service, local_site, width):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    with chromium() as browser, actor_page(browser, local_site, width, 840) as page:
        previews = []
        page.on(
            "request", lambda req: previews.append(req.url) if "/source/" in req.url else None
        )
        plan = web_service.plan
        page.goto(local_site + url(plan))
        expect(page.locator(".receipt h2")).to_have_count(7)
        assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
        page.get_by_text("Recommendations and corrections").click()
        for text in (
            "Independent AI Reviewer challenge",
            "Staff ID approver",
            "Staff ID vp",
            "Actual —",
            "Scheduled 2028-02-29",
        ):
            expect(page.locator(".receipt")).to_contain_text(text)
        assert not previews
        button = page.locator(".reading").filter(has_text="Draft $1,500").get_by_role("button")
        button.press("Enter")
        expect(page.locator("dialog mark")).to_have_text("15000.00")
        assert (
            len(previews) == 1
            and plan.run_id in previews[0]
            and "as_of_event_id=15" in previews[0]
        )
        page.keyboard.press("Escape")
        expect(button).to_be_focused()


def test_f77_gallery(tmp_path):
    import json

    from test_s10_cli import scenario

    from acme.application.bootstrap import PROJECT
    from acme.evaluation.gallery import publish
    from acme.evaluation.official import run as official

    index = official(tmp_path)
    source = tmp_path / "reports/official/index.json"
    extended = tmp_path / "extended.jsonl"
    records = scenario(tmp_path, "correction")
    extended.write_text("".join(json.dumps(x) + "\n" for x in records))
    root = tmp_path / "out"
    root.mkdir()
    readme = root / "README.md"
    readme.write_text("# Keep me\n")

    def snapshot():
        publish(source, extended, root)
        return {p: p.read_bytes() for p in root.rglob("*.md")}

    first = snapshot()
    assert first == snapshot() and readme.read_text().startswith("# Keep me")
    for base in (root, PROJECT):
        guide = "README.md" if base == root else "docs/verification.md"
        for doc in (base / guide, base / "docs/gallery/index.md"):
            links = re.findall(r"\]\(([^)]+-offline-[^)]+\.md)\)", doc.read_text())
            assert len(links) == 21
            for link in links:
                file = doc.parent / link
                text = file.read_text()
                assert (
                    text.count("## ") == 7
                    and file.name.split("-offline-")[1].split("-")[0] in text
                )
                assert not re.search(
                    r"account|https?://|@|api.key|bearer|prompt_text|provider_ref|Synthetic Supply|Atlas Industrial|trace|\\x00",
                    text,
                    re.I,
                )
    for row in index["rows"]:
        text = next(p.read_text() for p in first if row["run_id"] in p.name)
        assert all(row[k] in text for k in ("receipt_id", "invoice_id", "run_id"))
    assert "STOCK_SHORT" in readme.read_text()
    index["rows"][0]["receipt_id"] = "wrong"
    source.write_text(json.dumps(index))
    with pytest.raises(ValueError):
        snapshot()
    index["rows"].pop(0)
    source.write_text(json.dumps(index))
    snapshot()
    assert "Pending test" in readme.read_text()


def test_f53_receipt_browser(local_site, web_service):
    import json

    from playwright.sync_api import expect
    from test_s03_intake import pdf, send

    from tools.browser import actor_page, chromium

    with chromium() as browser, actor_page(browser, local_site, 390, 850) as page:
        held = drain(web_service, stock(web_service).invoice_id)
        page.goto(local_site + url(held))
        expect(page.locator(".finding").first).to_contain_text("STOCK_SHORT")
        page.emulate_media(media="print")
        expect(page.locator(".finding").first).to_be_visible()
        page.emulate_media(media="screen")
        item = send(web_service, pdf(), "invoice.pdf", "pdf")
        r = drain(web_service, item.invoice_id)
        page.goto(local_site + url(r))
        page.locator(".reading").filter(has_text="total").get_by_role("button").press("Enter")
        canvas = page.locator("canvas")
        expect(canvas).to_be_visible()
        initial = json.loads(canvas.get_attribute("data-rect"))
        page.get_by_role("button", name="Zoom").click()
        assert json.loads(canvas.get_attribute("data-rect")) == pytest.approx(
            [2 * x for x in initial]
        )


def test_t21_billed_retry(tmp_path):
    import httpx
    from test_s07_grok import RATES, extraction, live, packet, response, step, submit

    from acme.application.usage import Usage, settle

    calls = []

    def handle(req):
        calls.append(req.method)
        if len(calls) == 1:
            raise httpx.ReadTimeout("synthetic")
        if len(calls) == 2:
            return httpx.Response(429, json={"usage": {"fee_usd": "0.001"}})
        return response(extraction(packet(req)[2]), input_tokens=1000, output_tokens=200)

    a = live(tmp_path, handle, rates=RATES)
    i = submit(a)
    result = step(a, i)
    old = receipt(a, i.invoice_id, 1, result.event_id)
    assert len(calls) == 3 and old.processing["cost_reason"] == "COST_UNKNOWN"
    rows = old.processing["attempts"]
    assert [r["fee_source"] for r in rows] == ["Unknown", "Reported", "Estimated"]
    assert settle(a, rows[0]["call_id"], "late", Usage(fee_usd="0.002"))
    assert not settle(a, rows[0]["call_id"], "late", Usage(fee_usd="0.002"))
    before = effects(a)
    now = receipt(a, i.invoice_id, 1)
    assert now.processing["provider_cost_usd"] == "0.0066"
    assert now.processing["agents"]["Extraction"] == dict(calls=3, fee_usd="0.0066")
    assert receipt(a, i.invoice_id, 1, result.event_id) == old
    assert effects(a) == before and before[4] == 0 and len(calls) == 3


def test_t12_blind_boundary(tmp_path):
    from acme.application.bootstrap import Profile

    a = service(tmp_path, Profile.PILOT)
    for q in (
        dict(kind="receipt", version=1),
        dict(kind="receipt_view", version=1),
        dict(kind="evidence"),
        dict(kind="invoices"),
        dict(kind="comparison"),
    ):
        assert a.query(a.fixture("editor"), "workspace", q).code == "DENIED"
    assert not any(effects(a))


def test_t12_cross_invoice(tmp_path):
    from test_s03_intake import pdf, send

    a = service(tmp_path)
    left = drain(a, stock(a).invoice_id)
    right = drain(a, send(a, pdf(), "invoice.pdf", "pdf").invoice_id)
    assert left.run_id and right.run_id and left.run_id != right.run_id

    async def check(c):
        await c.get("/")
        for prefix in ("", "/api/v1"):
            assert (
                await c.get(prefix + url(left).replace(left.run_id, right.run_id))
            ).status_code == 404
        data = await c.get(url(right))
        src = unescape(re.search(r'data-preview="([^"]+field=total)"', data.text)[1])
        assert (await c.get(src)).json()["box"]
        assert (await c.get(src + "&image=true")).content.startswith(b"\x89PNG")
        assert (await c.get(src.replace(right.run_id, left.run_id))).status_code == 404

    before = effects(a)
    run_http(a, check)
    assert before == effects(a)


def test_f77_intake(tmp_path):
    from io import BytesIO

    from acme.application.synchronous import intake
    from acme.evaluation.gallery import md, render

    a = service(tmp_path)
    item, r = intake(a, "private.json", BytesIO(b'{"unclosed"'))
    assert not item.invoice_id
    text, outcome = render(r, "Invalid input", "Synthetic")
    assert item.item_id in text and "No invoice created" in text and "INVALID_FILE" in outcome
    assert "private.json" not in text and not counts(a)[4]
    assert not re.search(r"[|<>\[\]\n]", md("[bad](private)|<html>\n"))


def test_t12_rejection_and_comments(tmp_path):
    from test_s08_approval import decision, ready

    from acme.application.approval import Comment

    a, i, f = ready(tmp_path)
    before = receipt(a, i.invoice_id, 1)
    comment = a.execute(
        a.fixture("editor"),
        Comment(invoice_id=i.invoice_id, version=1, reason="<script>draft</script>"),
        f["row_version"],
        "note",
    )
    cmd = decision(f, outcome="reject")
    result = a.execute(a.fixture("approver"), cmd, comment.snapshot["row_version"], "reject")
    assert result.snapshot["approval"]["state"] == "REJECTED"
    after = receipt(a, i.invoice_id, 1)

    async def check(c):
        await c.get("/")
        html = (await c.get(url(after))).text
        assert "&lt;script&gt;draft" in html and "<script>draft" not in html
        assert "REJECTED" in html and cmd.reason in html
        old = (await c.get(url(before))).text
        assert "REJECTED" not in old and "draft" not in old

    run_http(a, check)
    assert counts(a)[4] == 0
