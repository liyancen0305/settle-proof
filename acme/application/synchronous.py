"""Drain the current version through the same commands as an interactive client."""

from acme.adapters.storage import opaque
from acme.application.approval import Authorize
from acme.application.bootstrap import Profile
from acme.application.coordinator import AgentTurn
from acme.application.intake import Upload
from acme.application.payment import Transfer
from acme.application.service import Error, allowed
from acme.projections.receipt import admission


class Failure(Exception):
    pass


def require(result):
    if isinstance(result, Error):
        raise Failure(result.code)
    return result


def current(app, invoice):
    with app.stores.connect() as db:
        if not allowed(db, "editor", "read", invoice, app._now()):
            raise Failure("DENIED")
        row = db.execute(
            "select current_version from invoice where invoice_id=?", (invoice,)
        ).fetchone()
        if not row:
            raise Failure("MISSING")
        return dict(invoice_id=invoice, version=row[0])


def receipt(app, invoice, version, cutoff=None):
    return require(
        app.query(
            app.fixture("editor"), invoice, dict(kind="receipt", version=version, cutoff=cutoff)
        )
    )


def drain(app, invoice, *, linked=False, turns=None):
    subject = current(app, invoice)
    actor = app.fixture("editor")
    s = require(app.query(actor, invoice, {"version": subject["version"]})).snapshot
    if not linked and not s.get("matches") and s["workflow"] != "SUPERSEDED":
        if "document_id" not in s:
            raise Failure("DENIED")
        if s["state"] == "DRAFT" and not s.get("approval"):
            while not s.get("agent", {}).get("reason"):
                key = opaque()
                if turns is not None:
                    turns.append(key)
                s = require(
                    app.execute(actor, AgentTurn(**subject), s["row_version"], key)
                ).snapshot
            if s["agent"].get("handoff") and app.app.settings.profile != Profile.EVALUATION:
                command = Authorize(**subject, run_id=s["agent"]["run_id"])
                s = require(app.execute(actor, command, s["row_version"], opaque())).snapshot
        if s.get("approval", {}).get("state") in ("APPROVED", "AUTO_APPROVED") and s[
            "payment"
        ] in ("NOT_CREATED", "PLANNED", "RETRYABLE"):
            require(
                app.execute(
                    app.fixture("manager"),
                    Transfer(kind="resume", **subject),
                    s["row_version"],
                    opaque(),
                )
            )
    return receipt(app, invoice, subject["version"])


def intake(app, name, source, *, turns=None):
    item = require(app.execute(app.fixture("editor"), Upload(name, source), 0, opaque()))
    if not item.invoice_id:
        return item, admission(app, item)
    return item, drain(
        app, item.invoice_id, linked=item.intake_outcome == "LINKED", turns=turns
    )
