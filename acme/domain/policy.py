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
