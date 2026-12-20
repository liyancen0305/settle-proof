"""F73. One frozen C record contains both ends of a review."""

import json
from collections import Counter
from decimal import Decimal

from acme.evaluation.scoring import correct, rate, unsafe, valid


def incremental(row):
    calls = row.get("calls", [])
    if len(calls) != row.get("provider_calls", len(calls)) or any(
        not c.get("role") or c.get("pass_number") is None for c in calls
    ):
        return None
    costs = [c for c in calls if c["role"] == "Reviewer" or c["pass_number"] > 1]
    if (
        not costs
        or not any(c["role"] == "Reviewer" for c in costs)
        or any(c.get("fee_source") != "Reported" or c.get("fee_usd") is None for c in costs)
    ):
        return None
    return sum(Decimal(c["fee_usd"]) for c in costs)


def errors(label, p):
    row = dict(label=label, final=p)
    result = {}
    if not correct(row):
        result["decision"] = "Critical" if unsafe(row) else "Medium"
    if not p.get("evidence") or not p.get("grounded", True):
        result["evidence"] = "Low"
    for k, v in label.get("fields", {}).items():
        if p.get(k) != v:
            result[k] = "High" if k in ("amount_minor", "currency", "duplicate") else "Low"
    return result


def analyze(rows):
    counts = Counter(
        dict.fromkeys(("wrong_right", "right_wrong", "right_right", "wrong_wrong"), 0)
    )
    severity = {k: Counter() for k in ("introduced", "repaired", "unresolved")}
    stopped = []
    missing = []
    critical = []
    details = []
    unverified = []
    exposure = Counter()
    recovered = []
    missed = []
    costs = []
    seen = set()
    for r in rows:
        key = [r[k] for k in ("case_id", "version", "trial", "generation")]
        if tuple(key) in seen:
            raise ValueError("duplicate C decision")
        seen.add(tuple(key))
        info = dict(
            key=key, run=r.get("run_id"), cause=r.get("missing_reason") or r.get("reason")
        )
        stages = r.get("stages", [])
        if r.get("review") == "not_reached" or not any(
            s.get("role", s["stage"]) == "Reviewer" for s in stages
        ):
            stopped.append(info)
            continue
        label = r.get("label") or {}
        a, b = r.get("initial"), r.get("final")

        def usable(p, version=r["version"], run=info["run"]):
            return bool(
                p
                and p.get("version") == version
                and p.get("run_id", run) == run
                and (p.get("action") == "recommend_approval" or p.get("level") is None)
                and valid(dict(attempted=True, completed=True, final=p))
            )

        judged = (
            label.get("actions")
            and label.get("verified", True)
            and usable(a)
            and r.get("run_id")
        )
        before = errors(label, a) if judged else None
        complete = usable(b) and r.get("review_complete")
        after = errors(label, b) if judged and complete else None
        if not complete:
            missing.append(
                dict(
                    info,
                    initial_correct=None if before is None else not before,
                    severity=list((before or {}).values())
                    or [label.get("severity", "unknown").title()],
                )
            )
        if before is None:
            unverified.append(info)
            continue
        if before:
            if any(
                s.get("correction") or s.get("dispute") or s["stage"] == "Correction"
                for s in stages
            ):
                recovered.append(after == {})
            else:
                missed.append(info)
        old = set(before.items())
        new = set(after.items()) if complete else old
        for category, items in (
            ("introduced", new - old),
            ("repaired", old - new),
            ("unresolved", old & new),
        ):
            severity[category].update(v for _, v in items)
        if any(v == "Critical" for _, v in old | new):
            fields = label.get("fields", {})
            amount = fields.get("amount_minor")
            currency = fields.get("currency")
            if amount is not None and currency:
                exposure[currency] += amount
            critical.append(
                dict(
                    info,
                    rule=r.get("rule"),
                    amount_minor=amount,
                    currency=currency,
                    initial=before,
                    final=after,
                )
            )
        if not complete:
            continue
        outcome = ("wrong" if before else "right") + "_" + ("wrong" if after else "right")
        counts[outcome] += 1
        details.append(
            dict(
                info,
                outcome=outcome,
                initial=before,
                final=after,
                changes={
                    k: [a.get(k), b.get(k)]
                    for k in label.get("fields", {})
                    if a.get(k) != b.get(k)
                },
            )
        )
        costs.append(incremental(r))
    n = sum(counts.values())
    net = counts["wrong_right"] - counts["right_wrong"]
    attempted = len(rows) - len(stopped)
    return dict(
        pairs=n,
        transitions=counts,
        decisions=details,
        missed=missed,
        unverified=unverified,
        stopped=stopped,
        abstentions=missing,
        severity=severity,
        critical=critical,
        exposure_minor=exposure,
        recovery=rate(recovered, len(rows)),
        regression=rate(
            [
                d["outcome"] == "right_wrong"
                for d in details
                if d["outcome"].startswith("right")
            ],
            len(rows),
        ),
        incomplete=rate(
            [True] * len(missing) + [False] * (attempted - len(missing)), len(rows)
        ),
        net_points=100 * net / n if n else None,
        net_improvement=net > 0 if n else None,
        cost_per_net_usd=format(sum(costs) / net, "f")
        if net > 0 and None not in costs
        else None,
    )


def review(rows):
    groups = {"unassisted": [], "synthetic_probes": [], "transport_tests": []}
    for r in rows:
        if r["arm"] != "C" or r["mode"] == "replay":
            continue
        groups[
            "synthetic_probes"
            if r["injection"]
            else "transport_tests"
            if r["double"]
            else "unassisted"
        ].append(r)
    return {k: analyze(v) for k, v in groups.items()}


def markdown(groups):
    lines = [
        "",
        "## Within C · pre-policy decisions",
        "",
        "Only unassisted Live trials can inform inference quality. Offline results are workflow checks.",
    ]
    for name, d in groups.items():
        lines.extend(
            [
                "",
                "### " + name.replace("_", " ").title(),
                "",
                f"Pairs {d['pairs']} · stopped before critique {len(d['stopped'])} · missed {len(d['missed'])} · unverified or invalid initial {len(d['unverified'])}",
                "",
                " | ".join(
                    k.replace("_", " → ") + f" {v}" for k, v in d["transitions"].items()
                ),
            ]
        )
        for key in ("recovery", "regression", "incomplete"):
            m = d[key]
            lines.append(
                f"- {key} "
                + (f"{m['numerator']}/{m['denominator']}" if m["denominator"] else "N/A")
            )
        points = d["net_points"]
        lines.append(
            "- Net points "
            + (
                "N/A"
                if points is None
                else f"{points:+g}" + (" (no net improvement)" if points <= 0 else "")
            )
        )
        lines.append("- USD per net correction " + (d["cost_per_net_usd"] or "N/A"))
        for k in ("severity", "critical", "exposure_minor", "abstentions"):
            lines.append(f"- {k} `{json.dumps(d[k], sort_keys=True)}`")
    return lines
