"""Pilot-only assignment, independent response and audit frame."""

import json
from dataclasses import dataclass
from typing import Literal

from pydantic import Field, field_validator, model_validator

from acme.adapters.storage import opaque
from acme.application.intake import Upload
from acme.application.service import allowed, error
from acme.domain.records import Key, Record
from acme.evaluation.pilot import estimate, select


@dataclass(frozen=True)
class Deferred:
    upload: Upload


class Complete(Record):
    id: Key


class Sample(Record):
    pass


class Submit(Record):
    id: Key
    version: Literal[1]
    amount_minor: int = Field(gt=0, lt=2**63)
    currency: Literal["USD"]
    action: Literal["recommend_approval", "recommend_rejection", "hold"]
    level: Literal[1, 2, 3, None]
    reason: str = Field(min_length=1, max_length=500)
    evidence: Key

    @field_validator("version", "level", mode="before")
    @classmethod
    def integer_only(cls, value):
        if value is not None and type(value) is not int:
            raise ValueError
        return value

    @model_validator(mode="after")
    def coherent(self):
        if not self.reason.strip() or (self.action == "recommend_approval") != (
            self.level is not None
        ):
            raise ValueError
        return self


def access(db, actor, scope, now):
    cap = {"editor": "verify", "vp": "approve_vp", "auditor": "audit", "manager": "verify"}.get(
        actor
    )
    return cap and all(allowed(db, actor, k, scope, now) for k in ("read", "evidence", cap))


def one(db, sql, *params):
    row = db.execute(sql, params).fetchone()
    return row[0] if row else None


def pair(db, i):
    ai = one(db, "select candidate from frozen_case join ai_lock on source=id where id=?", i)
    human = one(db, "select answer from response where id=?", i)
    if not ai or not human:
        return None
    a, h = json.loads(ai), json.loads(human)
    fields = {k: [a[k], h[k]] for k in ("amount_minor", "currency") if a[k] != h[k]}
    decision = all(a[k] == h[k] for k in ("action", "level"))
    return dict(
        ai=a,
        human=h,
        field_differences=fields,
        fields_agree=not fields,
        decision_agrees=decision,
    )


def population(db, actor, now):
    for i, fmt in db.execute("select id,format from frozen_case order by id"):
        if access(db, actor, i, now):
            yield i, fmt, pair(db, i)


def execute(s, actor, cmd, rev, key, cid):
    if not isinstance(cmd, (Submit, Complete, Sample)):
        return error("DENIED", cid)
    cmd = type(cmd).model_validate(cmd)
    with s.stores.connect() as db, db:
        db.execute("begin immediate")
        now = s._now()
        i = getattr(cmd, "id", "*")
        if not access(db, actor, i, now):
            return error("DENIED", cid)
        if isinstance(cmd, Submit):
            source = one(
                db,
                "select source from assignment where id=? and reviewer=? and version=?",
                i,
                actor,
                cmd.version,
            )
            if not source:
                return error("DENIED", cid)
            if cmd.evidence != "source_" + source:
                return error("INVALID", cid)
            data = cmd.model_dump_json()
            prior = one(db, "select answer from response where request=?", key)
            if prior and prior != data:
                return error("CONFLICT", cid)
            if rev or not prior and one(db, "select 1 from response where id=?", i):
                return error("STALE", cid)
            if not prior:
                db.execute(
                    "insert into response values(?,?,?,?,?,?)", (i, actor, 1, data, now, key)
                )
            return dict(id=i, revision=1, status="Submitted")
        if isinstance(cmd, Complete) and actor == "manager":
            if not one(db, "select candidate from frozen_case where id=?", i):
                return error("MISSING", cid)
            prior = one(db, "select source from ai_lock where request=?", key)
            if prior and prior != i:
                return error("CONFLICT", cid)
            if rev or not prior and one(db, "select 1 from ai_lock where source=?", i):
                return error("STALE", cid)
            if not prior:
                db.execute("insert into ai_lock values(?,?,?)", (i, now, key))
            return dict(id=i)
        if isinstance(cmd, Sample) and actor == "auditor":
            if rev:
                return error("STALE", cid)
            existing = one(db, "select id from audit_frame")
            if existing:
                return dict(id=existing)
            cohort = [
                (i, f, p["fields_agree"] and p["decision_agrees"])
                for i, f, p in population(db, actor, now)
                if p
            ]
            if not cohort:
                return error("MISSING", cid)
            seed = 19074
            frame = select(cohort, seed)
            for group in frame:
                for source in group["selected"]:
                    db.execute(
                        "insert into assignment values(?,?,?,1)", (opaque(), source, "vp")
                    )
            identity = opaque()
            db.execute(
                "insert into audit_frame values(?,?,?,?,?)",
                (identity, seed, json.dumps(frame), now, key),
            )
            return dict(id=identity)
    return error("DENIED", cid)


def report(db, actor, now):
    rows = list(population(db, actor, now))
    result = dict(
        pilot="Shadow",
        policy="demo-policy-v1",
        model="Offline",
        cases=[dict(id=i, paired=bool(p)) for i, _, p in rows],
        paired=sum(bool(p) for _, _, p in rows),
        unpaired=sum(not p for _, _, p in rows),
    )
    frozen = db.execute("select id,seed,population from audit_frame").fetchone()
    if frozen:
        frame = json.loads(frozen[2])
        visible = {i for i, _, _ in rows}
        if any(set(g["ids"]) - visible for g in frame):
            return None
        included = {i for g in frame for i in g["ids"]}
        result["outside_frame"] = [i for i, _, p in rows if p and i not in included]
        labels = {}
        result["verified"] = []
        for i, data in db.execute(
            "select source,answer from assignment join response using(id) where assignment.reviewer='vp'"
        ):
            if i in visible:
                verdict = json.loads(data)
                ai = pair(db, i)["ai"]
                labels[i] = any(
                    ai[k] != verdict[k] for k in ("amount_minor", "currency", "action", "level")
                )
                result["verified"].append(
                    dict(
                        id=i,
                        ai_error=labels[i],
                        amount_minor=verdict["amount_minor"],
                        currency=verdict["currency"],
                    )
                )
        result.update(frame=frozen[0], seed=frozen[1], estimate=estimate(frame, labels))
    return result


def read(s, actor, scope, filters, cid):
    deny = error("DENIED", cid)
    if not isinstance(scope, str) or not isinstance(filters, dict):
        return deny
    with s.stores.connect() as db, db:
        db.execute("begin")
        now = s._now()
        if (
            scope == "workspace"
            and actor == "auditor"
            and filters == {"kind": "assessment_report"}
            and access(db, actor, "*", now)
        ):
            return report(db, actor, now) or deny
        if (
            filters == {"kind": "comparison"}
            and actor == "auditor"
            and access(db, actor, scope, now)
        ):
            p = pair(db, scope)
            if p:
                verdict = one(
                    db,
                    "select answer from assignment join response using(id) where source=? and assignment.reviewer='vp'",
                    scope,
                )
                original = one(db, "select original from assessment where id=?", scope)
                return dict(
                    p,
                    source=dict(
                        reference="source_" + scope, original=json.loads(original)["raw_text"]
                    ),
                    verdict=json.loads(verdict) if verdict else None,
                )
            return deny
        if actor not in ("vp", "editor"):
            return deny
        inbox = scope == "workspace" and filters == {"kind": "originals"}
        if not inbox and filters not in ({"kind": "original"}, {"kind": "assessment"}):
            return deny
        items = []
        for i, source, raw, facts, locked in db.execute(
            """select a.id,a.source,b.original,f.facts,r.id from assignment a join assessment b on b.id=a.source join frozen_case f on f.id=b.id left join response r on r.id=a.id where a.reviewer=? order by a.id""",
            (actor,),
        ):
            if not (inbox or scope == i) or not access(db, actor, i, now):
                continue
            item = dict(id=i, original=json.loads(raw)["raw_text"])
            if filters == {"kind": "original"}:
                return item
            item.update(
                json.loads(facts),
                evidence="source_" + source,
                version=1,
                revision=int(bool(locked)),
            )
            if not inbox:
                return item
            items.append(item)
        return items if inbox else deny
