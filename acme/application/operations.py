"""Serialized AP actions and command receipts."""

import json
from hashlib import sha256
from typing import Literal

from pydantic import Field

from acme.adapters.storage import Stale, opaque
from acme.application.service import Request, allowed, error
from acme.domain.records import Key, Record


class TaskEvent(Record):
    kind: Literal["task_event"] = "task_event"
    task_id: Key
    action: Literal[
        "claim",
        "assign",
        "reassign",
        "comment",
        "follow_up",
        "transfer",
        "handoff",
        "external_payment",
        "evidence",
        "manual_recommendation",
        "reject",
        "resume_review",
    ]
    case_id: Key | None = None
    party: str | None = Field(default=None, max_length=500)
    staff_id: Key | None = None
    reason: str = Field(default="", max_length=300)


class Read(Record):
    kind: Literal["read_notice"] = "read_notice"
    notice_id: Key


def permitted(db, actor, scope, now):
    return all(allowed(db, actor, c, scope, now) for c in ("read", "verify", "evidence"))


def replay(db, actor, key, digest, cid):
    prior = db.execute(
        "select fingerprint,facts from command_result join snapshot on result_ref=ref where actor_id=? and command_id=?",
        (actor, key),
    ).fetchone()
    if prior:
        return json.loads(prior[1]) if digest == prior[0] else error("CONFLICT", cid)


def audit(
    db,
    s,
    actor,
    key,
    cid,
    entity,
    subject,
    action,
    reason,
    ref,
    invoice=None,
    version=None,
    before=None,
):
    return db.execute(
        """insert into audit_event(recorded_at,entity,subject,invoice_id,version,actor_kind,actor_id,
    action,reason,correlation_id,command_id,policy,before_ref,after_ref,mode,provenance,sensitivity)
    values(?,?,?,?,?,'Synthetic',?,?,?,?,?,?,?,?,?,'Synthetic','internal')""",
        (
            s._now(),
            entity,
            subject,
            invoice,
            version,
            actor,
            action,
            reason,
            cid,
            key,
            s.app.settings.policy.revision,
            before,
            ref,
            s.app.settings.mode.value,
        ),
    ).lastrowid


def save(db, s, actor, key, cid, digest, entity, subject, action, reason, result):
    ref = opaque()
    db.execute("insert into snapshot values(?,null,null,?)", (ref, json.dumps(result)))
    event = audit(db, s, actor, key, cid, entity, subject, action, reason, ref)
    db.execute("insert into command_result values(?,?,?,?,?)", (actor, key, digest, ref, event))
    return event


def notify(db, task, actor, event):
    db.execute(
        "insert or ignore into notice values(?,?,?,?,null)", (opaque(), task, actor, event)
    )


def open_task(db, subject, kind, version, event, task=None):
    now = db.execute(
        "select recorded_at from audit_event where event_id=?", (event,)
    ).fetchone()[0]
    task = task or opaque()
    if db.execute(
        "insert or ignore into task(task_id,subject,kind,version,opened) values(?,?,?,?,?)",
        (task, subject, kind, version, now),
    ).rowcount:
        if db.execute("pragma user_version").fetchone()[0] >= 16:
            db.execute("insert into task_transition values(?,'opened',?)", (task, event))
        for (actor,) in db.execute(
            "select distinct actor_id from grant_record where capability='verify'"
        ):
            if permitted(db, actor, subject, now):
                notify(db, task, actor, event)


def sync(db, f, event, state):
    if db.execute("pragma user_version").fetchone()[0] < 10:
        return
    invoice = f["invoice_id"]
    version = f["version"]
    kinds = set()
    if f["workflow"] != "SUPERSEDED":
        if f.get("matches"):
            kinds.add("Compare invoices")
        if state == "NEEDS_HUMAN" and (
            not kinds or set(f.get("holds", [])) - {m["code"] for m in f["matches"]}
        ):
            kinds.add("Review invoice")
    for task, kind, v in db.execute(
        "select task_id,kind,version from task where subject=? and closed is null", (invoice,)
    ).fetchall():
        if kind in ("DUPLICATE_SETTLEMENT", "PAID_REVISION"):
            continue
        if v != version or kind not in kinds:
            db.execute(
                "update task set closed=(select recorded_at from audit_event where event_id=?),revision=revision+1 where task_id=?",
                (event, task),
            )
            if db.execute("pragma user_version").fetchone()[0] >= 16:
                db.execute("insert into task_transition values(?,'closed',?)", (task, event))
    for kind in sorted(kinds):
        open_task(db, invoice, kind, version, event)


def execute(s, actor, cmd, rev, key, cid):
    from acme.application.matches import Resolve, resolve

    Request(command_id=key, expected_revision=rev)
    digest = sha256(json.dumps([cmd.model_dump(), rev], sort_keys=True).encode()).hexdigest()
    with s.stores.write() as db:
        now = s._now()
        if isinstance(cmd, Resolve):
            return resolve(db, s, actor, cmd, rev, key, cid, digest)
        read = isinstance(cmd, Read)
        notice = (
            db.execute(
                "select * from notice where id=? and recipient=?", (cmd.notice_id, actor)
            ).fetchone()
            if read
            else None
        )
        if read and not notice:
            return s._deny(db, actor, cid)
        tid = notice["task_id"] if read else cmd.task_id
        task = db.execute("select * from task where task_id=?", (tid,)).fetchone()
        if not task or not permitted(db, actor, task["subject"], now):
            return s._deny(db, actor, cid)
        from acme.application import takeover

        if not read and cmd.action in ("comment", "follow_up", *takeover.ACTIONS):
            if not allowed(db, actor, "contact", task["subject"], now):
                return s._deny(db, actor, cid)
            if prior := replay(db, actor, key, digest, cid):
                return prior
            if task["closed"] or rev != task["revision"]:
                raise Stale
            if cmd.action == "follow_up":
                from acme.application.verification import history

                cases = [
                    e
                    for e in history(db, (task["subject"], task["version"]))
                    if e["kind"] == "verification"
                ]
                if (
                    not cases
                    or cases[-1]["id"] != cmd.case_id
                    or cases[-1]["party"] != cmd.party
                ):
                    raise Stale
            elif not cmd.reason.strip():
                raise ValueError
            if cmd.action in takeover.ACTIONS:
                if denial := takeover.apply(db, s, cmd, task, actor, key, cid, now):
                    return denial
            db.execute("update task set revision=revision+1 where task_id=?", (tid,))
            result = dict(
                task_id=tid,
                actor=actor,
                time=now,
                action=cmd.action,
                reason=cmd.reason,
                revision=rev + 1,
                party=cmd.party,
                case_id=cmd.case_id,
                owner=task["owner"],
                previous_owner=task["owner"],
            )
            save(
                db,
                s,
                actor,
                key,
                cid,
                digest,
                "task",
                tid,
                "task." + cmd.action,
                cmd.reason or "Follow-up",
                result,
            )
            return result
        if not read:
            if not cmd.reason.strip():
                raise ValueError
            owner = actor if cmd.action == "claim" else cmd.staff_id
            if (
                cmd.action == "claim"
                and cmd.staff_id
                or cmd.action != "claim"
                and not allowed(db, actor, "assign", task["subject"], now)
                or not owner
                or not permitted(db, owner, task["subject"], now)
            ):
                return s._deny(db, actor, cid)
        if prior := replay(db, actor, key, digest, cid):
            return prior
        if read:
            if rev != 1 or notice["seen"]:
                raise Stale
            db.execute("update notice set seen=? where id=?", (now, cmd.notice_id))
            result = dict(notice_id=cmd.notice_id, revision=2, seen=now)
            save(
                db,
                s,
                actor,
                key,
                cid,
                digest,
                "notice",
                cmd.notice_id,
                "notice.read",
                "Read",
                result,
            )
        else:
            if (
                task["closed"]
                or task["revision"] != rev
                or cmd.action == "claim"
                and task["owner"]
                or owner == task["owner"]
            ):
                raise Stale
            db.execute(
                "update task set owner=?,revision=revision+1 where task_id=?", (owner, tid)
            )
            result = dict(
                task_id=tid,
                previous_owner=task["owner"],
                owner=owner,
                actor=actor,
                time=now,
                reason=cmd.reason,
                revision=rev + 1,
            )
            event = save(
                db,
                s,
                actor,
                key,
                cid,
                digest,
                "task",
                tid,
                "task." + cmd.action,
                cmd.reason,
                result,
            )
            notify(db, tid, owner, event)
        return result


def backfill(db):
    """Rebuild current waits from v9 committed records without replaying invoices."""
    for row in db.execute("""select u.item_id,u.task_id,u.classification,max(e.event_id) from upload_item u
         join audit_event e on e.entity='item' and e.subject=u.item_id
         where u.prior_item_id is null and u.classification in ('NEEDS_MANUAL_REVIEW','INVALID_FILE') group by u.item_id""").fetchall():
        i, tid, classification, event = row
        open_task(
            db,
            i,
            "Review document"
            if classification == "NEEDS_MANUAL_REVIEW"
            else "Upload replacement",
            1,
            event,
            tid,
        )
    for (
        event,
        raw,
        state,
    ) in db.execute("""select w.event_id,s.facts,w.state from work w join invoice i using(invoice_id)
        join audit_event e using(event_id) join snapshot s on e.after_ref=s.ref
        where i.current_version=w.version and w.revision=i.row_version and w.state='NEEDS_HUMAN'""").fetchall():
        sync(db, json.loads(raw), event, state)
