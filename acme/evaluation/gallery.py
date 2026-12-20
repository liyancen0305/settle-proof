"""F77 offline publisher. Only reviewed labels, enums, dates, integers and IDs leave the workspace."""

import argparse
import json
import re
from collections import Counter
from hashlib import sha256
from pathlib import Path

from acme.evaluation.official import MANIFEST, compare, read_receipt
from acme.evaluation.samples import check_root
from acme.projections.receipt import STOCK

START = "<!-- Acme gallery v1 -->"
END = "<!-- End Acme gallery -->"
HEADER = """| Case | Objective | Expectation | Observation | Mode | Result |
|---|---|---|---|---|---|"""
CODES = (
    set(
        """INVALID_FILE NOT_AN_INVOICE NEEDS_MANUAL_REVIEW UNASSESSED CURRENCY_REQUIRED DUE_DATE_REQUIRED INVALID_QUANTITY INVALID_TOTAL ISSUE_DATE_REQUIRED ITEM_MISSING LINE_MISMATCH MISSING_AP_DECISION NOT_CREATED NOT_REACHED NOT_STARTED PAYEE_VERIFICATION_REQUIRED PROMPT_INJECTION SOURCE_CONFLICT STOCK_SHORT SUPPLIER_REQUIRED UNSUPPORTED_DATE_FORMAT WAIT_AP ZERO_STOCK confirmed PENDING_VERIFICATION APPROVED PLANNED PAID REJECTED WAIT_VP FAILED NOT_APPLICABLE COST_UNKNOWN PASS FAIL UNSPECIFIED""".split()
    )
    | STOCK
)


def label(value):
    return value if value in CODES else "withheld"


def identity(value):
    if not re.fullmatch("[0-9a-f]{32}", value):
        raise ValueError("unsafe identifier")
    return value


def number(value):
    if type(value) is not int:
        raise ValueError("expected integer")
    return value


def amount(value):
    if value is None:
        return "unknown"
    n = number(value)
    return ("-" if n < 0 else "") + f"${abs(n) // 100:,}.{abs(n) % 100:02d}"


def date(value):
    return (
        value[:10] if value and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value[:10]) else "—"
    )


def md(text):
    return re.sub(r"([^a-zA-Z0-9 ,.-])", lambda m: f"&#{ord(m[0])};", text)


def render(r, case, origin):
    o, h, p, a = r.overview, r.review, r.payment, r.approval
    ids = f"Receipt `{identity(r.receipt_id)}` · Event {number(r.cutoff)}"
    if not o["invoice_id"]:
        return (
            f"# Intake evidence · {case}\n\n{origin} · Offline · {ids}\n\nItem `{identity(o['item_id'])}` · {label(o['disposition'])} · No invoice created. Validation not reached. Source details withheld.\n",
            "Intake stopped · " + label(o["disposition"]),
        )
    checks = r.validation["checks"]
    lines = []
    for c in checks:
        if c["code"] in STOCK:
            q = c.get("requested")
            available = c.get("available")
            lines.append(
                f"Line {number(c['line'])} · {label(c['code'])} · {label(c['status'])} · requested {int(q) if q is not None else 'unknown'} · available {number(available) if available is not None else 'unknown'}"
            )
    totals = Counter(label(c["status"]) for c in checks)
    issues = ", ".join(map(label, o["reason_codes"])) or "No holds recorded"
    observed = label(o["disposition"])
    if lines:
        observed += " · " + ", ".join(
            dict.fromkeys(label(c["code"]) for c in checks if c["code"] in STOCK)
        )
    missed = [c["cause"] for c in checks if c["status"] == "NOT_REACHED"]
    causes = ", ".join(
        dict.fromkeys(
            reason
            if reason
            in (
                "incomplete prices, quantities, components or payable",
                "invalid item or quantity",
            )
            else "reason withheld"
            for reason in missed
        )
    )
    change = h.get("discrepancy")
    correction = ""
    if change:
        correction = f"Independent AI Reviewer challenged the draft **{amount(change['before'])}**. Verified **{amount(change['after'])}** · source read `{identity(change['source_read_id'])}`. Only the verified amount establishes the tier."
    route = " → ".join(
        f"L{number(h[key]['level'])}"
        for key in ("initial", "final")
        if h.get(key) and h[key].get("level")
    )
    decisions = " then ".join(
        d["step"] + " " + d["outcome"]
        for d in a.get("decisions", [])
        if d["step"] in ("AP", "VP") and d["outcome"] in ("approve", "reject", "return")
    )
    actual = (
        (p.get("last_observation") or {}).get("settled_at") if p["state"] == "PAID" else None
    )
    run = identity(r.run_id) if r.run_id else "not started"
    m = r.processing
    return (
        f"""# Decision Receipt · {case}

{origin} · Offline · Synthetic actors · {ids}

Invoice `{identity(o["invoice_id"])}` · Version {number(o["version"])} · Run `{run}`

## Invoice Overview

**{amount(o.get("amount_minor"))}** · Issued {date(o.get("issue_date"))} · Due {date(o.get("due_date"))}

Approval Status **{label(a["state"])}** · Payment Status **{label(p["state"])}**

## Extraction & Evidence

{len(r.source.get("anchors", []))} field observations. Supplier, source values, private links, payment identifiers and free text omitted for privacy.

## Validation Summary

{", ".join(f"{k} {v}" for k, v in sorted(totals.items())) or "Not reached"} · {issues}{" · Checks not reached due to " + causes if causes else ""}

{chr(10).join("- " + s for s in lines) or "No stock observation."}

## AI Review & Self-Correction

{label(h["critique"])}{" · " + label(h.get("reason")) if h["critique"] == "NOT_REACHED" else ""} · Recommendation {route or "unavailable"} · Enforced {label(o["disposition"])}

{correction or "No amount correction recorded."}

## Approval & Authorization

Required {"L" + str(number(a["effective"])) if a.get("effective") else "tier not established"} · {decisions or "No human decision recorded"}

## Payment Summary

Simulated Payment · {label(p["state"])} · Scheduled {date(p.get("target_date"))} · Actual {date(actual)} · Attempts {number(p["attempts"]) if "attempts" in p else "N/A"}

## Processing Summary

Offline · {number(m["provider_calls"])} provider calls · AI Inference Cost {label(m["cost_reason"])} · AI processing time unknown · Human interventions {number(m["human_interventions"]) if "human_interventions" in m else "unknown"}
""",
        observed,
    )


def publish(index, extended, root):
    for path in (index, extended, root / "README.md", root / "docs/gallery"):
        check_root(path)
    data = json.loads(index.read_bytes())
    if data["manifest_sha256"] != sha256(MANIFEST.read_bytes()).hexdigest():
        raise ValueError("manifest mismatch")
    pages = {}
    rows = {row["path"]: row for row in data["rows"]}
    if len(rows) != len(data["rows"]):
        raise ValueError("duplicate case")
    tables = ["## Official", "", HEADER]

    def add(case, key, objective, expected, r=None, result="Pending test", observation="Unrun"):
        link = case
        if r:
            if r.mode != "offline":
                raise ValueError("mode")
            name = f"{key}-offline-{identity(r.run_id or r.receipt_id)}-{number(r.cutoff)}.md"
            pages[name], observation = render(
                r, case, "Synthetic" if key.startswith("synthetic") else "Case Provided"
            )
            link = f"[{case}]({name})"
        tables.append(
            f"| {link} | {objective} | {md(expected)} | {observation} | Offline | {result} |"
        )

    for n, fixture in enumerate(json.loads(MANIFEST.read_bytes())["files"], 1):
        row = rows.pop(fixture["path"], {})
        expected = fixture["expected_check"]
        args = (
            f"{n:02} · " + md(fixture["business_number"]),
            f"case-{n:02}-original",
            "Inventory and integrity",
            expected or "Unspecified",
        )
        if not row.get("receipt_ref"):
            cause = row.get("cause")
            add(
                *args,
                observation=cause
                if cause in ("SOURCE_CHANGED", "SOURCE_MISSING", "EXECUTION_FAILURE")
                else "Unrun",
            )
            continue
        r = read_receipt(index.parent, row)
        if (
            row["sha256"],
            row["expected_check"],
            row["variant"],
            row["receipt_id"],
            row["observed_checks"],
            row["disposition"],
            row["mode"],
            row["workspace_id"],
            row["approval_status"],
            row["payment_status"],
            row["reason_codes"],
            row["critique"],
        ) != (
            fixture["sha256"],
            expected,
            "original",
            r.receipt_id,
            r.validation["checks"],
            r.overview["disposition"],
            r.mode,
            r.workspace_id,
            r.approval["state"],
            r.payment["state"],
            r.overview["reason_codes"],
            r.review["critique"],
        ):
            raise ValueError("result mismatch")
        result = compare(expected, r.validation["checks"]) if r.run_id else "NOT_REACHED"
        if r.overview.get("owner") == "IT" or (
            r.run_id and r.overview.get("business_number") != fixture["business_number"]
        ):
            result = "FAIL"
        if row["comparison"] == "FAIL":
            result = "FAIL"
        if result != row["comparison"]:
            raise ValueError("comparison mismatch")
        add(*args, r, result)
    if rows:
        tables.extend(["", "Unattested inputs omitted."])
    tables.extend(["", "## Extended", "", HEADER])
    records = [json.loads(line) for line in extended.read_text().splitlines()]
    featured = "index.md"
    lineage = None
    for event, state in (("future_plan", "PLANNED"), ("due", "PAID")):
        args = (
            "Synthetic · " + event.replace("_", " "),
            "synthetic-correction",
            "Missing zero",
            "L3 AP then VP, " + state,
        )
        selected = [x for x in records if x["event"] == event]
        if not selected:
            add(*args)
            continue
        (row,) = selected
        r = read_receipt(extended.parent, row | dict(cutoff=row["event_id"]))
        if (
            row["scenario"] != "correction"
            or row["receipt_id"] != r.receipt_id
            or row["payment_status"] != r.payment["state"]
            or row["mode"] != r.mode
            or row["variant"] != "correction"
            or row["workspace_id"] != r.workspace_id
            or row["approval_status"] != r.approval["state"]
            or row.get("payment_id") != r.payment.get("payment_id")
            or r.provenance["origin"] != "Synthetic"
        ):
            raise ValueError("wrong variant")
        key = (
            r.workspace_id,
            r.run_id,
            r.overview["invoice_id"],
            r.overview["version"],
            r.payment.get("payment_id"),
        )
        if lineage and key != lineage:
            raise ValueError("different correction runs")
        lineage = key
        ds = r.approval["decisions"]
        ok = (
            r.approval["state"] == "APPROVED"
            and r.review.get("review_complete")
            and (r.review.get("initial") or {}).get("amount_minor") == 150000
            and r.review["final"]["amount_minor"] == r.overview["amount_minor"] == 1500000
            and r.approval["effective"] == 3
            and [d["step"] for d in ds if d["outcome"] == "approve"] == ["AP", "VP"]
            and len({d["actor_id"] for d in ds}) == 2
            and r.payment["state"] == state
            and row["ledger_count"] == int(state == "PAID")
            and bool(r.payment.get("bank_reference")) == (state == "PAID")
            and bool((r.payment.get("last_observation") or {}).get("settled_at"))
            == (state == "PAID")
        )
        add(*args, r, "PASS" if ok else "FAIL")
        if event == "future_plan":
            featured = next(reversed(pages))
    content = "\n".join(tables) + "\n"
    pages["index.md"] = (
        "# Decision Receipt gallery\n\nOffline runs · Synthetic actors and simulated payments. Official results score only the stated checks. Private details omitted.\n\n"
        + content
    )
    readme = root / "README.md"
    original = readme.read_text() if readme.exists() else ""
    block = (
        START
        + f"\n\n[missing-zero]: docs/gallery/{featured}\n\n"
        + content.replace("](", "](docs/gallery/")
        + END
    )
    if START in original:
        before, tail = original.split(START)
        _, after = tail.split(END)
        updated = before + block + after
    else:
        updated = original + "\n" + block + "\n"
    folder = root / "docs/gallery"
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in pages.items():
        check_root(folder / name)
        (folder / name).write_text(text)
    readme.write_text(updated)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    for name in ("index", "extended", "root"):
        parser.add_argument(name, type=Path)
    publish(**vars(parser.parse_args()))
