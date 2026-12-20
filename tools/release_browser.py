"""Loopback-only browser proof on synthetic data. Run in the disposable interpreter."""

import json
import socket
import sys
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

import uvicorn
from playwright.sync_api import expect

from acme.application.bootstrap import Profile, Settings
from acme.application.intake import Upload
from acme.application.service import compose
from acme.application.synchronous import drain, require
from acme.entrypoints.web import create_app
from acme.evaluation.correction import BILL
from acme.evaluation.scenarios import clock, decide, prepare
from tools.browser import actor_page, chromium
from tools.rehearse import ledger
from tools.rehearse import require as verify


@contextmanager
def serve(app, *, approval_demo=False):
    ready = Event()

    class Local(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets)
            ready.set()

    server = Local(
        uvicorn.Config(
            create_app(app, approval_demo=approval_demo),
            ws="none",
            access_log=False,
            proxy_headers=False,
            log_config=None,
        )
    )
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]})
        try:
            thread.start()
            verify(ready.wait(10) and server.started)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            if thread.ident:
                thread.join(10)
                verify(not thread.is_alive())


def switch(page, origin, actor):
    page.bring_to_front()
    # Pinned receipts intentionally omit the demo identity form.
    page.goto(origin)
    expect(page.locator("#actor")).to_be_attached()
    if not page.get_by_label("Demo user").is_visible():
        page.get_by_role("button", name="Menu", exact=True).click()
    page.get_by_label("Demo user").select_option(actor)
    page.get_by_role("button", name="Switch user").click()
    expect(page.locator(".bar")).to_contain_text(actor)


def await_state(page, url, state):
    page.bring_to_front()
    # Inspect the actual page used by the next action. An async predicate in
    # wait_for_function can return a truthy Promise while approval is still pending.
    field = "payment-state" if state == "PLANNED" else "approval-state"
    deadline = monotonic() + 30
    while monotonic() < deadline:
        response = page.goto(url)
        verify(response is not None and response.status == 200 and page.url == url)
        value = page.locator(f"#review > h2 > #{field}")
        if value.get_attribute("data-state") == state and value.inner_text() == {
            "WAIT_AP": "Pending AP approval",
            "WAIT_VP": "Pending VP approval",
            "PLANNED": "Scheduled",
        }.get(state, state):
            expect(value).to_be_visible()
            return
    raise TimeoutError(f"Review did not reach {state}")


def approve(page, url, actor):
    step = "VP" if actor == "vp" else "AP"
    await_state(page, url, "WAIT_" + step)
    expect(page.locator("#review")).to_have_attribute("data-actor", actor)
    expect(page.get_by_role("heading", name=step + " decision", exact=True)).to_be_visible()
    button = page.get_by_role("button", name="Approve", exact=True)
    expect(button).to_be_enabled()
    with page.expect_navigation(url=url), page.expect_response("**/decisions") as response:
        button.click()
    verify(response.value.status == 200)
    page.wait_for_load_state()


def check_layout(page, observations):
    """Record dimensions only. Page text and source values stay private."""
    # A visible form can still have browser defaults while its stylesheet is in flight.
    page.wait_for_load_state("load")
    result = page.evaluate("""() => {
      const main = document.querySelector('main');
      const issues = [];
      const css = document.querySelector('link[rel="stylesheet"][href="/static/workspace.css"]');
      if (!css?.sheet?.cssRules.length || css.sheet.disabled) issues.push("stylesheet");
      if (document.documentElement.scrollWidth > innerWidth) issues.push('overflow');
      if (main.innerText.trim().length <= 40) issues.push('empty');
      if (![...document.images].every(i => i.naturalWidth > 0)) issues.push('image');
      const controls = main.querySelectorAll(
        'button,.action,.figures h3,.money,.shadow pre,.shadow input,.shadow select,.shadow textarea'
      );
      for (const e of controls) {
        const r = e.getBoundingClientRect();
        if (!r.width) continue;
        if (r.left < -1 || r.right > innerWidth+1 ||
            e.scrollWidth > e.clientWidth+1 || parseFloat(getComputedStyle(e).fontSize) < 14)
          issues.push([e.tagName, r.left, r.right, e.scrollWidth, e.clientWidth,
                       getComputedStyle(e).fontSize]);
      }
      return {width: innerWidth, documentWidth: document.documentElement.scrollWidth, issues};
    }""")
    observations["layout"] = result
    verify(not result["issues"])


def exercise(browser, work, out, width, height, screens, observations):
    def page_at(origin):
        return actor_page(browser, origin, width, height, observations=observations)

    def capture(p, name):
        expect(p.locator("main")).to_be_visible()
        observations["step"] = name + "_layout"
        check_layout(p, observations)
        observations["step"] = name + "_screenshot"
        path = out / f"{name}-{width}.png"
        p.screenshot(path=path, full_page=True, animations="disabled")
        verify(path.stat().st_size > 5000)
        screens.append(path.name)

    observations.update(width=width, step="correction")
    app, item = prepare(work, "correction")
    invoice = item.invoice_id
    reviewed = drain(app, invoice)
    decide(app, decide(app, reviewed, "AP"), "VP")
    plan = drain(app, invoice)
    with serve(app) as origin, page_at(origin) as p:
        p.goto(
            f"{origin}/invoices/{invoice}/versions/1/receipt?run_id={plan.run_id}&as_of_event_id={plan.cutoff}"
        )
        expect(p.locator(".receipt h2")).to_have_count(7)
        expect(p.locator(".receipt")).to_contain_text("Scheduled 2028-02-29")
        p.get_by_text("Recommendations and corrections", exact=True).click()
        expect(p.locator(".receipt")).to_contain_text("Independent AI Reviewer challenge")
        button = p.locator(".reading").filter(has_text="Draft $1,500").get_by_role("button")
        button.press("Enter")
        expect(p.locator("dialog mark")).to_have_text("15000.00")
        p.keyboard.press("Escape")
        expect(button).to_be_focused()
        capture(p, "correction")
    verify(not ledger(app.app.root))
    observations["step"] = "blind"
    pilot = compose(Settings(Profile.PILOT, workspace=work / "blind"), clock("2026-01-01"))
    require(
        pilot.execute(
            pilot.fixture("manager"), Upload("sample.json", BytesIO(BILL)), 0, "shadow"
        )
    )
    with serve(pilot) as origin, page_at(origin) as p:
        p.get_by_role("link", name="Review original").click()
        expect(p.get_by_label("Total in cents")).to_be_visible()
        observations["step"] = "blind_privacy"
        verify(
            "recommendation" not in p.locator("main").inner_text().lower()
            and not p.get_by_label("Demo user").count()
        )
        capture(p, "blind")

    observations["step"] = "batch"
    demo = compose(Settings(workspace=work / "ui", business_calendar=True), clock("2026-01-01"))
    with (
        serve(demo) as origin,
        page_at(origin) as editor,
        page_at(origin) as ap,
        page_at(origin) as vp,
    ):
        expect(editor.locator(".bar")).to_contain_text("editor")
        editor.keyboard.press("Tab")
        expect(editor.get_by_role("link", name="Skip to content")).to_be_focused()
        files = batch_files()
        editor.locator("#picker").set_input_files(
            [
                dict(name=n, buffer=b, mimeType="application/octet-stream")
                for n, b in files.items()
            ]
        )
        editor.get_by_role("button", name="Submit invoices").click()
        expect(editor.get_by_role("heading", name="Batch results")).to_be_focused(timeout=30000)
        expect(editor.locator("#processing")).to_have_text(
            "No background work pending", timeout=40000
        )
        expect(editor.locator("#batch-summary")).to_contain_text("1 failed")
        expect(editor.locator("article").nth(1)).to_contain_text("Upload rejected")
        expect(editor.locator("article").first).to_contain_text("STOCK_SHORT")
        capture(editor, "batch")
        urls = [
            origin
            + editor.locator("article")
            .nth(i)
            .get_by_role("link", name="Open invoice")
            .get_attribute("href")
            for i in (0, 2, 3)
        ]
        held, review, high = urls
        observations["step"] = "evidence"
        editor.goto(held)
        expect(editor.locator("#review")).to_contain_text("STOCK_SHORT")
        editor.locator(".locate").filter(has_text="total ·").first.press("Enter")
        expect(editor.locator("mark")).to_have_text("15000.00")
        expect(editor.locator(".original")).to_be_focused()
        if width == 390:
            verify(
                editor.locator(".viewer").evaluate("e=>getComputedStyle(e).display==='block'")
            )
        capture(editor, "evidence")
        observations["step"] = "edit"
        editor.goto(review)
        old = origin + editor.get_by_role("link", name="Decision Receipt").get_attribute("href")
        editor.get_by_text("Correct amount", exact=True).click()
        form = editor.get_by_role("form", name="New revision")
        form.get_by_label("Amount (USD)").fill("5000.00")
        form.get_by_label("Evidence").select_option(label="total · 5000.00")
        form.get_by_label("Reason").fill("Re-entered verified source total")
        form.get_by_role("button").click()
        editor.wait_for_url("**/versions/2")
        new = editor.url
        await_state(editor, new, "WAIT_AP")
        verify(not editor.get_by_role("button", name="Approve", exact=True).count())
        observations["step"] = "denial"
        expect(editor.locator("#review")).to_have_attribute("data-actor", "editor")
        expect(editor.locator('form[action$="/decisions"]')).to_have_count(0)
        # Use only the editor's session and evidence for the unauthorized attempt.
        api = origin + "/api/v1"
        resource = api + new.removeprefix(origin)
        view = editor.request.get(resource + "/verification").json()
        facts = view["f"]
        verify(view["step"] is None and facts["approval"]["state"] == "WAIT_AP")
        total = next(row["id"] for row in view["rows"] if row["name"] == "total")
        body = dict(
            version=2,
            step="AP",
            round_id=facts["approval"]["round_id"],
            decision="approve",
            reason="Checked",
            evidence_ids=[total],
        )
        headers = {
            "Origin": origin,
            "X-CSRF-Token": editor.request.get(api + "/session").json()["csrf"],
            "Idempotency-Key": uuid4().hex,
            "If-Match": str(facts["row_version"]),
        }
        denied = editor.request.post(
            resource.rsplit("/versions/", 1)[0] + "/decisions", headers=headers, data=body
        )
        observations["editor_status"] = denied.status
        verify(denied.status == 403 and not ledger(demo.app.root))
        with demo.stores.connect() as db:
            verify(db.execute("select count(*) from decision").fetchone()[0] == 0)
        observations["step"] = "ap"
        switch(ap, origin, "approver")
        approve(ap, new, "approver")
        await_state(editor, new, "PLANNED")
        observations["step"] = "vp"
        approve(ap, high, "approver")
        switch(vp, origin, "vp")
        approve(vp, high, "vp")
        await_state(editor, high, "PLANNED")
        editor.goto(old)
        observations["step"] = "history"
        editor.reload()
        expect(editor.locator(".receipt")).to_contain_text("Version 1")
        switch(editor, origin, "auditor")
        editor.goto(old)
        expect(editor.locator(".receipt")).to_contain_text("Version 1")
        verify(not editor.get_by_role("button", name="Approve", exact=True).count())
        observations["step"] = "brief"
        switch(editor, origin, "cfo")
        expect(editor.get_by_role("heading", name="Monday Morning Brief")).to_be_visible()
        expect(editor.locator(".figures h3").first).to_contain_text("$0.00")
        expect(editor.locator("main")).to_contain_text("N/A")
        capture(editor, "brief")
        editor.goto(old)
        expect(editor.locator(".receipt")).to_contain_text("Historical · Version 1")
        observations["step"] = "redaction"
        expect(editor.locator("[data-preview]")).to_have_count(0)
        expect(editor.locator(".receipt")).to_contain_text("Withheld")
    verify(not ledger(demo.app.root))
    with demo.stores.connect() as db:
        verify(
            [r[0] for r in db.execute("select actor_id from decision order by rowid")]
            == ["approver", "approver", "vp"]
        )


def batch_files():
    return {
        "hold.json": BILL.replace(b"SYN-42", b"WH-999")
        .replace(b"WidgetA", b"GadgetX")
        .replace(b'"quantity":1', b'"quantity":20')
        .replace(b"15000.00", b"750.00")
        .replace(b'"total":"750.00"', b'"total":"15000.00"'),
        "bad.pdf": b"%PDF-broken",
        "review.json": BILL.replace(b"SYN-42", b"ORDER-372").replace(b"15000", b"5000"),
        "high.json": BILL.replace(b"15000", b"18000"),
    }


if __name__ == "__main__":
    work, out = map(Path, sys.argv[1:])
    screens = []
    observations = dict(loopback=0, external=0, page_errors=0, step="launch")
    try:
        with chromium() as browser:
            for width, height in [(1440, 900), (390, 844)]:
                exercise(browser, work / str(width), out, width, height, screens, observations)
        verify(
            observations["loopback"]
            and not observations["external"]
            and not observations["page_errors"]
        )
    finally:
        (out / "browser.json").write_text(json.dumps(observations))
    (out / "screens.json").write_text(json.dumps(screens))
