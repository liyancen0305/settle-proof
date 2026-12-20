import re
from typing import Literal

import httpx
from fastapi import Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict

from acme.adapters.storage import opaque
from acme.application.controls import Activate, Change, Pause, Resume, Review
from acme.entrypoints.operations import Payload
from acme.entrypoints.web import Problem, checked, mutation, query, templates


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: Literal["yes"]


def install(app, s, describe, actors):
    # This adapter only serves offline workspaces. An injected transport is
    # restricted to a mock and can never fall through to a network client.
    def available():
        return isinstance(getattr(s, "diagnostic_transport", None), httpx.MockTransport)

    probes = {}

    @app.post("/api/v1/settings/connection")
    async def connection(request: Request):
        session = app.state.session(request)
        _, key, form = await mutation(request, session, Confirmation, edit=False)
        if (
            app.state.session(request) != session
            or "technical" not in query(s, session, kind="settings")
            or not available()
        ):
            raise Problem(403)
        actor = session.actor
        previous = probes.get(actor, {})
        if previous.get("key") != key.command_id:
            success = previous.get("success")
            try:
                with httpx.Client(
                    transport=s.diagnostic_transport,
                    timeout=5,
                    trust_env=False,
                    follow_redirects=False,
                ) as client:
                    response = client.get("https://provider.invalid/status")
                status = (
                    "Connected (simulation)" if response.status_code == 200 else "Unavailable"
                )
                if response.status_code == 200:
                    success = s._now()
            except httpx.TimeoutException:
                status = "Timed out"
            except httpx.HTTPError:
                status = "Unavailable"
            probes[actor] = dict(status=status, success=success, key=key.command_id)
        return (
            RedirectResponse("/settings", 303)
            if form
            else {k: v for k, v in probes[actor].items() if k != "key"}
        )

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
                probe=probes.get(session.actor, {}),
                connection_enabled=available() and "technical" in data,
                budget=query(s, session, kind="health")["monthly"]
                if "technical" in data and "inspect_jobs" in describe(session)["capabilities"]
                else None,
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
