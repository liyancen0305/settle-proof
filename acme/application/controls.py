"""Append-only settings and incident decisions under the shared dispatch lock."""

import json
from hashlib import sha256
from typing import Annotated, Literal

from pydantic import Field, model_validator

from acme.adapters.storage import Stale, opaque
from acme.application import operations
from acme.application.service import Request, freeze, grant
from acme.domain.records import Key, Record

Reason = Annotated[str, Field(min_length=1, max_length=300, pattern=r"\S")]


class Business(Record):
    l1_ceiling: int = Field(default=100000, gt=0)
    l2_ceiling: int = Field(default=1000000, lt=2**63)
    sample_rate: int = Field(default=0, ge=0, le=10000)
    buffer_days: int = Field(default=0, ge=0, le=365)
    risk: int = Field(default=1, ge=1, le=3)
    exception_floor: int = Field(default=2, ge=2, le=3)
    pilot: Literal["Demo", "Assisted", "Limited", "Expanded"] = "Demo"
    cohort: Key = "none"

    @model_validator(mode="after")
    def ordered(self):
        if self.l1_ceiling >= self.l2_ceiling:
            raise ValueError
        return self


class Technical(Record):
    monthly_mode: Literal["Monitor", "Enforce"] = "Monitor"
    monthly_usd: str = Field(default="100.00", pattern=r"^[0-9]{1,9}(\.[0-9]{1,12})?$")
    sla_hours: int | None = Field(default=None, gt=0, le=8760)
    soft: int = Field(default=800000, gt=0)
    hard: int = Field(default=1000000, lt=2**63)

    @model_validator(mode="after")
    def ordered(self):
        if self.soft >= self.hard:
            raise ValueError
        return self


class Change(Record):
    area: Literal["business", "technical"]
    diff: dict[str, int | str]
    reason: Reason


class Pause(Record):
    reason: Reason


class Resume(Pause):
    evidence: Reason


class Review(Pause):
    proposal_id: Key
    verdict: Literal["approve", "reject"]
    area: Literal["business", "technical", "operate"]
    evidence: Reason | None = None


class Activate(Pause):
    area: Literal["business"] = "business"
    proposal_id: Key


COMMANDS = (Change, Pause, Review, Activate)


def history(db, area):
    return [
        json.loads(r[0])
        for r in db.execute("select data from control_log where area=? order by rowid", (area,))
    ]


def effective(db, area):
    if area == "operate":
        return max(
            (r["revision"] for r in history(db, area) if r["action"] == "pause"), default=0
        ), bool(db.execute("select paused from dispatch_control").fetchone()[0])
    rows = [r for r in history(db, area) if r["status"] == "ACTIVE"]
    if area == "technical" and rows:
        return len(rows), Technical.model_validate(rows[-1]["values"]).model_dump()
    return len(rows), rows[-1]["values"] if rows else (
        Business if area == "business" else Technical
    )().model_dump()


def read(s, actor, cid):
    from acme.application.service import error

    data = {}
    with s.stores.connect() as db, db:
        db.execute("begin")
        for area in ("business", "technical", "operate"):
            if grant(db, actor, area, "*", s._now()):
                rev, current = effective(db, area)
                rows = history(db, area)
                done = {r.get("proposal_id") for r in rows}
                for r in rows:
                    if r["id"] in done:
                        r["status"] = next(
                            d["status"]
                            for d in reversed(rows)
                            if d.get("proposal_id") == r["id"]
                        )
                    elif r["status"] == "PENDING":
                        r["pending"] = True
                        r["stale"] = r["base"] != rev or area == "operate" and not current
                data[area] = dict(revision=rev, current=current, history=rows)
                if area == "operate" and db.execute("pragma user_version").fetchone()[0] >= 18:
                    from acme.application.recovery import status

                    state = status(db)
                    data[area]["blocked"] = bool(state and state["blocked"])
    return data or error("DENIED", cid)


def authority_revision(db):
    return max(
        (
            r["revision"]
            for r in history(db, "business")
            if r["status"] == "ACTIVE" and r["action"] != "activate"
        ),
        default=0,
    )


def policy(db, canonical):
    if db.execute("pragma user_version").fetchone()[0] < 13:
        return []
    rows = [r for r in history(db, "business") if r["status"] == "ACTIVE"]
    if not any(r["action"] != "activate" for r in rows):
        return []
    start = db.execute(
        """with recursive family(id) as (select ? union select b.canonical_id from family
    join invoice a on a.canonical_id=id join ruling r on a.invoice_id in (r.survivor,r.retired)
    join invoice b on b.invoice_id in (r.survivor,r.retired))
    select min(revision) from inception join family on canonical_id=id""",
        (canonical,),
    ).fetchone()[0]
    # Calendar-only revisions leave the authorization basis unchanged.
    end = authority_revision(db)
    return ([Business().model_dump()] + [r["values"] for r in rows[:end]])[min(start, end) :]


def refresh(db, s, actor, key, cid):
    from acme.application import approval
    from acme.application.intake import MissingSource

    for i, v in db.execute("""select invoice_id,current_version from invoice i where workflow in
        ('AUTHORIZED','AWAITING_AUTHORIZATION') and not exists(select 1 from payment p where
        p.invoice_id=i.invoice_id and p.version=i.current_version and p.state not in ('PLANNED','RETRYABLE'))""").fetchall():
        r = approval.latest(db, (i, v))
        if not r:
            continue
        before = freeze(db, i)
        now = s._now()
        try:
            bundle = approval.bundle_for(db, s, (i, v), r["run_id"], now)
        except (Stale, MissingSource, ValueError):
            approval.transition(db, r, "INVALIDATED", "VERIFICATION_REQUIRED")
        else:
            approval.transition(db, r, "INVALIDATED", "POLICY_CHANGED")
            approval.open_round(db, bundle, now)
        db.execute("update invoice set row_version=row_version+1 where invoice_id=?", (i,))
        operations.audit(
            db,
            s,
            actor,
            key,
            cid,
            "invoice",
            i,
            "policy.revalidated",
            "POLICY_CHANGED",
            freeze(db, i),
            i,
            v,
            before,
        )


def execute(s, actor, cmd, rev, key, cid):
    Request(command_id=key, expected_revision=rev)
    area = getattr(cmd, "area", "operate")
    action = type(cmd).__name__.lower()
    digest = sha256(
        json.dumps([action, cmd.model_dump(), rev], sort_keys=True).encode()
    ).hexdigest()
    from contextlib import ExitStack

    from acme.application import recovery
    from acme.application.service import error

    with ExitStack() as stack, s.stores.write() as db:
        now = s._now()
        g = grant(db, actor, area, "*", now)
        if not g:
            return s._deny(db, actor, cid)
        if prior := operations.replay(db, actor, key, digest, cid):
            return prior
        base, current = effective(db, area)
        row = dict(
            id=opaque(),
            action=action,
            area=area,
            actor=actor,
            recorded=now,
            base=base,
            reason=cmd.reason,
            grant_id=g["grant_id"],
            grant_revision=g["revision"],
            status="PENDING",
            revision=base,
        )
        if area == "operate" and current and not base and type(cmd) is not Pause:
            raise Stale
        if base != rev:
            raise Stale
        if area == "operate" and type(cmd) is not Pause:
            bank = stack.enter_context(s.stores.connect("bank"))
            stack.enter_context(bank)
            bank.execute("begin immediate")
            recovery.verify(s, bank)
            state = recovery.status(db)
            if state and state["blocked"]:
                raise Stale
        if isinstance(cmd, Change):
            if not cmd.diff:
                raise ValueError
            if (
                set(cmd.diff) == {"beneficiary", "capability", "operation"}
                and area == "business"
            ):
                target, cap, op = (
                    cmd.diff[k] for k in ("beneficiary", "capability", "operation")
                )
                if target == actor:
                    return s._deny(db, actor, cid)
                if (
                    target not in ("approver", "editor", "vp", "manager")
                    or cap not in ("approve_ap", "approve_vp")
                    or op not in ("grant", "revoke")
                ):
                    raise ValueError
                old = grant(db, target, cap, "*", now)
                if bool(old) != (op == "revoke"):
                    raise ValueError
                row.update(
                    before={
                        "grant": old["grant_id"] if old else None,
                        "revision": old["revision"] if old else None,
                    },
                    values=current,
                    diff=cmd.diff,
                )
            else:
                model = Business if area == "business" else Technical
                values = model.model_validate(current | cmd.diff).model_dump()
                if values == current or "buffer_days" in cmd.diff and len(cmd.diff) > 1:
                    raise ValueError
                if values.get("pilot") == "Demo" and current.get("pilot") != "Demo":
                    raise ValueError
                row.update(
                    before={k: current[k] for k in cmd.diff}, values=values, diff=cmd.diff
                )
                if area == "technical" and set(cmd.diff) == {"sla_hours"}:
                    row.update(status="ACTIVE", revision=base + 1, effective=now)
        elif isinstance(cmd, Activate):
            from acme.application.schedule import calendar

            rows = history(db, area)
            proposal = next((r for r in rows if r["id"] == cmd.proposal_id), None)
            reviews = [r for r in rows if r.get("proposal_id") == cmd.proposal_id]
            if (
                not proposal
                or proposal["base"] != base
                or proposal["status"] != "PENDING"
                or set(proposal["diff"]) != {"buffer_days"}
                or len(reviews) != 1
                or reviews[0]["status"] != "PENDING_CALENDAR"
                or reviews[0]["base"] != base
                or proposal["values"]
                != Business.model_validate(current | proposal["diff"]).model_dump()
            ):
                raise Stale
            checker = reviews[0]
            if proposal["actor"] == checker["actor"]:
                return s._deny(db, actor, cid)
            for party in (proposal, checker):
                original = grant(db, party["actor"], area, "*", now, party["grant_id"])
                if not original or original["revision"] != party["grant_revision"]:
                    return s._deny(db, actor, cid)
            row.update(
                proposal_id=cmd.proposal_id,
                review_id=checker["id"],
                calendar=calendar(s.app.settings),
                status="ACTIVE",
                revision=base + 1,
                values=proposal["values"],
                effective=now,
            )
        elif isinstance(cmd, Review):
            rows = history(db, area)
            proposal = next((r for r in rows if r["id"] == cmd.proposal_id), None)
            if (
                not proposal
                or proposal["status"] != "PENDING"
                or proposal["base"] != rev
                or any(r.get("proposal_id") == cmd.proposal_id for r in rows)
            ):
                raise Stale
            maker = proposal["actor"]
            original = grant(db, maker, area, "*", now, proposal["grant_id"])
            diff = proposal.get("diff", {})
            if (
                not original
                or original["revision"] != proposal["grant_revision"]
                or actor in (maker, diff.get("beneficiary"))
            ):
                return s._deny(db, actor, cid)
            if cmd.evidence != proposal.get("evidence") or area == "operate" and not current:
                raise Stale
            row.update(proposal_id=cmd.proposal_id, status="REJECTED")
            if cmd.verdict == "approve":
                if area == "operate":
                    if state:
                        _, _, end, issues = recovery.inspect(s, db, bank, actor)
                        if issues or end != state["checked"] or proposal.get("coverage") != end:
                            return error("STALE", cid)
                    db.execute("update dispatch_control set paused=0")
                    row.update(status="RESUMED", effective=now)
                elif "buffer_days" in diff:
                    row.update(status="PENDING_CALENDAR")
                else:
                    if "beneficiary" in diff:
                        target, cap = diff["beneficiary"], diff["capability"]
                        old = grant(db, target, cap, "*", now)
                        if (old["grant_id"] if old else None) != proposal["before"]["grant"]:
                            raise Stale
                        if old:
                            if old["revision"] != proposal["before"]["revision"]:
                                raise Stale
                            db.execute(
                                "insert into revocation values(?,?,?,?)",
                                (old["grant_id"], old["revision"], now, cmd.reason),
                            )
                        else:
                            db.execute(
                                "insert into grant_record values(?,1,?,?,'*',?,null)",
                                (opaque(), target, cap, now),
                            )
                    row.update(
                        status="ACTIVE",
                        revision=base + 1,
                        values=proposal["values"],
                        effective=now,
                    )
        elif isinstance(cmd, Resume):
            if not current or not base:
                raise Stale
            row.update(evidence=cmd.evidence, coverage=state["checked"] if state else None)
        else:
            db.execute("update dispatch_control set paused=1")
            row.update(status="PAUSED", revision=rev + 1, effective=now)
        db.execute(
            "insert into control_log values(?,?,?,?)",
            (row["id"], area, action, json.dumps(row)),
        )
        if row["status"] == "ACTIVE" and area == "business" and not isinstance(cmd, Activate):
            refresh(db, s, actor, key, cid)
        operations.save(
            db,
            s,
            actor,
            key,
            cid,
            digest,
            "controls",
            row["id"],
            area + "." + action,
            cmd.reason,
            row,
        )
        return row
