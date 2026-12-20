"""Payment-only changes. No bank capability is used by these commands."""

import json
from hashlib import sha256
from typing import Literal

from acme.adapters.storage import Stale
from acme.application import operations, schedule
from acme.application.controls import Reason
from acme.application.service import Request, allowed, error, freeze
from acme.domain.records import Key, Record


class Reschedule(Record):
    payment_id: Key
    new_date: str
    reason: Reason


class Note(Record):
    payment_id: Key
    kind: Literal["it_evidence", "ap_disposition"]
    reason: Reason


def permissions(db, actor, invoice, now):
    def can(*caps):
        return all(allowed(db, actor, c, invoice, now) for c in caps)

    ap = can("read", "evidence")
    technical = can("query_bank", "inspect_jobs")
    return dict(
        receipt=ap,
        it_evidence=technical,
        ap_disposition=ap and can("contact"),
        reschedule=ap and can("schedule", "adjust_plan"),
    )


def execute(s, actor, cmd, rev, key, cid):
    Request(command_id=key, expected_revision=rev)
    action = cmd.kind if isinstance(cmd, Note) else "reschedule"
    digest = sha256(
        json.dumps([action, cmd.model_dump(), rev], sort_keys=True).encode()
    ).hexdigest()
    with s.stores.write() as db:
        p = db.execute(
            """select p.*,row_version,current_version,due_date from payment p
        join invoice using(invoice_id) join invoice_version using(invoice_id,version)
        where payment_id=?""",
            (cmd.payment_id,),
        ).fetchone()
        if not p or not permissions(db, actor, p["invoice_id"], s._now())[action]:
            return s._deny(db, actor, cid)
        i = p["invoice_id"]
        prior = db.execute(
            """select fingerprint,facts,event_id from command_result join snapshot on result_ref=ref
        where actor_id=? and command_id=?""",
            (actor, key),
        ).fetchone()
        if prior:
            if prior[0] != digest:
                return error("CONFLICT", cid)
            return response(json.loads(prior[1]), prior[2])
        if p["row_version"] != rev or p["current_version"] != p["version"]:
            raise Stale
        before = freeze(db, i)
        if action == "reschedule":
            if (
                p["state"] != "PLANNED"
                or db.execute(
                    "select 1 from payment_attempt where payment_id=?", (cmd.payment_id,)
                ).fetchone()
            ):
                raise Stale
            schedule.change(db, s, p, p["due_date"], actor, cmd)
        else:
            if p["state"] != "UNKNOWN":
                raise Stale
            if db.execute(
                "select 1 from investigation where payment_id=? and actor=? and kind<>?",
                (cmd.payment_id, actor, action),
            ).fetchone():
                return s._deny(db, actor, cid)
            db.execute(
                "insert into investigation values(?,?,?,?,?)",
                (cmd.payment_id, actor, action, s._now(), cmd.reason),
            )
        db.execute("update invoice set row_version=row_version+1 where invoice_id=?", (i,))
        ref = freeze(db, i)
        event = operations.audit(
            db,
            s,
            actor,
            key,
            cid,
            "payment",
            cmd.payment_id,
            "payment." + action,
            cmd.reason,
            ref,
            i,
            p["version"],
            before,
        )
        db.execute(
            "insert into command_result values(?,?,?,?,?)", (actor, key, digest, ref, event)
        )
        return response(
            json.loads(
                db.execute("select facts from snapshot where ref=?", (ref,)).fetchone()[0]
            ),
            event,
        )


def response(f, event):
    return dict(
        payment_id=f["payment_id"],
        state=f["payment"],
        revision=f["row_version"],
        schedule_revision=f["schedule"]["revision"],
        target_date=f["target_date"],
        event_id=event,
    )
