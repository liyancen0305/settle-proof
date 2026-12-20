"""Internal accounting. Usage events never mutate an invoice or advance a run."""

import json
import re
from datetime import date
from decimal import Decimal
from typing import Annotated

from pydantic import Field, model_validator

from acme.adapters.storage import opaque
from acme.application import budget, monthly
from acme.domain.records import Record

Count = Annotated[int, Field(ge=0, le=10**10)]
Price = Annotated[str, Field(pattern=r"^[0-9]{1,6}(\.[0-9]{1,12})?$")]


class Rates(Record):
    effective: date
    input_per_million: Price
    output_per_million: Price


class Usage(Record):
    input_tokens: Count | None = None
    output_tokens: Count | None = None
    cached_tokens: Count | None = None
    reasoning_tokens: Count | None = None
    fee_usd: Price | None = None

    @model_validator(mode="after")
    def inclusive(self):
        for sub, total in (
            (self.cached_tokens, self.input_tokens),
            (self.reasoning_tokens, self.output_tokens),
        ):
            if sub is not None and (total is None or sub > total):
                raise ValueError
        return self


def charge(usage, rates):
    if usage.fee_usd is not None:
        return "Reported", usage.fee_usd
    if rates and usage.input_tokens is not None and usage.output_tokens is not None:
        cost = (
            Decimal(rates.input_per_million) * usage.input_tokens
            + Decimal(rates.output_per_million) * usage.output_tokens
        ) / 1000000
        return "Estimated", format(cost, "f")
    return "Unknown", None


def audit(db, now, call, action, base):
    ref = db.execute(
        "select after_ref from audit_event where invoice_id=? and version=? order by event_id desc limit 1",
        (base["invoice_id"], base["version"]),
    ).fetchone()[0]
    return db.execute(
        """insert into audit_event(recorded_at,entity,subject,invoice_id,version,actor_kind,actor_id,action,reason,correlation_id,command_id,run_id,policy,before_ref,after_ref,mode,provenance,sensitivity)
    values(?,'usage',?,?,?,'System',?,?,?,?,?,?,?,?,?,'live',?,'internal')""",
        (
            now,
            call,
            base["invoice_id"],
            base["version"],
            base["actor_id"],
            action,
            action,
            base["correlation_id"],
            base["command_id"],
            base["run_id"],
            base["policy"],
            ref,
            ref,
            base["provenance"],
        ),
    ).lastrowid


def attempts(db, tid):
    return db.execute(
        """select a.*,o.status from call_usage a left join call_outcome o using(call_id)
    where turn_id=? order by attempt""",
        (tid,),
    ).fetchall()


def begin(db, coord, model, rates, mocked, reserve, size, limit):
    from acme.application.work import active

    previous = attempts(db, coord.tid)
    number = previous[-1]["attempt"] + 1 if previous else 1
    if lease := active.get():
        reserved = db.execute(
            "select attempts from work where event_id=?", (lease.job["event_id"],)
        ).fetchone()[0]
        if reserved < number:
            raise ValueError
        number = reserved
    if number > 3 or (previous and previous[-1]["status"] not in ("Timeout", "Transient")):
        raise ValueError
    call = opaque()
    ctx = coord.ctx
    minimum = size + limit + 1024
    ceiling = minimum if mocked else None
    # Only a bound explicitly attested for this model and experiment can
    # authorize unmocked attempts. Keep the existing unknown-bound stop.
    # Injected transports use their own conservative fixture ceiling.
    bound = getattr(reserve, "mock_token_bound" if mocked else "token_bound", None)
    if bound is not None:
        ceiling = bound(model, minimum)
        if type(ceiling) is not int or ceiling < minimum:
            raise budget.Exhausted
    coord.required_tokens = ceiling
    instant = coord.service._now()
    monthly.reserve(db, coord.service, ctx.invoice_id, call, ceiling, rates, instant)
    if reserve:
        reserve(db, ctx, call, size, limit)
    event = audit(
        db,
        instant,
        call,
        "usage.started",
        dict(
            invoice_id=ctx.invoice_id,
            version=ctx.version,
            actor_id=coord.actor,
            correlation_id=coord.cid,
            command_id=coord.key,
            run_id=ctx.run_id,
            policy=ctx.policy,
            provenance="Synthetic" if mocked else "Measured",
        ),
    )
    cause = (
        "retry"
        if previous
        else "repair"
        if coord.turn["repair"] or (lease and lease.job.get("operation"))
        else "initial"
    )
    db.execute(
        "insert into call_usage values(?,?,?,?,?,?,?)",
        (
            call,
            coord.tid,
            number,
            cause,
            model,
            rates.model_dump_json() if rates else None,
            event,
        ),
    )
    return call


def origin(db, call):
    return db.execute(
        "select e.*,a.rates from call_usage a join audit_event e using(event_id) where call_id=?",
        (call,),
    ).fetchone()


def finish(service, call, status, latency, ref, usage, http_status):
    with service.stores.write(accounting=True) as db:
        event = audit(db, service._now(), call, "usage." + status, origin(db, call))
        budget.reconcile(db, call, usage, str(event))
        db.execute(
            "insert into call_outcome values(?,?,?,?,?,?,?)",
            (call, status, http_status, latency, ref, usage.model_dump_json(), event),
        )


def settle(service, call, delivery, usage: Usage):
    """Trusted reconciliation only. No user command accepts charges."""
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", delivery):
        raise ValueError
    with service.stores.write() as db:
        existing = db.execute(
            "select * from call_settlement where call_id=? or delivery=?", (call, delivery)
        ).fetchone()
        if existing:
            if (existing["call_id"], existing["delivery"], existing["usage"]) != (
                call,
                delivery,
                usage.model_dump_json(),
            ):
                raise ValueError
            return False
        base = origin(db, call)
        if not base:
            raise ValueError
        row = db.execute("select usage from call_outcome where call_id=?", (call,)).fetchone()
        prior = Usage.model_validate_json(row[0]) if row else Usage()
        rates = Rates.model_validate_json(base["rates"]) if base["rates"] else None
        if prior == usage and prior.fee_usd is not None:
            return False
        merged = Usage.model_validate(prior.model_dump() | usage.model_dump(exclude_none=True))
        if any(
            v is not None and getattr(merged, k) != v for k, v in prior.model_dump().items()
        ) or (
            charge(merged, rates)[1] is None
            and (merged.input_tokens is None or merged.output_tokens is None)
        ):
            raise ValueError
        event = audit(db, service._now(), call, "usage.settled", base)
        budget.reconcile(db, call, merged, delivery)
        db.execute(
            "insert into call_settlement values(?,?,?,?)",
            (call, delivery, usage.model_dump_json(), event),
        )
        return True


def confirm_no_charge(service, call, proof):
    """Trusted provider confirmation of zero chargeable usage, never inferred from HTTP."""
    return settle(service, call, proof, Usage(input_tokens=0, output_tokens=0, fee_usd="0"))


def summary(db, invoice, version, cutoff):
    rows = db.execute(
        """select a.*,e.invoice_id,e.version,t.run_id,t.role,t.pass_number,t.repair,e.provenance,
    o.status,o.http_status,o.latency_ms,o.provider_ref,o.usage,s.usage as settled
    from call_usage a join agent_turn t using(turn_id) join audit_event e using(event_id)
    left join call_outcome o on o.call_id=a.call_id and o.event_id<=?
    left join call_settlement s on s.call_id=a.call_id and s.event_id<=?
    where e.invoice_id=? and e.version=? and a.event_id<=? order by a.event_id""",
        (cutoff, cutoff, invoice, version, cutoff),
    )
    details = []
    known = Decimal(0)
    complete = True
    for row in rows:
        item = dict(row)
        rates = Rates.model_validate_json(row["rates"]) if row["rates"] else None
        usage = Usage.model_validate_json(item.pop("usage") or "{}")
        if settled := item.pop("settled"):
            usage = Usage.model_validate(
                usage.model_dump()
                | Usage.model_validate_json(settled).model_dump(exclude_none=True)
            )
        source, fee = charge(usage, rates)
        if fee is None:
            complete = False
        else:
            known += Decimal(fee)
        item.update(
            status=row["status"] or "Pending",
            rates=json.loads(row["rates"]) if rates else None,
            **usage.model_dump(exclude={"fee_usd"}),
            fee_source=source,
            fee_usd=fee,
        )
        details.append(item)
    return dict(
        attempts=details,
        complete=complete,
        known_usd=format(known, "f"),
        total_usd=format(known, "f") if complete and details else None,
    )
