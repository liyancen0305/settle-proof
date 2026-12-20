"""Offline, isolated approval walkthrough. Never reset an existing invoice."""

import argparse
import fcntl
import json
from datetime import date, timedelta
from io import BytesIO
from pathlib import Path

import uvicorn

from acme.application.approval import Decide
from acme.application.bootstrap import LOCAL, Settings
from acme.application.intake import Upload
from acme.application.service import compose
from acme.application.synchronous import drain, receipt, require
from acme.entrypoints.web import create_app

CASES = (
    ("DEMO-AP-2500", 2500, "WidgetA", 5),
    ("DEMO-VP-15000", 15000, "WidgetB", 6),
    ("DEMO-HANDOFF-18000", 18000, "WidgetA", 9),
)


def seed(root: Path):
    root = root.absolute()
    if ".." in root.parts or any(p.is_symlink() for p in (root, *root.parents)):
        raise ValueError("Use a direct, private demo directory")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    marker = root / ".approval-demo-v1"
    if marker.is_symlink() or (not marker.exists() and any(root.iterdir())):
        raise ValueError("Choose a new directory for this demo")
    with marker.open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        lock.seek(0)
        start = lock.read().strip()
        if not start:
            start = date.today().isoformat()
            lock.write(start)
            lock.flush()
        service = compose(Settings(workspace=root / "workspace"))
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
            due = date.fromisoformat(start) + timedelta(days=365 + offset)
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
        return service


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--directory", type=Path, default=LOCAL / "approval-demo")
    parser.add_argument("--port", type=int, default=8325)
    args = parser.parse_args()
    service = seed(args.directory)
    print(
        f"Offline synthetic approval demo http://127.0.0.1:{args.port}/ · AP: approver · VP: vp · simulated payments",
        flush=True,
    )
    uvicorn.run(
        create_app(service, approval_demo=True),
        host="127.0.0.1",
        port=args.port,
        proxy_headers=False,
        access_log=False,
    )


if __name__ == "__main__":
    main()
