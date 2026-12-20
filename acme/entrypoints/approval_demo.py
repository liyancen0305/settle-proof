"""Offline, isolated approval walkthrough. Never reset an existing invoice."""

import argparse
import fcntl
import json
import socket
import sqlite3
from datetime import date, datetime, timedelta
from io import BytesIO
from pathlib import Path

import uvicorn

from acme.application.approval import Decide
from acme.application.bootstrap import LOCAL, Settings
from acme.application.intake import Upload
from acme.application.service import compose
from acme.application.synchronous import drain, receipt, require
from acme.entrypoints.profiles import ANCHOR, DemoClock, configure, populate
from acme.entrypoints.web import create_app

CASES = (
    ("DEMO-AP-2500", 2500, "WidgetA", 5),
    ("DEMO-VP-15000", 15000, "WidgetB", 6),
    ("DEMO-HANDOFF-18000", 18000, "WidgetA", 9),
)


def seed(root: Path, profile="approval"):
    root = root.absolute()
    if ".." in root.parts or any(p.is_symlink() for p in (root, *root.parents)):
        raise ValueError("Use a direct, private demo directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = root / (".approval-demo-v1" if profile == "approval" else f".{profile}-demo-v1")
    if marker.is_symlink() or (not marker.exists() and any(root.iterdir())):
        raise ValueError("Choose a new directory for this demo")
    with marker.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.seek(0)
        start = lock.read().strip()
        if not start:
            start = ANCHOR.date().isoformat()
            lock.write(start)
            lock.flush()
        modern = start == ANCHOR.date().isoformat()
        clock = DemoClock() if modern else None
        database = root / "workspace" / "app.db"
        if modern and (root / ".initialized").exists() and database.is_file():
            # Startup can reconcile a lost acknowledgement before populate() runs.
            prior = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
            try:
                last = prior.execute("select max(recorded_at) from audit_event").fetchone()[0]
                if last:
                    clock.set(max(ANCHOR, datetime.fromisoformat(last)))
            finally:
                prior.close()
        service = compose(
            Settings(workspace=root / "workspace", business_calendar=modern), clock
        )
        service.synthetic_profile = profile
        if modern:
            if not (root / ".initialized").exists():
                if profile == "history":
                    clock.set(ANCHOR - timedelta(days=90))
                configure(service)
                clock.set(ANCHOR)
                (root / ".initialized").touch()
            if profile != "approval":
                populate(service, profile, root)
                clock.run()
                return service
        for offset, (number, total, sku, qty) in enumerate(CASES):
            done = root / (number + ".ready")
            if done.exists():
                with service.stores.connect() as db:
                    if not db.execute(
                        "select 1 from invoice_version where invoice_id=? and version=1 and invoice_number=?",
                        (done.read_text(), number),
                    ).fetchone():
                        raise ValueError("Inconsistent demo identity: " + number)
                continue
            due = date.fromisoformat(start) + timedelta(days=(3 if modern else 365) + offset)
            bill = dict(
                invoice_number=number,
                vendor="Widgets Inc.",
                currency="USD",
                due_date=due.isoformat(),
                total=f"{total}.00",
                tax="0",
                discount="0",
                freight="0",
                line_items=[dict(item=sku, quantity=qty, unit_price=f"{total // qty}.00")],
            )
            item = require(
                service.execute(
                    service.fixture("editor"),
                    Upload(number + ".json", BytesIO(json.dumps(bill).encode())),
                    0,
                    "seed-" + number,
                )
            )
            i = item.invoice_id
            r = receipt(service, i, 1)
            if not r.approval.get("round_id"):
                r = drain(service, i)
            if offset == 1 and r.approval.get("state") == "WAIT_AP":
                cmd = Decide(
                    invoice_id=i,
                    version=1,
                    step="AP",
                    round_id=r.approval["round_id"],
                    outcome="approve",
                    reason="Synthetic demo · verified invoice and inventory",
                )
                require(
                    service.execute(
                        service.fixture("approver"),
                        cmd,
                        r.overview["row_version"],
                        "initial-ap-" + number,
                    )
                )
                r = receipt(service, i, 1)
            if (
                r.approval.get("state") != ("WAIT_VP" if offset == 1 else "WAIT_AP")
                or r.overview["amount_minor"] != total * 100
            ):
                raise RuntimeError(f"Cannot prepare {number}: {r.overview}")
            temp = done.with_suffix(".tmp")
            temp.write_text(i)
            temp.replace(done)
        if modern:
            with service.stores.connect() as db:
                last = db.execute("select max(recorded_at) from audit_event").fetchone()[0]
            clock.set(max(ANCHOR, datetime.fromisoformat(last)))
            clock.run()
        return service


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path)
    parser.add_argument(
        "--profile", choices=["approval", "payments", "history"], default="approval"
    )
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    port = args.port or {"approval": 8330, "payments": 8331, "history": 8332}[args.profile]
    root = args.directory or LOCAL / ("review-" + args.profile)
    with socket.socket() as sock:
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            sock.bind(("127.0.0.1", 0))
        service = seed(root, args.profile)
        print(
            f"Offline synthetic {args.profile} demo http://127.0.0.1:{sock.getsockname()[1]}/ · AP: approver · VP: vp · simulated payments",
            flush=True,
        )
        uvicorn.Server(
            uvicorn.Config(
                create_app(service, approval_demo=True),
                proxy_headers=False,
                access_log=False,
                ws="none",
            )
        ).run(sockets=[sock])


if __name__ == "__main__":
    main()
