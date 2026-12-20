"""Fixed spreadsheet schemas over scoped read models."""

import csv
import io

from fastapi import Request, Response

from acme.entrypoints.web import Problem, query

AUDIT = "event_id invoice_id version actor_id action recorded_at mode start end as_of cutoff zone provenance invoice_filter version_filter actor_filter action_filter".split()
EXECUTIVE = "start end_exclusive zone as_of cutoff provenance mode bucket matching_invoices pending_l3 scheduled settled overdue blocked due_unscheduled due_7 plan_7 due_30 plan_30 known_usd estimated_total_usd unit_cost_usd".split()


def safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def serialize(columns, rows):
    out = io.StringIO(newline="")
    writer = csv.writer(out, quoting=csv.QUOTE_MINIMAL)
    writer.writerow(columns)
    for row in rows:
        writer.writerow(safe(row[k]) for k in columns)
    return out.getvalue()


def audit(data):
    p = data["params"]
    meta = dict(
        zone=data["zone"],
        provenance=data["provenance"],
        start=p.get("start"),
        end=p.get("end"),
        as_of=p["as_of"],
        cutoff=p["cutoff"],
        invoice_filter=p.get("invoice_id"),
        version_filter=p.get("version"),
        actor_filter=p.get("actor"),
        action_filter=p.get("action"),
    )
    return serialize(AUDIT, (event | meta for event in data["events"]))


def executive(data):
    row = data | data["totals_minor"] | dict(matching_invoices=data["total"])
    for key in ("known_usd", "estimated_total_usd", "unit_cost_usd"):
        row[key] = data["cost"][key] if data["cost"][key] is not None else "N/A"
    row["provenance"] += " · cash in USD cents · bucket filters detail only"
    return serialize(EXECUTIVE, [row])


def install(app, service):
    @app.get("/exports/{name}.pdf")
    @app.get("/exports/{name}.csv")
    def download(request: Request, name: str):
        current = app.state.session(request)
        if name == "executive":
            kind, encode, fields = "brief", executive, {"week", "bucket"}
        elif name == "audit":
            kind, encode, fields = (
                "audit",
                audit,
                {
                    "invoice_id",
                    "actor",
                    "action",
                    "version",
                    "start",
                    "end",
                    "number",
                    "supplier",
                    "actor_type",
                    "timeline",
                    "category",
                },
            )
        else:
            raise Problem(403)
        params = request.query_params
        if len(params) != len(params.multi_items()) or set(params) - fields - {
            "cutoff",
            "as_of",
        }:
            raise Problem(422)
        result = query(service, current, kind=kind, download=True, **dict(params))
        if request.url.path.endswith(".pdf"):
            from acme.entrypoints.reports import report_pdf

            return Response(
                report_pdf(name, result),
                media_type="application/pdf",
                headers={
                    "Content-Disposition": f'attachment; filename="acme-{name}.pdf"',
                    "Cache-Control": "private, no-store",
                },
            )
        return Response(
            encode(result),
            media_type="text/csv",
            headers={
                "Content-Disposition": f'attachment; filename="acme-{name}.csv"',
                "Cache-Control": "private, no-store",
            },
        )
