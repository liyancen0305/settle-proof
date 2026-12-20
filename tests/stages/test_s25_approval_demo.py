"""Exercise production session switching and decisions in a disposable demo only."""

import json
import os
import time
from pathlib import Path
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from acme.application.synchronous import receipt
from acme.entrypoints.approval_demo import CASES, seed
from tools.browser import actor_page, chromium
from tools.release_browser import serve, switch

AP, VP, HAND = [c[0] for c in CASES]


def evidence(service):
    with service.stores.connect() as db:
        return [
            tuple(row)
            for row in db.execute(
                "select invoice_id, event_id, action from audit_event order by event_id"
            )
        ]


def check_bank(service):
    with service.stores.connect("bank") as bank:
        assert not bank.execute("select 1 from journal").fetchone()


def ids(root):
    return {key: (root / (key + ".ready")).read_text() for key in (AP, VP, HAND)}


def test_seed_recovery(tmp_path):
    s = seed(tmp_path)
    original = ids(tmp_path)
    events = evidence(s)
    assert sum(e[2] == "agent.Reviewer" for e in events) == 3
    for number, total, *_ in CASES:
        i = original[number]
        r = receipt(s, i, 1)
        assert r.overview["amount_minor"] == total * 100
        assert r.approval["state"] == ("WAIT_VP" if number == VP else "WAIT_AP")
        assert r.approval["effective"] == (2 if number == AP else 3)
        f = s.query(s.fixture("editor"), i, dict(version=1)).snapshot
        assert f["agent"]["review_complete"] and f["observations"] and not f["holds"]
    (tmp_path / (VP + ".ready")).unlink()
    for _ in range(2):
        s = seed(tmp_path)
        assert ids(tmp_path) == original and events == evidence(s)
        check_bank(s)
    with pytest.raises(ValueError):
        seed(tmp_path / "workspace")


def shot(page, name):
    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    if folder := os.environ.get("APPROVAL_PROOF"):
        page.screenshot(path=str(Path(folder) / (name + ".png")), animations="disabled")


def card(p, key):
    return p.locator(f'article[data-number="{key}"]')


def ready(p, key):
    card(p, key).get_by_role("link", name="Review & Approve").click()
    expect(p.locator("#eligibility")).to_contain_text("Ready for your approval")
    expect(p.locator("#eligibility")).to_contain_text(key)
    control = p.get_by_role("button", name="Approve & Next", exact=True)
    expect(control).to_be_enabled()
    expect(control).to_be_in_viewport()
    return control


def submit(p, control):
    with p.expect_response("**/decisions") as pending:
        control.click()
    assert pending.value.status == 200


def settled(s, i):
    for _ in range(80):
        r = receipt(s, i, 1)
        if r.payment["state"] == "PLANNED":
            return r
        time.sleep(0.25)
    raise AssertionError(r.payment["state"])


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_demo_journey(tmp_path):
    s = seed(tmp_path)
    keys = ids(tmp_path)
    with (
        serve(s, approval_demo=True) as url,
        chromium() as browser,
        actor_page(browser, url, 1440, 900) as p,
    ):
        switch(p, url, "approver")
        expect(p.locator(".counts strong")).to_have_text(["2", "0", "0"])
        expect(p.locator(".demo-guide")).to_contain_text("Synthetic demo")
        assert all(c["name"] != "acme_session" for c in p.context.cookies())
        p.context.add_cookies([dict(name="acme_session", value="other-demo", url=url)])
        p.reload()
        expect(p.locator(".bar")).to_contain_text("approver")
        shot(p, "ap-queue")
        p.set_viewport_size(dict(width=390, height=844))
        shot(p, "mobile-queue")
        for label in ["Priority", "Current Status", "Blocking Reason", "Next Action"]:
            expect(card(p, AP).get_by_text(label, exact=True)).to_be_in_viewport()
        p.set_viewport_size(dict(width=1440, height=900))
        p.locator(".counts a").first.press("Enter")
        expect(p.locator(".work")).to_have_count(2)
        control = ready(p, AP)
        p.evaluate("window.scrollTo(0,0)")
        shot(p, "ap-ready")
        p.locator(".locate").first.click()
        expect(p.locator(".location")).to_contain_text("JSON Pointer")
        p.locator("#back-list").click()
        expect(p.locator(".work")).to_have_count(2)
        submit(p, ready(p, AP))
        p.wait_for_url("**/" + keys[HAND] + "/versions/1")
        assert not receipt(s, keys[HAND], 1).approval["decisions"]
        first = settled(s, keys[AP])
        assert [d["step"] for d in first.approval["decisions"]] == ["AP"]
        switch(p, url, "vp")
        expect(p.locator(".counts strong").first).to_have_text("1")
        expect(card(p, HAND)).to_contain_text("Waiting for AP approval before VP review")
        card(p, HAND).get_by_role("link", name=HAND).click()
        expect(p.locator(".decision")).to_have_count(0)
        token = p.locator("#rail input[name=csrf]").input_value()
        subject = keys[HAND]
        pending = receipt(s, subject, 1)
        anchor = s.query(s.fixture("vp"), subject, dict(kind="verification", version=1))
        data = dict(
            step="VP",
            round_id=pending.approval["round_id"],
            decision="approve",
            version=1,
            reason="Check step",
            evidence_ids=[next(r["id"] for r in anchor["rows"] if r["name"] == "total")],
        )

        def request():
            return p.request.post(
                f"{url}/api/v1/invoices/{subject}/decisions",
                headers={
                    "Origin": url,
                    "X-CSRF-Token": token,
                    "If-Match": str(pending.overview["row_version"]),
                    "Idempotency-Key": uuid4().hex,
                },
                data=data,
            )

        assert request().status in (403, 412)
        assert not receipt(s, subject, 1).approval["decisions"]
        p.goto(url)
        control = ready(p, VP)
        expect(p.locator("#eligibility")).to_contain_text("AP · approver · approve")
        p.evaluate("window.scrollTo(0,0)")
        shot(p, "vp-ready")
        submit(p, control)
        expect(p.locator("#review")).to_contain_text("No decisions waiting")
        assert [d["actor_id"] for d in settled(s, keys[VP]).approval["decisions"]] == [
            "approver",
            "vp",
        ]
        switch(p, url, "approver")
        submit(p, ready(p, HAND))
        expect(p.locator("#review")).to_contain_text("No decisions waiting")
        assert receipt(s, subject, 1).approval["state"] == "WAIT_VP"
        switch(p, url, "vp")
        submit(p, ready(p, HAND))
        expect(p.locator("#review")).to_contain_text("No decisions waiting")
        token = p.locator("#rail input[name=csrf]").input_value()
        assert request().status == 412
        assert [d["actor_id"] for d in settled(s, subject).approval["decisions"]] == [
            "approver",
            "vp",
        ]
        check_bank(s)
        assert any(
            c["name"] == "acme_session" and c["value"] == "other-demo"
            for c in p.context.cookies()
        )
    assert evidence(s) == evidence(seed(tmp_path))


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_demo_hold(tmp_path):
    s = seed(tmp_path)
    number = "INV-90500"
    email = "https://example.invalid/synthetic"
    bill = dict(
        invoice_number=number,
        vendor="Unlisted Synthetic Works",
        currency="USD",
        due_date="2029-12-22",
        total="500.00",
        tax="0",
        discount="0",
        freight="0",
        line_items=[dict(item="WidgetB", quantity=1, unit_price="500.00")],
    )
    with (
        serve(s, approval_demo=True) as url,
        chromium() as browser,
        actor_page(browser, url, 1440, 900) as p,
    ):
        p.locator(".intake summary").press("Enter")
        with p.expect_file_chooser() as choice:
            p.get_by_role("button", name="Choose files").click()
        choice.value.set_files(
            dict(
                name="hold.json", mimeType="application/json", buffer=json.dumps(bill).encode()
            )
        )
        p.get_by_label("Original Email").fill(email)
        p.get_by_role("button", name="Submit invoices").click()
        expect(p.locator("#processing")).to_have_text(
            "No background work pending", timeout=30000
        )
        p.get_by_role("link", name="Open invoice").click()
        target = p.url
        expect(p.locator("#eligibility")).to_contain_text("Approval blocked")
        expect(p.get_by_role("button", name="Approve & Next")).to_be_disabled()
        expect(p.locator("#eligibility")).to_contain_text("Supplier could not be matched")
        shot(p, "blocked")
        p.get_by_role("link", name="Verify supplier").click()
        expect(p.locator("#findings")).to_be_in_viewport()
        p.goto(url + "/invoices")
        p.get_by_label("Supplier", exact=True).fill("Unlisted")
        p.get_by_label("Invoice number").fill(number)
        p.get_by_role("button", name="Search", exact=True).click()
        expect(p.locator(".work")).to_have_count(1)
        expect(card(p, number).get_by_text("Original Email")).to_have_attribute("href", email)
        switch(p, url, "manager")
        expect(p.locator(".counts strong")).to_have_text(["0", "1", "0"])
        p.goto(target)
        expect(p.get_by_role("button", name="Approve & Next")).to_be_disabled()
        switch(p, url, "approver")
        assert (
            email not in p.content()
            and email not in p.request.get(url + "/api/v1/invoices").text()
        )
        check_bank(s)
