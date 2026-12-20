"""One synchronous command advances at most one durable turn."""

import fcntl
import json
import sqlite3
from hashlib import sha256
from typing import Literal

from pydantic import ValidationError

from acme.adapters.storage import Stale, advance, opaque
from acme.agents import contracts as c
from acme.application import review
from acme.application.agent_evidence import Registry
from acme.application.bootstrap import Profile
from acme.application.intake import MissingSource, verify_original
from acme.application.service import Command, Request, allowed, error, freeze, project
from acme.domain.records import Checkpoint


class AgentTurn(Command):
    kind: Literal["agent_turn"] = "agent_turn"
    reason: Literal["PROCESS"] = "PROCESS"


def interruptions(db, ctx, until=2**63 - 1):
    if db.execute("pragma user_version").fetchone()[0] < 11:
        return 0
    return db.execute(
        "select count(*) from case_entry where invoice_id=? and version=? and revision>=? and revision<? and json_extract(data,'$.kind') not in ('decide','edit_amount')",
        (ctx.invoice_id, ctx.version, ctx.row_version, until),
    ).fetchone()[0]


def load(db, run):
    return db.execute(
        "select * from run join agent_state using(run_id,invoice_id,version) where run_id=?",
        (run,),
    ).fetchone()


def permitted(db, service, actor, cmd):
    return all(
        allowed(db, actor, cap, cmd.invoice_id, service._now())
        for cap in ("read", "evidence", "verify")
    )


def current(db, service, cmd, revision, *, verify=True):
    row = db.execute(
        """select p.ref,d.digest,d.document_id from invoice i join invoice_version v using(invoice_id)
      join document d using(document_id) join validation_pass p using(invoice_id,version)
      where invoice_id=? and version=? and current_version=version and row_version=? and v.state='DRAFT'
      and i.workflow in ('INGESTED','EXTRACTING','VALIDATING','REVIEWING','PENDING_VERIFICATION')
      order by p.rowid desc limit 1""",
        (cmd.invoice_id, cmd.version, revision),
    ).fetchone()
    if not row:
        raise Stale
    if verify:
        verify_original(db, service.app.root, row["document_id"])
    return row


def execute(service, actor, command, revision, key, cid):
    cmd = AgentTurn.model_validate(command)
    Request(command_id=key, expected_revision=revision)
    fingerprint = sha256(f"{cmd.model_dump_json()}:{revision}".encode()).hexdigest()
    path = service.app.root / f".run-{cmd.invoice_id}.lock"
    if path.is_symlink():
        raise ValueError
    with service.stores.write() as db:
        if not permitted(db, service, actor, cmd):
            return service._deny(db, actor, cid)
    from acme.application.work import active

    # Epoch fencing permits a replacement while an expired model call is still in flight.
    # Synchronous owners remain exclusive.
    with path.open("ab") as lock:
        try:
            fcntl.flock(
                lock, (fcntl.LOCK_SH if active.get() else fcntl.LOCK_EX) | fcntl.LOCK_NB
            )
        except BlockingIOError:
            if active.get():
                return error("UNAVAILABLE", cid)
            raise Stale from None
        return Coordinator(service, actor, cmd, revision, key, cid, fingerprint).step()


class Coordinator:
    def __init__(self, service, actor, cmd, revision, key, cid, fingerprint):
        self.service = service
        self.actor = actor
        self.cmd = cmd
        self.revision = revision
        self.key = key
        self.cid = cid
        self.fingerprint = fingerprint
        self.policy = service.app.settings.policy
        self.subject = (cmd.invoice_id, cmd.version)

    def start(self, db):
        now = self.service._now()
        if not permitted(db, self.service, self.actor, self.cmd):
            return self.service._deny(db, self.actor, self.cid)
        prior = db.execute(
            "select * from command_result where actor_id=? and command_id=?",
            (self.actor, self.key),
        ).fetchone()
        if prior:
            if prior["fingerprint"] != self.fingerprint:
                return error("CONFLICT", self.cid)
            return project(db, self.actor, now, prior["result_ref"], prior["event_id"])
        from acme.application.work import active

        if (
            not active.get()
            and db.execute("pragma user_version").fetchone()[0] >= 9
            and db.execute(
                """select 1 from work where invoice_id=? and version=? and revision=?
               and (state in ('LEASED','RETRY_WAIT','DEAD_LETTER') or reason='STORAGE_FAILURE')""",
                (*self.subject, self.revision),
            ).fetchone()
        ):
            raise Stale
        row = current(db, self.service, self.cmd, self.revision, verify=False)
        existing = db.execute(
            "select run_id from agent_state where validation_ref=?", (row["ref"],)
        ).fetchone()
        owner = opaque()
        if existing:
            run = existing[0]
            db.execute(
                "update run set owner=?,generation=generation+1 where run_id=?", (owner, run)
            )
        else:
            run = opaque()
            ctx = c.RunContext(
                invoice_id=self.cmd.invoice_id,
                version=self.cmd.version,
                run_id=run,
                row_version=self.revision,
                validation_ref=row["ref"],
                digest=row["digest"],
                inventory=json.loads(
                    db.execute(
                        "select report from validation_pass where ref=?", (row["ref"],)
                    ).fetchone()[0]
                )["inventory"]["ref"],
                policy=self.policy.revision,
                preliminary=getattr(self.service, "preliminary", {}).get(self.subject)
                if self.service.app.settings.profile in (Profile.SCENARIO, Profile.EVALUATION)
                else None,
                mode=self.service.app.settings.mode.value,
                prompts={r: r + "-v1" for r in c.RESULTS},
            )
            db.execute("insert into run values(?,?,?,?,1,0)", (run, *self.subject, owner))
            db.execute(
                "insert into agent_state(run_id,invoice_id,version,validation_ref,context,role) values(?,?,?,?,?,'Extraction')",
                (run, *self.subject, row["ref"], ctx.model_dump_json()),
            )
        state = self.state = load(db, run)
        self.ctx = c.RunContext.model_validate_json(state["context"])
        if (
            self.ctx.mode != self.service.app.settings.mode
            or state["reason"]
            or self.ctx.row_version + interruptions(db, self.ctx) + state["checkpoint"]
            != self.revision
            or self.ctx.policy != self.policy.revision
        ):
            raise Stale
        reg = self.reg = Registry(db, self.ctx, state["pass_number"], admit=not existing)
        if (
            reg.report.document_id != row["document_id"]
            or reg.report.inventory.ref != self.ctx.inventory
        ):
            raise Stale
        # A linked operation needs its own immutable turn and attempt sequence.
        # Negative slots are reserved for repair event IDs. Only the committed
        # run checkpoint is exposed to the model and stage writer.
        operation = active.get().job.get("operation") if active.get() else None
        slot = -operation if operation else state["checkpoint"]
        db.execute(
            "insert into agent_turn values(?,?,?,?,?,?,?) on conflict(run_id,checkpoint) do nothing",
            (opaque(), run, slot, state["role"], state["pass_number"], state["repair"], now),
        )
        self.turn = dict(
            db.execute(
                "select * from agent_turn where run_id=? and checkpoint=?",
                (run, slot),
            ).fetchone()
        )
        self.turn["checkpoint"] = state["checkpoint"]
        self.tid = self.turn["turn_id"]
        rebinding = reg.events and "correction" in reg.events[-1]
        try:
            verify_original(db, self.service.app.root, row["document_id"])
        except (MissingSource, OSError):
            if rebinding:
                return self.finish(db, "Rebind", "REBIND_FAILED")
            return self.finish(db, "Admission", "SOURCE_MISSING")
        if not existing:
            miss = (
                self.service.app.settings.profile == Profile.SCENARIO
                and getattr(self.service, "miss_subject", None) == self.subject
            )
            if "PROMPT_INJECTION" in reg.findings.values() or (not miss and reg.screen(db)):
                return self.finish(db, "Admission", "PROMPT_INJECTION")
            if reg.matches:
                return self.finish(db, "Admission", reg.matches[0])
            if reg.report.inventory.outage:
                return self.finish(db, "Admission", "INVENTORY_UNAVAILABLE")
        if rebinding:
            try:
                previous = Registry(db, self.ctx, reg.number - 1)
                rebound = review.rebind(db, reg, previous, reg.events[-1]["correction"])
            except (KeyError, ValueError):
                return self.finish(db, "Rebind", "REBIND_FAILED")
            return self.finish(db, "Rebind", None, rebound=rebound)
        saved = db.execute(
            "select request from tool_reservation where turn_id=?", (self.tid,)
        ).fetchone()
        if saved:
            return self.tool(db, c.ToolRequest.model_validate_json(saved[0]))
        if self.service.model is None:
            return self.finish(db, state["role"], "MODEL_UNAVAILABLE")
        return None

    def stale(self, db):
        updated = load(db, self.ctx.run_id)
        try:
            row = current(db, self.service, self.cmd, self.revision)
            if (
                updated == self.state
                and row["ref"] == self.ctx.validation_ref
                and permitted(db, self.service, self.actor, self.cmd)
            ):
                return False
        except Stale:
            pass
        db.execute(
            "insert or ignore into stale_turn values(?,?,?)",
            (self.tid, self.state["generation"], self.service._now()),
        )
        return True

    def step(self):
        with self.service.stores.write() as db:
            prior = self.start(db)
            if prior:
                return prior
        role = self.state["role"]
        try:
            model = self.service.model
            if self.ctx.mode == "live":
                from acme.adapters.grok import ConfigurationError

                model = model.bind(self)
            raw = model.turn(self.reg.packet(self.turn, self.policy))
        except sqlite3.Error:
            raise
        except Exception as exc:
            from acme.application.work import active

            if active.get() and isinstance(exc, OSError):
                return error("UNAVAILABLE", self.cid)
            with self.service.stores.write() as db:
                if self.stale(db):
                    return error("STALE", self.cid)
                from acme.application.budget import Exhausted

                if isinstance(exc, Exhausted):
                    return self.finish(
                        db,
                        "Budget",
                        "BUDGET_HOLD",
                        last_successful_stage=self.reg.events[-1]["stage"]
                        if self.reg.events
                        else None,
                        missing_action=role,
                        required_tokens=getattr(self, "required_tokens", None),
                        it_link="/runs/" + self.ctx.run_id + "/trace",
                    )
                if isinstance(exc, c.Denied):
                    return self.finish(db, "Denied", "TOOL_DENIED", count=True)
                return self.finish(
                    db,
                    role,
                    "LIVE_CONFIGURATION"
                    if self.ctx.mode == "live" and isinstance(exc, ConfigurationError)
                    else "MODEL_FAILURE",
                )
        with self.service.stores.write() as db:
            if self.stale(db):
                return error("STALE", self.cid)
            db.execute("savepoint response")
            try:
                result = c.parse(role, raw)
                if not isinstance(result, c.ToolRequest):
                    extra = {}
                    if result.security:
                        reason = self.reg.advice(db, result)
                    elif self.reg.dispute:
                        reason, extra = review.correct(db, self.reg, result)
                        role = "Correction"
                        if not reason:
                            Registry(db, self.ctx, self.reg.number + 1, admit=True)
                    elif isinstance(result, c.ReviewResult):
                        reason, extra = review.assess(
                            db, self.reg, result, self.policy, self.tid, self.revision
                        )
                    else:
                        reason = self.reg.advice(db, result)
                        if isinstance(result, c.ApprovalProposal):
                            extra["proposal"] = review.propose(self.reg, result, self.tid)
                        if reason == "SOURCE_CONFLICT" or reason in self.reg.holds:
                            extra["first_detector"] = "LocalValidation"
                    return self.finish(
                        db,
                        role,
                        reason,
                        **extra,
                        advice=None if result.security else result.model_dump(),
                    )
                self.reg.authorize(role, result)
                if self.ctx.mode == "live" and (
                    not model.provider_call
                    or db.execute(
                        "select 1 from provider_tool where provider_call=?",
                        (model.provider_call,),
                    ).fetchone()
                ):
                    raise c.Denied
            except c.Denied:
                db.execute("rollback to response")
                return self.finish(db, "Denied", "TOOL_DENIED", count=True)
            except (ValidationError, ValueError, TypeError, RecursionError, OverflowError):
                db.execute("rollback to response")
                if self.state["repair"]:
                    return self.finish(db, "Invalid", "INVALID_RESPONSE")
                return self.finish(db, "Repair", None)
            remaining = min(
                self.ctx.run_limit - self.state["used"],
                self.ctx.role_limit - self.state["role_used"],
            )
            if remaining <= 0:
                return self.finish(db, "Limit", "TOOL_LIMIT", count=True)
            db.execute(
                "insert into tool_reservation values(?,?,?)",
                (self.tid, result.model_dump_json(), remaining - 1),
            )
            if self.ctx.mode == "live":
                db.execute(
                    "insert into provider_tool values(?,?)", (self.tid, model.provider_call)
                )
        with self.service.stores.write() as db:
            if self.stale(db):
                return error("STALE", self.cid)
            return self.tool(db, result)

    def tool(self, db, request):
        data = self.reg.dispatch(db, self.turn, request, self.policy)
        return self.finish(db, "Tool", None, count=True, tool=data)

    def finish(self, db, stage, reason, *, count=False, **details):
        state = self.state
        run = self.ctx.run_id
        before = db.execute(
            "select after_ref from audit_event where invoice_id=? and version=? order by event_id desc limit 1",
            self.subject,
        ).fetchone()[0]
        role = state["role"]
        roles = list(c.RESULTS)
        next_role = role
        if stage == "Correction" and not reason:
            next_role = "Approval"
        elif not reason and stage == "Reviewer":
            next_role = (
                "Extraction" if details["dispute"]["field"] == "amount_minor" else "Approval"
            )
        elif not reason and stage in roles:
            next_role = roles[roles.index(role) + 1]
        used = state["used"] + int(count)
        local = (
            state["role_used"] + int(count)
            if role == next_role and stage != "Correction"
            else 0
        )
        now = self.service._now()
        reg = self.reg
        proposals = reg.proposals + ([details["proposal"]] if "proposal" in details else [])
        summary = {}
        if proposals:
            summary.update(initial=proposals[0], final=proposals[-1])
            if reg.corrections and proposals[-1]["pass_number"] == reg.number:
                summary["discrepancy"] = reg.corrections[-1] | dict(
                    replacement_id=proposals[-1]["id"]
                )
        complete = "handoff" in details
        payload = dict(
            **summary,
            obsolete_proposal_ids=[
                e["dispute"]["obsolete_id"] for e in reg.events if "dispute" in e
            ]
            + ([details["dispute"]["obsolete_id"]] if "dispute" in details else []),
            simulated=self.ctx.mode == "offline",
            transport_test=self.ctx.mode == "live" and self.service.model.transport is not None,
            injected=isinstance(self.service.model, c.ScriptedModel)
            or self.ctx.preliminary is not None,
            payment_allowed=False,
            review_complete=complete,
            review_status="confirmed"
            if complete
            else "incomplete"
            if reason == "BUDGET_HOLD" or role == "Reviewer" or reg.dispute or reg.corrections
            else "not_reached",
            resume_at=(
                "Policy"
                if complete
                else "Extraction"
                if stage in {"Admission", "Rebind"}
                or reason in {"DUE_DATE_REQUIRED", "SOURCE_CONFLICT"}
                else role
            )
            if reason
            else None,
            unresolved=[]
            if complete
            else list(
                dict.fromkeys(
                    [
                        *reg.holds,
                        *(proposals[-1]["unresolved"] if proposals else []),
                        *([reason] if reason else []),
                    ]
                )
            ),
            corrections=len(reg.corrections) + int("correction" in details),
            schema_repairs=sum(e["stage"] == "Repair" for e in reg.events)
            + int(stage == "Repair"),
            transport_retries=db.execute(
                "select count(*) from call_usage join agent_turn using(turn_id) where run_id=? and attempt>1",
                (run,),
            ).fetchone()[0],
            turn_id=self.tid,
            role=role,
            stage=stage,
            next_role=None if reason else next_role,
            reason=reason,
            owner=(
                "IT"
                if reason
                in {
                    "MODEL_FAILURE",
                    "LIVE_CONFIGURATION",
                    "MODEL_UNAVAILABLE",
                    "INVENTORY_UNAVAILABLE",
                    "INVALID_RESPONSE",
                    "REBIND_FAILED",
                    "SOURCE_MISSING",
                }
                else "AP"
            )
            if reason
            else None,
            not_reached=(
                roles[roles.index(role) + (stage == role and bool(details.get("advice"))) :]
                + ["Policy"]
            )
            if reason
            else [],
            used=used,
            role_used=local,
            at=now,
            **details,
        )
        step = Checkpoint(
            invoice_id=self.cmd.invoice_id,
            version=self.cmd.version,
            run_id=run,
            owner=state["owner"],
            generation=state["generation"],
            expected=state["checkpoint"],
            stage=stage if stage in roles and not reason else stage + "_" + self.tid,
            pass_number=state["pass_number"],
        )
        advance(db, step, payload)
        db.execute(
            "update agent_state set role=?,used=?,role_used=?,repair=?,reason=?,pass_number=? where run_id=?",
            (
                next_role,
                used,
                local,
                stage == "Repair",
                reason,
                reg.number + int("correction" in details),
                run,
            ),
        )
        workflow = {"Extraction": "EXTRACTING", "Validation": "VALIDATING"}.get(
            next_role, "REVIEWING"
        )
        if reason or self.reg.holds:
            workflow = "PENDING_VERIFICATION"
        if (
            db.execute(
                "update invoice set workflow=?,row_version=row_version+1 where invoice_id=? and current_version=? and row_version=?",
                (workflow, *self.subject, self.revision),
            ).rowcount
            != 1
        ):
            raise Stale
        after = freeze(db, self.cmd.invoice_id)
        event = db.execute(
            """insert into audit_event(recorded_at,entity,subject,invoice_id,version,actor_kind,actor_id,action,reason,correlation_id,command_id,run_id,policy,before_ref,after_ref,mode,provenance,sensitivity)
        values(?,'run',?,?,?,'Synthetic',?,?,?,?,?,?,?,?,?,?,'Synthetic','internal')""",
            (
                now,
                run,
                *self.subject,
                self.actor,
                "agent." + stage,
                reason or stage,
                self.cid,
                self.key,
                run,
                self.ctx.policy,
                before,
                after,
                self.ctx.mode,
            ),
        ).lastrowid
        db.execute(
            "insert into command_result values(?,?,?,?,?)",
            (self.actor, self.key, self.fingerprint, after, event),
        )
        return project(db, self.actor, now, after, event)
