"""Synthetic history produced through the same commands as the offline demo."""

import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from time import monotonic
from zoneinfo import ZoneInfo

from acme.application.approval import Decide, EditAmount
from acme.application.controls import Change, Review
from acme.application.finance import FinanceEntry, WorkEntry
from acme.application.intake import Upload
from acme.application.operations import TaskEvent
from acme.application.synchronous import drain, receipt, require
from acme.application.work import Worker

ANCHOR = datetime(2026, 12, 21, 16, tzinfo=UTC)
VENDORS = (
    "Widgets Inc.",
    "Precision Parts Ltd.",
    "Acme Industrial Supplies",
    "Summit Manufacturing Co.",
    "Synthetic Supply",
    "Atlas Industrial Supply",
)


class DemoClock:
    def __init__(self):
        self.set(ANCHOR)

    def set(self, instant):
        self.instant = instant
        self.tick = None

    def now(self):
        return (
            self.instant
            if self.tick is None
            else self.instant + timedelta(seconds=monotonic() - self.tick)
        )

    def today(self):
        return self.now().astimezone(ZoneInfo("America/Chicago")).date()

    def run(self):
        self.tick = monotonic()


def configure(s):
    def send(actor, cmd, key):
        return require(s.execute(s.fixture(actor), cmd, 0, key))

    p = send(
        "it",
        Change(
            area="technical",
            diff=dict(soft=8000, hard=10000, sla_hours=24),
            reason="Synthetic reviewer profile defaults",
        ),
        "profile-limits",
    )
    send(
        "it_peer",
        Review(
            area="technical",
            proposal_id=p["id"],
            verdict="approve",
            reason="Independent demo configuration check",
        ),
        "profile-review",
    )


class LostAcknowledgement:
    def __init__(self, bank):
        self.bank = bank

    def submit(self, *args):
        self.bank.submit(*args)
        raise TimeoutError

    def lookup(self, key):
        return self.bank.lookup(key)


class Outage:
    def turn(self, packet):
        raise TimeoutError


def example(s, number, vendor, amount, due, kind):
    clock = s.app.clock

    def send(actor, cmd, revision, key):
        return require(s.execute(s.fixture(actor), cmd, revision, number + "-" + key))

    bill = dict(
        invoice_number=number,
        vendor=vendor,
        currency="USD",
        due_date=due.isoformat(),
        total=f"{amount}.00",
        tax="0",
        discount="0",
        freight="0",
        line_items=[dict(item="WidgetA", quantity=1, unit_price=f"{amount}.00")],
    )
    item = send(
        "editor", Upload(number + ".json", BytesIO(json.dumps(bill).encode())), 0, "upload"
    )
    i = item.invoice_id
    if kind == "failure":
        model = s.model
        s.model = Outage()
        worker = Worker(s, jitter=lambda: 0)
        try:
            for delay in (1, 4, 0):
                lease = worker.claim()
                if not lease:
                    break
                if lease.job["invoice_id"] != i:
                    raise RuntimeError("Unexpected job during initialization")
                worker.process(lease)
                clock.set(clock.now() + timedelta(seconds=delay))
        finally:
            s.model = model
        return
    with s.stores.connect() as db:
        version = db.execute(
            "select current_version from invoice where invoice_id=?", (i,)
        ).fetchone()[0]
    r = receipt(s, i, version)
    if not r.approval.get("round_id"):
        r = drain(s, i)
    if kind == "blocked":
        with s.stores.connect() as db:
            task = db.execute(
                "select task_id,revision from task where subject=? and closed is null and owner is null order by task_id limit 1",
                (i,),
            ).fetchone()
        if task:
            send(
                "editor",
                TaskEvent(
                    task_id=task[0], action="claim", reason="Synthetic supplier follow-up"
                ),
                task[1],
                "claim",
            )
    if kind == "edit" and version == 1:
        send(
            "editor",
            EditAmount(
                invoice_id=i,
                version=1,
                reason="Re-enter verified source amount",
                amount_minor=amount * 100,
            ),
            r.overview["row_version"],
            "edit",
        )
        r = drain(s, i)
        version = 2
    if kind in ("ap", "blocked") or r.payment["state"] != "NOT_CREATED":
        return
    for step, actor in (("AP", "approver"), ("VP", "vp")):
        if r.approval.get("state") != "WAIT_" + step:
            continue
        if step == "VP" and kind == "vp":
            return
        clock.set(clock.now() + timedelta(minutes=12))
        cmd = Decide(
            invoice_id=i,
            version=version,
            step=step,
            round_id=r.approval["round_id"],
            outcome="reject" if kind == "reject" else "approve",
            reason="Synthetic budget rejection"
            if kind == "reject"
            else "Verified synthetic source and supplier",
        )
        send(actor, cmd, r.overview["row_version"], step)
        r = receipt(s, i, version)
    if kind == "reject":
        return
    bank = s.bank
    try:
        if kind == "unknown":
            s.bank = LostAcknowledgement(bank)
        if kind == "late":
            clock.set(clock.now() + timedelta(hours=25))
        drain(s, i)
    finally:
        s.bank = bank


def costs(s, number, kind):
    """Synthetic activity logs only. No elapsed time is converted to labor."""
    with s.stores.connect() as db:
        invoice, version, revision = db.execute(
            """select i.invoice_id,i.current_version,i.row_version
            from invoice i join invoice_version v on i.invoice_id=v.invoice_id and i.current_version=v.version
            where v.invoice_number=?""",
            (number,),
        ).fetchone()
    for label in ("work", "infra"):
        key = number + "-" + label
        fields = dict(
            source_id=key,
            invoice_id=invoice,
            version=version,
            approved=True,
            verifier="auditor",
            evidence_id=key + "-log",
            service_date=s.app.clock.today(),
        )
        cmd = (
            FinanceEntry(
                **fields, kind="infrastructure", amount_minor=8, transaction=key + "-allocation"
            )
            if label == "infra"
            else WorkEntry(
                **fields,
                minutes={"edit": 9, "blocked": 5, "reject": 4, "vp": 3, "high": 6}.get(kind, 0),
                role="AP",
                hourly_minor=3000,
                rework=kind == "edit",
            )
        )
        require(s.execute(s.fixture("manager"), cmd, revision, key))


def populate(s, profile, root):
    clock = s.app.clock
    if profile == "payments":
        specs = [("failure", 1), ("scheduled", 3), ("hold", -4), ("unknown", 0), ("paid", 0)]
    else:
        specs = []
        for n in range(108):
            days = 89 - n * 89 // 107
            now = ANCHOR - timedelta(days=days)
            workday = now.weekday() < 5
            kind = (
                "blocked",
                "ap",
                "vp",
                "reject",
                "edit",
                "hold",
                "late",
                "high",
                "paid",
                "paid",
                "paid",
            )[n % 11]
            if n >= 99:
                kind = (
                    "scheduled",
                    "scheduled",
                    "ap",
                    "scheduled",
                    "vp",
                    "blocked",
                    "scheduled",
                    "hold",
                    "scheduled",
                )[n - 99]
            if kind == "late" and (days < 2 or (n + 1) * 89 // 107 == n * 89 // 107):
                kind = "paid"
            if kind in ("paid", "late", "edit", "high") and not workday:
                kind = "ap"
            specs.append(
                (
                    kind,
                    {
                        "scheduled": (7, 14, 25)[n % 3],
                        "hold": -2,
                        "vp": 5,
                        "ap": 3,
                        "blocked": 1,
                    }.get(kind, 0),
                )
            )
    with s.stores.connect() as db:
        last = db.execute("select max(recorded_at) from audit_event").fetchone()[0]
    clock.set(datetime.fromisoformat(last) if last else ANCHOR - timedelta(days=90))
    for n, (kind, offset) in enumerate(specs):
        number = f"SP-{profile[:3].upper()}-{(n + 1) * 7919:07d}"
        marker = root / (number + ".ready")
        if marker.exists():
            continue
        days = 89 - n * 89 // 107 if profile == "history" else 0
        clock.set(
            max(
                clock.now() + timedelta(minutes=2),
                ANCHOR
                - timedelta(days=days, hours=3)
                + timedelta(minutes=n * 2 if profile == "payments" else 0),
            )
        )
        vendor = VENDORS[n % len(VENDORS)] if kind != "blocked" else "Unlisted Parts"
        amount = (
            15001
            if kind in ("vp", "high")
            else 1101
            if kind in ("ap", "reject", "edit", "unknown", "late")
            else 301
        ) + n * 3
        example(s, number, vendor, amount, clock.today() + timedelta(days=offset), kind)
        if profile == "history":
            costs(s, number, kind)
        marker.touch()
        if n % 10 == 0:
            print(f"Prepared {n + 1}/{len(specs)} synthetic cases", flush=True)
    clock.set(max(ANCHOR, clock.now()))
