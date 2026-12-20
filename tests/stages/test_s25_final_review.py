"""Final release invariants across installations and read surfaces."""

import sqlite3

import pytest

from acme.adapters.storage import MIGRATIONS
from acme.application.bootstrap import Settings
from acme.application.service import compose


def test_f03_atomic_upgrade(tmp_path, monkeypatch):
    settings = Settings(workspace=tmp_path / "old")
    service = compose(settings)
    versions = MIGRATIONS["app"]
    monkeypatch.setitem(
        MIGRATIONS, "app", (*versions, "create table staged(id integer);", "invalid;")
    )
    with pytest.raises(sqlite3.Error):
        compose(settings)
    with service.stores.connect() as db:
        assert db.execute("pragma user_version").fetchone()[0] == len(versions)
        assert not db.execute("select 1 from sqlite_master where name='staged'").fetchone()
    monkeypatch.setitem(MIGRATIONS, "app", versions)
    assert compose(settings).workspace_id == service.workspace_id


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_t12_correction_surfaces(tmp_path):
    import re

    from test_s09_payment import journal
    from test_s10_cli import scenario
    from test_s11_workspace import run_http
    from test_s14_receipts import effects, url

    from acme.application.bootstrap import PROJECT
    from acme.application.synchronous import receipt
    from acme.evaluation.gallery import render
    from acme.evaluation.official import read_receipt
    from acme.evaluation.scenarios import clock, reopen

    *_, plan, due, result = scenario(tmp_path, "correction")
    service = reopen((tmp_path / plan["receipt_ref"]).parent.parent, clock("2028-02-29"))
    [entry] = journal(service)
    assert entry["outcome"] == result["payment_status"] == "PAID"
    assert entry["payment_id"] == plan["payment_id"] == due["payment_id"]
    assert entry["provider_ref"] == due["bank_reference"]
    before = effects(service)
    index = (PROJECT / "docs/gallery/index.md").read_text()
    links = re.findall(r"\]\((synthetic-correction-[^)]+\.md)\)", index)
    assert len(links) == 2

    async def inspect(client):
        await client.get("/")
        for row, link, title, state, attempts in zip(
            (plan, due), links, ("future plan", "due"), ("PLANNED", "PAID"), (0, 1), strict=True
        ):
            snapshot = read_receipt(tmp_path, row | dict(cutoff=row["event_id"]))
            assert snapshot == receipt(service, plan["invoice_id"], 1, row["event_id"])
            assert snapshot.run_id == plan["run_id"]
            static, _ = render(snapshot, title, "Synthetic")
            published = (PROJECT / "docs/gallery" / link).read_text()
            assert snapshot.run_id not in published
            for page in (static, published):
                for fact in (
                    "$1,500.00",
                    "$15,000.00",
                    "Recommendation L2 → L3",
                    "Required L3 · AP approve then VP approve",
                    f"Simulated Payment · {state}",
                    f"Attempts {attempts}",
                    "0 provider calls",
                ):
                    assert fact in page
                assert entry["provider_ref"] not in page and entry["payment_id"] not in page
            html = (await client.get(url(snapshot))).text
            data = (await client.get("/api/v1" + url(snapshot))).json()
            assert data["payment"] == snapshot.payment
            assert data["overview"]["amount_minor"] == 1500000
            assert [d["actor_id"] for d in data["approval"]["decisions"]] == ["approver", "vp"]
            source = data["review"]["discrepancy"]["source_read_id"]
            assert source in html and source in static
            assert (entry["provider_ref"] in html) == bool(attempts)
            assert (
                "Simulated debit recorded" if attempts else "Scheduled · No debit attempted"
            ) in html
            assert (
                await client.get(url(snapshot).replace(plan["run_id"], "wrong"))
            ).status_code == 404

    run_http(service, inspect)
    assert effects(service) == before and journal(service) == [entry]


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_t06_conflict_retry(tmp_path):
    from test_s08_approval import ready
    from test_s09_payment import journal
    from test_s11_workspace import run_http
    from test_s13_review import API, headers, view
    from test_s14_receipts import effects

    app, item, state = ready(tmp_path)

    async def exercise(client):
        await client.get("/")
        base = "/invoices/" + item.invoice_id
        anchor = next(r for r in view(app, item)["rows"] if r["name"] == "total")
        body = dict(
            amount_minor=50000,
            version=1,
            reason="Verify disputed amount",
            evidence_ids=[anchor["id"]],
        )
        original = await headers(client, "edit-original") | {
            "If-Match": str(state["row_version"])
        }

        async def submit(h):
            return await client.post(API + base + "/revisions", json=body, headers=h)

        assert (await submit(original)).json()["version"] == 2
        before = effects(app)
        for _ in range(2):
            page = await client.get(base + "/versions/2")
            assert "CANDIDATE_CONFLICT" in page.text and "Decision reason" not in page.text
        assert (await submit(original | {"Idempotency-Key": "stale"})).status_code == 412
        with app.stores.write() as db:
            db.execute(
                "insert into revocation select grant_id,revision,?,'withdrawn' from grant_record where actor_id='editor' and capability='edit'",
                (app._now(),),
            )
        assert (await submit(original)).status_code == 403
        assert effects(app) == before

    run_http(app, exercise)
    assert not journal(app)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_t12_keyboard_cutoffs(tmp_path):
    from playwright.sync_api import expect
    from test_s14_receipts import scheduled, url

    from acme.application.synchronous import drain
    from acme.evaluation.scenarios import clock, reopen
    from tools.browser import actor_page, chromium
    from tools.release_browser import serve

    service, plan = scheduled(tmp_path)
    service = reopen(service.app.root, clock(plan.payment["target_date"]))
    paid = drain(service, plan.overview["invoice_id"])
    with serve(service) as origin, chromium() as browser:
        for width in (1440, 390):
            with actor_page(browser, origin, width, 844) as page:
                for pin, label in (
                    (plan, "Scheduled · No debit attempted"),
                    (paid, "Simulated debit recorded"),
                ):
                    page.goto(origin + url(pin))
                    expect(page.locator(".receipt")).to_contain_text(label)
                    button = (
                        page.locator(".reading")
                        .filter(has_text="Draft $1,500")
                        .get_by_role("button")
                    )
                    for _ in range(50):
                        page.keyboard.press("Tab")
                        if button.evaluate("b=>b===document.activeElement"):
                            break
                    expect(button).to_be_focused()
                    page.keyboard.press("Enter")
                    expect(page.locator("dialog mark")).to_have_text("15000.00")
                    page.keyboard.press("Escape")
                    expect(button).to_be_focused()
                    assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")


@pytest.mark.parametrize(
    "fault",
    ["unverified", "boolean", "reject-tier"],
    ids=["unresolved-truth", "boolean-tier", "rejection-with-tier"],
)
def test_t22_invalid_pairs(fault):
    from test_s18_evaluation import vector

    from acme.evaluation.scoring import APPROVE, cell, pairs, score

    rows = [vector(arm=arm) for arm in "ABC"]
    for row in rows:
        if fault == "unverified":
            row["label"]["verified"] = False
        elif fault == "boolean":
            row["label"].update(actions=[APPROVE], level=1)
            row["final"].update(action=APPROVE, level=True)
        else:
            row["final"]["level"] = 2
    matched = pairs(rows)
    assert matched["ABC"]["count"] == 0
    assert all(not group["keys"] for group in matched.values())
    metrics = score(rows)
    assert metrics["recommendation"]["denominator"] == 0
    assert metrics["recommendation"]["excluded"] == 3
    stats = cell(rows[:1], matched)
    assert stats["attempted"] == stats["unscored"] == 1
    if fault == "unverified":
        assert stats["unresolved_labels"] == 1
        assert metrics["system"]["value"] is None
    else:
        assert stats["missing_decisions"] == 1


def test_f55_layout_after_load():
    from tools.release_browser import check_layout

    class PendingPage:
        loaded = False

        def wait_for_load_state(self, state):
            assert state == "load"
            self.loaded = True

        def evaluate(self, script):
            assert self.loaded, "DOM visibility can precede stylesheet completion"
            return {"issues": [], "width": 390, "documentWidth": 390}

    observations = {}
    check_layout(PendingPage(), observations)
    assert observations["layout"]["documentWidth"] == 390
