"""Loopback demo adapter. Authority is held by the server."""

import re
import sqlite3
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from secrets import compare_digest, token_urlsafe
from threading import Lock, Thread

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import ValidationError
from starlette.exceptions import HTTPException

from acme.adapters.storage import FIXTURES, opaque
from acme.application.bootstrap import PROJECT, Mode, Profile
from acme.application.service import Error, error
from acme.application.service import Request as CommandKey
from acme.application.work import Worker
from acme.domain.records import Key, Record
from acme.projections.workspace import Browse

COOKIE = "acme_session"
templates = Jinja2Templates(directory=PROJECT / "templates")


def money(cents):
    if cents is None:
        return "Amount unknown"
    return ("-" if cents < 0 else "") + f"${abs(cents) // 100:,}.{abs(cents) % 100:02d}"


def local_time(value, zone="America/Chicago"):
    from datetime import datetime
    from zoneinfo import ZoneInfo

    if not value:
        return "Unknown"
    if len(value) == 10:
        return value
    return (
        datetime.fromisoformat(value)
        .astimezone(ZoneInfo(zone))
        .strftime("%b %-d, %Y · %-I:%M %p %Z")
    )


def human(value):
    return {
        "AMOUNT_L1": "Within the automatic approval limit",
        "SAMPLE_REVIEW": "Selected for independent AP sampling",
        "AWAITING_AUTHORIZATION": "Awaiting authorization",
        "WAIT_AP": "Pending AP approval",
        "WAIT_VP": "Pending VP approval",
        "NOT_CREATED": "Not created",
        "PLANNED": "Scheduled",
        "PAID": "Settled",
        "UNKNOWN": "Unconfirmed",
        "DISPATCHING": "Unconfirmed",
        "AMOUNT_L2": "Amount requires AP review",
        "AMOUNT_L3": "Amount requires AP and VP review",
    }.get(value, str(value or "Not reached").replace("_", " ").capitalize())


templates.env.filters["human"] = human
templates.env.globals.update(money=money, local_time=local_time, human=human)
STATUS = {
    "MISSING": 404,
    "DENIED": 403,
    "CONFLICT": 409,
    "STALE": 412,
    "REJECTED": 409,
    "INVALID": 422,
    "UNAVAILABLE": 503,
    "STORAGE_FAILURE": 503,
    "SOURCE_MISSING": 409,
}


class Problem(Exception):
    def __init__(self, status, issue=None):
        self.status = status
        self.issue = issue or error(
            {
                401: "DENIED",
                403: "DENIED",
                404: "MISSING",
                409: "CONFLICT",
                503: "UNAVAILABLE",
            }.get(status, "INVALID"),
            opaque(),
        )


def checked(value):
    if isinstance(value, Error):
        raise Problem(STATUS[value.code], value)
    return value


def query(service, session, **filters):
    return checked(service.query(session.principal, "workspace", filters))


@dataclass(frozen=True)
class Session:
    actor: str
    principal: object
    csrf: str
    last_switch: str | None = None


class Switch(Record):
    actor: Key


async def mutation(request, session, model, *, edit=True):
    if any(
        len(request.headers.getlist(k)) > 1
        for k in ("origin", "x-csrf-token", "idempotency-key", "if-match")
    ):
        raise Problem(400)
    origin = str(request.base_url).rstrip("/")
    if request.headers.get("origin") != origin:
        raise Problem(403)
    csrf = request.headers.get("x-csrf-token")
    key = request.headers.get("idempotency-key")
    revision = request.headers.get("if-match")
    form = (
        request.headers.get("content-type", "").split(";")[0]
        == "application/x-www-form-urlencoded"
    )
    try:
        if form:
            values = await request.form()
            if len(values) != len(values.multi_items()):
                raise Problem(400)
            body = dict(values)
            csrf = body.pop("csrf", None)
            key = body.pop("command_id", None)
            revision = body.pop("revision", None)
        else:
            if not csrf:
                raise Problem(403)
            import json

            from acme.documents.readers import unique

            body = json.loads(await request.body(), object_pairs_hook=unique)
    except (ValueError, RecursionError):
        raise Problem(400) from None
    if (
        not isinstance(csrf, str)
        or not csrf
        or not csrf.isascii()
        or not compare_digest(csrf, session.csrf)
    ):
        raise Problem(403)
    if not key or edit and not revision:
        raise Problem(400)
    if edit and not re.fullmatch(r'(?:[0-9]{1,19}|"[0-9]{1,19}")', revision):
        raise Problem(400)
    command = CommandKey(
        command_id=key, expected_revision=int(revision.strip('"')) if edit else 0
    )
    return model.model_validate(body), command, form


async def execute(request, service, session, model, make_command):
    payload, key, form = await mutation(request, session, model)
    cmd = make_command(payload)
    if request.app.state.session(request) != session:
        raise Problem(401)
    result = service.execute(session.principal, cmd, key.expected_revision, key.command_id)
    if isinstance(result, Error) and result.code == "STALE":
        latest = query(service, session, kind="detail", invoice_id=cmd.invoice_id)
        if latest["row_version"] == key.expected_revision:
            raise Problem(409, result)
    checked(result)
    current = query(service, session, kind="detail", invoice_id=cmd.invoice_id)
    return (
        RedirectResponse("/invoices/" + cmd.invoice_id, 303)
        if form
        else dict(command_id=key.command_id, **current)
    )


def create_app(service, *, worker=True, approval_demo=False):
    if service.app.settings.mode != Mode.OFFLINE:
        raise ValueError
    demo = service.app.settings.profile == Profile.DEMO
    # Loopback ports share a cookie jar. Separate each guided demo launch
    # from the ordinary workspace and from expired in-memory demo sessions.
    guided = demo and approval_demo
    cookie_name = "settle_approval_" + opaque() if guided else COOKIE
    sessions = {}
    guard = Lock()
    identities = {a: service.fixture(a) for a in FIXTURES}

    @asynccontextmanager
    async def lifespan(app):
        if worker and demo:
            service.worker_expected = True
            runner = Worker(service)
            thread = Thread(target=runner.run, name="acme-worker")
            thread.start()
        try:
            yield
        finally:
            if worker and demo:
                runner.stop.set()
                thread.join()
            service.worker_expected = False
            sessions.clear()

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.mount("/static", StaticFiles(directory=PROJECT / "static"))

    def issue(actor, key=None):
        sid = token_urlsafe()
        sessions[sid] = Session(actor, identities[actor], token_urlsafe(), key)
        return sid

    def session(request):
        current = sessions.get(request.cookies.get(cookie_name))
        if not current:
            raise Problem(401)
        return current

    app.state.session = session
    if service.app.settings.profile == Profile.PILOT:
        app.state.issue_pilot = issue
        app.state.expire_pilot = lambda sid: sessions.pop(sid, None)

    def cookie(response, sid):
        response.set_cookie(cookie_name, sid, httponly=True, samesite="strict")
        return response

    def describe(current):
        return dict(query(service, current, kind="session"), csrf=current.csrf)

    def problem(request, exc):
        data = asdict(exc.issue)
        if request.url.path.startswith("/api/"):
            return JSONResponse(data, status_code=exc.status)
        return templates.TemplateResponse(
            request=request, name="error.html", context=data, status_code=exc.status
        )

    app.add_exception_handler(Problem, problem)

    @app.exception_handler(HTTPException)
    async def http_error(request, exc):
        return problem(request, Problem(exc.status_code))

    @app.exception_handler(RequestValidationError)
    @app.exception_handler(ValidationError)
    async def invalid(request, exc):
        return problem(request, Problem(422))

    @app.middleware("http")
    async def protect(request, call_next):
        if (
            len(request.headers.getlist("host")) != 1
            or not re.fullmatch(
                r"(127\.0\.0\.1|localhost)(:[0-9]{1,5})?", request.headers.get("host", "")
            )
            or request.headers.get("sec-fetch-site") in ("cross-site", "same-site")
        ):
            response = problem(request, Problem(403))
        else:
            try:
                response = await call_next(request)
            except (sqlite3.Error, OSError):
                response = problem(request, Problem(503))
        response.headers.update(
            {
                "Cache-Control": "private, no-store",
                "Content-Security-Policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'",
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "same-origin",
                "Cross-Origin-Resource-Policy": "same-origin",
            }
        )
        return response

    @app.get("/api/v1/session")
    def info(request: Request):
        return describe(session(request))

    @app.post("/api/v1/demo/session")
    async def switch(request: Request):
        old = session(request)
        if not demo:
            raise Problem(403)
        body, key, form = await mutation(request, old, Switch, edit=False)
        if body.actor not in identities:
            raise Problem(403)
        with guard:
            if session(request) != old:
                raise Problem(401)
            if old.last_switch == key.command_id and old.actor == body.actor:
                return (
                    RedirectResponse("/", 303)
                    if form
                    else dict(describe(old), command_id=key.command_id)
                )
            with service.stores.write() as db:
                if db.execute(
                    "select 1 from identity_switch where id=?", (key.command_id,)
                ).fetchone():
                    raise Problem(409)
                db.execute(
                    "insert into identity_switch values(?,?,?,?)",
                    (key.command_id, old.actor, body.actor, service._now()),
                )
            del sessions[request.cookies[cookie_name]]
            sid = issue(body.actor, key.command_id)
            response = (
                RedirectResponse("/?switched=1", 303)
                if form
                else JSONResponse(dict(describe(sessions[sid]), command_id=key.command_id))
            )
            return cookie(response, sid)

    def browse(request, current, invoice_id=None):
        params = dict(request.query_params)
        if set(params) - {
            "cursor",
            "limit",
            "number",
            "supplier",
            "focus",
            "owner",
            "state",
            "priority",
            "order",
            "assigned",
            "warning",
        } or len(params) != len(request.query_params.multi_items()):
            raise Problem(422)
        if not request.url.path.startswith("/api/"):
            params = {k: v for k, v in params.items() if v}
        q = Browse(
            presentation=not request.url.path.startswith("/api/"),
            kind="detail" if invoice_id else "invoices",
            invoice_id=invoice_id,
            **params,
        )
        return query(service, current, **q.model_dump())

    @app.get("/ops/runbook")
    def runbook(request: Request):
        from fastapi.responses import PlainTextResponse

        if "inspect_jobs" not in describe(session(request))["capabilities"]:
            raise Problem(403)
        return PlainTextResponse((PROJECT / "docs/it-runbook.md").read_text(encoding="utf-8"))

    @app.get("/exports/invoices.csv")
    def register_export(request: Request):
        from fastapi import Response

        from acme.entrypoints.exports import serialize

        data = register_query(request, session(request), True)
        columns = "invoice_number supplier amount_minor priority due_date approval payment assigned level scheduled version event".split()
        return Response(
            serialize(columns, data["items"]),
            media_type="text/csv",
            headers={
                "Content-Disposition": "attachment; filename=invoices.csv",
                "Cache-Control": "private, no-store",
            },
        )

    def register_query(request, current, download):
        params = request.query_params
        if len(params) != len(params.multi_items()) or {"download", "kind"} & set(params):
            raise Problem(422)
        return query(
            service,
            current,
            kind="register",
            download=download,
            **{k: v for k, v in params.items() if v},
        )

    @app.get("/completed")
    def completed(request: Request, search: str = ""):
        from acme.application.service import allowed

        current = session(request)
        user = describe(current)
        if "/completed" not in user["navigation"].values():
            raise Problem(403)
        rows = []
        with service.stores.connect() as db, db:
            db.execute("begin")
            now = service._now()
            for result in db.execute("""select invoice_id,version,invoice_number,amount_minor,actor_id,step,outcome,recorded_at,round_id as stable
                from decision join approval_round using(round_id) join authorization_basis using(basis_id)
                join invoice_version using(invoice_id,version)
                union all
                select t.subject,t.version,v.invoice_number,v.amount_minor,e.actor_id,t.kind,e.action,t.closed,t.task_id
                from task t join task_transition tr on t.task_id=tr.task_id and tr.phase='closed'
                join audit_event e on e.event_id=tr.event_id join invoice_version v on v.invoice_id=t.subject and v.version=t.version
                where t.closed is not null and e.action!='decide'
                order by recorded_at desc,stable,step"""):
                if not allowed(db, user["actor"], "read", result["invoice_id"], now):
                    continue
                row = dict(result)
                row["local"] = local_time(row["recorded_at"], service.app.settings.zone)
                if search.casefold() in " ".join(str(x) for x in row.values()).casefold():
                    rows.append(row)
        return templates.TemplateResponse(
            request=request,
            name="completed.html",
            context=dict(
                user=user,
                actors=FIXTURES if demo else {},
                rows=rows,
                command_id=opaque(),
                search=search,
            ),
        )

    @app.get("/api/v1/invoices")
    @app.get("/api/v1/invoices/{invoice_id}")
    def invoices(request: Request, invoice_id: str | None = None):
        return browse(request, session(request), invoice_id)

    @app.get("/")
    @app.get("/invoices")
    @app.get("/invoices/{invoice_id}")
    @app.get("/invoices/{invoice_id}/versions/{version}")
    def page(request: Request, invoice_id: str | None = None, version: int | None = None):
        sid = request.cookies.get(cookie_name)
        home = request.url.path == "/"
        if home and service.app.settings.profile == Profile.PILOT:
            if sid is None:
                sid = issue("editor")
            elif sid not in sessions:
                raise Problem(401)
            if sessions[sid].actor == "auditor":
                return RedirectResponse("/assessments", 303)
            originals = query(service, sessions[sid], kind="originals")
            return cookie(
                templates.TemplateResponse(
                    request=request, name="blind.html", context=dict(originals=originals)
                ),
                sid,
            )
        if home and (
            len(request.query_params.multi_items()) != len(request.query_params)
            or set(request.query_params)
            - {
                "switched",
                "week",
                "cursor",
                "cutoff",
                "as_of",
                "bucket",
            }
        ):
            raise Problem(422)
        if (
            sid not in sessions
            and home
            and (demo or service.app.settings.profile == Profile.SCENARIO)
        ):
            sid = issue("editor")
        current = sessions.get(sid)
        if not current:
            raise Problem(401)
        user = describe(current)
        if service.app.settings.profile == Profile.PILOT:
            raise Problem(403)
        rows = None
        brief = None
        if home and {"read", "finance"} <= set(user["capabilities"]):
            brief = query(
                service,
                current,
                kind="brief",
                **{k: v for k, v in request.query_params.items() if k != "switched"},
            )
        elif request.url.path == "/invoices" and user["role"] in ("CFO", "Auditor"):
            return templates.TemplateResponse(
                request=request,
                name="register.html",
                context=dict(
                    user=user,
                    actors=FIXTURES if demo else {},
                    command_id=opaque(),
                    rows=register_query(request, current, False),
                ),
            )
        elif home and "inspect_jobs" in user["capabilities"]:
            return cookie(
                templates.TemplateResponse(
                    request=request,
                    name="support.html",
                    context=dict(
                        user=user,
                        actors=FIXTURES if demo else {},
                        command_id=opaque(),
                        new_key=opaque,
                        kind="health",
                        emergency=query(service, current, kind="settings").get("operate")
                        if "operate" in user["capabilities"]
                        else None,
                        d=query(service, current, kind="health"),
                    ),
                ),
                sid,
            )
        elif home:
            if "read" in user["capabilities"]:
                rows = query(service, current, kind="invoices", presentation=True, limit=10)
        else:
            rows = browse(request, current, invoice_id)
            if version is not None and version != rows["version"]:
                historical = checked(
                    service.query(
                        current.principal, invoice_id, dict(kind="receipt", version=version)
                    )
                )
                rows = dict(
                    historical.overview,
                    receipt_id=historical.receipt_id,
                    cutoff=historical.cutoff,
                    payment=historical.payment["state"],
                )
        view = None
        if invoice_id and "evidence" in user["capabilities"]:
            # An offline worker can advance between the projection and evidence
            # reads. Retry the pinned version once, then fail closed in the panel.
            for attempt in range(2):
                view = checked(
                    service.query(
                        current.principal,
                        invoice_id,
                        dict(kind="verification", version=rows["version"]),
                    )
                )
                if (
                    attempt
                    or "panel" not in rows
                    or (
                        rows["row_version"] == view["f"]["row_version"]
                        and rows["step"] == view["step"]
                    )
                ):
                    break
                fresh = browse(request, current, invoice_id)
                if fresh["version"] != rows["version"]:
                    break
                rows = fresh
        next_url = (
            str(request.url.include_query_params(cursor=rows["cursor"]))
            if rows and rows.get("cursor")
            else None
        )
        return cookie(
            templates.TemplateResponse(
                request=request,
                name="home.html",
                context=dict(
                    user=user,
                    actors=FIXTURES if demo else {},
                    command_id=opaque(),
                    home=home,
                    guided=guided,
                    brief=brief,
                    detail=invoice_id,
                    view=view,
                    rows=rows,
                    next_url=next_url,
                ),
            ),
            sid,
        )

    from acme.entrypoints.operations import install

    install(app, service, describe, FIXTURES if demo else {})
    from acme.entrypoints.controls import install as controls_routes
    from acme.entrypoints.finance import install as finance_routes
    from acme.entrypoints.payments import install as payment_routes
    from acme.entrypoints.support import install as support_routes

    finance_routes(app, service, describe, FIXTURES if demo else {})
    payment_routes(app, service, describe, FIXTURES if demo else {})
    controls_routes(app, service, describe, FIXTURES if demo else {})
    support_routes(app, service, describe, FIXTURES if demo else {})
    from acme.entrypoints.receipts import install as receipts
    from acme.entrypoints.verification import install as reviewers

    receipts(app, service, describe)
    reviewers(app, service, describe, FIXTURES if demo else {})
    return app
