"""Synchronous payment commands. One workspace lock spans two independent commits."""

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256
from typing import Literal

from acme.adapters.bank import Bank, Payload
from acme.adapters.storage import Stale, opaque
from acme.application import approval, schedule, validation
from acme.application.bootstrap import Mode, Profile
from acme.application.service import Command, Request, allowed, error, freeze, project


class Transfer(Command):
    kind: Literal["plan", "dispatch", "resume", "lookup", "recover"]
    reason: Literal["PAYMENT_CHECK"] = "PAYMENT_CHECK"


KINDS = set(Transfer.model_json_schema()["properties"]["kind"]["enum"])
OUTSTANDING = ("DISPATCHING", "UNKNOWN")


def current(db, subject):
    return db.execute(
        "select * from payment where invoice_id=? and version=?", subject
    ).fetchone()


def observation(db, key):
    return db.execute(
        """select o.* from payment_observation o join payment_attempt using(attempt_id)
    where payment_id=? order by o.id desc limit 1""",
        (key,),
    ).fetchone()


def summarize(db, subject, facts):
    p = current(db, subject)
    if not p:
        return
    key = p["payment_id"]
    obs = observation(db, key)
    facts.update(
        payment_id=key,
        bank_reference=p["bank_reference"],
        simulated=True,
        attempts=db.execute(
            "select count(*) from payment_attempt where payment_id=?", (key,)
        ).fetchone()[0],
        target_date=facts["due_date"],
        last_observation=dict(obs) if obs else None,
    )
    c = schedule.load(db, p, facts["due_date"])
    facts.update(schedule=c, target_date=c["target"])
    if db.execute("pragma user_version").fetchone()[0] >= 14:
        facts["investigation"] = [
            dict(x)
            for x in db.execute(
                "select actor,kind,recorded,note from investigation where payment_id=? order by rowid",
                (key,),
            )
        ]
    holds = [
        r[0]
        for r in db.execute(
            "select code from finding where invoice_id=? and version=? and active and blocking",
            subject,
        )
    ]
    if p["state"] in OUTSTANDING:
        holds.append("VERIFY_SETTLEMENT")
        facts["payment_owner"] = "IT and AP"
    elif c["missed"] and p["state"] == "PLANNED":
        holds.append("MISSED_SCHEDULE")
        facts["payment_owner"] = "AP Manager"
    elif holds or p["state"] == "FAILED":
        facts["payment_owner"] = "AP"
    facts["holds"] = list(dict.fromkeys(facts.get("holds", []) + holds))


def supersede(db, cmd):
    p = current(db, (cmd.invoice_id, cmd.version))
    if not p:
        return
    if p["state"] in (*OUTSTANDING, "PAID"):
        code = "PAID_REVISION" if p["state"] == "PAID" else "UNRESOLVED_REVISION"
        db.execute(
            """insert into finding(finding_id,invoice_id,version,code,severity,blocking)
            values(?,?,?,?,'HIGH',1)""",
            (opaque(), cmd.invoice_id, cmd.version, code),
        )
        return code
    if p["state"] in ("RETRYABLE", "PLANNED"):
        db.execute(
            "update payment set state='CANCELLED' where payment_id=?", (p["payment_id"],)
        )


@contextmanager
def transaction(service):
    with service.stores.connect() as db, db:
        db.execute("begin immediate")
        from acme.adapters.storage import business_write

        with business_write(db):
            yield db


def install(service, wrapper, owner):
    s = service.app.settings
    if s.profile not in (Profile.DEMO, Profile.SCENARIO) or s.mode == Mode.REPLAY:
        return
    with service.stores.connect() as db:
        if db.execute("pragma user_version").fetchone()[0] < 8:
            return
        ledger = db.execute("select ledger_id from dispatch_control").fetchone()[0]
        pending = db.execute("""select invoice_id,version,row_version from payment join invoice using(invoice_id)
            where state in ('DISPATCHING','UNKNOWN')""").fetchall()
    service.ledger = Bank(service.stores, service._now, ledger)
    service.bank = wrapper(service.ledger) if wrapper else service.ledger
    service.owner = owner
    for invoice, version, rev in pending:
        service.execute(
            service.fixture("manager"),
            Transfer(kind="recover", invoice_id=invoice, version=version),
            rev,
            opaque(),
        )


@dataclass
class Operation:
    service: object
    actor: str
    cmd: Transfer
    request: Request
    cid: str

    @property
    def subject(self):
        return (self.cmd.invoice_id, self.cmd.version)

    @property
    def fingerprint(self):
        return sha256(
            (self.cmd.model_dump_json() + self.request.model_dump_json()).encode()
        ).hexdigest()

    def authorized(self, db):
        return all(
            allowed(db, self.actor, c, self.cmd.invoice_id, self.service._now())
            for c in ("read", "evidence", "schedule")
        )

    def own(self, db):
        from acme.application.work import active

        if lease := active.get():
            lease.check(db)
        control = db.execute("select * from dispatch_control").fetchone()
        if (
            not control
            or control["location"] != self.service.stores.location()
            or control["ledger_id"] != self.service.ledger.ledger_id
        ):
            raise Stale
        # Synchronous ownership is scoped to this lock and authenticated command.
        if self.service.owner is not None and not self.service.owner(
            db, self.subject, self.service._now()
        ):
            raise Stale
        return control

    def record(self, db, before, rev, action, reason, final=True):
        if (
            db.execute(
                "update invoice set row_version=row_version+1 where invoice_id=? and current_version=? and row_version=?",
                (*self.subject, rev),
            ).rowcount
            != 1
        ):
            raise Stale
        after = freeze(db, self.cmd.invoice_id)
        now = self.service._now()
        event = db.execute(
            """insert into audit_event(recorded_at,entity,subject,invoice_id,version,actor_kind,actor_id,action,reason,
        correlation_id,command_id,policy,before_ref,after_ref,mode,provenance,sensitivity)
        values(?,'payment',?,?,?,'Synthetic',?,?,?,?,?,?,?,?,?,'Synthetic','internal')""",
            (
                now,
                self.key,
                *self.subject,
                self.actor,
                action,
                reason,
                self.cid,
                self.request.command_id,
                self.service.app.settings.policy.revision,
                before,
                after,
                self.service.app.settings.mode,
            ),
        ).lastrowid
        if final:
            return self.save(db, after, event)

    def save(self, db, ref, event):
        db.execute(
            "insert into command_result values(?,?,?,?,?)",
            (self.actor, self.request.command_id, self.fingerprint, ref, event),
        )
        return project(db, self.actor, self.service._now(), ref, event)

    def prepare(self, db):
        a = self.service
        invoice, version = self.subject
        rev = self.request.expected_revision
        if not self.authorized(db):
            return a._deny(db, self.actor, self.cid)
        prior = db.execute(
            "select * from command_result where actor_id=? and command_id=?",
            (self.actor, self.request.command_id),
        ).fetchone()
        if prior:
            if prior["fingerprint"] != self.fingerprint:
                return error("CONFLICT", self.cid)
            return project(db, self.actor, a._now(), prior["result_ref"], prior["event_id"])
        reservation = db.execute(
            "select fingerprint from dispatch_request where actor_id=? and command_id=?",
            (self.actor, self.request.command_id),
        ).fetchone()
        if reservation and reservation[0] != self.fingerprint:
            return error("CONFLICT", self.cid)
        control = self.own(db)
        v = db.execute(
            """select v.*,row_version,canonical_id from invoice join invoice_version v using(invoice_id)
            where invoice_id=? and current_version=version and version=?""",
            self.subject,
        ).fetchone()
        if not v:
            raise Stale
        p = current(db, self.subject)
        self.key = p["payment_id"] if p else opaque()
        state = p["state"] if p else None
        self.lookup = state in OUTSTANDING
        if isinstance(self, Investigation) and (not self.lookup or rev != v["row_version"]):
            raise Stale
        if p and (
            state in ("FAILED", "CANCELLED", "PAID")
            or (self.cmd.kind == "plan" and self.lookup)
            or rev != v["row_version"]
        ):
            if rev > v["row_version"]:
                raise Stale
            event = db.execute(
                "select after_ref,event_id from audit_event where invoice_id=? and version=? order by event_id desc limit 1",
                self.subject,
            ).fetchone()
            return self.save(db, *event)
        if v["row_version"] != rev:
            raise Stale
        self.rev = rev
        last = db.execute(
            "select * from payment_attempt where payment_id=? order by attempt_number desc limit 1",
            (self.key,),
        ).fetchone()
        if self.lookup:
            if not last:
                raise Stale
            self.attempt = last["attempt_id"]
            self.number = last["attempt_number"]
            self.fields = Payload(**{k: p[k] for k in Payload.model_fields})
            return
        with a.stores.connect("bank") as bank:
            if not a.stores.owns(bank):
                raise Stale
        if control["paused"] and self.cmd.kind == "resume":
            from acme.application.work import active

            if active.get():
                return error("PAUSED", self.cid)
        if self.cmd.kind in ("lookup", "recover") or control["paused"]:
            raise Stale
        r = approval.latest(db, self.subject)
        if not r or r["state"] not in ("AUTO_APPROVED", "APPROVED"):
            raise Stale
        if (
            db.execute(
                "select count(*) from invoice where canonical_id=?", (v["canonical_id"],)
            ).fetchone()[0]
            != 1
        ):
            raise Stale
        before = freeze(db, invoice)
        if (
            validation.open_cases(db, invoice, version)
            or db.execute(
                "select 1 from invoice where invoice_id=? and workflow='SUPERSEDED'", (invoice,)
            ).fetchone()
        ):
            raise Stale
        now = a._now()
        from acme.application.operations import audit

        def peer(code, other, v, prior, after):
            audit(
                db,
                a,
                self.actor,
                self.request.command_id,
                self.cid,
                "invoice",
                other,
                code,
                code,
                after,
                other,
                v,
                prior,
            )

        if validation.guard(db, invoice, version, now, peer):
            db.execute(
                "update invoice set workflow='PENDING_VERIFICATION' where invoice_id=?",
                (invoice,),
            )
            return self.record(db, before, rev, "payment.held", "MATCH_REVIEW")
        issue = approval.revalidate(db, a, *self.subject, r["round_id"], now)
        if issue:
            approval.invalidate(db, a, r, issue, now)
            return self.record(db, before, rev, "approval.invalidated", issue)
        binding = validation.report(db, r["validation_ref"]).verified.payee
        self.fields = Payload(
            invoice_id=invoice,
            version=version,
            amount_minor=v["amount_minor"],
            currency=v["currency"],
            payee_id=binding.payee_id,
            account_ref=binding.account_ref,
        )
        if p:
            c = schedule.load(db, p, v["due_date"])
            if any(p[k] != val for k, val in self.fields.model_dump().items()):
                raise Stale
        else:
            db.execute(
                "insert into payment values(?,?,?,?,?,?,?,?,1,'PLANNED',null)",
                (
                    self.key,
                    *self.subject,
                    v["canonical_id"],
                    v["amount_minor"],
                    v["currency"],
                    binding.payee_id,
                    binding.account_ref,
                ),
            )
            c = schedule.create(db, a, self.key, v["due_date"], r)
        if c["missed"]:
            return self.record(db, before, rev, "payment.held", "MISSED_SCHEDULE")
        if self.cmd.kind == "plan" or schedule.local(a, c).isoformat() < c["target"]:
            return self.record(db, before, rev, "payment.planned", "DUE_DATE")
        self.number = 1
        if last:
            obs = observation(db, self.key)
            if (
                state != "RETRYABLE"
                or not obs
                or obs["attempt_id"] != last["attempt_id"]
                or obs["state"] != "RETRYABLE"
                or last["attempt_number"] >= 3
            ):
                raise Stale
            if now < obs["retry_at"]:
                return self.record(db, before, rev, "payment.wait", "BACKOFF")
            self.number = last["attempt_number"] + 1
        self.attempt = opaque()
        db.execute("update payment set state='DISPATCHING' where payment_id=?", (self.key,))
        db.execute(
            "insert into payment_attempt values(?,?,?,'DISPATCHING',?)",
            (self.attempt, self.key, self.number, now),
        )
        db.execute(
            "insert into dispatch_request values(?,?,?,?)",
            (self.actor, self.request.command_id, self.fingerprint, self.attempt),
        )
        self.record(db, before, rev, "payment.dispatch", "DUE", False)
        self.rev += 1

    def observe(self):
        a = self.service
        try:
            result = (
                a.bank.lookup(self.key) if self.lookup else a.bank.submit(self.key, self.fields)
            )
            if not result:
                return None
            # Ignore any response that disagrees with the independent durable record.
            if (
                result == a.ledger.lookup(self.key)
                and result["attempt"] == self.number
                and result["payload"] == self.fields.model_dump_json()
                and result["provider_ref"]
            ):
                return result
        except (ValueError, OSError, sqlite3.Error, TypeError, KeyError):
            return None

    def finish(self, db, result):
        self.own(db)
        if not self.authorized(db):
            raise Stale
        before = freeze(db, self.cmd.invoice_id)
        now = self.service._now()
        outcome = result["outcome"] if result else "INDETERMINATE"
        ref = result["provider_ref"] if result else None
        retry = None
        state = "UNKNOWN"
        if outcome == "PAID" and result["settled_at"]:
            state = "PAID"
            db.execute(
                "update invoice set workflow='CLOSED' where invoice_id=?",
                (self.cmd.invoice_id,),
            )
        elif outcome in ("RETRYABLE", "DECLINED"):
            state = "FAILED"
            if outcome == "RETRYABLE" and self.number < 3:
                state = "RETRYABLE"
                retry = (
                    datetime.fromisoformat(now) + timedelta(minutes=self.number)
                ).isoformat()
        if (
            db.execute(
                "update payment set state=?,bank_reference=? where payment_id=? and state in ('DISPATCHING','UNKNOWN')",
                (state, ref if state == "PAID" else None, self.key),
            ).rowcount
            != 1
        ):
            raise Stale
        source = "lookup" if self.lookup else "submit"
        db.execute(
            "insert into payment_observation values(null,?,?,?,?,?,?,?,?)",
            (
                self.attempt,
                source,
                now,
                outcome,
                state,
                ref,
                result["settled_at"] if result else None,
                retry,
            ),
        )
        return self.record(db, before, self.rev, "payment." + source, state)

    def run(self):
        with self.service.stores.lock():
            with transaction(self.service) as db:
                saved = self.prepare(db)
                if saved:
                    return saved
            with self.service.stores.connect() as db:
                self.own(db)
            result = self.observe()
            with transaction(self.service) as db:
                return self.finish(db, result)


class Investigation(Operation):
    """IT can only look up the immutable key. Never return the business snapshot."""

    def authorized(self, db):
        return self.cmd.kind == "lookup" and all(
            allowed(db, self.actor, cap, self.cmd.invoice_id, self.service._now())
            for cap in ("inspect_jobs", "query_bank")
        )

    def observe(self):
        if not self.lookup:
            raise Stale
        return super().observe()


def investigate(service, actor, cmd, request, cid):
    from acme.application.service import Error

    with service.stores.connect() as db:
        row = db.execute(
            "select invoice_id,version from payment where payment_id=?", (cmd.payment_id,)
        ).fetchone()
        if not row or not allowed(db, actor, "query_bank", row[0], service._now()):
            return error("DENIED", cid)
    lookup = Transfer(kind="lookup", invoice_id=row[0], version=row[1])
    result = Investigation(service, actor, lookup, request, cid).run()
    if isinstance(result, Error):
        return result
    return dict(
        command_id=request.command_id,
        payment_id=cmd.payment_id,
        revision=result.snapshot["row_version"],
        state=result.snapshot["payment"],
        allowed_actions=["lookup"] if result.snapshot["payment"] == "UNKNOWN" else [],
    )
