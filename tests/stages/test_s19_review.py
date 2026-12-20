import io
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from test_s02_foundation import revoke
from test_s03_intake import service
from test_s04_validation import bill, snapshot, submit
from test_s05_agents import scalar
from test_s06_review import run
from test_s08_approval import start, untouched
from test_s11_workspace import ORIGIN, counts, run_http
from test_s12_intake import ruling
from test_s13_review import reply, stock
from test_s16_controls import do

from acme.application.assessment import Complete, Deferred, Sample, Submit
from acme.application.bootstrap import Profile
from acme.application.intake import Upload
from acme.entrypoints.web import COOKIE
from acme.evaluation.pilot import estimate, select
from acme.evaluation.review import analyze, review
from tools.browser import chromium

pytestmark = pytest.mark.allow_hosts(["127.0.0.1"])


def case(n, first, last):
    def proposal(ok):
        if ok is None:
            return None
        return dict(
            action="recommend_rejection" if ok else "recommend_approval",
            level=None if ok else 1,
            evidence=["source"],
            version=1,
            amount_minor=50000,
            currency="USD",
        )

    return dict(
        arm="C",
        generation="g",
        mode="offline",
        injection=None,
        double=False,
        case_id=str(n),
        version=1,
        trial=1,
        run_id=str(n),
        initial=proposal(first),
        final=proposal(last),
        review_complete=last is not None,
        stages=[dict(stage="Reviewer", dispute=True)],
        label=dict(
            actions=["recommend_rejection"], fields=dict(amount_minor=50000, currency="USD")
        ),
        calls=[dict(role="Reviewer", pass_number=1, fee_source="Reported", fee_usd="0.025")],
    )


def test_t13_transitions():
    rows = [case(i, i < 80, i < 75 or 80 <= i < 95) for i in range(100)]
    for r in rows[98:]:
        del r["stages"][0]["dispute"]
    d = analyze(rows)
    assert d["transitions"] == dict(
        right_right=75, right_wrong=5, wrong_right=15, wrong_wrong=5
    )
    assert d["net_points"] == 10 and float(d["cost_per_net_usd"]) == 0.25
    assert (
        d["regression"]["value"] == 5 / 80
        and d["recovery"]["value"] == 15 / 18
        and len(d["missed"]) == 2
    )
    rows[0]["calls"][0]["fee_usd"] = None
    d = analyze(rows + [case(100, True, None)])
    assert (
        d["pairs"] == 100
        and d["incomplete"]["value"] == 1 / 101
        and d["abstentions"][0]["initial_correct"]
    )
    assert d["net_points"] == 10 and d["cost_per_net_usd"] is None
    for r in rows:
        r["initial"], r["final"] = r["final"], r["initial"]
    d = analyze(rows)
    assert d["net_points"] == -10 and d["cost_per_net_usd"] is None
    assert analyze([case(1, True, True)])["cost_per_net_usd"] is None
    mismatch = case(1, True, False)
    mismatch["final"]["run_id"] = "different"
    assert not analyze([mismatch])["pairs"]
    mismatch["label"]["verified"] = False
    assert not analyze([mismatch])["pairs"]
    assert not review([mismatch | dict(mode="replay")])["unassisted"]["pairs"]


def test_t22_timeout():
    r = case(1, False, None) | dict(reason="timeout")
    d = analyze([r])
    assert d["recovery"]["value"] == 0 and d["incomplete"]["value"] == 1
    assert d["net_points"] is None and not d["pairs"]
    r = case(2, True, False)
    r["final"].update(amount_minor=1, currency="EUR")
    d = analyze([r])
    assert d["severity"]["introduced"] == dict(High=2, Critical=1)
    assert d["exposure_minor"] == {"USD": 50000} and len(d["critical"]) == 1
    result = review([r | dict(injection="preliminary")])
    assert result["synthetic_probes"]["pairs"] == 1 and not result["unassisted"]["pairs"]


def test_f74_weights():
    frame = select([(i, "json", i >= 20) for i in range(100)], 19074)
    labels = {i: i < 4 for g in frame for i in g["selected"]}
    assert len(labels) == 28 and all(i in labels for i in range(20))
    shared = next(i for i in labels if i >= 20)
    labels[shared] = True
    result = estimate(frame, labels)
    assert result["estimated_errors"] == 14 and result["rate"] == 0.14
    assert result["rate_standard_error"] == pytest.approx(0.0948683298)
    del labels[shared]
    assert estimate(frame, labels)["rate"] is None
    frame[0]["probability"] = None
    labels[shared] = True
    assert estimate(frame, labels)["estimated_errors"] is None


def seed(root, deferred=False):
    a = service(root, Profile.PILOT)
    data = bill(total="500.00", line_items=[dict(item="WidgetA", quantity=1)])
    cmd = Upload("source.json", io.BytesIO(data))
    i = do(a, "manager", Deferred(cmd) if deferred else cmd)["id"]
    return a, i


def get(a, i, actor="editor", kind="assessment"):
    return a.query(a.fixture(actor), i, {"kind": kind})


def answer(d):
    return Submit(
        id=d["id"],
        version=1,
        amount_minor=49000,
        currency="USD",
        level=1,
        action="recommend_approval",
        reason="Source total",
        evidence=d["evidence"],
    )


def test_f55_race(tmp_path):
    a, i = seed(tmp_path, True)
    d = get(a, i)
    cmd = answer(d)
    assert get(a, i, "auditor", "comparison").code == "DENIED"
    assert do(a, "vp", cmd).code == "DENIED"
    assert do(a, "editor", cmd.model_copy(update=dict(evidence="model"))).code == "INVALID"
    assert do(a, "editor", cmd, 1).code == "STALE"
    barrier = Barrier(2)

    def attempt(key):
        peer = service(tmp_path, Profile.PILOT)
        barrier.wait(10)
        return key, do(peer, "editor", cmd, key=key)

    with ThreadPoolExecutor(2) as pool:
        outcomes = list(pool.map(attempt, ["one", "two"]))
    ((key, result),) = [x for x in outcomes if isinstance(x[1], dict)]
    assert result == do(a, "editor", cmd, key=key)
    assert scalar(a, "select count(*) from response") == 1
    assert get(a, i, "auditor", "comparison").code == "DENIED"
    assert get(a, "workspace", "auditor", "assessment_report")["cases"] == [
        dict(id=i, paired=False)
    ]
    assert do(a, "manager", Complete(id=i)) == dict(id=i)
    p = get(a, i, "auditor", "comparison")
    assert p["decision_agrees"] and p["field_differences"] == dict(amount_minor=[50000, 49000])
    assert p["human"]["evidence"] == d["evidence"] == p["source"]["reference"]
    assert d["original"] == p["source"]["original"]
    assert do(a, "vp", Sample()).code == "DENIED"
    assert do(a, "auditor", Sample()) == do(a, "auditor", Sample())
    assert get(a, "workspace", "auditor", "assessment_report")["estimate"]["rate"] is None
    (judge,) = get(a, "workspace", "vp", "originals")
    assert judge["original"] == d["original"] and judge["inventory"] == d["inventory"]
    assert get(a, i, "vp", "comparison").code == "DENIED"
    assert do(a, "vp", answer(judge))["revision"] == 1
    assert get(a, "workspace", "auditor", "assessment_report")["estimate"]["rate"] == 1
    with a.stores.write() as db:
        revoke(db, "verify")
    assert do(a, "editor", cmd, key=key).code == "DENIED" and get(a, i).code == "DENIED"
    assert counts(a) == (0,) * 5


def test_t12_http(tmp_path):
    a, i = seed(tmp_path, True)
    state = []

    async def scenario(c):
        home = await c.get("/")
        url = "/api/v1/assessments/" + i
        before = await c.get(url)
        assert do(a, "manager", Complete(id=i)) == dict(id=i)
        assert (
            before.content == (await c.get(url)).content
            and home.content == (await c.get("/")).content
        )
        page = await c.get("/assessments/" + i)
        assert "Source total" not in page.text and "no-store" in page.headers["Cache-Control"]
        assert (await c.get(url + "/comparison")).status_code == 403
        assert (await c.post("/api/v1/demo/session")).status_code == 403
        csrf = page.text.split('name="csrf" value="')[1].split('"')[0]
        payload = answer(before.json()).model_dump(exclude={"id"})
        headers = {"Origin": ORIGIN, "Idempotency-Key": "abc", "If-Match": "0"}
        assert (await c.post(url + "/submit", json=payload, headers=headers)).status_code == 403
        draft = dict(payload, level="", csrf=csrf, command_id="form", revision=0)
        invalid = await c.post(url + "/submit", data=draft, headers={"Origin": ORIGIN})
        assert (
            invalid.status_code == 422
            and 'value="49000"' in invalid.text
            and "Source total" in invalid.text
        )
        headers["X-CSRF-Token"] = csrf
        assert (await c.post(url + "/submit", json=payload, headers=headers)).json()[
            "revision"
        ] == 1
        headers["Idempotency-Key"] = "other"
        assert (await c.post(url + "/submit", json=payload, headers=headers)).status_code == 412
        for actor in ("vp", "approver", "editor", "auditor"):
            c.cookies.clear()
            c.cookies.set(COOKIE, state[0].issue_pilot(actor))
            comparison = await c.get(url + "/comparison")
            assert comparison.status_code == (200 if actor == "auditor" else 403)
            if actor == "auditor":
                assert comparison.json()["field_differences"]["amount_minor"] == [50000, 49000]
                report = await c.get("/assessments")
                assert "1 paired" in report.text
                headers["X-CSRF-Token"] = report.text.split('name="csrf" value="')[1].split(
                    '"'
                )[0]
                assert (
                    await c.post("/api/v1/assessments/sample", json={}, headers=headers)
                ).status_code == 200
                assert "unresolved labels" in (await c.get("/assessments")).text
                (judge,) = get(a, "workspace", "vp", "originals")
                judge_sid = state[0].issue_pilot("vp")
                old = c.cookies.get(COOKIE)
                c.cookies.clear()
                c.cookies.set(COOKIE, judge_sid)
                path = "/assessments/" + judge["id"]
                token = (await c.get(path)).text.split('name="csrf" value="')[1].split('"')[0]
                data = dict(
                    answer(judge).model_dump(exclude={"id"}),
                    command_id="judge",
                    csrf=token,
                    revision=0,
                )
                saved = await c.post(
                    "/api/v1" + path + "/submit", data=data, headers={"Origin": ORIGIN}
                )
                assert saved.status_code == 303 and saved.headers["location"] == path
                assert "Submitted" in (await c.get(path)).text
                c.cookies.clear()
                c.cookies.set(COOKIE, old)
                assert "100.00%" in (await c.get("/assessments")).text
                state[0].expire_pilot(c.cookies.get(COOKIE))
                assert (await c.get(url + "/comparison")).status_code == 401

    run_http(a, scenario, lambda app: state.append(app.state))
    assert counts(a) == (0,) * 5


@pytest.fixture
def web_service(tmp_path, monkeypatch):
    from acme.entrypoints import web

    mark_ai(monkeypatch)
    a, i = seed(tmp_path)
    a.subject = i
    original = web.create_app

    def capture(service):
        app = original(service)
        a.web = app.state
        return app

    monkeypatch.setattr(web, "create_app", capture)
    return a


def test_t12_browser(local_site, web_service):
    a = web_service
    path = "/assessments/" + a.subject
    with chromium() as browser:

        def open_as(actor):
            ctx = browser.new_context()
            sid = a.web.issue_pilot(actor)
            ctx.add_cookies([dict(name=COOKIE, value=sid, url=local_site)])
            return ctx.new_page(), sid

        page, sid = open_as("editor")
        judge, _ = open_as("vp")
        evaluator, _ = open_as("auditor")
        url = local_site + "/api/v1" + path + "/comparison"
        assert evaluator.goto(url).status == 403
        responses = []
        page.on("response", lambda response: responses.append(response))
        assert page.goto(local_site + path).status == 200
        assert (
            MARKER not in page.content() and MARKER not in page.locator("body").aria_snapshot()
        )
        assert all(MARKER not in r.text() for r in responses if r.status == 200)
        page.get_by_label("Total in cents").fill("49000")
        page.get_by_label("Currency").fill("USD")
        page.get_by_label("Decision").select_option("recommend_approval")
        page.get_by_label("Reason and source location").fill("Line one")
        page.get_by_role("button").click()
        page.get_by_role("alert").wait_for()
        assert page.get_by_label("Total in cents").input_value() == "49000"
        page.get_by_label("Required tier").select_option("1")
        page.get_by_role("button").click()
        page.get_by_text("Submitted", exact=True).wait_for()
        assert page.url == local_site + path
        result = evaluator.goto(url).json()
        assert result["field_differences"]["amount_minor"] == [50000, 49000]
        assert result["ai"]["evidence"] == [MARKER]
        evaluator.goto(local_site + "/assessments")
        evaluator.get_by_role(
            "button", name="Freeze sample and assign independent review"
        ).click()
        evaluator.get_by_text("Frozen audit sample").wait_for()
        assert judge.goto(url).status == 403
        judge.goto(local_site + "/assessments")
        judge.get_by_role("link", name="Review original").click()
        assert "Line one" not in judge.content() and 'value="49000"' not in judge.content()
        assert MARKER not in judge.content()
        page.goto(local_site + "/assessments")
        a.web.expire_pilot(sid)
        page.go_back()
        page.locator("body").filter(has_text="Synthetic Supply").wait_for(state="detached")
        assert "Synthetic Supply" not in page.content()
    assert counts(a) == (0,) * 5


def test_t27_controls(tmp_path):
    a = service(tmp_path / "tier")
    i = submit(a, total="9999.99", line_items=[dict(item="WidgetA", quantity=14)])
    assert start(a, i).snapshot["approval"]["effective"] == 2
    untouched(a)
    for n, changes in enumerate(
        [dict(due_date=None), dict(line_items=[dict(item="WidgteA", quantity=1)])]
    ):
        a = service(tmp_path / str(n))
        i = submit(a, **changes)
        assert run(a, i)[-1]["review_status"] == "not_reached"
        untouched(a)
    a = service(tmp_path / "warehouse")
    i = stock(a)
    assert run(a, i)[-1]["review_status"] == "not_reached"
    reply(a, i)
    assert "STOCK_SHORT" in snapshot(a, i)["holds"]
    untouched(a)


def test_t22_monthly(tmp_path):
    a = service(tmp_path)
    items = [
        submit(
            a,
            num,
            invoice_number=num,
            total="600.00",
            due_date=date,
            line_items=[dict(item="WidgetA", quantity=1)],
        )
        for num, date in [("INV-1001", "2026-01-01"), ("INV-1OO1", "2026-02-01")]
    ]
    assert do(a, "editor", ruling(a, items[0], "distinct"), 1)["decision"] == "distinct"
    assert all(not snapshot(a, i)["matches"] for i in items)
    assert scalar(a, "select count(distinct canonical_id) from invoice") == 2
    untouched(a)


MARKER = "ai-only-485901a"


def mark_ai(monkeypatch):
    from acme.application import shadow

    original = shadow.ai_response
    monkeypatch.setattr(
        shadow,
        "ai_response",
        lambda final: original(final) | dict(evidence=[MARKER], action="hold", level=None),
    )


def test_f55_noninterference(tmp_path, monkeypatch):
    from acme.adapters.storage import MIGRATIONS

    with monkeypatch.context() as patch:
        patch.setitem(MIGRATIONS, "app", MIGRATIONS["app"][:14])
        service(tmp_path / "old", Profile.PILOT)
    a, i = seed(tmp_path / "old")
    mark_ai(monkeypatch)
    b, j = seed(tmp_path / "new")

    def normalized(s):
        rows = get(s, "workspace", kind="originals")
        assert [x["id"] for x in rows] == sorted(x["id"] for x in rows)
        for d in rows:
            del d["id"], d["evidence"], d["inventory"]["ref"]
        return rows

    assert normalized(a) == normalized(b)
    assert MARKER in scalar(b, "select candidate from frozen_case")

    async def check(c):
        for path in (
            "/",
            "/assessments",
            "/assessments/" + j,
            "/api/v1/assessments/" + j,
            "/api/v1/assessments/" + j + "/comparison",
            "/audit",
            "/tasks",
            "/api/v1/notifications",
            "/api/v1/evidence/" + j,
            "/invoices/" + j + "/versions/1/receipt",
        ):
            r = await c.get(path)
            assert MARKER not in r.text and MARKER not in str(r.headers)

    run_http(b, check)
    assert counts(a) == counts(b) == (0,) * 5
