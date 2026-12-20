from fastapi import Request
from fastapi.responses import RedirectResponse
from pydantic import ValidationError

from acme.adapters.storage import opaque
from acme.application.assessment import Sample, Submit
from acme.entrypoints.operations import Payload
from acme.entrypoints.web import Problem, checked, mutation, templates


def install(app, s):
    def session(request):
        current = app.state.session(request)
        if s.app.settings.profile != "pilot":
            raise Problem(403)
        if request.query_params:
            raise Problem(422)
        return current

    def render(request, current, data, draft=None):
        return templates.TemplateResponse(
            request=request,
            name="assessment.html",
            context=dict(
                d=data,
                csrf=current.csrf,
                key=opaque(),
                draft=draft or {},
                invalid=draft is not None,
            ),
            status_code=422 if draft is not None else 200,
        )

    @app.get("/assessments")
    @app.get("/api/v1/assessments")
    def inbox(request: Request):
        current = session(request)
        if current.actor == "auditor":
            report = checked(
                s.query(current.principal, "workspace", dict(kind="assessment_report"))
            )
            if request.url.path.startswith("/api"):
                return report
            return templates.TemplateResponse(
                request=request,
                name="assessment_report.html",
                context=dict(report=report, csrf=current.csrf, key=opaque()),
            )
        rows = checked(s.query(current.principal, "workspace", dict(kind="originals")))
        if request.url.path.startswith("/api"):
            return rows
        return templates.TemplateResponse(
            request=request, name="blind.html", context=dict(originals=rows)
        )

    @app.post("/api/v1/assessments/sample")
    async def sample(request: Request):
        current = session(request)
        cmd, key, form = await mutation(request, current, Sample)
        if current != session(request):
            raise Problem(401)
        result = checked(
            s.execute(current.principal, cmd, key.expected_revision, key.command_id)
        )
        return RedirectResponse("/assessments", 303) if form else result

    @app.get("/api/v1/assessments/{identity}/comparison")
    def comparison(request: Request, identity: str):
        return checked(s.query(session(request).principal, identity, dict(kind="comparison")))

    @app.get("/assessments/{identity}")
    @app.get("/api/v1/assessments/{identity}")
    def view(request: Request, identity: str):
        current = session(request)
        data = checked(s.query(current.principal, identity, dict(kind="assessment")))
        if request.url.path.startswith("/api"):
            return data
        return render(request, current, data)

    @app.post("/api/v1/assessments/{identity}/submit")
    async def submit(request: Request, identity: str):
        current = session(request)
        body, key, form = await mutation(request, current, Payload)
        if current != session(request):
            raise Problem(401)
        data = checked(s.query(current.principal, identity, dict(kind="assessment")))
        try:
            values = body.copy()
            if form:
                for k in ("version", "amount_minor", "level"):
                    value = values.get(k, "")
                    values[k] = None if k == "level" and value == "" else int(value)
            cmd = Submit.model_validate(dict(id=identity, **values))
            if cmd.evidence != data["evidence"]:
                raise ValueError
        except (ValidationError, TypeError, ValueError):
            if form:
                return render(request, current, data, body)
            raise Problem(422) from None
        result = checked(
            s.execute(current.principal, cmd, key.expected_revision, key.command_id)
        )
        return RedirectResponse("/assessments/" + identity, 303) if form else result
