"""Isolated, explicitly injected preliminary observation for F24."""

import io

from acme.application.bootstrap import Application, Profile, Settings
from acme.application.intake import Upload
from acme.application.service import _compose, compose

BILL = b"""{"invoice_number":"SYN-42","vendor":"Synthetic Supply","currency":"USD",
"due_date":"2028-02-29","total":"15000.00","tax":"0","discount":"0","freight":"0",
"line_items":[{"item":"WidgetA","quantity":1,"unit_price":"15000.00"}]}"""


def scenario(parent, clock):
    app = compose(Settings(profile=Profile.SCENARIO, workspace=parent), clock)
    item = app.execute(
        app.fixture("editor"), Upload("synthetic.json", io.BytesIO(BILL)), 0, "synthetic"
    )
    app.preliminary = {(item.invoice_id, 1): 150000}
    return app, item


def reopen(root, clock):
    root = root.absolute()
    if (
        ".." in root.parts
        or any(p.is_symlink() for p in (root, *root.parents))
        or any(
            (root / name).is_symlink()
            for name in (".acme-profile", "originals", "app.db", "bank.db", "inventory.db")
        )
        or not (root / ".stores-ready").is_file()
        or (root / ".acme-profile").read_text() != Profile.SCENARIO.value
    ):
        raise ValueError
    settings = Settings(profile=Profile.SCENARIO, workspace=root.parent)
    return _compose(Application(settings, clock, root))


def demonstration(parent):
    """Stream synthetic checkpoints without exporting source text or payee details."""
    from datetime import UTC, date, datetime

    from acme.application.bootstrap import FrozenClock
    from acme.application.coordinator import AgentTurn
    from acme.application.intake import ItemResult
    from acme.application.service import Result

    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC), date(2026, 1, 1))
    app, item = scenario(parent, clock)
    if not isinstance(item, ItemResult) or not item.invoice_id:
        raise ValueError
    principal = app.fixture("editor")
    command = AgentTurn(invoice_id=item.invoice_id, version=1)
    revision = 1
    while True:
        outcome = app.execute(principal, command, revision, f"correction-{revision}")
        if not isinstance(outcome, Result):
            raise ValueError
        facts = outcome.snapshot
        revision = facts["row_version"]
        event = facts["agent"]
        envelope = dict(
            timestamp=event["at"],
            mode="offline",
            correlation_id=item.attempt_id,
            run_id=event["run_id"],
            invoice_id=item.invoice_id,
            version=1,
            pass_number=event["pass_number"],
            simulated=True,
            scenario="correction",
            event_id=outcome.event_id,
        )
        fields = {
            k: event[k]
            for k in (
                "turn_id",
                "role",
                "tool",
                "proposal",
                "dispute",
                "correction",
                "rebound",
                "reason",
            )
            if k in event
        }
        if event["stage"] == "Reviewer" and event.get("advice"):
            fields["review"] = event["advice"]
        yield dict(envelope, event=event["stage"], **fields)
        if event["reason"]:
            break
    summary = {
        k: event[k]
        for k in (
            "initial",
            "final",
            "discrepancy",
            "review_status",
            "review_complete",
            "corrections",
            "schema_repairs",
            "transport_retries",
            "used",
            "unresolved",
            "reason",
            "owner",
            "payment_allowed",
        )
        if k in event
    }
    yield dict(
        envelope,
        event="result",
        **summary,
        disposition=facts["workflow"],
        approval_status="NOT_STARTED",
        payment_status=facts["payment"],
        provider_calls=0,
        required_roles=event.get("handoff", {}).get("required_roles"),
        ledger_count=None,
    )
