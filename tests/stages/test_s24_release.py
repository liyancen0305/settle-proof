"""Distribution checks never invoke the cumulative gate or a second test runner."""

import ast
import json
import re
import shutil
import subprocess
import sys

import pytest
from test_s18_evaluation import manifest
from test_s23_handoff import gallery

from acme.evaluation.comparison import evaluate
from acme.evaluation.manifest import digest
from tools.rehearse import CHECKS, ROOT, distribute, lines, safe, success
from tools.release_report import coverage


def audit(root):
    lld = (root / "docs/Galatiq-LLD.md").read_text()
    doc = root / "docs/acceptance.md"
    body = doc.read_text()
    for key, pattern, count in (
        ("F", r"^### (F\d+) · (\w+) · (.+)$", 70),
        ("T", r"^\| (T\d+) \| (P\d) \| (.+) \|$", 28),
    ):
        expected = re.findall(pattern, lld, re.M)
        rows = [
            [c.strip() for c in row.split("|")[1:-1]]
            for row in body.splitlines()
            if row.startswith("| " + key) and row[3].isdigit()
        ]
        assert len(rows) == len(expected) == count
        assert len({row[0] for row in rows}) == count
        for row, (ident, rank, title) in zip(rows, expected, strict=True):
            assert len(row) == 6 and all(row) and row[:2] == [ident, rank]
            if key == "T":
                assert row[2:4] == [f"`-k {ident.lower()}`", title] and len(row[4]) > 15
                assert any(
                    "def test_" + ident.lower() in p.read_text()
                    for p in (root / "tests/stages").glob("test_s*.py")
                )
            else:
                assert row[2] == title
                if ident in {"F48", "F79"}:
                    assert row[5] == rank == "Future"
                    continue
                assert rank in {"P0", "P1", "P2"} and row[5] in {"Local", "Browser"}
                module, fn, path = re.fullmatch(
                    r"\[(\w+)::(test_\w+)\]\((.+)\)", row[4]
                ).groups()
                source = doc.parent / path
                assert source.stem == module
                assert fn in {
                    n.name
                    for n in ast.parse(source.read_text()).body
                    if isinstance(n, ast.FunctionDef)
                }
    for link in re.findall(r"\]\(([^)]+)\)", body):
        dest = (doc.parent / link.partition("#")[0]).resolve()
        assert dest.is_relative_to(root) and dest.is_file()
    gallery(root)


def test_release_inventory():
    audit(ROOT)


@pytest.mark.parametrize(
    "fault",
    ["missing", "link", "assertion", "rank"],
    ids=["input", "receipt", "assertion", "priority"],
)
def test_release_corruption(tmp_path, fault):
    root = tmp_path / "release"
    distribute(ROOT, root)
    if fault == "missing":
        source = tmp_path / "source"
        shutil.copytree(ROOT / "data/invoices", source)
        (source / "invoice1.txt").unlink()
        result = subprocess.run(
            [sys.executable, "tools/import_samples.py", "--source", source],
            cwd=root,
            capture_output=True,
            timeout=10,
        )
        assert (
            result.returncode == 2
            and b"missing" in result.stderr
            and not (root / "data/invoices").exists()
        )
        return
    if fault == "link":
        file = root / "README.md"
        file.write_text(
            file.read_text().replace("](docs/gallery/case-01-", "](docs/gallery/case-03-", 1)
        )
    else:
        file = root / "docs/acceptance.md"
        body = file.read_text()
        if fault == "rank":
            body = body.replace("| F01 | P0", "| F01 | P1")
        else:
            body = re.sub(
                r"^(\| T01 [^\n]+?\| [^|]+\| [^|]+\| [^|]+\|)[^|]+", r"\1 ", body, flags=re.M
            )
        file.write_text(body)
    with pytest.raises(AssertionError):
        audit(root)


def test_distribution(tmp_path):
    root = tmp_path / "candidate with spaces"
    inventory = distribute(ROOT, root)
    assert not any(
        (root / k).exists()
        for k in (".git", ".venv", ".acme-local", ".acme-wheels", "data/invoices")
    )
    assert inventory["tools/rehearse.py"] == digest((root / "tools/rehearse.py").read_bytes())
    assert inventory["docs/acceptance.md"]
    out = tmp_path / "evidence files"
    source = tmp_path / "empty"
    source.mkdir()
    args = [
        sys.executable,
        "tools/rehearse.py",
        "--source",
        source,
        "--wheelhouse",
        tmp_path / "absent wheels",
        "--output",
        out,
    ]

    def attempt():
        return subprocess.run(args, cwd=root, capture_output=True, timeout=10)

    assert attempt().returncode
    report = out / "rehearsal.json"
    before = report.read_bytes()
    assert json.loads(before)["checks"]["install"] == "FAIL"
    assert attempt().returncode and report.read_bytes() == before
    link = tmp_path / "link"
    link.symlink_to(out)
    with pytest.raises(ValueError):
        safe(link / "result")
    (root / "tools/unsafe.py").symlink_to(report)
    with pytest.raises(ValueError):
        distribute(root, tmp_path / "other")


def test_release_status():
    report = dict(
        mode="offline",
        provider_calls=0,
        checks=dict.fromkeys(CHECKS, "PASS"),
        offline_coverage=dict(
            attempted_by_arm=dict.fromkeys("ABC", 1),
            verified_common_cases=1,
            live_by_arm=dict.fromkeys("ABC", "NOT_RUN"),
        ),
    )
    assert success(report)
    assert not success(report | dict(provider_calls=1))
    assert not success(report | dict(checks=dict.fromkeys(CHECKS[:-1], "PASS")))
    assert not success(report | dict(offline_coverage={}))
    with pytest.raises(ValueError):
        lines(b"")
    with pytest.raises(ValueError):
        lines(b"invalid")


def test_release_reports(tmp_path):
    meta = evaluate(tmp_path, manifest(tmp_path))
    original = tmp_path / "reports/evaluation"
    generation = meta["generation"]
    assert coverage(original, generation) == dict(
        attempted_by_arm=dict.fromkeys("ABC", 1),
        verified_common_cases=1,
        live_by_arm=dict.fromkeys("ABC", "NOT_RUN"),
    )
    with pytest.raises(ValueError):
        coverage(original, "old")
    for fault in (
        "unrun",
        "zero",
        "missing",
        "intersection",
        "inflated",
        "live",
        "generation",
        "run_id",
        "duplicate",
        "external",
    ):
        root = tmp_path / fault
        shutil.copytree(original, root)
        index = json.loads((root / "index.json").read_bytes())
        cells = index["cells"]["offline"]
        summary = json.loads((root / "offline/summary.json").read_bytes())
        rows = list(map(json.loads, (root / "offline/cases.jsonl").read_bytes().splitlines()))
        if fault == "unrun":
            for cell in cells.values():
                cell.update(attempted=0, status="NOT_RUN")
        elif fault == "zero":
            cells["A"]["attempted"] = 0
        elif fault == "missing":
            del cells["B"]
        elif fault == "live":
            del index["cells"]["live"]["A"]["status"]
        elif fault in ("intersection", "inflated"):
            summary["paired"]["ABC"]["count"] = 0 if fault == "intersection" else 2
        elif fault == "duplicate":
            rows.append(rows[0])
        elif fault == "external":
            rows[0]["provider_calls"] = 1
        else:
            rows[0][fault] = "e" * 32
        for name, content in (
            ("cases.jsonl", "".join(json.dumps(r) + "\n" for r in rows)),
            ("summary.json", json.dumps(summary)),
        ):
            (root / "offline" / name).write_text(content)
            index["digests"][name] = digest(content.encode())
        (root / "index.json").write_text(json.dumps(index))
        with pytest.raises((ValueError, KeyError)):
            coverage(root, generation)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_release_authority(tmp_path):
    """Check the browser batch and grants over ASGI even on a socket-denied host."""
    from test_s11_workspace import run_http
    from test_s12_intake import API, headers, parts

    from acme.application.bootstrap import Settings
    from acme.application.service import compose
    from acme.application.work import Worker
    from acme.evaluation.scenarios import clock
    from tools.rehearse import ledger
    from tools.release_browser import batch_files

    app = compose(Settings(workspace=tmp_path, business_calendar=True), clock("2026-01-01"))
    worker = Worker(app)

    def process():
        for _ in range(60):
            lease = worker.claim()
            if not lease:
                return
            worker.process(lease)
        pytest.fail("unbounded continuation")

    def effects():
        with app.stores.connect() as db:
            return tuple(
                db.execute(f"select count(*) from {name}").fetchone()[0]
                for name in ("decision", "payment", "call_outcome", "agent_turn", "audit_event")
            )

    async def exercise(client):
        await client.get("/")
        response = await client.post(
            API + "/uploads",
            headers=await headers(client, "batch"),
            files=parts(list(batch_files().items())),
        )
        assert response.status_code == 202
        process()
        url = response.json()["url"]
        batch = (await client.get(API + url)).json()
        assert batch["counts"] == dict(ACCEPTED=3, FAILED=1)
        assert 'aria-describedby="batch-summary"' in (await client.get(url)).text
        held, bad, review, high = batch["items"]
        assert "STOCK_SHORT" in held["holds"] and bad["label"] == "Upload rejected"

        async def submit(item, version, action, actor):
            path = API + "/invoices/" + item["invoice_id"]
            view = (await client.get(path + f"/versions/{version}/verification")).json()
            if action == "decisions":
                html = (await client.get(item["invoice_url"][:-1] + str(version))).text
                assert f'id="review" data-actor="{actor}"' in html
                assert view["f"]["approval"]["state"] == (
                    "WAIT_VP" if actor == "vp" else "WAIT_AP"
                )
                state = view["f"]["approval"]["state"]
                label = "Pending VP approval" if actor == "vp" else "Pending AP approval"
                assert f'<span id="approval-state" data-state="{state}">{label}</span>' in html
                assert (
                    '<span id="payment-state" data-state="NOT_CREATED">Not created</span>'
                    in html
                )
                if actor == "editor":
                    assert view["step"] is None and f'action="{path}/decisions"' not in html
                else:
                    step = "VP" if actor == "vp" else "AP"
                    assert view["step"] == step and f"<h3>{step} decision</h3>" in html
                    assert 'value="approve">Approve</button>' in html
            row = next(x for x in view["rows"] if x["name"] == "total")
            data = dict(
                version=version, evidence_ids=[row["id"]], reason="Verified source total"
            )
            if action == "revisions":
                data.update(amount_minor=500000)
            else:
                data.update(
                    step="VP" if actor == "vp" else "AP",
                    decision="approve",
                    round_id=view["f"]["approval"]["round_id"],
                )
            h = await headers(client, actor + action + item["invoice_id"])
            return await client.post(
                path + "/" + action,
                headers=h | {"If-Match": str(view["f"]["row_version"])},
                json=data,
            )

        detail = (await client.get(review["invoice_url"])).text
        pinned = re.search(r'href="([^"]+/versions/1/receipt\?as_of_event_id=\d+)"', detail)[1]
        revision = await submit(review, 1, "revisions", "editor")
        assert revision.status_code == 200 and revision.json()["version"] == 2
        process()
        assert (
            "Approve &amp; Next"
            not in (await client.get(review["invoice_url"][:-1] + "2")).text
        )
        before = effects()
        denied = await submit(review, 2, "decisions", "editor")
        assert denied.status_code == 403 and effects() == before and not ledger(tmp_path)
        for actor, item, version in (
            ("approver", review, 2),
            ("approver", high, 1),
            ("vp", high, 1),
        ):
            switched = await client.post(
                API + "/demo/session",
                headers=await headers(client, "change" + actor + str(version)),
                json=dict(actor=actor),
            )
            assert switched.status_code == 200
            assert (await submit(item, version, "decisions", actor)).status_code == 200
            process()
        for url in (review["invoice_url"][:-1] + "2", high["invoice_url"]):
            planned = await client.get(url)
            assert (
                '<span id="payment-state" data-state="PLANNED">Scheduled</span>' in planned.text
            )
        after = effects()
        for actor in ("editor", "auditor", "cfo"):
            home = await client.get("/")
            assert 'id="actor"' in home.text
            switch = await client.post(
                API + "/demo/session",
                headers=await headers(client, "read-" + actor),
                json=dict(actor=actor),
            )
            assert switch.status_code == 200
            if actor == "cfo":
                brief = (await client.get("/?switched=1")).text
                assert "Monday Morning Brief" in brief and "<h3>$0.00</h3>" in brief
            for _ in range(2):
                page = await client.get(pinned)
                assert page.status_code == 200 and "Historical · Version 1" in page.text
                assert 'id="actor"' not in page.text and "Approve &amp; Next" not in page.text
                assert ("data-preview=" in page.text) == (actor != "cfo")
        assert effects() == after
        assert effects()[:4] == (3, 2, 0, before[3])
        with app.stores.connect() as db:
            assert [
                r[0] for r in db.execute("select actor_id from decision order by rowid")
            ] == ["approver", "approver", "vp"]
        assert not ledger(tmp_path)

    run_http(app, exercise)


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_release_browser_pending(local_site):
    """Two pending renders must not let the proof act on an unfinished revision."""
    from tools.browser import actor_page, chromium
    from tools.release_browser import await_state

    renders = []
    url = local_site + "/pending-test"

    def render(route):
        state = "Pending Verification" if len(renders) < 2 else "WAIT_AP"
        renders.append(state)
        label = "Pending AP approval" if state == "WAIT_AP" else state
        route.fulfill(
            content_type="text/html; charset=utf-8",
            body=(
                '<section id="review"><h2>Invoice · Version 2 · '
                f'<span id="approval-state" data-state="{state}">{label}</span> · Payment '
                '<span id="payment-state" data-state="NOT_CREATED">Not created</span></h2></section>'
            ),
        )

    with chromium() as browser, actor_page(browser, local_site, 1440, 900) as page:
        page.route(url, render)
        await_state(page, url, "WAIT_AP")
        assert renders == ["Pending Verification", "Pending Verification", "WAIT_AP"]
        assert "Pending AP approval" in page.locator("#review h2").inner_text()


@pytest.mark.allow_hosts(["127.0.0.1"])
def test_release_browser_blind_phone(tmp_path):
    from io import BytesIO

    from acme.application.bootstrap import Profile, Settings
    from acme.application.intake import Upload
    from acme.application.service import compose
    from acme.application.synchronous import require
    from acme.evaluation.correction import BILL
    from acme.evaluation.scenarios import clock
    from tools.browser import actor_page, chromium
    from tools.release_browser import check_layout, ledger, serve

    app = compose(Settings(Profile.PILOT, workspace=tmp_path), clock("2026-01-01"))
    require(
        app.execute(app.fixture("manager"), Upload("sample.json", BytesIO(BILL)), 0, "shadow")
    )
    observations = {}
    with (
        serve(app) as origin,
        chromium() as browser,
        actor_page(browser, origin, 390, 844) as page,
    ):
        page.get_by_role("link", name="Review original").click()
        page.get_by_label("Total in cents").wait_for()
        assert "recommendation" not in page.locator("main").inner_text().lower()
        assert not page.get_by_label("Demo user").count()
        assert "15000.00" in page.locator("pre").inner_text()
        check_layout(page, observations)
        assert observations["layout"]["documentWidth"] == 390
        page.evaluate("document.styleSheets[0].disabled = true")
        with pytest.raises(ValueError):
            check_layout(page, observations)
        assert "stylesheet" in observations["layout"]["issues"]
        page.evaluate("document.styleSheets[0].disabled = false")
        button = page.get_by_role("button", name="Submit and lock")
        button.focus()
        assert button.evaluate("e=>e===document.activeElement")
        button.evaluate("e=>e.style.width=e.style.minWidth='600px'")
        with pytest.raises(ValueError):
            check_layout(page, observations)
        assert "overflow" in observations["layout"]["issues"]
    assert not ledger(app.app.root)
