from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse

from acme.adapters.storage import opaque
from acme.application.support import Claim, Created, Feedback, Lookup, Repair, Verdict
from acme.domain.records import Key, Record
from acme.entrypoints.web import Problem, checked, mutation, query, templates


class LookupBody(Record):
    payment_id: Key | None = None


class ClaimBody(Claim):
    job_id: int | None = None


class RepairBody(Repair):
    job_id: int | None = None


class VerdictBody(Verdict):
    feedback_id: Key | None = None


def install(app, s, describe, actors):
    def page(request, kind, **filters):
        if kind != "audit" and request.query_params:
            raise Problem(422)
        current = app.state.session(request)
        data = query(s, current, kind=kind, **filters)
        if request.url.path.startswith("/api/"):
            return data
        return templates.TemplateResponse(
            request=request,
            name="support.html",
            context=dict(
                user=describe(current),
                actors=actors,
                command_id=opaque(),
                new_key=opaque,
                kind=kind,
                emergency=query(s, current, kind="settings").get("operate")
                if kind == "health" and "operate" in describe(current)["capabilities"]
                else None,
                d=data,
            ),
        )

    @app.get("/ops")
    @app.get("/api/v1/ops/health")
    def health(request: Request):
        return page(request, "health")

    @app.get("/audit")
    @app.get("/api/v1/audit")
    def audit(request: Request):
        params = request.query_params
        if len(params.multi_items()) != len(params) or set(params) - {
            "actor",
            "number",
            "supplier",
            "category",
            "actor_type",
            "timeline",
            "invoice_id",
            "version",
            "action",
            "start",
            "as_of",
            "cutoff",
            "cursor",
            "limit",
            "end",
        }:
            raise Problem(422)
        return page(request, "audit", **{k: v for k, v in params.items() if v})

    @app.get("/runs/{run_id}/trace")
    @app.get("/api/v1/runs/{run_id}/trace")
    def trace(request: Request, run_id: Key):
        return page(request, "run_trace", run_id=run_id)

    @app.get("/replays/{run_id}")
    @app.get("/api/v1/replays/{run_id}")
    def replay(request: Request, run_id: Key):
        return page(request, "replay", run_id=run_id)

    @app.get("/feedback/{invoice_id}")
    @app.get("/api/v1/feedback/{invoice_id}")
    def feedback(request: Request, invoice_id: Key):
        return page(request, "feedback", invoice_id=invoice_id)

    async def write(request, model, **ids):
        current = app.state.session(request)
        body, key, form = await mutation(request, current, model)
        if app.state.session(request) != current:
            raise Problem(401)
        data = body.model_dump()
        if any(data[k] is not None for k in ids):
            raise Problem(422)
        cls = {
            LookupBody: Lookup,
            ClaimBody: Claim,
            RepairBody: Repair,
            VerdictBody: Verdict,
            Feedback: Feedback,
        }[model]
        cmd = cls.model_validate(data | ids)
        result = checked(
            s.execute(current.principal, cmd, key.expected_revision, key.command_id)
        )
        if not form:
            if isinstance(result, Created):
                return JSONResponse(result, status_code=202 if cls is Repair else 201)
            return result
        if cls is Lookup and request.query_params.get("payments") == "1":
            return RedirectResponse(
                "/payments?view=Unconfirmed&selected=" + cmd.payment_id, 303
            )
        return RedirectResponse(
            "/ops" if cls in (Claim, Repair, Lookup) else "/feedback/" + result["invoice_id"],
            303,
        )

    @app.post("/api/v1/jobs/{job_id}/claim")
    async def claim(request: Request, job_id: int):
        return await write(request, ClaimBody, job_id=job_id)

    @app.post("/api/v1/jobs/{job_id}/repair")
    async def repair(request: Request, job_id: int):
        return await write(request, RepairBody, job_id=job_id)

    @app.post("/api/v1/feedback")
    async def submit(request: Request):
        return await write(request, Feedback)

    @app.post("/api/v1/feedback/{feedback_id}/adjudications")
    async def adjudicate(request: Request, feedback_id: Key):
        return await write(request, VerdictBody, feedback_id=feedback_id)

    @app.post("/api/v1/payments/{payment_id}/lookup")
    async def lookup(request: Request, payment_id: Key):
        return await write(request, LookupBody, payment_id=payment_id)
