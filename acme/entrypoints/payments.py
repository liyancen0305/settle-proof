from typing import Literal

from fastapi import Request
from fastapi.responses import RedirectResponse

from acme.adapters.storage import opaque
from acme.application.payment_actions import Note, Reschedule
from acme.domain.records import Key
from acme.entrypoints.operations import Payload
from acme.entrypoints.web import Problem, checked, mutation, query, templates

View = Literal["Scheduled", "On hold", "Unconfirmed", "Settled"]


def install(app, s, describe, actors):
    @app.get("/api/v1/payments")
    @app.get("/payments")
    def payments(request: Request, view: View | None = None, selected: Key | None = None):
        current = app.state.session(request)
        params = request.query_params
        if set(params) - {"view", "selected"} or len(params.multi_items()) != len(params):
            raise Problem(422)
        data = query(s, current, kind="payments")
        if request.url.path.startswith("/api"):
            return dict(
                items=[
                    r
                    for r in data["items"]
                    if (not view or view == r["group"])
                    and (not selected or selected == r["payment_id"])
                ]
            )
        return templates.TemplateResponse(
            request=request,
            name="payments.html",
            context=dict(
                rows=data["items"],
                user=describe(current),
                actors=actors,
                command_id=opaque(),
                new_key=opaque,
                views=View.__args__,
                view=view or "Scheduled",
                selected=selected,
            ),
        )

    async def post(request, model, payment_id):
        current = app.state.session(request)
        body, key, form = await mutation(request, current, Payload)
        if current != app.state.session(request):
            raise Problem(401)
        if "payment_id" in body:
            raise Problem(422)
        view = body.pop("view", "Scheduled") if form else None
        if form and view not in View.__args__:
            raise Problem(422)
        cmd = model.model_validate(dict(body, payment_id=payment_id))
        result = checked(
            s.execute(current.principal, cmd, key.expected_revision, key.command_id)
        )
        if form:
            return RedirectResponse(f"/payments?view={view}&selected={payment_id}", 303)
        return result

    @app.post("/api/v1/payments/{payment_id}/reschedule")
    async def reschedule(request: Request, payment_id: Key):
        return await post(request, Reschedule, payment_id)

    @app.post("/api/v1/payments/{payment_id}/investigations")
    async def investigations(request: Request, payment_id: Key):
        return await post(request, Note, payment_id)
