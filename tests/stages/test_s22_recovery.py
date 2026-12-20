import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Barrier

import pytest
from test_s04_validation import snapshot, submit
from test_s05_agents import scalar, step
from test_s07_grok import live, provider
from test_s08_approval import ready
from test_s09_payment import journal, open_at, pay, settled
from test_s15_operations import read
from test_s16_controls import do, propose, verdict

from acme.application import budget, monthly, usage
from acme.application.controls import Pause, Resume
from acme.application.recovery import Maintenance

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def cli(root, *args, ok=True):
    result = subprocess.run(
        [sys.executable, "main.py", "--workspace", root, *args],
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert (result.returncode == 0) == ok, result.stdout + result.stderr
    assert str(root) not in result.stdout
    return json.loads(result.stdout.splitlines()[-1]) if ok else None


def pause(a, rev=0):
    return do(a, "it", Pause(reason="Maintenance"), rev)["revision"]


def request_resume(a, rev):
    return do(a, "it", Resume(reason="Independent check", evidence="ticket"), rev)


def resume(a, rev):
    proposal = request_resume(a, rev)
    assert do(a, "it_peer", verdict(proposal), rev)["status"] == "RESUMED"


def drill(root, known):
    source = root / "source"
    a, i, s = ready(source, "500.00", due_date="2026-01-01")
    if known:
        s = pay(a, s, "plan").snapshot
    pause(a)
    old = request_resume(a, 1)
    backup = cli(source, "--backup", root / "copy")
    assert backup["journal_end"] == 0
    resume(a, 1)
    settled(a, pay(a, s).snapshot)
    pause(a, 1)
    result = cli(source, "--restore", root / "copy", "--destination", root / "new")
    assert result["journal_end"] == 1 and result["generation"] == 2
    b = open_at(root / "new")
    assert do(b, "it_peer", verdict(old), 1).code == "STALE"
    assert request_resume(b, 3).code == "STALE"
    return a, b, i, s


@pytest.mark.parametrize("known", [False, True], ids=["absent", "planned"])
def test_t23_restore(tmp_path, known):
    a, b, i, s = drill(tmp_path, known)
    result = cli(b.app.root, "--reconcile-restore")
    assert result["journal_start"] == 0 and result["journal_end"] == 1
    assert result["unresolved"] == int(not known)
    assert request_resume(a, 2).code == "STALE"
    if known:
        resume(b, 3)
        b = open_at(b.app.root)
        settled(b, snapshot(b, i))
        settled(b, pay(b, s).snapshot)
    else:
        assert request_resume(b, 3).code == "STALE"
        assert read(b)["recovery"]["issues"][0]["reference"] == journal(a)[0]["provider_ref"]
        assert pay(b, s).code == "STALE"
    assert journal(b) == journal(a) and len(journal(a)) == 1


def test_t23_integrity(tmp_path):
    root = tmp_path / "source"
    a, i, s = ready(root, "500.00", due_date="2026-01-01")
    cmd = Maintenance(action="backup", snapshot=tmp_path / "copy")
    assert do(a, "editor", cmd).code == "DENIED"
    cli(root, "--backup", tmp_path / "copy", ok=False)
    pause(a)
    cli(root, "--backup", tmp_path / "copy")
    file = next((tmp_path / "copy" / "originals").iterdir())
    file.unlink()
    cli(root, "--restore", tmp_path / "copy", "--destination", tmp_path / "bad", ok=False)
    assert not (tmp_path / "bad").exists()
    cli(root, "--backup", tmp_path / "copy2")
    cli(root, "--restore", tmp_path / "copy2", "--destination", root, ok=False)
    cli(root, "--backup", root / "child", ok=False)
    assert not journal(a)


def policy(a, rev=0, **changes):
    p = propose(a, rev, actor="it", area="technical", **changes)
    assert do(a, "it_peer", verdict(p), rev)["status"] == "ACTIVE"


RATES = usage.Rates(effective=date(2025, 1, 1), input_per_million="10", output_per_million="10")


@pytest.mark.parametrize(
    ("maximum", "hard"), [("0.010", 500), ("0.005", 1000)], ids=["tokens", "usd"]
)
def test_t20_atomic(tmp_path, maximum, hard):
    calls = []
    a = live(tmp_path, provider(calls), rates=RATES)
    i = submit(a)
    policy(a, monthly_mode="Enforce", monthly_usd=maximum, soft=1, hard=hard)
    with a.stores.write() as db:
        with pytest.raises(budget.Exhausted):
            monthly.reserve(db, a, i.invoice_id, "atomic", 600, RATES, a._now())
        assert budget.balance(db, i.invoice_id)["remaining"] == hard
        assert monthly.summary(db, a, a._now())["remaining"] == maximum
    step(a, i)
    assert not calls and not scalar(a, "select count(*) from allowance") and not journal(a)


def test_t11_unknown(tmp_path):
    calls = []
    a = live(tmp_path, provider(calls))
    i = submit(a)
    step(a, i)
    assert len(calls) == 1 and read(a)["monthly"]["mode"] == "Monitor"
    pause(a)
    policy(a, monthly_mode="Enforce")
    step(a, i, 2)
    assert len(calls) == 1 and read(a)["monthly"]["remaining"] is None
    assert read(a, "settings")["operate"]["current"]
    for actor in ("editor", "auditor"):
        assert propose(a, 1, actor=actor, area="technical", monthly_usd="10").code == "DENIED"


def test_t20_month(tmp_path):
    from dataclasses import replace
    from datetime import timedelta

    import httpx

    from acme.application.bootstrap import FrozenClock

    calls = []

    def bound(db, ctx, call, size, limit):
        calls.append(call)

    bound.mock_token_bound = lambda model, minimum: 60000

    def timeout(req):
        raise httpx.ReadTimeout("simulation")

    rates = usage.Rates(
        effective=date(2025, 1, 1), input_per_million="1", output_per_million="1"
    )
    a = live(tmp_path, timeout, rates=rates, reserve=bound)
    from hashlib import sha256

    from test_s07_grok import ENV, bill

    items = []
    for n in ("1", "2"):
        env = ENV | dict(ACME_LIVE_SHA256=sha256(bill(invoice_number=n)).hexdigest())
        worker = live(tmp_path, timeout, rates=rates, reserve=bound, env=env)
        items.append((worker, submit(worker, key=n, invoice_number=n)))
    policy(a, monthly_mode="Enforce", monthly_usd="0.10")
    gate = Barrier(2)

    def attempt(pair):
        worker, i = pair
        gate.wait(5)
        return step(worker, i, key=i.invoice_id)

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(attempt, items))
    [call] = calls
    assert all(r.snapshot["agent"]["reason"] == "BUDGET_HOLD" for r in results)
    assert read(a)["monthly"]["reserved"] == "0.06"
    a = live(tmp_path, timeout)
    previous = a._now()
    midnight = a.app.clock.now() + timedelta(hours=6)
    a.app = replace(a.app, clock=FrozenClock(midnight, midnight.date()))
    for result in (True, False):
        assert (
            usage.settle(
                a,
                call,
                "delivery",
                usage.Usage(input_tokens=4000, output_tokens=0, fee_usd="0.04"),
            )
            is result
        )
    assert read(a)["monthly"]["remaining"] == "0.10"
    with a.stores.connect() as db:
        assert monthly.summary(db, a, previous)["remaining"] == "0.06"
    assert scalar(a, "select count(*) from call_settlement") == 1 and not journal(a)


def test_t23_cutoff(tmp_path):
    a, b, i, s = drill(tmp_path, True)
    cli(b.app.root, "--reconcile-restore")
    proposal = request_resume(b, 3)
    later = b.ledger.submit("later", json.loads(journal(b)[0]["payload"]))
    assert do(b, "it_peer", verdict(proposal), 3).code == "STALE"
    assert read(b)["recovery"]["issues"][0]["reference"] == later["provider_ref"]
    assert read(b, "settings")["operate"]["current"]
    assert len(journal(b)) == 2


def test_t23_gap(tmp_path):
    a, b, i, s = drill(tmp_path, True)
    with b.stores.connect("bank") as bank:
        bank.execute("drop trigger protect_journal_delete")
        bank.execute("delete from journal")
    assert cli(b.app.root, "--reconcile-restore")["unresolved"]
    assert request_resume(b, 3).code == "STALE" and pay(b, s).code == "STALE"


def test_t23_fence(tmp_path):
    root = tmp_path / "source"
    a, i, s = ready(root, "500.00", due_date="2026-01-01")
    pause(a)
    cli(root, "--backup", tmp_path / "copy")
    cli(root, "--restore", tmp_path / "copy", "--destination", tmp_path / "new")
    b = open_at(tmp_path / "new")
    assert cli(b.app.root, "--reconcile-restore")["unresolved"] == 0
    resume(b, 2)
    gate = Barrier(2)

    def dispatch(service):
        gate.wait(5)
        return pay(service, s)

    with ThreadPoolExecutor(2) as pool:
        retired, current = pool.map(dispatch, [a, b])
    assert retired.code == "STALE"
    settled(b, current.snapshot)
    assert journal(a) == journal(b)
    with pytest.raises(ValueError):
        a.ledger.submit("retired", json.loads(journal(a)[0]["payload"]))


@pytest.fixture
def web_service(tmp_path, request):
    _, b, _, _ = drill(tmp_path, request.param)
    cli(b.app.root, "--reconcile-restore")
    return b


@pytest.mark.parametrize(
    "web_service", [False, True], indirect=True, ids=["blocked", "verified"]
)
def test_t23_browser(local_site, web_service, tmp_path):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    with chromium() as browser, actor_page(browser, local_site, 1280, 920) as page:
        page.get_by_label("Demo user").select_option("it")
        page.get_by_role("button", name="Switch user").click()
        page.goto(local_site + "/ops")
        blocked = read(web_service)["recovery"]["blocked"]
        expect(
            page.get_by_text(
                "Unlinked obligation" if blocked else "Coverage verified", exact=False
            )
        ).to_be_visible()
        expect(page.get_by_text("USD maximum", exact=False)).to_be_visible()
        page.screenshot(path=tmp_path / "operations.png", full_page=True)
        policy(web_service, monthly_usd="200.00", monthly_mode="Enforce")
        page.goto(local_site + "/settings")
        expect(page.get_by_text("Automation paused", exact=False)).to_be_visible()
        expect(page.get_by_role("button", name="Request resume")).to_have_count(
            0 if blocked else 1
        )
        if not blocked:
            request_resume(web_service, 3)
            with actor_page(browser, local_site, 1280, 920) as peer:
                peer.get_by_label("Demo user").select_option("it_peer")
                peer.get_by_role("button", name="Switch user").click()
                peer.goto(local_site + "/settings")
                expect(peer.get_by_role("button", name="Approve resume")).to_be_visible()
        for actor in ("editor", "auditor"):
            with actor_page(browser, local_site, 1280, 920) as other:
                if actor != "editor":
                    other.get_by_label("Demo user").select_option(actor)
                    other.get_by_role("button", name="Switch user").click()
                session = other.request.get(local_site + "/api/v1/session").json()
                headers = {
                    "X-CSRF-Token": session["csrf"],
                    "Origin": local_site,
                    "If-Match": "1",
                    "Idempotency-Key": "copy" + actor,
                }
                response = other.request.post(
                    local_site + "/api/v1/settings/changes",
                    headers=headers,
                    data=dict(
                        area="technical",
                        reason="Unauthorized",
                        diff=dict(monthly_mode="Monitor"),
                    ),
                )
                assert response.status == 403
        assert len(journal(web_service)) == 1


def test_t23_interrupted(tmp_path):
    root = tmp_path / "source"
    a, i, s = ready(root, "500.00", due_date="2026-01-01")
    pause(a)
    archive = tmp_path / "copy"
    target = tmp_path / "interrupted"
    cli(root, "--backup", archive)
    script = """
import os,shutil
from acme.entrypoints.cli import main
original=shutil.copyfile
def stop(src,dst):
    original(src,dst)
    os._exit(73)
shutil.copyfile=stop
main()
"""
    child = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            "--workspace",
            root,
            "--restore",
            archive,
            "--destination",
            target,
        ],
        timeout=20,
    )
    assert child.returncode == 73 and (target / ".restoring").exists()
    with pytest.raises(ValueError):
        open_at(target)
    assert not (target / "bank.db").exists() and not journal(a)
    cli(root, "--restore", archive, "--destination", target, ok=False)
    other = open_at(tmp_path / "other")
    pause(other)
    cli(other.app.root, "--restore", archive, "--destination", tmp_path / "wrong", ok=False)
    assert not (tmp_path / "wrong").exists()
    fresh = tmp_path / "fresh"
    cli(root, "--restore", archive, "--destination", fresh)
    (fresh / ".authority").write_text(str(other.app.bank_db))
    cli(fresh, "--reconcile-restore", ok=False)
    assert not journal(a) and not journal(other)


def test_t23_verified_link(tmp_path):
    root = tmp_path / "source"
    a, i, s = ready(root, "500.00", due_date="2026-01-01")
    pause(a)
    cli(root, "--backup", tmp_path / "early")
    resume(a, 1)
    settled(a, pay(a, s).snapshot)
    pause(a, 1)
    cli(root, "--backup", tmp_path / "complete")
    first = tmp_path / "unmatched"
    cli(root, "--restore", tmp_path / "early", "--destination", first)
    assert cli(first, "--reconcile-restore")["unresolved"] == 1
    last = tmp_path / "linked"
    result = cli(first, "--restore", tmp_path / "complete", "--destination", last)
    assert result["generation"] == 3
    assert cli(last, "--reconcile-restore")["unresolved"] == 0
    b = open_at(last)
    resume(b, result["pause_revision"])
    settled(b, snapshot(b, i))
    assert len(journal(a)) == 1


def test_t23_links_and_wal(tmp_path):
    root = tmp_path / "source"
    a, i, s = ready(root, "500.00", due_date="2026-01-01")
    archive = tmp_path / "copy"
    with a.stores.connect() as db:
        assert db.execute("pragma journal_mode=wal").fetchone()[0] == "wal"
        pause(a)
        cmd = Maintenance(action="backup", snapshot=archive)
        result = do(a, "it", cmd, 1, "consistent")
        assert result == do(a, "it", cmd, 1, "consistent")
        assert result["paused"] and result["workspace"] == a.workspace_id
        assert result["ledger"] == a.ledger.ledger_id
        assert not (archive / "bank.db").exists()
        assert (
            scalar(a, "select count(*) from audit_event where action='maintenance.backup'") == 1
        )
    file = next((archive / "originals").iterdir())
    content = file.read_bytes()
    file.write_bytes(b"corrupt")
    target = tmp_path / "bad"
    cli(root, "--restore", archive, "--destination", target, ok=False)
    file.unlink()
    external = tmp_path / "external"
    external.write_bytes(content)
    file.symlink_to(external)
    cli(root, "--restore", archive, "--destination", target, ok=False)
    assert not target.exists() and not journal(a)


def test_t11_settings_http(tmp_path):
    from test_s11_workspace import API, run_http
    from test_s12_intake import headers
    from test_s15_operations import switch

    a = open_at(tmp_path)

    async def check(client):
        await client.get("/")
        for name in ("editor", "auditor", "it"):
            await switch(client, name)
            result = await client.post(
                API + "/settings/changes",
                headers=await headers(client, "copied" + name) | {"If-Match": "0"},
                json=dict(
                    area="technical", reason="Review cost", diff=dict(monthly_mode="Enforce")
                ),
            )
            assert result.status_code == (200 if name == "it" else 403)
        assert "USD maximum" in (await client.get("/ops")).text
        assert "Monitor or Enforce" in (await client.get("/settings")).text

    run_http(a, check)
    assert scalar(a, "select count(*) from control_log") == 1 and not journal(a)
