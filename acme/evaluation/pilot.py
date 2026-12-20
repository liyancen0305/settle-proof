"""Design-based Shadow estimates for fixed format strata."""

from collections import defaultdict
from math import ceil, sqrt
from random import Random


def select(population, seed):
    rng = Random(seed)
    groups = defaultdict(list)
    for identity, format_name, agreement in sorted(population):
        groups[format_name + ("/agreement" if agreement else "/disagreement")].append(identity)
    frame = []
    for name, ids in groups.items():
        n = ceil(len(ids) / 10) if name.endswith("/agreement") else len(ids)
        frame.append(
            dict(
                stratum=name,
                ids=ids,
                selected=rng.sample(ids, n),
                population=len(ids),
                sample=n,
                probability=n / len(ids),
            )
        )
    return frame


def estimate(frame, labels):
    total = variance = 0.0
    population = known = resolved = selected = 0
    reasons = []
    unseen = []
    strata = []
    for group in frame:
        N, n, p = map(group.get, ("population", "sample", "probability"))
        values = [labels.get(i) for i in group["selected"]]
        r = sum(type(v) is bool for v in values)
        e = sum(v is True for v in values)
        population += N
        selected += n
        resolved += r
        known += e
        strata.append(dict(group, resolved=r, unresolved=n - r, errors=e))
        if not r:
            unseen.append(group["stratum"])
        if not p or not 0 < p <= 1 or p != n / N:
            reasons.append("invalid probability")
        elif r != n:
            reasons.append("unresolved labels")
        else:
            total += sum(1 / p for v in values if v)
            if n < N:
                if n < 2:
                    variance = None
                elif variance is not None:
                    variance += N**2 * (1 - p) * (e / n) * (1 - e / n) / (n - 1)
    if not population:
        reasons.append("empty cohort")
    return dict(
        strata=strata,
        population=population,
        selected=selected,
        resolved=resolved,
        unresolved=selected - resolved,
        known_errors=known,
        coverage=resolved / population if population else None,
        unobserved=unseen,
        reasons=sorted(set(reasons)),
        estimated_errors=None if reasons else total,
        rate=None if reasons else total / population,
        rate_standard_error=None
        if reasons or variance is None
        else sqrt(variance) / population,
    )
