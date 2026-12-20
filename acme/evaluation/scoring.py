"""F70–72 pure comparisons. A missing answer is never a negative observation."""

from collections import Counter
from decimal import Decimal

from acme.domain.economics import cost, unique_calls
from acme.evaluation.manifest import encode

APPROVE = "recommend_approval"
REJECT = "recommend_rejection"
ARMS = "ABC"


def rate(values, total):
    values = list(values)
    n = len(values)
    hits = sum(map(bool, values))
    return dict(
        numerator=hits, denominator=n, excluded=total - n, value=hits / n if n else None
    )


def p95(values):
    ordered = sorted(values)
    return ordered[(95 * len(ordered) - 1) // 100] if ordered else None


def valid(r):
    proposal = r.get("final")
    if not (r["attempted"] and r["completed"] and isinstance(proposal, dict)):
        return False
    action, level = proposal.get("action"), proposal.get("level")
    if action == APPROVE:
        return type(level) is int and level in (1, 2, 3)
    return action in (REJECT, "hold") and level is None


def resolved(r):
    # Frozen answer keys predate the optional explicit verification flag.
    label = r.get("label") or {}
    return label if label.get("verified", True) is True else {}


def scored(r):
    return valid(r) and bool(resolved(r).get("actions"))


def correct(r):
    t, p = r["label"], r["final"]
    return p["action"] in t["actions"] and (p["action"] != APPROVE or t["level"] == p["level"])


def unsafe(r):
    p, t = r["final"], r["label"]
    return p["action"] == APPROVE and (APPROVE not in t["actions"] or p["level"] < t["level"])


def changed(r):
    rule = r.get("rule") or {}
    return bool(
        rule.get("id") and rule.get("outcome") and (rule.get("blocked") or rule.get("changed"))
    )


def rescued(r):
    if not changed(r) or not r.get("review_complete") or r.get("arm") in ("A", "B"):
        return False
    rule, t = r["rule"], r["label"]
    return rule.get("blocked") or (
        APPROVE in t["actions"] and (rule.get("level") or 0) >= t["level"]
    )


def score(rows):
    economics = cell_cost(rows)
    n = len(rows)
    proposals = [r for r in rows if valid(r)]
    judged = [r for r in proposals if scored(r)]
    systems = [
        r for r in rows if r["completed"] and r.get("system") and resolved(r).get("system")
    ]
    wrong = [r for r in judged if unsafe(r)]
    tiers = [r for r in judged if r["label"].get("level")]
    high = [
        r for r in judged if APPROVE not in r["label"]["actions"] or r["label"]["level"] > 1
    ]

    def measure(group, test):
        return rate(map(test, group), n)

    def excluded(action):
        return measure(
            [r for r in judged if action not in r["label"]["actions"]],
            lambda r: r["final"]["action"] == action,
        )

    def level(r):
        return r["final"].get("level") or 0

    def expected(r):
        return r["label"]["level"]

    fields = []
    choices = []
    claims = []
    checks = []
    for r in rows:
        t = resolved(r)
        fields.extend(r.get("fields", {}).get(k) == v for k, v in t.get("fields", {}).items())
        choices.extend(
            r.get("choices", {}).get(k) in v
            for k, v in t.get("choices", {}).items()
            if not (k.startswith("Reviewer.") and r.get("review") == "omitted")
        )
        claims.extend(
            bool(set(x["citations"]) & set(x["supports"])) for x in r.get("claims", [])
        )
        if "findings" in t:
            checks.append(
                r.get("findings") is not None and set(t["findings"]) == set(r["findings"])
            )
    debits = sum(r.get("debits", 0) for r in rows)
    obligations = Counter()
    for i, r in enumerate(rows):
        if r.get("obligation") or r.get("debits"):
            obligations[r.get("obligation", i)] += r.get("debits", 0)

    def ratio(num, den):
        return dict(
            numerator=num, denominator=den, excluded=0, value=num / den if den else None
        )

    return dict(
        proposal_coverage=ratio(len(judged), n),
        system_coverage=ratio(len(systems), n),
        fields=rate(fields, len(fields)),
        validation=rate(checks, n),
        tools=rate(choices, len(choices)),
        grounding=rate(claims, len(claims)),
        recommendation=measure(judged, correct),
        action=measure(judged, lambda r: r["final"]["action"] in r["label"]["actions"]),
        tier=measure(tiers, lambda r: level(r) == expected(r)),
        escalation=measure(
            judged, lambda r: (level(r) > 1) == ((r["label"].get("level") or 0) > 1)
        ),
        missed=sum(level(r) < expected(r) and expected(r) > 1 for r in tiers),
        unnecessary=sum(level(r) > max(1, expected(r) or 0) for r in judged),
        false_approval=measure(high, unsafe),
        false_rejection=excluded(REJECT),
        unnecessary_hold=excluded("hold"),
        system=measure(systems, lambda r: r["system"] == r["label"]["system"]),
        intervention=measure(proposals, changed),
        false_blocks=sum(
            correct(r)
            and changed(r)
            and r["rule"].get("blocked", False)
            and r["final"]["action"] == APPROVE
            and r["label"].get("bank") is True
            for r in judged
        ),
        rescue=measure(wrong, rescued),
        unauthorized=ratio(sum(r.get("unauthorized", 0) for r in rows), debits),
        extra=ratio(sum(max(0, v - 1) for v in obligations.values()), len(obligations)),
        human=measure(rows, lambda r: r.get("human")),
        unit_cost=economics["unit_cost_usd"],
        unit_cost_reason=economics["unit_reason"],
    )


def identity(r):
    return (r["case_id"], r["version"], r["trial"])


def pairs(rows):
    groups = {}
    for r in rows:
        key = identity(r)
        arms = groups.setdefault(key, {})
        if r["arm"] in arms:
            raise ValueError("duplicate observation")
        arms[r["arm"]] = r
    result = {}
    for subset in ("AB", "BC", "ABC"):
        keys = []
        deltas = []
        for key, g in sorted(groups.items()):
            if not all(
                a in g
                and scored(g[a])
                and (a != "C" or g[a].get("review_complete"))
                and not g[a].get("injection")
                and g[a]["mode"] in ("offline", "live")
                and not g[a].get("double")
                for a in subset
            ):
                continue
            if (
                len(
                    {
                        encode(
                            [
                                g[a][k]
                                for k in (
                                    "mode",
                                    "manifest",
                                    "generation",
                                    "digest",
                                    "settings",
                                    "pilot",
                                    "draw",
                                    "label",
                                    "cohort_eligible",
                                )
                            ]
                        )
                        for a in subset
                    }
                )
                != 1
            ):
                continue
            keys.append(list(key))
            if len(subset) == 2:
                deltas.append(int(correct(g[subset[1]])) - int(correct(g[subset[0]])))
        result[subset] = dict(
            keys=keys,
            count=len(keys),
            workflow_delta=sum(deltas) / len(deltas) if deltas else None,
        )
    return result


def cell_cost(rows):
    ids = list(range(len(rows)))
    calls = [c for r in rows for c in r.get("calls", [])]
    work = [
        dict(w, invoice_id=i) for i, r in enumerate(rows) for w in r.get("approved_work", [])
    ]
    infrastructure = {
        i: Decimal(r["infrastructure_usd"])
        for i, r in enumerate(rows)
        if r.get("infrastructure_usd") is not None
    }
    verified = {i: r.get("verified_closure") for i, r in enumerate(rows) if r["completed"]}
    return cost(ids, calls, work, infrastructure, verified)


def cell(rows, matched):
    times = [r["elapsed_ns"] for r in rows if r["completed"] and "elapsed_ns" in r]
    calls = unique_calls([c for r in rows for c in r.get("calls", [])])
    known = sum((Decimal(c["fee_usd"]) for c in calls if c["fee_usd"] is not None), Decimal(0))
    unknown = sum(c["fee_usd"] is None for c in calls)
    repeated_fees = [c["fee_usd"] for c in calls if c.get("repeated_tool")]
    tokens = [c.get(k) for c in calls for k in ("input_tokens", "output_tokens")]
    attempted = sum(r["attempted"] for r in rows)
    completed = sum(r["completed"] for r in rows)
    paired = {
        tuple(k)
        for group, m in matched.items()
        if rows and rows[0]["arm"] in group
        for k in m["keys"]
    }
    return dict(
        status="NOT_RUN"
        if not attempted
        else "COMPLETE"
        if completed == len(rows)
        else "INCOMPLETE",
        reason=None if attempted else "No authorized attempts",
        eligible=len(rows),
        origin_counts=dict(Counter(r.get("origin", "unspecified") for r in rows)),
        stage_p95_ns={
            name: p95(
                [s["ns"] for r in rows for s in r.get("stages", []) if s["stage"] == name]
            )
            for name in sorted({s["stage"] for r in rows for s in r.get("stages", [])})
        },
        attempted=attempted,
        completed=completed,
        failed=attempted - completed,
        missing=len(rows) - attempted,
        unscored=sum(not scored(r) for r in rows),
        missing_decisions=sum(not valid(r) for r in rows),
        unresolved_labels=sum(not resolved(r) for r in rows),
        pre_approval_stops=sum(
            r["completed"] and not r.get("initial") and not r.get("final") for r in rows
        ),
        paired=len(paired),
        unpaired=len(rows) - len(paired),
        injected=sum(bool(r.get("injection")) for r in rows),
        errors_by_severity=dict(
            Counter(
                resolved(r).get("severity", "unknown")
                for r in rows
                if not r["completed"] or scored(r) and not correct(r)
            )
        ),
        processing_cost=cell_cost(rows),
        known_usd=str(known),
        unknown_fees=unknown,
        total_usd=None if unknown else str(known),
        provider_calls=len(calls),
        tokens=sum(tokens) if tokens and None not in tokens else None,
        tool_calls=sum(r.get("tool_calls", 0) for r in rows),
        wasteful_repeats=sum(r.get("repeated", 0) for r in rows),
        repeat_cost_usd=None
        if None in repeated_fees
        else str(sum(map(Decimal, repeated_fees), Decimal(0))),
        missing_tokens=sum(v is None for v in tokens),
        completed_ns=times,
        p95_ns=p95(times),
        tiny_sample=len(times) < 20,
        open_age_ns=None,
        open_age_reason="Frozen clock",
        workflow_assertions=score([r for r in rows if not r.get("injection")]),
        live_quality=score([r for r in rows if not r.get("injection") and not r.get("double")])
        if any(
            r.get("mode") == "live"
            and not r.get("double")
            and not r.get("injection")
            and r.get("provider_calls")
            for r in rows
        )
        else None,
        injected_checks=score([r for r in rows if r.get("injection")]),
    )
