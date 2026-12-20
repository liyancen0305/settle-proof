"""Version-bound pair decisions under the shared eligibility lock."""

import json
from typing import Literal

from pydantic import Field

from acme.adapters.storage import Stale, opaque
from acme.application import approval, validation
from acme.application.intake import MissingSource, verify_original
from acme.application.operations import audit, open_task, permitted, replay, save
from acme.application.service import freeze
from acme.domain.records import Key, Record


class Side(Record):
    invoice_id: Key
    version: int = Field(gt=0)
    row_version: int = Field(gt=0)


class Resolve(Record):
    kind: Literal["resolve"] = "resolve"
    case_id: Key
    sides: tuple[Side, Side]
    decision: Literal["duplicate", "revision", "distinct"]
    reason: str = Field(max_length=300, pattern=r"\S")


def view(db, actor, now, case):
    row = db.execute(
        """select m.*,c.*,f.details,(select count(*) from comparison where case_id=m.case_id) revision
    from match_case m join comparison c using(case_id) left join factors f using(case_id,first_ref,second_ref)
    where m.case_id=? order by c.rowid desc limit 1""",
        (case,),
    ).fetchone()
    if not row or not all(permitted(db, actor, row[k], now) for k in ("a", "b")):
        return
    sources = []
    sides = []
    for k, ref in (("a", "first_ref"), ("b", "second_ref")):
        i, v = row[k], row[k + "v"]
        current = db.execute(
            "select row_version,current_version from invoice where invoice_id=?", (i,)
        ).fetchone()
        if v != current[1]:
            return
        sides.append(dict(invoice_id=i, version=v, row_version=current[0]))
        r = validation.report(db, row[ref])
        sources.append(
            dict(
                supplier_as_written=validation.value(r.observations.header, "supplier"),
                document_id=r.document_id,
                validation_ref=row[ref],
                **r.verified.model_dump(exclude={"payee"}),
            )
        )
    return dict(
        case_id=case,
        sides=sides,
        sources=sources,
        code=row["code"],
        state=row["state"],
        revision=row["revision"],
        factors=json.loads(row["details"] or "{}"),
    )


def survivor(db, i):
    if db.execute("pragma user_version").fetchone()[0] >= 10:
        while row := db.execute("select survivor from ruling where retired=?", (i,)).fetchone():
            i = row[0]
    return i


def resolve(db, s, actor, cmd, rev, key, cid, digest):
    now = s._now()
    case = cmd.case_id
    pair = db.execute("select a,b from match_case where case_id=?", (case,)).fetchone()
    if not pair or not all(permitted(db, actor, i, now) for i in pair):
        return s._deny(db, actor, cid)
    if prior := replay(db, actor, key, digest, cid):
        return prior
    data = view(db, actor, now, case)
    if (
        not data
        or data["state"] != "OPEN"
        or rev != data["revision"]
        or data["sides"] != [x.model_dump() for x in cmd.sides]
    ):
        raise Stale
    records = {}
    for side, src in zip(cmd.sides, data["sources"], strict=True):
        i = side.invoice_id
        row = db.execute("select rowid,* from invoice where invoice_id=?", (i,)).fetchone()
        latest = db.execute(
            "select ref from validation_pass where invoice_id=? and version=? order by rowid desc limit 1",
            (i, side.version),
        ).fetchone()
        if not latest or latest[0] != src["validation_ref"] or row["workflow"] == "SUPERSEDED":
            raise Stale
        try:
            verify_original(db, s.app.root, src["document_id"])
        except MissingSource:
            raise Stale from None
        records[i] = dict(row) | src
    paid = {}
    ids = sorted(records, key=lambda i: records[i]["rowid"])
    for i in ids:
        states = list(
            db.execute(
                "select state,bank_reference from payment where canonical_id=?",
                (records[i]["canonical_id"],),
            )
        )
        if any(p[0] in ("UNKNOWN", "DISPATCHING") for p in states):
            raise Stale
        paid[i] = [p[1] for p in states if p[0] == "PAID"]
    keep, drop = ids
    if paid[drop] and not paid[keep]:
        keep, drop = drop, keep
    merge = cmd.decision != "distinct"
    incident = (
        "DUPLICATE_SETTLEMENT"
        if merge and all(paid.values())
        else "PAID_REVISION"
        if cmd.decision == "revision" and paid[keep]
        else None
    )
    before = {i: freeze(db, i) for i in ids}
    db.execute("update match_case set state='RESOLVED' where case_id=?", (case,))
    result = dict(
        case_id=case,
        decision=cmd.decision,
        survivor=keep if merge else None,
        retired=drop if merge else None,
        incident=incident,
        settlements=paid,
    )
    db.execute(
        "insert into ruling values(?,?,?,?,?,?,?,?)",
        (
            case,
            cmd.decision,
            result["survivor"],
            result["retired"],
            incident,
            actor,
            cmd.reason,
            now,
        ),
    )
    if merge:
        for i in ids:
            if i == drop or cmd.decision == "revision":
                prior_round = approval.latest(db, (i, records[i]["current_version"]))
                if (
                    not paid[i]
                    and prior_round
                    and prior_round["state"]
                    in ("APPROVED", "AUTO_APPROVED", "WAIT_AP", "WAIT_VP")
                ):
                    approval.transition(db, prior_round, "INVALIDATED", "MATCH_RETIRED")
                db.execute(
                    "update payment set state='CANCELLED' where invoice_id=? and state in ('PLANNED','RETRYABLE')",
                    (i,),
                )
        a, b = (records[i]["canonical_id"] for i in (keep, drop))
        db.execute(
            "insert or ignore into editor_exclusion select ?,actor_id from editor_exclusion where canonical_id=?",
            (a, b),
        )
        pending = [
            x
            for r in db.execute(
                "select pending from obligation_control where canonical_id in (?,?)", (a, b)
            )
            for x in json.loads(r[0])
        ]
        db.execute(
            "update obligation_control set pending=? where canonical_id=?",
            (json.dumps(pending), a),
        )
        db.execute("update invoice set workflow='SUPERSEDED' where invoice_id=?", (drop,))
        if incident:
            db.execute(
                "insert into finding(finding_id,invoice_id,version,code,severity,blocking) values(?,?,?,?,'HIGH',1)",
                (opaque(), keep, records[keep]["current_version"], incident),
            )
        if cmd.decision == "revision" and not paid[keep]:
            v = records[keep]["current_version"]
            db.execute("insert or ignore into editor_exclusion values(?,?)", (a, actor))
            audit(
                db,
                s,
                actor,
                key,
                cid,
                "invoice",
                keep,
                "revision.retired",
                cmd.reason,
                freeze(db, keep),
                keep,
                v,
                before[keep],
            )
            db.execute(
                "insert into invoice_version(invoice_id,version,document_id,created_by,reason,prior_version) values(?,?,?,?,?,?)",
                (keep, v + 1, records[drop]["document_id"], actor, cmd.reason, v),
            )
            db.execute(
                "update invoice set current_version=?,workflow='INGESTED' where invoice_id=?",
                (v + 1, keep),
            )

            def peer(code, i, version, old, new):
                audit(
                    db, s, actor, key, cid, "invoice", i, code, cmd.reason, new, i, version, old
                )

            validation.commit_pass(
                db,
                keep,
                v + 1,
                validation.report(db, records[drop]["validation_ref"]),
                now,
                peer,
            )
        # Preserve a third party's dispute even if only the archived source matched it.
        for m in db.execute(
            "select * from match_case where state='OPEN' and (a in (?,?) or b in (?,?))",
            (*ids, *ids),
        ).fetchall():
            other = m["a"] if m["b"] in ids else m["b"]
            v = db.execute(
                "select current_version from invoice where invoice_id=?", (keep,)
            ).fetchone()[0]
            if (keep, v) in ((m["a"], m["av"]), (m["b"], m["bv"])):
                continue
            if not permitted(db, actor, other, now):
                raise Stale
            previous = freeze(db, other)
            db.execute(
                "update match_case set state='RESOLVED' where case_id=?", (m["case_id"],)
            )
            x, y = sorted([keep, other])
            ov = db.execute(
                "select current_version from invoice where invoice_id=?", (other,)
            ).fetchone()[0]
            new = opaque()
            if db.execute(
                "insert or ignore into match_case values(?,?,?,?,?,'OPEN')",
                (new, x, v if x == keep else ov, y, v if y == keep else ov),
            ).rowcount:
                refs = [
                    db.execute(
                        "select ref from validation_pass where invoice_id=? and version=? order by rowid desc limit 1",
                        (i, v if i == keep else ov),
                    ).fetchone()[0]
                    for i in (x, y)
                ]
                db.execute(
                    "insert into comparison values(?,?,?,'LINKED_DISPUTE',?)", (new, *refs, now)
                )
            db.execute(
                "update invoice set row_version=row_version+1 where invoice_id=?", (other,)
            )
            audit(
                db,
                s,
                actor,
                key,
                cid,
                "invoice",
                other,
                "match.carried",
                cmd.reason,
                freeze(db, other),
                other,
                ov,
                previous,
            )
    for i in ids:
        v = db.execute(
            "select current_version from invoice where invoice_id=?", (i,)
        ).fetchone()[0]
        if validation.open_cases(db, i, v):
            db.execute(
                "update invoice set workflow='PENDING_VERIFICATION' where invoice_id=? and workflow not in ('SUPERSEDED','CLOSED')",
                (i,),
            )
        elif not (merge and i == drop) and not incident and not paid[i]:
            r = approval.latest(db, (i, v))
            if r:
                approval.workflow(db, i, r["state"])
        db.execute("update invoice set row_version=row_version+1 where invoice_id=?", (i,))
        event = audit(
            db,
            s,
            actor,
            key,
            cid,
            "invoice",
            i,
            "match." + cmd.decision,
            cmd.reason,
            freeze(db, i),
            i,
            v,
            before[i],
        )
        if not validation.open_cases(db, i, v) and not (merge and i == drop):
            # A paused, unfinished turn keeps its immutable checkpoint and evidence.
            # Rebind its next request only across the exact match-only history.
            state = db.execute(
                """select a.run_id,a.context,r.checkpoint from agent_state a join run r using(run_id)
            join invoice_version iv on iv.invoice_id=a.invoice_id and iv.version=a.version
            where a.invoice_id=? and a.version=? and a.reason is null and iv.state='DRAFT'
            and a.validation_ref=?""",
                (i, v, records[i]["validation_ref"]),
            ).fetchone()
            if state:
                context = json.loads(state[1])
                base = context["row_version"]
                revision = db.execute(
                    "select row_version from invoice where invoice_id=?", (i,)
                ).fetchone()[0]
                changes = db.execute(
                    """select count(distinct json_extract(s.facts,'$.row_version')) from audit_event e join snapshot s on s.ref=e.after_ref
                where e.invoice_id=? and e.version=? and json_extract(s.facts,'$.row_version')>?
                and e.action in ('FUZZY_MATCH','POTENTIAL_REVISION','EXACT_BUSINESS_MATCH','match.carried','match.distinct','match.duplicate')""",
                    (i, v, base),
                ).fetchone()[0]
                if base + state[2] + changes == revision:
                    context["row_version"] = revision - state[2]
                    db.execute(
                        "update agent_state set context=? where run_id=?",
                        (json.dumps(context), state[0]),
                    )
        if incident and i == keep:
            open_task(db, i, incident, v, event)
    save(db, s, actor, key, cid, digest, "match", case, "match.resolved", cmd.reason, result)
    return result
