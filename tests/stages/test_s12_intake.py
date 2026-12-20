import asyncio
from contextlib import ExitStack

import httpx
import pytest
from test_s03_intake import TXT, UNCLEAR, counts, pdf, race, service
from test_s04_validation import snapshot, submit
from test_s05_agents import scalar
from test_s09_payment import OutageOnSend, journal, open_at, pay
from test_s11_workspace import API, ORIGIN, run_http

from acme.adapters.storage import opaque
from acme.application.intake import Classify
from acme.application.matches import Resolve, Side
from acme.application.operations import Read, TaskEvent
from acme.application.synchronous import drain
from acme.documents.readers import FILE_LIMIT
from acme.entrypoints.web import create_app

MIX = [
    ("same.txt", TXT),
    ("bad.pdf", b"%PDF-broken"),
    ("same.txt", b"Dear team, thank you for attending the meeting."),
    ("scan.txt", UNCLEAR),
    ("repeat.txt", TXT),
]


def parts(files):
    return [("files", file) for file in files]


async def headers(c, key):
    return {
        "Origin": ORIGIN,
        "Idempotency-Key": key,
        "X-CSRF-Token": (await c.get(API + "/session")).json()["csrf"],
    }


async def mixed(c):
    await c.get("/")
    h = await headers(c, "batch")
    r = await c.post(API + "/uploads", headers=h, files=parts(MIX))
    assert r.status_code == 202, r.text
    assert (await c.post(API + "/uploads", headers=h, files=parts(MIX))).json() == r.json()
    assert (await c.post(API + "/uploads", headers=h, files=parts(MIX[:-1]))).status_code == 409
    path = r.json()["url"]
    assert (await c.get(path)).text.count("data-item=") == 5
    result = (await c.get(API + path)).json()
    assert result["counts"] == dict(ACCEPTED=1, LINKED=1, FAILED=2, RECEIVED=1)
    items = result["items"]
    assert [i["ordinal"] for i in items] == list(range(1, 6))
    assert [i["filename"] for i in items] == [n for n, _ in MIX]
    assert items[0]["job_id"] and items[0]["invoice_url"].endswith("/versions/1")
    assert items[-1]["prior_item_id"] == items[0]["item_id"]
    assert items[3]["task_url"] and not items[3]["invoice_url"]
    for i in items:
        assert (await c.get(i["item_url"])).status_code == 200
    return result


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_t10_mixed(tmp_path):
    a = service(tmp_path)

    async def check(c):
        assert counts(a) == (0,) * 7
        batch = await mixed(c)
        assert counts(a) == (5, 5, 3, 1, 1, 0, 0)
        assert (
            scalar(
                a, "select count(*) from audit_event where action='intake.validation_completed'"
            )
            == 5
        )
        assert scalar(a, "select count(*) from agent_turn") == 0
        row = batch["items"][3]
        info = (await c.get(API + row["item_url"])).json()
        url = API + row["item_url"] + "/classify"
        h = await headers(c, "triage") | {"If-Match": "1"}
        body = dict(
            action="confirm_invoice", reason="Confirmed reference", evidence=info["evidence"]
        )
        assert (
            await c.post(url, headers=h, json=body | dict(evidence=["fake"]))
        ).status_code == 422
        assert (await c.post(url, headers=h | {"If-Match": "0"}, json=body)).status_code == 412
        assert (
            await c.post(
                API + "/demo/session",
                headers=await headers(c, "switch"),
                json=dict(actor="cfo"),
            )
        ).status_code == 200
        assert (
            await c.post(url, headers=await headers(c, "denied") | {"If-Match": "1"}, json=body)
        ).status_code == 403
        assert counts(a) == (5, 5, 3, 1, 1, 0, 0)
        cmd = Classify(
            item_id=row["item_id"], **(body | dict(evidence=tuple(info["evidence"])))
        )
        results = race(tmp_path, lambda app, k: app.execute(app.fixture("editor"), cmd, 1, k))
        assert sorted(getattr(x, "code", "OK") for x in results) == ["OK", "STALE"]
        assert counts(a) == (5, 6, 3, 1, 2, 0, 0)
        assert a.query(a.fixture("editor"), batch["batch_id"], dict(kind="batch"))[
            "counts"
        ] == dict(ACCEPTED=2, FAILED=2, LINKED=1)
        assert not scalar(a, "select count(*) from intake_task where closed_at is null")

    run_http(a, check)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_f16_repair(tmp_path):
    a = service(tmp_path)

    async def check(c):
        batch = await mixed(c)
        info = (await c.get(API + batch["items"][3]["item_url"])).json()
        r = await c.post(
            API + info["item_url"] + "/classify",
            headers=await headers(c, "dismiss") | {"If-Match": "1"},
            json=dict(
                action="dismiss_non_invoice",
                reason="Confirmed letter",
                evidence=info["evidence"],
            ),
        )
        assert r.json()["classification"] == "NOT_AN_INVOICE"
        bad = batch["items"][1]
        r = await c.post(
            "/uploads",
            files=parts([("new.txt", TXT + b" ")]),
            headers={"Origin": ORIGIN},
            data=dict(
                parent=bad["item_id"],
                csrf=(await headers(c, "new"))["X-CSRF-Token"],
                command_id="new",
            ),
        )
        assert r.status_code == 303
        repair = (await c.get(API + r.headers["location"])).json()
        assert repair["total"] == 1 and repair["parent"] == bad["item_id"]
        updated = (await c.get(API + "/batches/" + batch["batch_id"])).json()
        assert updated["total"] == 5 and updated["counts"]["FAILED"] == 3
        assert updated["items"][1]["repairs"] == [repair["items"][0]["item_id"]]

    run_http(a, check)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_f51_claim(tmp_path):
    a = service(tmp_path)

    async def check(c):
        batch = await mixed(c)
        task = batch["items"][3]["task_id"]
        cmd = TaskEvent(task_id=task, action="claim", reason="Checking source")
        results = race(
            tmp_path,
            lambda app, k: app.execute(app.fixture(["editor", "manager"][int(k)]), cmd, 1, k),
        )
        assert sorted(getattr(x, "code", "OK") for x in results) == ["OK", "STALE"]
        q = next(x for x in results if isinstance(x, dict))
        target = "manager" if q["owner"] == "editor" else "editor"
        assign = TaskEvent(task_id=task, action="assign", staff_id=target, reason="Cover")
        assert a.execute(a.fixture("editor"), assign, 2, "denied").code == "DENIED"
        assert (
            a.execute(a.fixture("manager"), assign, 2, "cover")["previous_owner"] == q["owner"]
        )
        actor = a.fixture(target)
        n = a.query(actor, "workspace", dict(kind="notifications"))["items"][-1]
        assert a.execute(actor, Read(notice_id=n["notice_id"]), 1, "seen")["seen"]
        current = a.query(actor, task, dict(kind="tasks"))["items"][0]
        assert (
            current["status"] == "Open"
            and current["owner"] == target
            and len(current["history"]) == 2
        )
        for path in ("/tasks", "/tasks/" + task, "/notifications"):
            assert (await c.get(path)).status_code == 200

    run_http(a, check)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_f16_count_and_pages(tmp_path):
    a = service(tmp_path)

    async def check(c):
        await c.get("/")
        h = await headers(c, "limit")
        files = parts([("x.txt", TXT)] * 51)
        for _ in range(2):
            assert (await c.post(API + "/uploads", headers=h, files=files)).status_code == 422
        assert counts(a) == (0,) * 7 and not scalar(a, "select count(*) from work")
        assert (
            scalar(a, "select count(*) from audit_event where action='intake.batch_rejected'")
            == 1
        )
        r = await c.post(
            API + "/uploads",
            headers=await headers(c, "ok"),
            files=files[:48] + parts([("a.pdf", pdf(30)), ("b.pdf", pdf(31))]),
        )
        rows = (await c.get(API + r.json()["url"])).json()["items"]
        assert (
            len(rows) == 50
            and rows[-1]["reason_codes"] == ["PAGE_LIMIT"]
            and rows[-2]["classification"] == "INVOICE"
        )

    run_http(a, check)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_f16_streamed(tmp_path):
    a = service(tmp_path / "app")

    async def check():
        async with httpx.AsyncClient(
            base_url=ORIGIN,
            transport=httpx.ASGITransport(app=create_app(a, worker=False)),
            trust_env=False,
        ) as c:
            with ExitStack() as stack:
                await exercise(c, stack)

    async def exercise(c, stack):
        await c.get("/")
        files = []
        for i in range(5):
            f = stack.enter_context((tmp_path / str(i)).open("w+b"))
            f.write(f"Invoice INV-{i}000\nVendor: Alpha\nTotal: $20\n".encode())
            while f.tell() < FILE_LIMIT:
                f.write(b" " * min(65536, FILE_LIMIT - f.tell()))
            files.append(("bill.txt", f))

        async def send(batch, key):
            req = c.build_request(
                "POST", API + "/uploads", files=parts(batch), headers=await headers(c, key)
            )

            async def chunks():
                for chunk in req.stream:
                    yield chunk

            return await c.post(
                req.url,
                headers={k: v for k, v in req.headers.items() if k != "content-length"},
                content=chunks(),
            )

        assert (await send(files + [("extra.txt", b"x")], "big")).status_code == 422
        assert counts(a) == (0,) * 7 and not scalar(a, "select count(*) from work")
        r = await send(files, "exact")
        assert r.status_code == 202, r.text
        assert (await c.get(API + r.json()["url"])).json()["counts"] == {"ACCEPTED": 5}
        files[0][1].seek(0, 2)
        files[0][1].write(b"x")
        r = await send([files[0], ("good.txt", TXT)], "over")
        rows = (await c.get(API + r.json()["url"])).json()["items"]
        assert (
            rows[0]["reason_codes"] == ["FILE_LIMIT"] and rows[1]["classification"] == "INVOICE"
        )

    async def bounded():
        task = asyncio.create_task(check())
        async with asyncio.timeout(55):
            while not task.done():
                await asyncio.wait({task}, timeout=0.001)
            await task

    asyncio.run(bounded())


def bill600(a, number):
    return submit(
        a,
        number,
        invoice_number=number,
        total="600.00",
        due_date="2026-01-01",
        line_items=[dict(item="WidgetA", quantity=1)],
    )


def pair(a):
    return bill600(a, "INV-1001"), bill600(a, "INV-1OO1")


def ruling(a, item, decision):
    case = snapshot(a, item)["matches"][0]["case_id"]
    data = a.query(a.fixture("editor"), case, dict(kind="match"))
    assert data["factors"]["visual"]
    return Resolve(
        case_id=case,
        sides=tuple(Side(**r) for r in data["sides"]),
        decision=decision,
        reason="Checked both originals",
    )


@pytest.mark.parametrize(
    "decision", ["duplicate", "distinct", "revision"], ids=["duplicate", "distinct", "revision"]
)
def test_t26_pair(tmp_path, decision):
    a = service(tmp_path)
    first, second = pair(a)
    before = snapshot(a, first)
    assert before["workflow"] == snapshot(a, second)["workflow"] == "PENDING_VERIFICATION"
    assert scalar(a, "select count(*) from match_case") == 1 and not journal(a)
    cutoff = scalar(a, "select max(event_id) from audit_event")
    cmd = ruling(a, first, decision)
    assert a.execute(a.fixture("cfo"), cmd, 1, "deny").code == "DENIED"
    result = a.execute(a.fixture("editor"), cmd, 1, "rule")
    assert (
        result == a.execute(a.fixture("editor"), cmd, 1, "rule")
        and result["decision"] == decision
    )
    assert snapshot(a, first, cutoff=cutoff) == before
    if decision == "revision":
        assert scalar(a, "select max(current_version) from invoice") == 2 and not journal(a)
        return
    for item in [first, second] if decision == "distinct" else [first]:
        drain(a, item.invoice_id)
        assert pay(a, snapshot(a, item)).snapshot["payment"] == "PAID"
    assert len(journal(a)) == (2 if decision == "distinct" else 1)
    if decision == "duplicate":
        assert snapshot(a, second)["workflow"] == "SUPERSEDED"
        assert (
            submit(
                a,
                "copy",
                invoice_number="INV-1OO1",
                total="600.00",
                due_date="2026-01-01",
                line_items=[dict(item="WidgetA", quantity=1)],
            ).invoice_id
            == first.invoice_id
        )


def test_t18_stale_unknown(tmp_path):
    a = service(tmp_path)
    i = bill600(a, "INV-1001")
    a = open_at(tmp_path, bank_wrapper=lambda b: OutageOnSend())
    drain(a, i.invoice_id)
    assert snapshot(a, i)["payment"] == "UNKNOWN"
    bill600(a, "INV-1OO1")
    cmd = ruling(a, i, "duplicate")
    old = cmd.sides[0]
    stale = cmd.model_copy(
        update=dict(
            sides=(old.model_copy(update=dict(row_version=old.row_version + 1)), cmd.sides[1])
        )
    )
    for c in (stale, cmd):
        assert a.execute(a.fixture("editor"), c, 1, opaque()).code == "STALE"
        assert not scalar(a, "select count(*) from ruling") and not journal(a)
        assert snapshot(a, i)["payment"] == "UNKNOWN"


@pytest.mark.allow_hosts(["127.0.0.1"])
@pytest.mark.parametrize(
    "mode", ["desktop", "touch", "plain"], ids=["desktop", "touch", "plain"]
)
def test_t10_browser(local_site, mode):
    from playwright.sync_api import expect

    from tools.browser import actor_page, chromium

    with (
        chromium() as browser,
        actor_page(
            browser,
            local_site,
            390 if mode == "touch" else 1440,
            900,
            has_touch=mode == "touch",
            java_script_enabled=mode != "plain",
        ) as page,
    ):
        page.set_default_timeout(15000)
        inputs = [dict(name=n, buffer=b, mimeType="application/octet-stream") for n, b in MIX]
        if mode == "plain":
            page.locator("#picker").set_input_files(inputs)
        else:
            choose = page.get_by_role("button", name="Choose files")
            with page.expect_file_chooser() as event:
                if mode == "touch":
                    choose.tap()
                else:
                    choose.press("Enter")
            event.value.set_files(inputs[:-1] if mode == "desktop" else inputs)
            if mode == "desktop":
                dt = page.evaluate_handle(
                    """([name,data])=>{const dt=new DataTransfer();dt.items.add(new File([new Uint8Array(data)],name));return dt}""",
                    ["repeat.txt", list(TXT)],
                )
                page.locator("#drop").dispatch_event("drop", {"dataTransfer": dt})
            expect(page.locator("#totals")).to_contain_text(
                f"5 files · {sum(len(b) for _, b in MIX)} bytes"
            )
        page.get_by_role("button", name="Submit invoices").click()
        expect(page.get_by_role("heading", name="Batch results")).to_be_visible(timeout=15000)
        data = page.request.get(local_site + API + page.url.removeprefix(local_site)).json()
        assert data["counts"] == dict(ACCEPTED=1, LINKED=1, RECEIVED=1, FAILED=2)
        for i, (row, label, action) in enumerate(
            zip(
                data["items"],
                [
                    "Accepted",
                    "Upload rejected",
                    "Not an Invoice",
                    "Needs Manual Review",
                    "Already received",
                ],
                [
                    "Open invoice",
                    "Upload replacement",
                    "Upload replacement",
                    "Review document",
                    "Open original",
                ],
                strict=True,
            )
        ):
            card = page.locator("article").nth(i)
            expect(card).to_have_attribute("data-item", row["item_id"])
            expect(card).to_contain_text(row["filename"])
            expect(card).to_contain_text(label)
            expect(card.get_by_role("link", name=action)).to_be_visible()
        page.reload()
        expect(page.locator("article")).to_have_count(5)


def test_t18_paid_pair(tmp_path):
    # Discover a comparison after two independently authorized, settled records.
    a = service(tmp_path)
    items = [bill600(a, number) for number in ("INV-1001", "BILL-7492")]
    for item in items:
        drain(a, item.invoice_id)
    refs = [snapshot(a, i)["bank_reference"] for i in items]
    assert len(set(refs)) == 2 and len(journal(a)) == 2
    case = opaque()
    left, right = sorted(items, key=lambda i: i.invoice_id)
    with a.stores.write() as db:
        db.execute(
            "insert into match_case values(?,?,1,?,1,'OPEN')",
            (case, left.invoice_id, right.invoice_id),
        )
        db.execute(
            "insert into comparison values(?,?,?,'LINKED_DISPUTE',?)",
            (case, left.validation_ref, right.validation_ref, a._now()),
        )
    actor = a.fixture("editor")
    data = a.query(actor, case, dict(kind="match"))
    cmd = Resolve(
        case_id=case,
        sides=tuple(Side(**r) for r in data["sides"]),
        decision="duplicate",
        reason="Supplier confirmed",
    )
    result = a.execute(actor, cmd, 1, "settlements")
    assert result["incident"] == "DUPLICATE_SETTLEMENT"
    assert [snapshot(a, i)["bank_reference"] for i in items] == refs and len(journal(a)) == 2
    assert (
        scalar(
            a, "select count(*) from task where kind='DUPLICATE_SETTLEMENT' and closed is null"
        )
        == 1
    )


def test_f15_corroboration(tmp_path):
    from acme.application.validation import near

    assert near("abcde", "abXde") and near("abcde", "abcXde")
    assert not near("1001", "1002") and not near("abcdef", "abzzef")
    a = service(tmp_path)
    first = submit(a, invoice_number="REF-5000")
    second = submit(a, "second", invoice_number="B-909", vendor="Synthetic Suply")
    case = snapshot(a, first)["matches"][0]["case_id"]
    assert case == snapshot(a, second)["matches"][0]["case_id"]
    assert a.query(a.fixture("editor"), case, dict(kind="match"))["factors"]["near_supplier"]
    assert not journal(a)


def test_t26_planned(tmp_path):
    from test_s08_approval import start

    a = service(tmp_path)
    first = bill600(a, "INV-1001")
    initial = pay(a, start(a, first).snapshot, "plan").snapshot
    second = bill600(a, "INV-1OO1")
    assert pay(a, snapshot(a, first)).code == "STALE" and not journal(a)
    result = a.execute(a.fixture("editor"), ruling(a, first, "duplicate"), 1, "resolve")
    assert result["retired"] == second.invoice_id
    paid = pay(a, snapshot(a, first)).snapshot
    assert paid["payment"] == "PAID" and paid["payment_id"] == initial["payment_id"]
    assert len(journal(a)) == 1 and paid["amount_minor"] == 60000


def test_f15_paused_worker(tmp_path):
    from acme.application.work import Worker

    a = service(tmp_path)
    first = bill600(a, "INV-1001")
    w = Worker(a)
    w.process(w.claim())
    bill600(a, "INV-1OO1")
    assert w.claim() is None
    assert (
        a.execute(a.fixture("editor"), ruling(a, first, "duplicate"), 1, "resolve")["survivor"]
        == first.invoice_id
    )
    drain(a, first.invoice_id)
    assert snapshot(a, first)["payment"] == "PAID" and len(journal(a)) == 1
    assert scalar(a, "select count(*) from run") == 1


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_f08_pair_and_queue(tmp_path):
    a = service(tmp_path)
    first, _ = pair(a)

    async def check(c):
        await c.get("/")
        q = (await c.get(API + "/tasks?priority=High&search=INV&status=Open")).json()
        assert q["invoices"] == q["total"] == 2
        case = q["items"][0]["matches"][0]["case_id"]
        url = "/matches/" + case
        assert "Compare invoices" in (await c.get(url)).text
        data = (await c.get(API + url)).json()
        result = await c.post(
            API + url + "/resolve",
            headers=await headers(c, "resolve") | {"If-Match": "1"},
            json=dict(sides=data["sides"], decision="distinct", reason="Verified both"),
        )
        assert result.status_code == 200 and not snapshot(a, first)["matches"]
        assert not journal(a)

    run_http(a, check)


def test_f51_upgrade(tmp_path, monkeypatch):
    from test_s03_intake import send

    from acme.adapters.storage import MIGRATIONS

    with monkeypatch.context() as patch:
        patch.setitem(MIGRATIONS, "app", MIGRATIONS["app"][:9])
        a = service(tmp_path)
        old = send(a, UNCLEAR)
    a = service(tmp_path)
    rows = a.query(a.fixture("editor"), "workspace", dict(kind="tasks"))
    assert rows["total"] == 1 and rows["items"][0]["task_id"] == old.task_id
    assert not journal(a)


def test_f15_third_party(tmp_path):
    a = service(tmp_path)
    first, second = pair(a)
    cmd = ruling(a, first, "duplicate")
    third = bill600(a, "INV-1OO2")
    assert a.execute(a.fixture("editor"), cmd, 1, "old").code == "STALE"
    assert not scalar(a, "select count(*) from ruling")
    cmd = ruling(a, first, "duplicate")
    assert a.execute(a.fixture("editor"), cmd, 1, "new")["retired"] == second.invoice_id
    assert snapshot(a, first)["matches"] == snapshot(a, third)["matches"]
    assert snapshot(a, first)["workflow"] == "PENDING_VERIFICATION"
    assert scalar(a, "select count(*) from match_case where state='OPEN'") == 1
    assert not journal(a)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_f16_email_and_keys(tmp_path):
    a = service(tmp_path)

    async def check(c):
        await c.get("/")
        h = await headers(c, "email")
        for bad in [
            "javascript:alert(1)",
            "https://user:password@example.invalid/",
            "http://example.invalid",
        ]:
            assert (
                await c.post(
                    API + "/uploads", headers=h, files=parts(MIX[3:4]), data={"email": bad}
                )
            ).status_code == 422
        assert counts(a) == (0,) * 7
        email = "https://example.invalid/mail/123"
        r = await c.post(
            API + "/uploads", headers=h, files=parts(MIX[3:4]), data={"email": email}
        )
        assert r.status_code == 202
        assert (await c.get(API + "/tasks")).json()["items"][0]["email"] == email
        assert (
            await c.post(
                API + "/uploads",
                headers=h,
                files=parts([("scan.txt", UNCLEAR + b"x")]),
                data={"email": email},
            )
        ).status_code == 409
        assert counts(a) == (1, 1, 1, 1, 0, 0, 0)
        task = (await c.get(API + "/tasks")).json()["items"][0]
        path = API + "/tasks/" + task["task_id"] + "/events"
        res = await c.post(
            path,
            headers=await headers(c, "claim") | {"If-Match": "1"},
            json=dict(action="claim", reason="On duty"),
        )
        assert res.json()["owner"] == "editor"
        n = (await c.get(API + "/notifications")).json()["items"][0]
        res = await c.post(
            API + "/notifications/" + n["notice_id"] + "/read",
            json={},
            headers=await headers(c, "read") | {"If-Match": "1"},
        )
        assert res.json()["seen"] and (await c.get(API + "/tasks")).json()["open"] == 1

    run_http(a, check)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_t02_legible_replacement(tmp_path):
    a = service(tmp_path)

    async def check(c):
        await c.get("/")
        r = await c.post(
            API + "/uploads",
            headers=await headers(c, "scan"),
            files=parts([("unreadable.pdf", pdf(blank=True)), ("legible.txt", TXT)]),
        )
        first, second = r.json()["items"]
        scan = (await c.get(API + first["item_url"])).json()
        source = (await c.get(API + second["item_url"])).json()
        h = await headers(c, "confirm") | {"If-Match": "1"}
        url = API + first["item_url"] + "/classify"
        cmd = dict(
            action="confirm_invoice", reason="Reviewed replacement", evidence=scan["evidence"]
        )
        assert (await c.post(url, headers=h, json=cmd)).status_code == 422
        cmd.update(evidence=source["evidence"], replacement_item_id=source["item_id"])
        assert (await c.post(url, headers=h, json=cmd)).status_code == 422
        repaired = await c.post(
            API + "/uploads",
            headers=await headers(c, "repair"),
            files=parts([("new.txt", TXT)]),
            data=dict(parent=scan["item_id"]),
        )
        cmd.update(replacement_item_id=repaired.json()["items"][0]["item_id"])
        confirmed = await c.post(url, headers=h, json=cmd)
        assert confirmed.json()["invoice_id"] == source["invoice_id"]
        assert (
            scalar(a, "select count(*) from invoice") == 1
            and scalar(a, "select count(*) from editor_exclusion") == 1
        )
        assert not journal(a)

    run_http(a, check)


def test_f46_planned_revision(tmp_path):
    from test_s08_approval import start

    a = service(tmp_path)
    first = bill600(a, "INV-1001")
    plan = pay(a, start(a, first).snapshot, "plan").snapshot
    bill600(a, "INV-1OO1")
    cmd = ruling(a, first, "revision")
    assert a.execute(a.fixture("editor"), cmd, 1, "correct")["survivor"] == first.invoice_id
    old = snapshot(a, first)
    assert (
        old["payment_id"] == plan["payment_id"]
        and old["payment"] == "CANCELLED"
        and old["approval"]["state"] == "INVALIDATED"
    )
    assert not journal(a)
