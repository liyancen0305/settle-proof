import re
from datetime import date, datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import Request
from fastapi.responses import RedirectResponse

from acme.adapters.storage import opaque
from acme.application.payment_actions import Note, Reschedule
from acme.domain.records import Key
from acme.entrypoints.operations import Payload
from acme.entrypoints.web import Problem, checked, mutation, query, templates

View = Literal["Scheduled", "On hold", "Unconfirmed", "Settled"]


def calendar_rows(service, rows, filters):
    zone = ZoneInfo(service.app.settings.zone)
    today = service.app.clock.now().astimezone(zone).date()
    monday = today - timedelta(days=today.weekday())

    def amount(name):
        raw = filters.get(name)
        if not raw:
            return None
        if not re.fullmatch(r"[0-9]{1,12}(?:[.][0-9]{1,2})?", raw):
            raise Problem(422)
        units, _, part = raw.partition(".")
        return int(units) * 100 + int(part.ljust(2, "0"))

    low, high = amount("minimum"), amount("maximum")
    start, end = filters.get("start"), filters.get("end")
    try:
        for bound in (start, end):
            if bound and date.fromisoformat(bound).isoformat() != bound:
                raise ValueError
    except ValueError:
        raise Problem(422) from None
    if (start and end and start > end) or (low is not None and high is not None and low > high):
        raise Problem(422)
    day = filters.get("day")
    period = filters.get("period")
    if period and period not in ("week", "month"):
        raise Problem(422)
    result = []
    for row in rows:
        plan = row["scheduled"]
        paid = (
            datetime.fromisoformat(row["paid"]).astimezone(zone).date() if row["paid"] else None
        )
        row["day"] = paid.isoformat() if paid else plan
        row["week"] = bool(
            row["group"] == "Scheduled"
            and plan
            and monday.isoformat() <= plan < (monday + timedelta(days=7)).isoformat()
        )
        row["month"] = bool(paid and paid.replace(day=1) == today.replace(day=1))
        if period and not row[period] or day and day != (row["day"] or "Undated"):
            continue
        if start and (not plan or plan < start) or end and (not plan or plan > end):
            continue
        if any(
            filters.get(k, "").casefold() not in str(row.get(k) or "").casefold()
            for k in ("invoice_number", "supplier")
        ):
            continue
        value = row.get("amount_minor")
        if (
            low is not None
            and (value is None or value < low)
            or high is not None
            and (value is None or value > high)
        ):
            continue
        result.append(row)
    result.sort(key=lambda r: (r["scheduled"] or "9999", r["payment_id"]))
    return result, today, monday


def install(app, s, describe, actors):
    @app.get("/api/v1/payments")
    @app.get("/payments")
    def payments(request: Request, view: View | None = None, selected: Key | None = None):
        current = app.state.session(request)
        params = request.query_params
        accepted = {"view", "selected"}
        if request.url.path == "/payments":
            accepted.update(
                (
                    "invoice_number",
                    "supplier",
                    "minimum",
                    "maximum",
                    "start",
                    "end",
                    "layout",
                    "day",
                    "period",
                )
            )
        if set(params) - accepted or len(params.multi_items()) != len(params):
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
        rows, today, monday = calendar_rows(s, data["items"], params)

        def url(**changes):
            values = dict(params)
            values.pop("selected", None)
            if "view" in changes:
                for k in ("period", "day"):
                    values.pop(k, None)
            values.update(changes)
            from urllib.parse import urlencode

            return "/payments?" + urlencode(values)

        return templates.TemplateResponse(
            request=request,
            name="payments.html",
            context=dict(
                rows=rows,
                all_rows=data["items"],
                today=today,
                monday=monday,
                url=url,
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
