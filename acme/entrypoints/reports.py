"""Local, whitelisted PDF presentation of already authorized export projections."""

from io import BytesIO

from reportlab.lib.utils import simpleSplit
from reportlab.pdfgen.canvas import Canvas

from acme.entrypoints.web import local_time, money


def report_pdf(name, data):
    output = BytesIO()
    pdf = Canvas(output, pagesize=(612, 792), invariant=1)
    title = "Executive Report" if name == "executive" else "Invoice Audit Report"
    pdf.setTitle(title)
    meta = data if name == "executive" else data["params"]

    def header():
        pdf.setFillColorRGB(0.06, 0.16, 0.26)
        pdf.rect(0, 708, 612, 84, fill=1, stroke=0)
        pdf.setFillColorRGB(1, 1, 1)
        pdf.setFont("Helvetica-Bold", 19)
        pdf.drawString(40, 748, "SettleProof   /   " + title)
        pdf.setFont("Helvetica", 10)
        pdf.drawString(
            40, 726, f"Acme Payables   |   {data['provenance']}   |   Simulated payments"
        )
        pdf.setFillColorRGB(0.16, 0.26, 0.32)
        pdf.drawString(40, 28, f"As of {meta['as_of']}   |   Event cutoff {meta['cutoff']}")
        pdf.drawRightString(568, 28, f"Page {pdf.getPageNumber()}")
        return 680

    y = header()

    def line(value, heading=False):
        nonlocal y
        font, size = ("Helvetica-Bold", 13) if heading else ("Helvetica", 11)
        for part in simpleSplit(value, font, size, 520):
            if y < (96 if heading else 56):
                pdf.showPage()
                y = header()
            pdf.setFont(font, size)
            pdf.setFillColorRGB(0.0, 0.38, 0.36) if heading else pdf.setFillColorRGB(
                0.1, 0.2, 0.3
            )
            pdf.drawString(40, y, part)
            y -= 20 if heading else 16

    if name == "executive":
        line(
            f"Week starting {data['local_start']}   |   {data['zone']}   |   {data['period']}",
            True,
        )
        line("Cash commitments in USD. Categories overlap. Excludes disputed open claims.")
        for key, label in (
            ("outstanding", "Outstanding"),
            ("scheduled", "Weekly plan"),
            ("settled", "Already settled within plan"),
            ("overdue", "Overdue unpaid"),
            ("blocked", "Blocked exposure"),
            ("due_unscheduled", "Due without plan"),
            ("pending_l3_amount", "Pending level 3"),
        ):
            line(f"{label}    {money(data['totals_minor'][key])}")
        line("Cash outlook from cutoff", True)
        for period in ("7", "30"):
            line(
                f"{period} days   |   Due {money(data['totals_minor']['due_' + period])}   |   Planned {money(data['totals_minor']['plan_' + period])}"
            )
        line("The 30-day horizon includes the first seven days.")
        rate = data["on_time"]
        line("Coverage and risk", True)
        line(
            f"On time: {rate['on_time']} of {rate['matured']} matured obligations. Zero eligible means unavailable."
        )
        for key in ("missing_amount", "missing_due", "unknown_payment", "disputed"):
            line(f"{key.replace('_', ' ').title()}: {data['counts'].get(key, 0)}")
        line("Estimated processing cost", True)
        cost = data["cost"]
        line(
            f"Known USD {cost['known_usd']}   |   Total USD {cost['estimated_total_usd'] or 'Unavailable'}"
        )
        line(f"Verified closure unit cost USD {cost['unit_cost_usd'] or 'Unavailable'}")
        line(
            cost["unit_reason"] or "Includes recorded fees, approved labor and infrastructure."
        )
        line("Holds are potential exposure. No savings assumed. No real funds transferred.")
    else:
        line(
            f"{data['total']} authorized events   |   {data['zone']}   |   Chronological", True
        )
        line("Internal identifiers masked. Use the historical receipt for authorized evidence.")
        for event in sorted(data["events"], key=lambda e: (e["recorded_at"], e["event_id"])):
            inv = event["invoice_id"]
            label = f"Invoice ...{inv[-5:]} v{event['version']}" if inv else "Workspace"
            line(
                f"{local_time(event['recorded_at'])}   |   {label}   |   Event {event['event_id']}",
                True,
            )
            line(
                f"{event['actor_id']}   |   {event['action'].replace('_', ' ')}   |   {event['mode']}"
            )
            if (
                event.get("previous_minor") is not None
                and event["previous_minor"] != event["amount_minor"]
            ):
                line(
                    f"Amount changed from {money(event['previous_minor'])} to {money(event['amount_minor'])}"
                )
            if event.get("approval") and event["approval"] != event["previous_approval"]:
                line(
                    f"Authorization · {event['previous_approval'] or 'None'} to {event['approval']}"
                )
    pdf.save()
    return output.getvalue()
