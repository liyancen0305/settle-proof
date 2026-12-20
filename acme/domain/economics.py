"""USD economics. Each invocation owns one observation population."""

from decimal import Decimal as D
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


def unique_calls(calls):
    seen = {}
    for index, c in enumerate(calls):
        key = c.get("call_id") or index
        if key in seen and seen[key] != c:
            raise ValueError("Conflicting attempt")
        seen[key] = c
    return list(seen.values())


def cost(cohort, calls, work, infrastructure, verified, *, frame=None):
    ids = set(cohort)
    attempts = unique_calls(calls)
    unknown = sum(c.get("fee_usd") is None for c in attempts)
    fees = sum((D(c["fee_usd"]) for c in attempts if c.get("fee_usd") is not None), D(0))
    entries = {e["source_id"]: e for e in work}
    if (
        not set(infrastructure) <= ids
        or not set(verified) <= ids
        or any(e["invoice_id"] not in ids for e in entries.values())
    ):
        raise ValueError("Mixed cohorts")
    infra = sum(infrastructure.values(), D(0))
    labor = (
        sum(
            (
                D(e["minutes"]) * D(e["hourly_usd"])
                for e in entries.values()
                if e.get("hourly_usd") is not None
            ),
            D(0),
        )
        / 60
    )
    missing = []
    if not ids:
        missing.append("Empty cohort")
    if unknown:
        missing.append("Unpriced attempts")
    if ids - set(infrastructure):
        missing.append("Infrastructure allocation")
    if ids - {e["invoice_id"] for e in entries.values()}:
        missing.append("Approved minutes")
    if any(e.get("hourly_usd") is None for e in entries.values()):
        missing.append("Hourly rates")
    known = fees + infra + labor
    count = sum(v in ("paid", "rejected") for v in verified.values())
    denominator = count
    uncertainty = None
    if frame is not None:
        from acme.evaluation.pilot import estimate

        population = [i for g in frame for i in g["ids"]]
        if (
            len(set(population)) != len(population)
            or not set(population) <= ids
            or any(
                g["population"] != len(g["ids"])
                or len(set(g["selected"])) != g["sample"]
                or not set(g["selected"]) <= set(g["ids"])
                for g in frame
            )
        ):
            raise ValueError
        estimate_result = estimate(
            frame,
            {
                i: v in ("paid", "rejected")
                for i, v in verified.items()
                if v in ("paid", "rejected", "incorrect")
            },
        )
        uncertainty = estimate_result["rate_standard_error"]
        denominator = estimate_result["estimated_errors"] if uncertainty is not None else None
    return dict(
        currency="USD",
        obligations=len(ids),
        attempts=len(attempts),
        unpriced=unknown,
        fees_usd=str(fees),
        labor_usd=str(labor)
        if any(e.get("hourly_usd") is not None for e in entries.values())
        else None,
        infrastructure_usd=str(infra) if infrastructure else None,
        known_usd=str(known),
        estimated_total_usd=None if missing else str(known),
        missing=missing,
        verified_correct=count,
        closure_denominator=denominator,
        rate_standard_error=uncertainty,
        unit_cost_usd=str(known / D(str(denominator))) if denominator and not missing else None,
        unit_reason=", ".join(missing)
        or (None if denominator else "No defensible verified denominator"),
    )


Money = Annotated[D, Field(ge=0, max_digits=14, decimal_places=2)]
Rate = Annotated[D, Field(ge=0, le=100, decimal_places=4)]
Growth = Annotated[D, Field(ge=-100, le=1000, decimal_places=4)]


class Scenario(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_default=True)
    currency: Literal["USD"] = "USD"
    horizon_months: int = Field(ge=1, le=120)
    duplicate_usd: Money
    duplicate_pct: Rate
    other_exclusive_usd: Money = 0
    other_pct: Rate = 0
    unallocated_usd: Money | None = None
    implementation_usd: Money
    incremental_operations_usd: Money = 0
    invoices: int | None = Field(None, ge=0, le=10**9)
    business_growth_pct: Growth | None = None
    invoice_growth_pct: Growth | None = None
    hourly_usd: Money | None = None
    batch_extra_usd: Money | None = None
    batch_saved_minutes: Money | None = None
    before_minutes_each: Money | None = None
    after_minutes_each: Money | None = None
    available_hours: Money | None = None

    @model_validator(mode="before")
    @classmethod
    def numeric(cls, values):
        if isinstance(values, dict):
            values = {k: v for k, v in values.items() if v != ""}
        if not isinstance(values, dict) or any(isinstance(v, bool) for v in values.values()):
            raise ValueError
        return values

    def preview(self):
        base = self.duplicate_usd + self.other_exclusive_usd
        gross = (
            self.duplicate_usd * self.duplicate_pct + self.other_exclusive_usd * self.other_pct
        ) / 100
        spend = self.implementation_usd + self.incremental_operations_usd
        volume = (
            self.invoices * (1 + self.invoice_growth_pct / 100)
            if self.invoices is not None and self.invoice_growth_pct is not None
            else None
        )

        def hours(minutes):
            return volume * minutes / 60 if volume is not None and minutes is not None else None

        before, after = hours(self.before_minutes_each), hours(self.after_minutes_each)
        capacity = self.available_hours
        fee = self.batch_extra_usd
        rate = self.hourly_usd
        saved = self.batch_saved_minutes
        values = dict(
            covered_usd=base,
            unallocated_usd=self.unallocated_usd,
            gross_usd=gross,
            incremental_usd=spend,
            net_usd=gross - spend,
            roi_pct=100 * (gross - spend) / spend if spend else None,
            break_even_pct=100 * spend / base if base else None,
            forecast_invoices=volume,
            before_hours=before,
            after_hours=after,
            available_hours=capacity,
            potential_hiring_hours_avoided=max(
                0, max(0, before - capacity) - max(0, after - capacity)
            )
            if None not in (before, after, capacity)
            else None,
            batch_break_even_minutes=60 * fee / rate if rate and fee is not None else None,
            batch_net_capacity_usd=saved * rate / 60 - fee
            if None not in (saved, rate, fee)
            else None,
        )
        return dict(
            method="Estimated · private assumptions v1 · no realized savings",
            horizon_months=self.horizon_months,
            infeasible=spend > base if base else None,
            **{k: format(v, "f") if v is not None else None for k, v in values.items()},
        )
