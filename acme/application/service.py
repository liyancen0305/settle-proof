import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC
from hashlib import sha256

from pydantic import Field, ValidationError

from acme.adapters.storage import Stale, Stores, advance, opaque
from acme.agents.contracts import ModelPort
from acme.application.bootstrap import Mode, Settings, bootstrap
from acme.domain.records import NOT_CREATED, Checkpoint, Key, Record, Subject


class Command(Subject):
    kind: Key
    reason: Key


class Request(Record):
    command_id: Key
    expected_revision: int = Field(ge=0, lt=2**63 - 1)


class Filters(Record):
    version: int = Field(gt=0, lt=2**63)
    cutoff: int | None = Field(default=None, ge=0, lt=2**63)


@dataclass(frozen=True)
class Handler:
    model: type[Command]
    capability: str
    apply: Callable[[sqlite3.Connection, Command, str], Checkpoint | None]


@dataclass(frozen=True)
class Result:
    ref: str
    event_id: int
    snapshot: dict


@dataclass(frozen=True)
class Error:
    code: str
    retry_class: str
    explanation: str
    correlation_id: str
    next_action: str


ERRORS = {
    "PAUSED": ("refresh", "Automation paused", "Await independent recovery approval"),
    "STORAGE_FAILURE": (
        "never",
        "Durable write unavailable",
        "Verify storage and audit history",
    ),
    "SOURCE_MISSING": ("never", "Original missing or changed", "Investigate source integrity"),
    "DENIED": ("never", "Access denied", "Check current permissions"),
    "INVALID": ("never", "Invalid request", "Check the request fields"),
    "CONFLICT": ("never", "Command key already used", "Check prior submission"),
    "STALE": ("refresh", "Revision or checkpoint changed", "Reload and review"),
    "UNAVAILABLE": ("retry", "Transaction unavailable", "Retry with the same key"),
    "MISSING": ("never", "No snapshot at this cutoff", "Check the selection"),
    "REJECTED": ("never", "Change violates a record constraint", "Review current facts"),
}


def error(code, correlation):
    retry, message, action = ERRORS[code]
    return Error(code, retry, message, correlation, action)


def allowed(db, actor, capability, subject, now):
    return bool(grant(db, actor, capability, subject, now))


def grant(db, actor, capability, subject, now, grant_id=None):
    if not actor:
        return False
    if (
        capability in ("approve_ap", "approve_vp")
        and db.execute(
            """select 1 from editor_exclusion join invoice using(canonical_id)
        where invoice_id=? and actor_id=?""",
            (subject, actor),
        ).fetchone()
    ):
        return False
    if (
        capability == "approve_ap"
        and db.execute("pragma user_version").fetchone()[0] >= 11
        and db.execute(
            """select 1 from invoice i join sample s using(invoice_id)
        where i.invoice_id=? and i.current_version=s.version
        and (s.draw<s.rate or exists(select 1 from scrutiny t where t.invoice_id=s.invoice_id and t.version=s.version)
        or exists(select 1 from authorization_basis b,json_each(b.bundle,'$.route.reasons') reason
        where b.invoice_id=i.invoice_id and b.version=s.version and reason.value in ('OUTSIDE_COHORT','PILOT_REVIEW','SAMPLE_REVIEW')))
        and (exists(select 1 from audit_event e where e.invoice_id=i.invoice_id and e.action='intake.draft_created' and e.actor_id=?)
          or exists(select 1 from case_entry c where c.invoice_id=i.invoice_id and c.version=s.version
          and c.actor=? and json_extract(c.data,'$.kind')='clear_security'))""",
            (subject, actor, actor),
        ).fetchone()
    ):
        return False
    return db.execute(
        """select g.* from grant_record g where actor_id=? and capability=? and scope in ('*',?)
        and valid_from<=? and (valid_until is null or valid_until>?)
        and not exists(select 1 from revocation r where r.grant_id=g.grant_id and r.revision=g.revision)
        and not exists(select 1 from grant_record newer where newer.grant_id=g.grant_id
        and newer.revision>g.revision and newer.valid_from<=?) and (? is null or g.grant_id=?) order by g.grant_id""",
        (actor, capability, subject, now, now, now, grant_id, grant_id),
    ).fetchone()


def freeze(db, invoice_id):
    row = db.execute(
        """select i.invoice_id,v.version,i.row_version,i.workflow,v.state,v.amount_minor,v.currency,
        v.invoice_number,v.due_date,v.issue_date,v.supplier_id,v.supplier,v.document_id,p.state payment
        from invoice i join invoice_version v on i.invoice_id=v.invoice_id and i.current_version=v.version
        left join payment p on p.invoice_id=i.invoice_id and p.version=v.version where i.invoice_id=?""",
        (invoice_id,),
    ).fetchone()
    if not row:
        raise Stale
    from acme.application.validation import open_cases, report
    from acme.application.verification import effective

    facts = dict(row)
    subject = (invoice_id, row["version"])
    validation = db.execute(
        "select ref from validation_pass where invoice_id=? and version=? order by rowid desc limit 1",
        subject,
    ).fetchone()
    if validation:
        facts["validation_ref"] = validation[0]
        facts["matches"] = open_cases(db, *subject)
        facts["holds"] = list(
            dict.fromkeys(
                (
                    *effective(db, subject, report(db, validation[0]).holds),
                    *(m["code"] for m in facts["matches"]),
                )
            )
        )
    stage = db.execute(
        """select r.run_id,r.checkpoint,s.pass_number,s.result from run r
    join stage_result s on s.run_id=r.run_id and s.checkpoint=r.checkpoint
    where r.invoice_id=? and r.version=? and json_type(s.result,'$.turn_id')='text' order by s.rowid desc limit 1""",
        subject,
    ).fetchone()
    if stage:
        facts["agent"] = dict(
            run_id=stage[0], checkpoint=stage[1], pass_number=stage[2], **json.loads(stage[3])
        )
        if db.execute(
            "select 1 from agent_state where run_id=? and reason is null", (stage[0],)
        ).fetchone():
            facts["agent"]["reason"] = None
        if reason := facts["agent"]["reason"]:
            facts["holds"] = list(dict.fromkeys([*facts.get("holds", []), reason]))
    security = [
        dict(r)
        for r in db.execute(
            """select s.occurrence_id,s.finding_id,s.evidence_id,s.digest,s.start,s.end,s.reason,e.locator,f.severity,f.blocking
    from security_occurrence s join evidence e using(evidence_id) join finding f using(finding_id)
    where s.invoice_id=? and s.version=? and f.active=1 order by s.rowid""",
            subject,
        )
    ]
    if security:
        for entry in security:
            entry["locator"] = json.loads(entry["locator"])
        facts["security"] = security
        facts["holds"] = list(dict.fromkeys([*facts.get("holds", []), "PROMPT_INJECTION"]))
    facts["payment"] = facts["payment"] or NOT_CREATED
    facts["lines"] = [
        dict(line)
        for line in db.execute(
            "select ordinal,item,quantity,unit_price_minor from line_item where invoice_id=? and version=? order by ordinal",
            (invoice_id, row["version"]),
        )
    ]
    facts["observations"] = [
        r[0]
        for r in db.execute(
            "select observation_id from field_observation where invoice_id=? and version=? order by rowid",
            (invoice_id, row["version"]),
        )
    ]
    from acme.application.approval import summarize

    summarize(db, subject, facts)
    if (
        row["workflow"] == "CLOSED"
        and "approval" not in facts
        and db.execute("pragma user_version").fetchone()[0] >= 13
        and db.execute(
            "select 1 from takeover where invoice_id=? and version=? and action='reject'",
            subject,
        ).fetchone()
    ):
        facts["approval"] = dict(state="REJECTED", reason="AP_REJECTION", decisions=[])
    if row["payment"] and db.execute("pragma user_version").fetchone()[0] >= 8:
        from acme.application import payment

        payment.summarize(db, subject, facts)
    ref = opaque()
    db.execute(
        "insert into snapshot values(?,?,?,?)",
        (ref, invoice_id, row["version"], json.dumps(facts)),
    )
    return ref


def project(db, actor, now, ref, event):
    facts = json.loads(
        db.execute("select facts from snapshot where ref=?", (ref,)).fetchone()[0]
    )
    if not allowed(db, actor, "evidence", facts["invoice_id"], now):
        del facts["observations"], facts["document_id"], facts["lines"]
        facts.pop("validation_ref", None)
        facts.pop("matches", None)
        facts.pop("agent", None)
        facts.pop("security", None)
        facts.pop("approval", None)
        for field in (
            "last_observation",
            "payment_id",
            "bank_reference",
            "schedule",
            "investigation",
        ):
            facts.pop(field, None)
    elif "validation_ref" in facts:
        from acme.application.validation import report

        facts["validation"] = report(db, facts["validation_ref"]).model_dump(mode="json")
        if db.execute("select mode from workspace").fetchone()[0] == "live":
            from acme.application.usage import summary

            facts["usage"] = summary(db, facts["invoice_id"], facts["version"], event)
    return Result(ref, event, facts)


def compose(
    settings=None,
    clock=None,
    *,
    repository=Stores,
    handlers=None,
    model: ModelPort | None = None,
    live_config=None,
    transport=None,
    bank_wrapper=None,
    owner=None,
):
    settings = settings or Settings()
    app = bootstrap(settings, clock)
    return _compose(
        app, repository, handlers, model, live_config, transport, bank_wrapper, owner
    )


def _compose(
    app,
    repository=Stores,
    handlers=None,
    model=None,
    live_config=None,
    transport=None,
    bank_wrapper=None,
    owner=None,
):
    settings = app.settings
    stores = repository(app.root)
    service = Service(app, stores, stores.migrate(settings), dict(handlers or {}))
    from acme.application import payment

    payment.install(service, bank_wrapper, owner)
    from acme.agents.offline import Offline

    if settings.mode == Mode.LIVE:
        from acme.adapters.grok import Grok

        if model is not None:
            raise ValueError("Live requires the provider adapter")
        service.model = Grok(live_config, transport)
        return service
    service.model = Offline() if model is None and settings.mode == Mode.OFFLINE else model
    return service


class Service:
    def __init__(self, app, stores, workspace_id, handlers):
        from acme.application.budget import DEFAULT

        self.limits = DEFAULT
        self.worker_expected = False
        self.app = app
        self.stores = stores
        self.workspace_id = workspace_id
        self._handlers = handlers
        self._sessions = {}
        self.sample_rate = 0
        self.exception_days = 7 if app.settings.profile == "demo" else None
        self.exception_channels = ("email", "phone")

    def fixture(self, actor):
        """Trusted local composition only. Never pass client-supplied IDs here."""
        with self.stores.connect() as db:
            if not db.execute("select 1 from actor where actor_id=?", (actor,)).fetchone():
                raise ValueError("unknown fixture")
        principal = object()
        self._sessions[principal] = actor
        return principal

    def _now(self):
        return self.app.clock.now().astimezone(UTC).isoformat()

    def _deny(self, db, actor, cid):
        db.execute("insert into denial values(?,?,?,?)", (cid, actor, self._now(), "DENIED"))
        return error("DENIED", cid)

    def execute(self, principal, command, expected_revision, command_id):
        cid = opaque()
        try:
            actor = self._sessions.get(principal)
            from acme.application import (
                batches,
                controls,
                coordinator,
                intake,
                matches,
                operations,
                support,
            )

            if self.app.settings.profile == "pilot":
                from acme.application.shadow import assess

                return assess(self, actor, command, expected_revision, command_id, cid)
            from acme.application import finance

            if isinstance(command, finance.TYPES):
                return finance.execute(self, actor, command, expected_revision, command_id, cid)
            from acme.application import payment_actions

            if isinstance(command, (payment_actions.Note, payment_actions.Reschedule)):
                if self.app.settings.profile != "demo" or not hasattr(self, "bank"):
                    return error("DENIED", cid)
                return payment_actions.execute(
                    self,
                    actor,
                    type(command).model_validate(command),
                    expected_revision,
                    command_id,
                    cid,
                )
            from acme.application import recovery

            if isinstance(command, recovery.Maintenance):
                return recovery.execute(
                    self,
                    actor,
                    recovery.Maintenance.model_validate(command),
                    expected_revision,
                    command_id,
                    cid,
                )
            if isinstance(command, controls.COMMANDS):
                if self.app.settings.mode == Mode.REPLAY or self.app.settings.profile != "demo":
                    return error("DENIED", cid)
                return controls.execute(
                    self,
                    actor,
                    type(command).model_validate(command),
                    expected_revision,
                    command_id,
                    cid,
                )
            if (
                isinstance(command, operations.TaskEvent)
                and self.app.settings.mode == Mode.LIVE
            ):
                return operations.execute(
                    self, actor, command, expected_revision, command_id, cid
                )
            if (
                isinstance(command, support.Lookup)
                and self.app.settings.profile == "demo"
                and hasattr(self, "bank")
            ):
                from acme.application.payment import investigate

                return investigate(
                    self,
                    actor,
                    support.Lookup.model_validate(command),
                    Request(command_id=command_id, expected_revision=expected_revision),
                    cid,
                )
            if isinstance(command, support.COMMANDS):
                return support.execute(
                    self,
                    actor,
                    type(command).model_validate(command),
                    expected_revision,
                    command_id,
                    cid,
                )

            if self.app.settings.mode == Mode.OFFLINE:
                if isinstance(command, batches.Batch):
                    try:
                        return batches.execute(
                            self, actor, command, expected_revision, command_id, cid
                        )
                    except intake.MissingSource:
                        return error("SOURCE_MISSING", cid)
                if isinstance(
                    command, (operations.TaskEvent, operations.Read, matches.Resolve)
                ):
                    return operations.execute(
                        self,
                        actor,
                        type(command).model_validate(command),
                        expected_revision,
                        command_id,
                        cid,
                    )

            if self.app.settings.mode in (Mode.OFFLINE, Mode.LIVE) and (
                isinstance(command, coordinator.AgentTurn)
                or isinstance(command, dict)
                and command.get("kind") == "agent_turn"
            ):
                try:
                    return coordinator.execute(
                        self, actor, command, expected_revision, command_id, cid
                    )
                except intake.MissingSource:
                    return error("SOURCE_MISSING", cid)
            if self.app.settings.mode in (Mode.OFFLINE, Mode.LIVE) and (
                isinstance(command, (intake.Upload, intake.Classify))
                or isinstance(command, dict)
                and command.get("kind") == "classify"
            ):
                try:
                    return intake.execute(
                        self, actor, command, expected_revision, command_id, cid
                    )
                except intake.MissingSource:
                    return error("SOURCE_MISSING", cid)
            from acme.application import approval

            data = (
                command.model_dump(mode="python") if isinstance(command, Command) else command
            )
            from acme.application import payment

            if type(data) is dict and data.get("kind") in payment.KINDS:
                if not hasattr(self, "bank"):
                    return error("DENIED", cid)
                return payment.Operation(
                    self,
                    actor,
                    payment.Transfer.model_validate(data),
                    Request(command_id=command_id, expected_revision=expected_revision),
                    cid,
                ).run()
            built_in = type(data) is dict and data.get("kind") in approval.MODELS
            if built_in and self.app.settings.mode in (Mode.OFFLINE, Mode.LIVE):
                cmd = approval.MODELS[data["kind"]].model_validate(data)
                capability = approval.capability(cmd)
            elif (
                type(data) is not dict
                or data.get("kind") not in self._handlers
                or self.app.settings.mode != Mode.OFFLINE
            ):
                return error("INVALID", cid)
            else:
                handler = self._handlers[data["kind"]]
                cmd = handler.model.model_validate(data)
                capability = handler.capability
            request = Request(command_id=command_id, expected_revision=expected_revision)
            fingerprint = sha256(
                json.dumps(
                    [
                        capability,
                        cmd.model_dump(mode="json"),
                        request.expected_revision,
                    ],
                    sort_keys=True,
                    separators=(",", ":"),
                    allow_nan=False,
                ).encode()
            ).hexdigest()
            scope = cmd.invoice_id

            def authorized(db, now):
                return all(
                    allowed(db, actor, cap, scope, now)
                    for cap in (
                        ("read", "evidence", capability) if built_in else ("read", capability)
                    )
                )

            with self.stores.connect() as db:
                permitted = authorized(db, self._now())
            with self.stores.write() as db:
                now = self._now()
                if not permitted or not authorized(db, now):
                    return self._deny(db, actor, cid)
                prior = db.execute(
                    "select * from command_result where actor_id=? and command_id=?",
                    (actor, command_id),
                ).fetchone()
                if prior:
                    if prior["fingerprint"] != fingerprint:
                        return error("CONFLICT", cid)
                    return project(db, actor, now, prior["result_ref"], prior["event_id"])
                if built_in and isinstance(cmd, approval.Authorize):
                    saved = approval.existing(db, cmd, actor, now)
                    if saved:
                        db.execute(
                            "insert into command_result values(?,?,?,?,?)",
                            (actor, command_id, fingerprint, saved.ref, saved.event_id),
                        )
                        return saved
                if (
                    built_in
                    and db.execute(
                        "select 1 from invoice where invoice_id=? and workflow='SUPERSEDED'",
                        (scope,),
                    ).fetchone()
                ):
                    raise Stale
                before = freeze(db, scope)
                changed = db.execute(
                    "update invoice set row_version=row_version+1 where invoice_id=? and current_version=? and row_version=?",
                    (scope, cmd.version, expected_revision),
                )
                if changed.rowcount != 1:
                    raise Stale
                run_id = None
                action, reason = cmd.kind, cmd.reason

                def record_revision(invoice, version, action, prior_ref, new_ref):
                    db.execute(
                        """insert into audit_event(recorded_at,entity,subject,invoice_id,version,actor_kind,actor_id,
                    action,reason,correlation_id,command_id,policy,before_ref,after_ref,mode,provenance,sensitivity)
                    values(?,'invoice',?,?,?,'Synthetic',?,?,?,?,?,?,?,?,?,'Synthetic','internal')""",
                        (
                            now,
                            invoice,
                            invoice,
                            version,
                            actor,
                            action,
                            cmd.reason,
                            cid,
                            command_id,
                            self.app.settings.policy.revision,
                            prior_ref,
                            new_ref,
                            self.app.settings.mode,
                        ),
                    )

                if built_in:
                    run_id, invalidation = approval.apply(
                        db, self, cmd, actor, now, expected_revision, record_revision
                    )
                    if invalidation:
                        action, reason = (
                            (
                                "payment.investigation"
                                if invalidation in ("PAID_REVISION", "UNRESOLVED_REVISION")
                                else "approval.invalidated"
                            ),
                            invalidation,
                        )
                    step = None
                else:
                    step = handler.apply(db, cmd, actor)
                if capability == "edit" and action != "payment.investigation":
                    db.execute(
                        """insert into editor_exclusion select canonical_id,? from invoice where invoice_id=?
                      on conflict do nothing""",
                        (actor, scope),
                    )
                if step is not None:
                    step = Checkpoint.model_validate(step)
                    if (step.invoice_id, step.version) != (scope, cmd.version):
                        raise Stale
                    advance(db, step, {"command": command_id})
                after = freeze(db, scope)
                resulting_version = db.execute(
                    "select current_version from invoice where invoice_id=?", (scope,)
                ).fetchone()[0]
                event = db.execute(
                    """insert into audit_event(recorded_at,entity,subject,invoice_id,version,actor_kind,actor_id,
                 action,reason,correlation_id,command_id,run_id,policy,before_ref,after_ref,mode,provenance,sensitivity)
                 values(?,'invoice',?,?,?,'Synthetic',?,?,?,?,?,?,?,?,?,?,'Synthetic','internal')""",
                    (
                        now,
                        scope,
                        scope,
                        resulting_version,
                        actor,
                        action,
                        reason,
                        cid,
                        command_id,
                        step.run_id if step else run_id,
                        self.app.settings.policy.revision,
                        before,
                        after,
                        self.app.settings.mode,
                    ),
                ).lastrowid
                db.execute(
                    "insert into command_result values(?,?,?,?,?)",
                    (actor, command_id, fingerprint, after, event),
                )
                return project(db, actor, now, after, event)
        except Stale:
            return error("STALE", cid)
        except (ValidationError, TypeError, ValueError, OverflowError):
            return error("INVALID", cid)
        except (sqlite3.Error, OSError) as exc:
            from acme.application.work import active

            if active.get():
                return error("STORAGE_FAILURE", cid)
            return error(
                "REJECTED" if isinstance(exc, sqlite3.IntegrityError) else "UNAVAILABLE", cid
            )

    def query(self, principal, scope, filters):
        cid = opaque()
        try:
            actor = self._sessions.get(principal)
            if self.app.settings.profile == "pilot":
                from acme.application.assessment import read as blind

                return blind(self, actor, scope, filters, cid)
            if isinstance(filters, dict) and filters.get("kind") in (
                "brief",
                "metrics",
                "scenario",
            ):
                from acme.projections.finance import report

                return report(self, actor, scope, filters, cid)
            if (
                scope == "workspace"
                and isinstance(filters, dict)
                and filters.get("kind") == "register"
            ):
                from acme.projections.register import register

                return register(self, actor, filters, cid)
            if filters == {"kind": "payments"} and scope == "workspace":
                from acme.projections.payments import browse

                if not hasattr(self, "bank"):
                    return error("DENIED", cid)
                return browse(self, actor, cid)
            if filters == {"kind": "settings"} and scope == "workspace":
                from acme.application.controls import read

                return read(self, actor, cid)
            if isinstance(filters, dict) and filters.get("kind") in (
                "health",
                "audit",
                "run_trace",
                "replay",
                "feedback",
            ):
                from acme.projections.support import browse as support_read

                return support_read(self, actor, scope, filters, cid)
            if isinstance(filters, dict) and filters.get("kind") in (
                "verification",
                "evidence",
                "approvals",
            ):
                from acme.projections.verification import browse

                return browse(self, actor, scope, filters, cid)
            if isinstance(filters, dict) and filters.get("kind") in (
                "batch",
                "upload_item",
                "tasks",
                "notifications",
                "match",
            ):
                from acme.projections.operations import browse

                return browse(self, actor, scope, filters, cid)
            if isinstance(filters, dict) and filters.get("kind") in (
                "session",
                "invoices",
                "detail",
            ):
                from acme.projections.workspace import workspace

                return workspace(self, actor, filters, cid)
            if isinstance(filters, dict) and filters.get("kind") in ("item", "source"):
                from acme.application.intake import MissingSource, lookup

                try:
                    return lookup(self, actor, scope, filters, cid)
                except MissingSource:
                    return error("SOURCE_MISSING", cid)
            selection = None
            if isinstance(filters, dict) and filters.get("kind") in ("receipt", "receipt_view"):
                from acme.projections.receipt import MissingPin, Selection, build

                selection = Selection.model_validate(filters)
                filters = selection.model_dump(exclude={"kind", "run_id"})
            selected = Filters.model_validate(filters)
            Subject(invoice_id=scope, version=selected.version)
            with self.stores.connect() as db, db:
                db.execute("begin")
                now = self._now()
                if allowed(db, actor, "read", scope, now):
                    event = db.execute(
                        """select after_ref,event_id from audit_event where invoice_id=? and version=?
                     and event_id<=? order by event_id desc limit 1""",
                        (
                            scope,
                            selected.version,
                            selected.cutoff if selected.cutoff is not None else 2**63 - 1,
                        ),
                    ).fetchone()
                    if not event:
                        return error("MISSING", cid)
                    result = project(db, actor, now, *event)
                    if not selection:
                        return result
                    if selection.kind == "receipt_view":
                        if self.app.settings.profile not in ("demo", "scenario"):
                            return error("DENIED", cid)
                        if selection.cutoff is not None and selection.cutoff != result.event_id:
                            return error("MISSING", cid)
                    try:
                        return build(db, self, actor, result, selection)
                    except MissingPin:
                        return error("MISSING", cid)
            with self.stores.write() as db:
                return self._deny(db, actor, cid)
        except (TypeError, ValueError):
            return error("INVALID", cid)
        except (sqlite3.Error, OSError):
            return error("UNAVAILABLE", cid)
