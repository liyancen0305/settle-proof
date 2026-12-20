import re

from fastapi import Request, Response
from starlette.concurrency import run_in_threadpool

from acme.adapters.storage import opaque
from acme.application import approval, verification
from acme.entrypoints.operations import Payload
from acme.entrypoints.web import Problem, checked, mutation, templates


def install(app, service, describe, actors):
    session = app.state.session

    @app.get("/api/v1/evidence/{eid}")
    def evidence(request: Request, eid: str, image: bool = False):
        result = checked(
            service.query(session(request).principal, eid, dict(kind="evidence", image=image))
        )
        return Response(result, media_type="image/png") if image else result

    @app.get("/api/v1/invoices/{invoice}/versions/{version}/verification")
    def detail(request: Request, invoice: str, version: int):
        return checked(
            service.query(
                session(request).principal, invoice, dict(kind="verification", version=version)
            )
        )

    @app.get("/api/v1/approvals")
    @app.get("/approvals")
    def queue(request: Request):
        current = session(request)
        rows = checked(service.query(current.principal, "workspace", dict(kind="approvals")))
        if request.url.path.startswith("/api"):
            return rows
        return templates.TemplateResponse(
            request=request,
            name="approvals.html",
            context=dict(rows=rows, user=describe(current), actors=actors, command_id=opaque()),
        )

    @app.post("/api/v1/invoices/{object_id}/decisions")
    @app.post("/api/v1/invoices/{object_id}/revisions")
    @app.post("/api/v1/verifications")
    @app.post("/api/v1/verifications/{object_id}/responses")
    @app.post("/api/v1/findings/{object_id}/resolve")
    @app.post("/api/v1/exceptions")
    @app.post("/api/v1/exceptions/{object_id}/review")
    async def submit(request: Request, object_id: str | None = None):
        current = session(request)
        body, key, _ = await mutation(request, current, Payload)
        kind = request.url.path.split("/")[-1]
        try:
            if kind in ("decisions", "revisions"):
                if not body.get("evidence_ids"):
                    raise ValueError
                if kind == "decisions":
                    decision = body.pop("decision")
                    if decision == "approve" and not body.get("reason"):
                        body["reason"] = "Reviewed evidence"
                    cmd = approval.Decide(
                        invoice_id=object_id,
                        outcome=decision,
                        requested=body["reason"] if decision == "return" else None,
                        **body,
                    )
                else:
                    if "amount_usd" in body:
                        value = body.pop("amount_usd")
                        if (
                            "amount_minor" in body
                            or not isinstance(value, str)
                            or not re.fullmatch(r"[0-9]{1,12}(?:[.][0-9]{1,2})?", value)
                        ):
                            raise ValueError
                        whole, _, fraction = value.partition(".")
                        body["amount_minor"] = int(whole) * 100 + int(fraction.ljust(2, "0"))
                        if not body["amount_minor"]:
                            raise ValueError
                    cmd = approval.EditAmount(invoice_id=object_id, **body)
            elif kind == "responses":
                cmd = verification.Response(case_id=object_id, **body)
            elif kind == "resolve":
                cmd = verification.Resolve(finding_id=object_id, **body)
            elif kind == "review":
                cmd = verification.Review(request_id=object_id, **body)
            elif kind == "exceptions":
                cmd = verification.ExceptionRequest(**body)
            else:
                cmd = verification.Open(**body)
        except (ValueError, TypeError, KeyError):
            raise Problem(422) from None
        if session(request) != current:
            raise Problem(401)
        result = checked(
            await run_in_threadpool(
                service.execute, current.principal, cmd, key.expected_revision, key.command_id
            )
        )
        if kind == "decisions" and not any(
            d["step"] == cmd.step
            and d["reviewed_revision"] == key.expected_revision
            and d["actor_id"] == current.actor
            for d in result.snapshot["approval"]["decisions"]
        ):
            raise Problem(412)
        return dict(
            event_id=result.event_id,
            version=result.snapshot["version"],
            row_version=result.snapshot["row_version"],
        )
