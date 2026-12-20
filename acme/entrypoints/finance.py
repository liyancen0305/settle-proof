from fastapi import Request

from acme.adapters.storage import opaque
from acme.domain.economics import Scenario
from acme.entrypoints.web import Problem, mutation, query, templates


def install(app, service, describe, actors):
    from acme.entrypoints import exports

    exports.install(app, service)

    def render(request, current, name, **data):
        return templates.TemplateResponse(
            request=request,
            name=name,
            context=dict(user=describe(current), actors=actors, command_id=opaque(), **data),
        )

    @app.get("/api/v1/brief")
    @app.get("/api/v1/metrics")
    @app.get("/metrics")
    def read(request: Request):
        current = app.state.session(request)
        params = request.query_params
        if len(params) != len(params.multi_items()) or set(params) - {
            "week",
            "as_of",
            "bucket",
            "days",
            "start",
            "end",
            "measure",
            "received",
            "workflow",
            "cursor",
            "limit",
            "cutoff",
        }:
            raise Problem(422)
        result = query(
            service,
            current,
            kind=request.url.path.split("/")[-1],
            **{k: v for k, v in params.items() if v or request.url.path.startswith("/api")},
        )
        if request.url.path.startswith("/api"):
            return result
        return render(request, current, "metrics.html", brief=result)

    @app.get("/simulator")
    def simulator(request: Request):
        current = app.state.session(request)
        if request.query_params or "Business Simulator" not in describe(current).get(
            "navigation", {}
        ):
            raise Problem(403)
        defaults = dict(
            horizon_months=12,
            duplicate_usd=1200000,
            duplicate_pct=20,
            other_exclusive_usd=0,
            other_pct=0,
            unallocated_usd=800000,
            implementation_usd=40000,
            incremental_operations_usd=20000,
            invoices=10000,
            business_growth_pct=15,
            invoice_growth_pct=10,
            before_minutes_each=12,
            after_minutes_each=8,
            available_hours=1800,
        )
        return render(
            request,
            current,
            "simulator.html",
            result=None,
            defaults=defaults,
            preview=query(
                service, current, kind="scenario", inputs=Scenario(**defaults).model_dump()
            ),
        )

    @app.post("/api/v1/scenarios/preview")
    async def preview(request: Request):
        current = app.state.session(request)
        if "Business Simulator" not in describe(current)["navigation"]:
            raise Problem(403)
        if request.query_params:
            raise Problem(422)
        scenario, _, form = await mutation(request, current, Scenario, edit=False)
        result = query(service, current, kind="scenario", inputs=scenario.model_dump())
        if form:
            return render(request, current, "simulator.html", result=result)
        return result
