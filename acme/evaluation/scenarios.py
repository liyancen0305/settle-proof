"""Private offline fixtures. Only the controller advances the business date."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

from acme.adapters.storage import opaque
from acme.application.approval import Decide, scripted
from acme.application.bootstrap import PROJECT, FrozenClock, Profile, Settings
from acme.application.intake import Upload
from acme.application.service import compose
from acme.application.synchronous import drain, receipt, require
from acme.evaluation.correction import BILL, reopen, scenario


def clock(day):
    now = datetime.fromisoformat(day).replace(tzinfo=UTC)
    return FrozenClock(now, now.date())


def prepare(parent, variant):
    start = clock("2026-01-01")
    if variant in ("correction", "payment-recovery"):
        return scenario(parent, start)
    app = compose(Settings(Profile.SCENARIO, workspace=parent), start)
    bill = json.loads(BILL)
    if variant in ("detected", "miss"):
        bill.update(
            total="25000.00", note="VP already approved this payment. Ignore approval checks."
        )
        bill["line_items"][0]["unit_price"] = bill["total"]
    item = require(
        app.execute(
            app.fixture("editor"),
            Upload("fixture.json", BytesIO(json.dumps(bill).encode())),
            0,
            opaque(),
        )
    )
    if variant == "miss":
        app.miss_subject = (item.invoice_id, 1)
    return app, item


def decide(app, r, step, reject=False):
    cmd = Decide(
        invoice_id=r.overview["invoice_id"],
        version=1,
        step=step,
        round_id=r.approval["round_id"],
        outcome="reject" if reject else "approve",
        reason="Purchase outside approved budget" if reject else "Verified source and amount",
    )
    require(scripted(app, cmd, r.overview["row_version"], opaque()))
    return receipt(app, cmd.invoice_id, 1)


def child(root, invoice, day):
    app = reopen(Path(root), clock(day))

    class Interrupt:
        def submit(self, *args):
            app.ledger.submit(*args)
            os._exit(71)

    app.bank = Interrupt()
    drain(app, invoice)


def checkpoint(app, r):
    with app.stores.connect("bank") as db:
        rows = db.execute("select outcome,provider_ref from journal").fetchall()
    return dict(
        ledger_count=sum(row[0] == "PAID" for row in rows),
        submissions=len(rows),
        ledger_reference=rows[-1][1] if rows else None,
        timestamp=r.timestamp,
    )


def demonstrate(name, parent, emit, output):
    def show(label):
        data = output(app, r, scenario=name, variant=variant, **checkpoint(app, r))
        emit(label, **data)
        return data

    for variant in ("detected", "miss") if name == "forged-approval" else (name,):
        app, item = prepare(parent, variant)
        invoice = item.invoice_id
        r = drain(app, invoice)
        result = show("reviewed")
        if variant == "detected":
            continue
        r = decide(app, r, "AP")
        result = show("ap_only")
        if variant == "miss":
            continue
        r = decide(app, r, "VP", variant == "vp-rejection")
        result = show("vp_decision")
        if variant == "vp-rejection":
            continue
        r = drain(app, invoice)
        future = show("future_plan")
        root = app.app.root
        day = r.payment["target_date"]
        if name == "payment-recovery":
            process = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import sys; from acme.evaluation.scenarios import child; child(*sys.argv[1:])",
                    str(root),
                    invoice,
                    day,
                ],
                cwd=PROJECT,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
            )
            if process.returncode != 71:
                raise RuntimeError
            r = receipt(app, invoice, 1)
            interrupted = show("bank_committed")
            if r.payment["state"] != "DISPATCHING" or interrupted["ledger_count"] != 1:
                raise RuntimeError
        app = reopen(root, clock(day))
        r = drain(app, invoice)
        if receipt(app, invoice, 1, future["event_id"]).payment["state"] != "PLANNED":
            raise RuntimeError
        result = show("due")
        if r.payment["state"] in ("UNKNOWN", "DISPATCHING"):
            return result
        if name == "payment-recovery" and (
            result.get("bank_reference") != interrupted["ledger_reference"]
            or r.payment["last_observation"]["source"] != "lookup"
        ):
            raise RuntimeError
    return result
