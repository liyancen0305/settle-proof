"""USD exposure for paid attempts. All writes share the token transaction."""

from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal, localcontext
from zoneinfo import ZoneInfo

from acme.application import budget, controls, schedule


def period(service, instant):
    zone = schedule.calendar(service.app.settings)["zone"]
    start = (
        datetime.fromisoformat(instant)
        .astimezone(ZoneInfo(zone))
        .replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    )
    return start, (start + timedelta(days=32)).replace(day=1), zone


def summary(db, service, instant):
    from acme.application.usage import Rates, Usage, charge

    start, end, zone = period(service, instant)
    revision, policy = controls.effective(db, "technical")
    sources = Counter()
    unknown = 0
    settled = reserved = Decimal(0)
    with localcontext() as ctx:
        ctx.prec = 60
        for row in db.execute("""select m.period,m.maximum_fee,e.recorded_at,a.rates,o.usage,s.usage as late
        from call_usage a join audit_event e using(event_id) left join monthly m using(call_id)
        left join call_outcome o using(call_id) left join call_settlement s using(call_id)"""):
            if (
                row["period"] or period(service, row["recorded_at"])[0].isoformat()
            ) != start.isoformat():
                continue
            data = {}
            for part in (row["usage"], row["late"]):
                if part:
                    data.update(Usage.model_validate_json(part).model_dump(exclude_none=True))
            source, fee = charge(
                Usage(**data), Rates.model_validate_json(row["rates"]) if row["rates"] else None
            )
            sources[source] += 1
            if fee is not None:
                settled += Decimal(fee)
            elif row["maximum_fee"] is None:
                unknown += 1
            else:
                reserved += Decimal(row["maximum_fee"])
        remaining = Decimal(policy["monthly_usd"]) - settled - reserved
        return dict(
            month=start.strftime("%Y-%m"),
            start=start.isoformat(),
            end=end.isoformat(),
            zone=zone,
            currency="USD",
            revision=revision,
            mode=policy["monthly_mode"],
            enforced=policy["monthly_mode"] == "Enforce",
            maximum=policy["monthly_usd"],
            known_usd=format(settled, "f"),
            reserved=format(reserved, "f"),
            unresolved=unknown,
            remaining=None if unknown else format(remaining, "f"),
            sources=dict(sources),
            unknown=sources["Unknown"],
        )


def reserve(db, service, invoice, call, ceiling, rates, instant):
    if type(ceiling) is not int or not 0 < ceiling < 2**63:
        raise budget.Exhausted
    info = summary(db, service, instant)
    if db.execute("select 1 from monthly where zone<>? limit 1", (info["zone"],)).fetchone():
        raise budget.Exhausted
    with localcontext() as ctx:
        ctx.prec = 60
        bound = (
            max(Decimal(rates.input_per_million), Decimal(rates.output_per_million))
            * ceiling
            / 1000000
            if rates
            else None
        )
        if info["enforced"] and (
            bound is None or info["remaining"] is None or bound > Decimal(info["remaining"])
        ):
            raise budget.Exhausted
    budget.reserve(db, invoice, call, ceiling, service.limits)
    db.execute(
        "insert into monthly values(?,?,?,?,?,?)",
        (
            call,
            instant,
            info["start"],
            info["zone"],
            info["revision"],
            format(bound, "f") if bound is not None else None,
        ),
    )
