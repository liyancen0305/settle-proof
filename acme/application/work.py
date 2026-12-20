"""Transactional continuation of committed invoice snapshots."""

import json
import random
import sqlite3
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from threading import Event, Thread
from zoneinfo import ZoneInfo

from acme.adapters.storage import Stale, opaque
from acme.application.service import Error

active = ContextVar("active_lease", default=None)


def route(f):
    if f["workflow"] == "SUPERSEDED":
        return "closed", "DONE"
    if f.get("matches") and f["payment"] != "DISPATCHING":
        return "comparison", "NEEDS_HUMAN"
    agent = f.get("agent", {})
    approval = f.get("approval", {}).get("state")
    payment = f["payment"]
    if payment == "DISPATCHING":
        return "recover", "READY"
    if payment in ("PAID", "CANCELLED") or approval == "REJECTED":
        return "closed", "DONE"
    if payment in ("UNKNOWN", "FAILED"):
        return "investigation", "NEEDS_HUMAN"
    if approval in ("APPROVED", "AUTO_APPROVED") and not f.get("holds"):
        return "resume", "READY"
    if not approval and f["state"] == "DRAFT":
        if handoff := agent.get("handoff"):
            if handoff["expected_revision"] != f["row_version"]:
                return "review", "NEEDS_HUMAN"
            return "authorize", "READY"
        if not agent.get("reason"):
            return "agent_turn", "READY"
    return "review", "NEEDS_HUMAN"


def flush(db):
    pending = db.execute("""select e.event_id,s.facts from pending_work join audit_event e using(event_id)
      join snapshot s on s.ref=e.after_ref join invoice i on i.invoice_id=e.invoice_id
      where i.current_version=e.version and i.row_version=json_extract(s.facts,'$.row_version')
      order by event_id""").fetchall()
    for event, raw in pending:
        f = json.loads(raw)
        invoice = f["invoice_id"]
        revision = f["row_version"]
        stage, state = route(f)
        from acme.application.operations import sync

        sync(db, f, event, state)
        agent = f.get("agent", {})
        # Keep the same lease through the locked two-phase dispatch.
        if stage == "recover" and active.get():
            db.execute(
                "update work set revision=?, stage='recover' where event_id=?",
                (revision, active.get().job["event_id"]),
            )
            continue
        db.execute(
            """update work set state='DONE' where invoice_id=? and revision<?
          and state not in ('DONE','DEAD_LETTER')""",
            (invoice, revision),
        )
        retry = (f.get("last_observation") or {}).get("retry_at")
        due = f.get("target_date") if stage == "resume" else None
        available = datetime.fromisoformat(retry).timestamp() if retry else 0
        if due and (zone := f.get("schedule", {}).get("zone")):
            available = max(
                available,
                datetime.fromisoformat(due).replace(tzinfo=ZoneInfo(zone)).timestamp(),
            )
            due = None
        db.execute(
            """insert into work(event_id,invoice_id,version,revision,stage,checkpoint,run_id,state,due,available,reason)
        values(?,?,?,?,?,?,?,?,?,?,?) on conflict do nothing""",
            (
                event,
                invoice,
                f["version"],
                revision,
                stage,
                agent.get("checkpoint", 0),
                agent.get("run_id"),
                state,
                due,
                available,
                agent.get("reason") if state == "NEEDS_HUMAN" else None,
            ),
        )
    db.execute("delete from pending_work")


@dataclass(frozen=True)
class Lease:
    worker: object
    job: dict

    def check(self, db, committing=False):
        row = db.execute(
            """select w.revision,i.row_version from work w join invoice i using(invoice_id)
          where event_id=? and owner=? and epoch=? and expires>? and w.state='LEASED'
          and i.current_version=w.version""",
            (self.job["event_id"], self.worker.owner, self.job["epoch"], self.worker.now()),
        ).fetchone()
        if not row or row[1] - row[0] not in ((0, 1) if committing else (0,)):
            raise Stale

    def renew(self):
        with self.worker.app.stores.write() as db:
            self.check(db)
            db.execute(
                "update heartbeat set seen=? where worker=?",
                (self.worker.app._now(), self.worker.owner),
            )
            db.execute(
                "update work set expires=? where event_id=?",
                (self.worker.now() + 60, self.job["event_id"]),
            )


class Worker:
    def __init__(self, app, *, jitter=random.random):
        self.app = app
        self.jitter = jitter
        self.owner = opaque()
        self.stop = Event()
        self.actors = {a: app.fixture(a) for a in ("editor", "manager")}

    def now(self):
        return self.app.app.clock.now().timestamp()

    def claim(self):
        with self.app.stores.write() as db:
            now = self.now()
            db.execute(
                """insert into heartbeat values(?,?) on conflict(worker) do update set seen=excluded.seen""",
                (self.owner, self.app._now()),
            )
            db.execute(
                """update work set state=case when attempts>=3 and stage!='recover' then 'DEAD_LETTER' else 'READY' end,
            reason='LEASE_EXPIRED' where state='LEASED' and expires<=?""",
                (now,),
            )
            row = db.execute(
                """update work set owner=?,epoch=epoch+1,expires=?,state='LEASED'
             where event_id=(select w.event_id from work w join invoice i using(invoice_id)
             where w.state in ('READY','RETRY_WAIT') and available<=? and (due is null or due<=?)
             and (stage!='resume' or not (select paused from dispatch_control))
             and i.current_version=w.version and i.row_version=w.revision
             order by stage='recover' desc,event_id limit 1)
             and state in ('READY','RETRY_WAIT') returning *""",
                (self.owner, now + 60, now, self.app.app.clock.today().isoformat()),
            ).fetchone()
            return Lease(self, dict(row)) if row else None

    def process(self, lease):
        from acme.application.approval import Authorize
        from acme.application.coordinator import AgentTurn
        from acme.application.payment import Transfer

        if lease.worker is not self:
            raise Stale
        job = lease.job
        stage = job["stage"]
        subject = dict(invoice_id=job["invoice_id"], version=job["version"])
        actor = "editor"
        if stage == "agent_turn":
            cmd = AgentTurn(**subject)
        elif stage == "authorize":
            cmd = Authorize(**subject, run_id=job["run_id"])
        else:
            actor = "manager"
            cmd = Transfer(kind=stage, **subject)
        with self.app.stores.write() as db:
            lease.check(db)
            count = db.execute(
                """update work set attempts=min(3,attempts+1) where event_id=? and attempts=? returning attempts""",
                (job["event_id"], job["attempts"]),
            ).fetchone()
            if not count:
                raise Stale
            count = count[0]
        token = active.set(lease)
        try:
            result = self.app.execute(self.actors[actor], cmd, job["revision"], opaque())
        finally:
            active.reset(token)
        with self.app.stores.write() as db:
            if (
                db.execute(
                    "select state from work where event_id=?", (job["event_id"],)
                ).fetchone()[0]
                == "DONE"
            ):
                return result
            lease.check(db)
            delay = 0
            state = "DONE"
            reason = None
            if isinstance(result, Error):
                if stage == "resume" and result.code == "PAUSED":
                    db.execute(
                        "update work set state='READY',attempts=attempts-1 where event_id=?",
                        (job["event_id"],),
                    )
                    return result
                reason = result.code
                state = "NEEDS_HUMAN"
                if result.retry_class == "retry":
                    state = "DEAD_LETTER"
                    if count < 3:
                        delay = (1, 4)[count - 1] + max(0, min(1, self.jitter()))
                        state = "RETRY_WAIT"
            db.execute(
                "update work set state=?,reason=?,available=? where event_id=?",
                (state, reason, self.now() + delay, job["event_id"]),
            )
        return result

    def maintain(self, lease, finished):
        while not finished.wait(15):
            try:
                lease.renew()
            except (Stale, OSError, sqlite3.Error):
                return

    def run(self):
        while not self.stop.is_set():
            try:
                lease = self.claim()
                if lease:
                    finished = Event()
                    renewal = Thread(target=self.maintain, args=(lease, finished))
                    renewal.start()
                    try:
                        self.process(lease)
                    finally:
                        finished.set()
                        renewal.join()
                    continue
            except (OSError, sqlite3.Error, Stale):
                pass
            self.stop.wait(0.5)
