import fcntl
import json
import re
from contextlib import contextmanager
from hashlib import sha256
from typing import Literal

from pydantic import Field

from acme.adapters.storage import Stale, opaque
from acme.adapters.uploads import Staged, Upload, promote, reconcile, stage
from acme.application import validation
from acme.application.service import Request, allowed, error, freeze
from acme.documents.identity import ACTIONS, REPLACEMENT, REVISION, Decision, classify
from acme.documents.readers import FILE_LIMIT, TYPES, ParsedDocument, parse
from acme.domain.records import Key, Record


class Classify(Record):
    kind: Literal["classify"] = "classify"
    item_id: Key
    action: Literal["confirm_invoice", "dismiss_non_invoice"]
    evidence: tuple[str, ...] = Field(min_length=1, max_length=25000)
    reason: str = Field(min_length=1, max_length=300, pattern=r"\S")
    replacement_item_id: Key | None = None


class ItemResult(Record):
    item_id: str
    attempt_id: str
    revision: int
    batch_id: str
    ordinal: int
    intake_outcome: Literal["ACCEPTED", "FAILED", "RECEIVED", "LINKED"]
    review_status: Literal["not_reached"] = "not_reached"
    classification: Literal[
        "INVALID_FILE", "NOT_AN_INVOICE", "NEEDS_MANUAL_REVIEW", "INVOICE", "UNASSESSED"
    ]
    canonical_outcome: str
    rule_revision: str
    holds: tuple[str, ...] = ()
    validation_ref: str | None = None
    reason_codes: tuple[str, ...]
    explanation: str
    next_action: str
    document_id: str | None
    prior_item_id: str | None
    replacement_item_id: str | None
    invoice_id: str | None
    task_id: str | None
    job_id: str | None
    evidence: tuple[str, ...]
    signals: dict[str, tuple[str, ...]]
    mode: str
    event_id: int
    correlation_id: str
    timestamp: str


class ItemFilters(Record):
    kind: Literal["item", "source"]
    cutoff: int | None = Field(default=None, ge=0, lt=2**63)


class MissingSource(Exception):
    pass


def verify_original(db, root, document_id):
    doc = db.execute("select * from document where document_id=?", (document_id,)).fetchone()
    if not doc or not re.fullmatch("source-[a-f0-9]{32}", doc["storage_key"]):
        raise MissingSource
    path = root / "originals" / doc["storage_key"]
    if (
        path.parent.is_symlink()
        or path.is_symlink()
        or not path.is_file()
        or path.stat().st_size != doc["size_bytes"]
        or sha256(path.read_bytes()).hexdigest() != doc["digest"]
    ):
        raise MissingSource


def read_source(db, document_id):
    row = db.execute(
        "select parsed from parsed_source where document_id=?", (document_id,)
    ).fetchone()
    if not row:
        raise ValueError
    return ParsedDocument.model_validate_json(row[0])


def lookup(service, actor, scope, filters, cid):
    selected = ItemFilters.model_validate(filters)
    with service.stores.connect() as db, db:
        db.execute("begin")
        if all(allowed(db, actor, cap, scope, service._now()) for cap in ("read", "evidence")):
            row = db.execute(
                """select facts from audit_event join snapshot on after_ref=ref
            where entity='item' and subject=? and event_id<=? order by event_id desc limit 1""",
                (scope, selected.cutoff if selected.cutoff is not None else 2**63 - 1),
            ).fetchone()
            if not row:
                return error("MISSING", cid)
            result = ItemResult.model_validate_json(row[0])
            if selected.kind == "item":
                return result
            if not result.document_id:
                return error("MISSING", cid)
            verify_original(db, service.app.root, result.document_id)
            return read_source(db, result.document_id)
    with service.stores.write() as db:
        return service._deny(db, actor, cid)


def inspect_file(file):
    fmt = file.name.rpartition(".")[2].lower() if "." in file.name else ""
    if file.size > FILE_LIMIT:
        return Decision("INVALID_FILE", "FILE_LIMIT", {}, None), None
    if not file.size:
        return Decision("INVALID_FILE", "EMPTY", {}, None), None
    if fmt not in TYPES:
        return Decision("INVALID_FILE", "UNSUPPORTED", {}, None), None
    file.stream.seek(0)
    data = file.stream.read(FILE_LIMIT + 1)
    if sha256(data).hexdigest() != file.digest or len(data) != file.size:
        raise ValueError
    try:
        return classify(parse(data, fmt)), data
    except ValueError:
        return Decision("INVALID_FILE", "MALFORMED", {}, None), None


def item(db, key):
    return db.execute("select * from upload_item where item_id=?", (key,)).fetchone()


def canonical(db, digest):
    return db.execute(
        "select * from upload_item where digest=? and prior_item_id is null", (digest,)
    ).fetchone()


def receive(db, root, file, prior, inspection, now):
    key = opaque()
    document = task = invoice = None
    if prior:
        if prior["document_id"]:
            verify_original(db, root, prior["document_id"])
        if prior["replacement_item_id"]:
            verify_original(db, root, item(db, prior["replacement_item_id"])["document_id"])
        category, code, signals, document, task, invoice, rule = (
            prior[k]
            for k in (
                "classification",
                "reason",
                "signals",
                "document_id",
                "task_id",
                "invoice_id",
                "rule_revision",
            )
        )
    else:
        decision, data = inspection
        category, code, rule = decision.classification, decision.code, REVISION
        if decision.parsed:
            document = opaque()
            storage = promote(root, data)
            db.execute(
                "insert into document values(?,?,?,?,?)",
                (document, file.digest, storage, TYPES[decision.parsed.format], file.size),
            )
            db.execute(
                "insert into parsed_source values(?,?)",
                (document, decision.parsed.model_dump_json()),
            )
        signals = json.dumps(
            {
                k: [f"{document}:{index}" for index in indices]
                for k, indices in decision.signals.items()
            }
        )
    if prior and invoice:
        from acme.application.matches import survivor

        invoice = survivor(db, invoice)
    outcome, explanation, action = ACTIONS[category]
    if code in REPLACEMENT:
        action = "Supply a legible single invoice and link it in AP review"
    name = re.sub(r"[^\w .()-]", "_", re.split(r"[/\\]", file.name)[-1])[-180:]
    db.execute(
        """insert into upload_item(item_id,batch_id,ordinal,name,document_id,outcome,reason,invoice_id,
    classification,revision,prior_item_id,task_id,digest,next_action,explanation,rule_revision,signals)
    values(?,?,?,?,?,?,?,?,?,1,?,?,?,?,?,?,?)""",
        (
            key,
            file.batch_id,
            file.ordinal,
            name,
            document,
            "LINKED" if prior else outcome,
            code,
            invoice,
            category,
            prior["item_id"] if prior else None,
            task,
            file.digest,
            action,
            explanation,
            rule,
            signals,
        ),
    )
    if prior and prior["replacement_item_id"]:
        db.execute(
            "update upload_item set replacement_item_id=? where item_id=?",
            (prior["replacement_item_id"], key),
        )
    if not prior and category == "NEEDS_MANUAL_REVIEW":
        task = opaque()
        db.execute("insert into intake_task values(?,?,'AP',?,null,null)", (task, key, now))
        db.execute("update upload_item set task_id=? where item_id=?", (task, key))
    return item(db, key)


def refs(row):
    return tuple(ref for group in json.loads(row["signals"]).values() for ref in group)


def review(db, cmd, revision, actor, now, root):
    row = item(db, cmd.item_id)
    if (
        not row
        or row["revision"] != revision
        or row["prior_item_id"]
        or row["classification"] != "NEEDS_MANUAL_REVIEW"
    ):
        raise Stale
    confirm = cmd.action == "confirm_invoice"
    invoice = None
    source = row
    if cmd.replacement_item_id:
        source = item(db, cmd.replacement_item_id)
        if (
            not confirm
            or not source
            or source["replacement_item_id"]
            or source["classification"] != "INVOICE"
            or not source["invoice_id"]
        ):
            raise ValueError
        if db.execute("pragma user_version").fetchone()[0] >= 10:
            if (
                db.execute(
                    "select 1 from batch where batch_id=?", (row["batch_id"],)
                ).fetchone()
                and not db.execute(
                    "select 1 from batch where batch_id=? and parent=?",
                    (source["batch_id"], cmd.item_id),
                ).fetchone()
            ):
                raise ValueError
        from acme.application.matches import survivor

        invoice = survivor(db, source["invoice_id"])
        if not all(
            allowed(db, actor, cap, invoice, now) for cap in ("read", "verify", "evidence")
        ):
            raise Stale
    elif confirm and row["reason"] not in ("CHECK_REFERENCE", "CONFLICTING_TYPE"):
        raise ValueError
    available = set(refs(source))
    if not available:
        available.add(source["document_id"])
    if not set(cmd.evidence) <= available or (confirm and set(cmd.evidence) != available):
        raise ValueError
    if confirm:
        verify_original(db, root, source["document_id"])
    category = "INVOICE" if confirm else "NOT_AN_INVOICE"
    outcome, explanation, action = ACTIONS[category]
    if (
        db.execute(
            """update upload_item set revision=revision+1,classification=?,outcome=?,explanation=?,next_action=?,
      reason=?,invoice_id=?,replacement_item_id=? where item_id=? and revision=?""",
            (
                category,
                outcome,
                explanation,
                action,
                "AP_CONFIRMED" if confirm else "AP_DISMISSED",
                invoice,
                cmd.replacement_item_id,
                cmd.item_id,
                revision,
            ),
        ).rowcount
        != 1
    ):
        raise Stale
    if (
        db.execute(
            "update intake_task set closed_at=?,closed_by=? where item_id=? and closed_at is null",
            (now, actor, cmd.item_id),
        ).rowcount
        != 1
    ):
        raise Stale
    return item(db, cmd.item_id)


def record(db, service, row, cmd, request, cid, actor, now, fingerprint, pinned, repair=None):
    key = row["item_id"]
    review_cmd = isinstance(cmd, Classify)
    parent = db.execute(
        "select attempt_id,result_ref from upload_attempt where item_id=? order by attempt_number desc limit 1",
        (row["prior_item_id"] or key,),
    ).fetchone()
    policy = service.app.settings.policy.revision
    mode = service.app.settings.mode.value

    def event(action, ref, invoice=None, version=1, before=None):
        return db.execute(
            """insert into audit_event(recorded_at,entity,subject,invoice_id,version,actor_kind,actor_id,
            action,reason,correlation_id,command_id,policy,before_ref,after_ref,mode,provenance,sensitivity)
            values(?,?,?,?,?,'Synthetic',?,?,?,?,?,?,?,?,?,'Synthetic','internal')""",
            (
                now,
                "invoice" if invoice else "item",
                invoice or key,
                invoice,
                version if invoice else None,
                actor,
                action,
                cmd.reason if review_cmd else row["reason"],
                cid,
                request.command_id,
                policy,
                before or (parent[1] if parent else None),
                ref,
                mode,
            ),
        ).lastrowid

    draft = row["outcome"] == "ACCEPTED" and not row["invoice_id"]
    invoice = opaque() if draft else row["invoice_id"]
    attempt = opaque()
    ref = opaque()
    action = cmd.action if review_cmd else "intake.validation_completed"
    # SQLite serializes writers. Defer the snapshot FK to include the actual event ID.
    db.execute("pragma defer_foreign_keys=on")
    eid = event(action, ref)
    if (
        not review_cmd
        and not row["prior_item_id"]
        and row["classification"] == "INVALID_FILE"
        and db.execute("pragma user_version").fetchone()[0] >= 10
    ):
        from acme.application.operations import open_task

        open_task(db, key, "Upload replacement", 1, eid)
    if db.execute("pragma user_version").fetchone()[0] >= 10 and row["task_id"]:
        from acme.application.operations import open_task

        if review_cmd:
            db.execute(
                "update task set closed=?,revision=revision+1 where task_id=?",
                (now, row["task_id"]),
            )
        elif not row["prior_item_id"]:
            open_task(db, key, "Review document", 1, eid, row["task_id"])
    fields = {
        k: row[k]
        for k in ItemResult.model_fields
        if k in row.keys() and k not in {"invoice_id", "signals"}
    }
    result = ItemResult(
        **fields,
        signals={k: tuple(v) for k, v in json.loads(row["signals"]).items()},
        attempt_id=attempt,
        invoice_id=invoice,
        canonical_outcome=ACTIONS[row["classification"]][0],
        reason_codes=(row["reason"],),
        mode=mode,
        event_id=eid,
        timestamp=now,
        correlation_id=cid,
        evidence=cmd.evidence
        if review_cmd
        else refs(row) or ((row["document_id"],) if row["document_id"] else ()),
    )

    db.execute(
        "insert into upload_attempt values(?,?,?,?,?,?,?,?)",
        (
            attempt,
            key,
            row["revision"],
            action,
            repair or (parent[0] if parent else None),
            row["reason"],
            now,
            ref,
        ),
    )
    if draft:
        control = opaque()
        db.execute(
            "insert into obligation_control(canonical_id,policy) values(?,?)", (control, policy)
        )
        db.execute("insert into invoice values(?,?,1,1,'INGESTED',?)", (invoice, control, now))
        db.execute(
            """insert into invoice_version(invoice_id,version,document_id,created_by,reason)
          values(?,1,?,?,?)""",
            (invoice, row["document_id"], actor, row["reason"]),
        )
        db.execute("update upload_item set invoice_id=? where item_id=?", (invoice, key))

        def peer_event(code, other, version, before, after):
            event(code, after, other, version, before)

        candidates, inventory = pinned
        doc = row["document_id"]
        report = validation.assess(db, doc, read_source(db, doc), candidates, inventory, now)
        validation_ref, holds = validation.commit_pass(db, invoice, 1, report, now, peer_event)
        result = result.model_copy(
            update={
                "holds": holds,
                "validation_ref": validation_ref,
                "next_action": (
                    "IT must restore inventory"
                    if inventory.outage
                    else "AP must verify findings"
                )
                if holds
                else "Continue extraction and review",
            }
        )
        event("intake.draft_created", freeze(db, invoice), invoice)
    db.execute("insert into snapshot values(?,null,null,?)", (ref, result.model_dump_json()))
    if review_cmd and invoice:
        db.execute(
            "insert or ignore into editor_exclusion select canonical_id,? from invoice where invoice_id=?",
            (actor, invoice),
        )
    if fingerprint is None:
        return result
    db.execute(
        "insert into command_result values(?,?,?,?,?)",
        (actor, request.command_id, fingerprint, ref, eid),
    )
    return result


@contextmanager
def prepare(service, cmd):
    if isinstance(cmd, Upload):
        with stage(service.app.root, [cmd]) as files:
            yield files[0]
    else:
        yield Classify.model_validate(cmd)


def execute(service, actor, command, revision, command_id, cid):
    request = Request(command_id=command_id, expected_revision=revision)
    root = service.app.root
    with prepare(service, command) as cmd:
        upload = isinstance(cmd, Staged)
        scopes = (
            ["*"]
            if upload
            else [cmd.item_id] + ([cmd.replacement_item_id] if cmd.replacement_item_id else [])
        )

        def permitted(db):
            now = service._now()
            return all(
                allowed(db, actor, cap, scope, now)
                for scope in scopes
                for cap in ("read", "evidence", "edit" if upload else "verify")
            )

        payload = ["upload", cmd.name, cmd.digest] if upload else cmd.model_dump(mode="json")
        fingerprint = sha256(
            json.dumps([payload, revision], sort_keys=True).encode()
        ).hexdigest()
        lock = root / ".intake.lock"
        if lock.is_symlink():
            raise ValueError
        with lock.open("ab") as stream:
            # Serialize inspection without holding a database transaction or eligibility lock.
            fcntl.flock(stream, fcntl.LOCK_EX)
            with service.stores.connect() as db:
                granted = permitted(db)
                inspect = (
                    granted
                    and upload
                    and revision == 0
                    and not canonical(db, cmd.digest)
                    and not db.execute(
                        "select 1 from command_result where actor_id=? and command_id=?",
                        (actor, command_id),
                    ).fetchone()
                )
            inspection = inspect_file(cmd) if inspect else None
            parsed = (
                inspection[0].parsed
                if inspection and inspection[0].classification == "INVOICE"
                else None
            )
            if (
                granted
                and not upload
                and cmd.action == "confirm_invoice"
                and not cmd.replacement_item_id
            ):
                with service.stores.connect() as db:
                    source = item(db, cmd.item_id)
                    if source and source["document_id"]:
                        parsed = read_source(db, source["document_id"])
            pinned = None
            if parsed:
                fields = validation.extract(parsed)
                pinned = (fields, validation.pin(service, fields))
            with service.stores.write() as db:
                if not granted or not permitted(db):
                    return service._deny(db, actor, cid)
                reconcile(root, db)
                previous = db.execute(
                    """select fingerprint,facts from command_result join snapshot on result_ref=ref
                  where actor_id=? and command_id=?""",
                    (actor, command_id),
                ).fetchone()
                if previous:
                    if previous[0] != fingerprint:
                        return error("CONFLICT", cid)
                    return ItemResult.model_validate_json(previous[1])
                now = service._now()
                if upload:
                    if revision:
                        raise Stale
                    row = receive(db, root, cmd, canonical(db, cmd.digest), inspection, now)
                else:
                    row = review(db, cmd, revision, actor, now, root)
                return record(
                    db, service, row, cmd, request, cid, actor, now, fingerprint, pinned
                )
