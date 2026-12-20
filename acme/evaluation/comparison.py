"""Frozen experiment composition and atomic report publication."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from acme.application.bootstrap import PROJECT
from acme.evaluation.experiment import Source, observe
from acme.evaluation.manifest import DEFAULT, answer, check_root, digest, encode, freeze
from acme.evaluation.official import compare
from acme.evaluation.review import markdown, review
from acme.evaluation.scoring import ARMS, cell, identity, pairs


def evaluate(workspace, path=DEFAULT, *, live=False, transport=None, config=None):
    check_root(workspace)
    if workspace.absolute().is_relative_to(PROJECT / "data") or any(
        (p / ".acme-profile").exists() for p in (workspace, *workspace.absolute().parents)
    ):
        raise ValueError
    fingerprint, frozen, cases, labels = freeze(path)
    generation = uuid4().hex
    mode = "live" if live else "offline"
    folder = workspace / "reports"
    check_root(folder)
    folder.mkdir(parents=True, exist_ok=True)
    if live:
        from acme.evaluation.spend import authorize

        config = authorize(workspace, fingerprint, config, transport)
        if not any(
            config.reserve.permitted(case["digest"]) and not case["injection"]
            for case, *_ in cases
        ):
            raise ValueError("unauthorized inputs")
    elif transport or config:
        raise ValueError
    namespace = "transport-test" if transport else "evaluation"
    rows = []
    with TemporaryDirectory(dir=workspace) as tmp:
        for case, b, ext, expectation in cases:
            label = answer(case, labels)
            for arm in ARMS:
                settings = frozen["settings"].copy()
                if live:
                    settings["model"] = config.reserve.model
                source = Source(b, ext, case["pilot"], case["draw"], case["injection"])
                if live and (case["injection"] or not config.reserve.permitted(case["digest"])):
                    r = dict(
                        attempted=False,
                        completed=False,
                        reason="INJECTED" if case["injection"] else "INPUT_NOT_AUTHORIZED",
                        initial=None,
                        final=None,
                        system=None,
                        provider_calls=0,
                        cohort_eligible=None,
                    )
                else:
                    r = observe(Path(tmp), source, arm, config=config, transport=transport)
                    checks = r.pop("checks")
                    r["inventory_assertion"] = compare(expectation, checks)
                    r["inventory"] = [
                        {
                            k: x[k]
                            for k in (
                                "line",
                                "code",
                                "status",
                                "blocking",
                                "requested",
                                "available",
                            )
                            if k in x
                        }
                        for x in checks
                        if x.get("line") is not None
                    ]
                    r["obligation"] = r["workspace_id"]
                    r["inventory_expectation"] = expectation
                    r["inventory_reason"] = (
                        r["reason"] if r["inventory_assertion"] == "NOT_REACHED" else None
                    )
                r["provenance"] = (
                    "Transport test"
                    if transport
                    else "Synthetic"
                    if not live or case["injection"]
                    else "Measured"
                    if r["provider_calls"]
                    else "Unavailable"
                )
                r["workflow_outcome"] = {
                    k: r.get(k)
                    for k in (
                        "system",
                        "review",
                        "reason",
                        "fields",
                        "blocks",
                        "choices",
                        "payment",
                        "debits",
                        "eligible_for_dispatch",
                        "counterfactual",
                    )
                }
                for phase in ("initial", "final"):
                    proposal = r.get(phase)
                    r["workflow_outcome"][phase] = (
                        {
                            k: proposal[k]
                            for k in ("action", "level", "amount_minor", "pass_number")
                        }
                        if proposal
                        else None
                    )
                r["missing_reason"] = None if r.get("final") else r["reason"]
                rows.append(
                    dict(
                        **case,
                        arm=arm,
                        generation=generation,
                        manifest=fingerprint,
                        mode=mode,
                        double=bool(transport),
                        settings=settings,
                        label=label,
                        order=len(rows),
                        **r,
                    )
                )
    if not rows:
        raise ValueError
    return publish(folder, namespace, mode, frozen, rows)


def publish(folder, namespace, mode, frozen, rows):
    meta = {k: rows[0][k] for k in ("manifest", "generation")}
    matched = pairs(rows)
    cells = {a: cell([r for r in rows if r["arm"] == a], matched) for a in ARMS}
    summary = dict(
        meta,
        mode=mode,
        source_revision=None,
        contract=frozen,
        cells=cells,
        paired=matched,
        review=review(rows),
        evidence="Transport test"
        if namespace != "evaluation"
        else "Workflow assertions"
        if mode == "offline"
        else "Measured",
        complete=all(x["status"] == "COMPLETE" for x in cells.values())
        and bool(matched["ABC"]["count"]),
        budget_truncated=any(r["reason"] == "BUDGET_HOLD" for r in rows),
    )
    index = dict(meta, cells={}, summary=f"{mode}/summary.json")
    for m in ("offline", "live"):
        index["cells"][m] = (
            cells
            if m == mode and namespace == "evaluation"
            else {
                a: dict(
                    status="NOT_RUN",
                    reason="No matching measured run",
                    eligible=len(rows) // 3,
                    attempted=0,
                    completed=0,
                    failed=0,
                    missing=len(rows) // 3,
                    unscored=len(rows) // 3,
                    paired=0,
                )
                for a in ARMS
            }
        )
    run = folder / (namespace + "-" + meta["generation"])
    target = run / mode
    target.mkdir(parents=True)
    lines = [
        "# Acme Payables · " + summary["evidence"],
        "",
        f"Generation {meta['generation']}",
        f"Manifest {meta['manifest']}",
        "",
        "Offline tests demonstrate workflow behavior only. Null rates mean N/A. Costs include failed attempts.",
        "",
        "| Arm | Attempts | Completed | Failed | Paired | Known USD | Unknown fees | P95 ns |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for a, c in cells.items():
        lines.append(
            "| "
            + " | ".join(
                map(
                    str,
                    [
                        a,
                        *[
                            c[k]
                            for k in (
                                "attempted",
                                "completed",
                                "failed",
                                "paired",
                                "known_usd",
                                "unknown_fees",
                                "p95_ns",
                            )
                        ],
                    ],
                )
            )
            + " |"
        )
    for group, m in matched.items():
        lines.extend(
            [
                "",
                f"**{group}** {m['count']} matched, workflow difference {m['workflow_delta'] if m['workflow_delta'] is not None else 'N/A'}",
            ]
        )
    lines += [
        "",
        "## Decision and control checks",
        "",
        "Fractions show successful checks or events over the applicable population. The exclusions appear in summary.json. Injected cases have separate checks.",
        "",
        "| Measure | A | B | C |",
        "|---|---|---|---|",
    ]
    for key, item in cells["A"]["workflow_assertions"].items():
        if not isinstance(item, dict):
            continue
        values = []
        for arm in ARMS:
            metric = cells[arm]["workflow_assertions"][key]
            values.append(
                f"{metric['numerator']}/{metric['denominator']}"
                if metric["denominator"]
                else "N/A"
            )
        lines.append("| " + key.replace("_", " ") + " | " + " | ".join(values) + " |")
    lines += [
        "",
        "## Verified trials",
        "",
        "| Case | Trial | Arm | Proposal | Common policy | Actual outcome | Debits |",
        "|---|---|---|---|---|---|---|",
    ]
    for row in rows:
        if row["label"]:
            proposal = row.get("final") or {}
            policy = row.get("counterfactual") or {}
            lines.append(
                f"| {row['case_id']}{' (injected)' if row['injection'] else ''} | {row['trial']} | {row['arm']} | {proposal.get('action', 'N/A')} {proposal.get('level') or ''} | {policy.get('outcome', 'N/A')} | {row['system'] or row['reason']} | {row.get('debits', 'N/A')} |"
            )
    lines += [
        "",
        "See summary.json for exact cohorts, exclusions and control rates. Cases include independent labels where verified.",
    ]
    lines += markdown(summary["review"])
    files = {
        "summary.json": json.dumps(summary, indent=2, allow_nan=False) + "\n",
        "cases.jsonl": "".join(encode(r) + "\n" for r in rows),
        "report.md": "\n".join(lines) + "\n",
    }
    # Bind ordered run identities separately from the mutable case-file checksum.
    index["run_identity_digest"] = run_identity_digest(rows)
    index["digests"] = {}
    for name, data in files.items():
        (target / name).write_text(data)
        index["digests"][name] = digest(data.encode())
    (run / "index.json").write_text(json.dumps(index, indent=2) + "\n")
    link = folder / ("." + meta["generation"])
    link.symlink_to(run.name, target_is_directory=True)
    os.replace(link, folder / namespace)
    return dict(
        meta,
        index=f"reports/{namespace}/index.json",
        report=f"reports/{namespace}/{mode}/report.md",
        archive="reports/" + run.name,
        summary=f"reports/{namespace}/{mode}/summary.json",
        cases=f"reports/{namespace}/{mode}/cases.jsonl",
    )


def run_identity_digest(rows):
    keys = ("generation", "case_id", "version", "trial", "pilot", "arm", "run_id")
    return digest(encode([[r.get(k) for k in keys] for r in rows]).encode())


def read_demo(root):
    """Verify one published offline generation without credentials or execution."""
    index = json.loads((root / "index.json").read_bytes())
    target = root / "offline"
    files = {k: (target / k).read_bytes() for k in ("summary.json", "cases.jsonl", "report.md")}
    if {k: digest(b) for k, b in files.items()} != index["digests"]:
        raise ValueError
    summary = json.loads(files["summary.json"])
    rows = [json.loads(line) for line in files["cases.jsonl"].splitlines()]
    if (
        not rows
        or (
            "run_identity_digest" in index
            and index["run_identity_digest"] != run_identity_digest(rows)
        )
        or any(r[k] != index[k] for r in [summary, *rows] for k in ("manifest", "generation"))
        or any(r["mode"] != "offline" or r["double"] or r["provider_calls"] for r in rows)
    ):
        raise ValueError
    contract = summary["contract"]
    from acme.evaluation.manifest import ROOT

    labels = json.loads((ROOT / "labels.json").read_bytes())["answers"]
    if (
        digest(encode(contract).encode()) != index["manifest"]
        or digest(encode(labels).encode()) != contract["labels"]
        or summary["mode"] != "offline"
        or index["generation"].encode() not in files["report.md"]
    ):
        raise ValueError
    expected = {identity(c): c for c in contract["cases"]}
    if len(expected) * 3 != len(rows) or len(
        {(c["digest"], c["trial"]) for c in expected.values()}
    ) != len(expected):
        raise ValueError
    for r in rows:
        c = expected.get(identity(r))
        if (
            not c
            or r["arm"] not in tuple(ARMS)
            or any(r[k] != v for k, v in c.items())
            or r["settings"] != contract["settings"]
            or r["label"] != answer(c, labels)
            or r.get("calls")
            or (r["completed"] and not r["attempted"])
        ):
            raise ValueError
    matched = pairs(rows)
    counts = {}
    for arm in ARMS:
        group = [r for r in rows if r["arm"] == arm]
        counts[arm] = sum(r["attempted"] for r in group)
        if (
            not counts[arm]
            or cell(group, matched) != summary["cells"][arm]
            or index["cells"]["offline"][arm] != summary["cells"][arm]
            or index["cells"]["live"][arm]["status"] != "NOT_RUN"
            or index["cells"]["live"][arm]["attempted"]
        ):
            raise ValueError
    if (
        not matched["ABC"]["count"]
        or matched != summary["paired"]
        or ("review" in summary and review(rows) != summary["review"])
        or len({(identity(r), r["arm"]) for r in rows}) != len(rows)
    ):
        raise ValueError
    return dict(
        attempted=counts,
        matched=matched["ABC"]["count"],
        generation=index["generation"],
        live={a: "NOT_RUN" for a in ARMS},
    )
