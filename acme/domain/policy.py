from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True, slots=True)
class DemoPolicy:
    revision: str = field(default="demo-policy-v1", init=False)
    l1_ceiling: int = field(default=100_000, init=False)
    l2_ceiling: int = field(default=1_000_000, init=False)

    def amount_floor(self, cents: int) -> Literal["L1", "L2", "L3"]:
        """Classification only. Grants no authority."""
        if type(cents) is not int or cents <= 0:
            raise ValueError("positive integer USD cents required")
        if cents <= self.l1_ceiling:
            return "L1"
        return "L2" if cents <= self.l2_ceiling else "L3"


def minimum_tier(
    policy: DemoPolicy, amount_minor: int, *, edited=False, exception=False
) -> int:
    """Read-only recommendation floor. Callers must still check eligibility."""
    return max(int(policy.amount_floor(amount_minor)[1]), 2 if edited or exception else 1)


@dataclass(frozen=True)
class Route:
    amount_floor: int | None
    effective: int | None
    policy: str
    obligations: tuple[str, ...]
    blockers: tuple[str, ...]
    reasons: tuple[str, ...]
    owner: str | None
    disposition: str
    buffer_days: int = 0
    automation_scope: str = "clean-reviewed-demo-L1"


def route(
    policy,
    cents,
    *,
    currency,
    sealed,
    beneficiary,
    confirmed,
    action,
    blockers=(),
    edited=False,
    exception=False,
    verified_exception=False,
    risk=1,
    automatic=True,
    thresholds=None,
):
    stops = list(blockers)
    reasons = []
    floor = None
    if type(cents) is int and cents > 0 and currency == "USD":
        floor = (
            minimum_tier(policy, cents)
            if thresholds is None
            else 1 + sum(cents > t for t in thresholds)
        )
        reasons.append(f"AMOUNT_L{floor}")
    else:
        stops.append("AMOUNT_UNVERIFIED")
    if policy != DemoPolicy():
        stops.append("UNKNOWN_POLICY")
    if not sealed:
        stops.append("UNSEALED")
    if not beneficiary:
        stops.append("PAYEE_VERIFICATION_REQUIRED")
    if not confirmed:
        stops.append("REVIEW_INCOMPLETE")
    if action != "recommend_approval":
        stops.append("AP_DISPOSITION_REQUIRED")
    if edited:
        reasons.append("HUMAN_EDIT")
    if exception:
        reasons.append("INVENTORY_EXCEPTION")
        if not verified_exception:
            stops.append("EXCEPTION_UNSUPPORTED")
    if risk not in (1, 2, 3):
        stops.append("UNKNOWN_RISK")
        risk = 1
    if risk > 1:
        reasons.append(f"RISK_L{risk}")
    if not automatic:
        reasons.append("MANUAL_SCOPE")
    level = max(risk, floor, 2 if edited or exception else 1) if floor else None
    steps = ("AP", "VP") if level == 3 else ("AP",) if level == 2 or not automatic else ()
    status = "NOT_STARTED" if stops else "WAIT_AP" if steps else "AUTO_APPROVED"
    return Route(
        floor,
        level,
        policy.revision,
        steps,
        tuple(dict.fromkeys(stops)),
        tuple(reasons),
        "AP" if stops or steps else None,
        status,
    )
