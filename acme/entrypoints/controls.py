import re

from fastapi import Request
from fastapi.responses import RedirectResponse

from acme.adapters.storage import opaque
from acme.application.controls import Activate, Change, Pause, Resume, Review
from acme.entrypoints.operations import Payload
from acme.entrypoints.web import Problem, checked, mutation, query, templates


def install(app, s, describe, actors):
    from acme.entrypoints.assessments import install as assessments

    assessments(app, s)

    @app.get("/api/v1/settings/changes")
    @app.get("/settings")
    @app.get("/api/v1/settings")
    def settings(request: Request):
        session = app.state.session(request)
        if request.query_params:
            raise Problem(422)
        data = query(s, session, kind="settings")
        if request.url.path.startswith("/api"):
            return data
        return templates.TemplateResponse(
            request=request,
            name="settings.html",
            context=dict(
                d=data,
                user=describe(session),
                actors=actors,
                command_id=opaque(),
                new_key=opaque,
            ),
        )

    async def post(request, model, **fields):
        current = app.state.session(request)
        body, key, form = await mutation(request, current, Payload)
        if current != app.state.session(request):
            raise Problem(401)
        if form and model is Change:
            name = body.pop("field", "")
            value = body.pop("value", "")
            if body.pop("display", None) == "scaled":
                if name not in ("l1_ceiling", "l2_ceiling", "sample_rate") or not re.fullmatch(
                    r"[0-9]{1,15}(?:[.][0-9]{1,2})?", value
                ):
                    raise Problem(422)
                whole, _, fraction = value.partition(".")
                value = str(int(whole) * 100 + int(fraction.ljust(2, "0")))
            if name == "grant":
                parts = value.split()
                if len(parts) != 3:
                    raise Problem(422)
                body["diff"] = dict(
                    zip(("beneficiary", "capability", "operation"), parts, strict=True)
                )
            else:
                body["diff"] = {
                    name: int(value)
                    if name != "monthly_usd" and value.isdecimal() and len(value) < 20
                    else value
                }
        if body.keys() & fields.keys():
            raise Problem(422)
        cmd = model.model_validate(body | fields)
        if model is Review and cmd.area == "operate" and "area" not in fields:
            raise Problem(403)
        result = checked(
            s.execute(current.principal, cmd, key.expected_revision, key.command_id)
        )
        return RedirectResponse("/settings", 303) if form else result

    @app.post("/api/v1/settings/changes")
    async def change(request: Request):
        return await post(request, Change)

    @app.post("/api/v1/settings/changes/{identity}/review")
    async def review(request: Request, identity: str):
        return await post(request, Review, proposal_id=identity)

    @app.post("/api/v1/settings/changes/{identity}/activate")
    async def activate(request: Request, identity: str):
        return await post(request, Activate, proposal_id=identity)

    @app.post("/api/v1/automation/pause")
    async def pause(request: Request):
        return await post(request, Pause)

    @app.post("/api/v1/automation/resume-requests")
    async def resume(request: Request):
        return await post(request, Resume)

    @app.post("/api/v1/automation/resume-requests/{identity}/review")
    async def decide(request: Request, identity: str):
        return await post(request, Review, proposal_id=identity, area="operate")
