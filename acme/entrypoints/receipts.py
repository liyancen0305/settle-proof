"""Pinned business views. No trace or comparison endpoint."""

from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import Request, Response

from acme.entrypoints.web import Problem, checked, templates


def install(app, service, describe):
    path = "/invoices/{invoice}/versions/{version}/receipt"

    @app.get("/invoices/{invoice}/latest-receipt")
    def latest(request: Request, invoice: str):
        from fastapi.responses import RedirectResponse

        session = app.state.session(request)
        row = checked(
            service.query(
                session.principal, "workspace", dict(kind="detail", invoice_id=invoice)
            )
        )
        return RedirectResponse(
            f"/invoices/{invoice}/versions/{row['version']}/receipt?as_of_event_id={row['cutoff']}",
            303,
        )

    @app.get(path)
    @app.get("/api/v1" + path)
    def receipt(
        request: Request,
        invoice: str,
        version: int,
        run_id: str | None = None,
        as_of_event_id: int | None = None,
    ):
        current = app.state.session(request)
        params = request.query_params
        if set(params) - {"run_id", "as_of_event_id", "payments"} or len(
            params.multi_items()
        ) != len(params):
            raise Problem(422)
        if "payments" in params and params["payments"] not in (
            "Scheduled",
            "On hold",
            "Unconfirmed",
            "Settled",
        ):
            raise Problem(422)
        r = checked(
            service.query(
                current.principal,
                invoice,
                dict(
                    kind="receipt_view", version=version, cutoff=as_of_event_id, run_id=run_id
                ),
            )
        )
        if request.url.path.startswith("/api"):
            return r
        pin = dict(as_of_event_id=r.cutoff)
        if r.run_id:
            pin["run_id"] = r.run_id
        url = f"/invoices/{invoice}/versions/{version}/receipt"

        def preview(row):
            return (
                "/api/v1"
                + url
                + "/source/"
                + str(row["index"])
                + "?"
                + urlencode(pin | dict(field=row["name"]))
            )

        origin = str(request.base_url) + "audit?"
        source = request.headers.get("referer", "")
        filters = parse_qsl(urlsplit(source).query) if source.startswith(origin) else []
        return templates.TemplateResponse(
            request=request,
            name="receipt.html",
            context=dict(
                user=describe(current),
                actors={},
                audit_filters=filters,
                r=r,
                o=r.overview,
                a=r.approval,
                p=r.payment,
                m=r.processing,
                v=r.validation,
                h=r.review,
                visible="fields" in r.source,
                link=url + "?" + urlencode(pin),
                preview=preview,
            ),
        )

    @app.get("/api/v1" + path + "/source/{index}")
    def source(
        request: Request,
        invoice: str,
        version: int,
        index: int,
        field: str,
        as_of_event_id: int,
        run_id: str | None = None,
        image: bool = False,
    ):
        if not 0 < as_of_event_id < 2**63:
            raise Problem(422)
        pin = dict(
            invoice=invoice, version=version, field=field, cutoff=as_of_event_id, run_id=run_id
        )
        result = checked(
            service.query(
                app.state.session(request).principal,
                f"preview_{invoice}_{version}_{index}",
                dict(kind="evidence", image=image, pin=pin),
            )
        )
        return Response(result, media_type="image/png") if image else result
