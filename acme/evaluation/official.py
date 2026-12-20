"""Offline F76 comparison. Only the observer sees expectations."""

import json
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from acme.application.bootstrap import PROJECT, Settings
from acme.application.service import compose
from acme.application.synchronous import intake
from acme.evaluation.samples import attestations, check_root
from acme.evaluation.scenarios import clock
from acme.projections.receipt import STOCK, ReceiptSnapshot

MANIFEST = PROJECT / "data/official-manifest.json"
ORIGINALS = PROJECT / "data/invoices"


def compare(label, checks):
    rows = sorted((c for c in checks if c["code"] in STOCK), key=lambda c: c["line"])
    if label is None:
        return "UNSPECIFIED"
    if not rows:
        return "NOT_REACHED"
    if [c["line"] for c in rows] != sorted(
        {c["line"] for c in checks if c.get("line") is not None}
    ):
        return "NOT_REACHED"
    if any(
        c["status"] != "PASS"
        if c["code"] == "STOCK_OK"
        else c["status"] != "FAIL" or not c["blocking"]
        for c in rows
    ):
        return "FAIL"
    codes = [c["code"] for c in rows]
    match label:
        case "inventory pass":
            ok = all(c["code"] == "STOCK_OK" and not c["blocking"] for c in rows)
        case "GadgetX requested 20, available 5":
            ok = codes == ["STOCK_SHORT"] and (
                rows[0]["item"],
                rows[0]["requested"],
                rows[0]["available"],
            ) == ("GadgetX", 20, 5)
        case "FakeItem zero stock":
            ok = (
                codes == ["ZERO_STOCK"]
                and rows[0]["item"] == "FakeItem"
                and rows[0]["available"] == 0
            )
        case "missing SuperGizmo and MegaSprocket" | "missing WidgetC":
            wanted = (
                [(3, "WidgetC")]
                if label == "missing WidgetC"
                else [(1, "SuperGizmo"), (2, "MegaSprocket")]
            )
            ok = [
                (c["line"], c["item"])
                for c in rows
                if c["code"] == "ITEM_MISSING" and c["available"] is None
            ] == wanted
        case "negative quantity before aggregation":
            ok = (
                rows[0]["line"] == 1
                and codes[0] == "INVALID_QUANTITY"
                and rows[0]["requested"] == "-5"
            )
        case _:
            ok = False
    return "PASS" if ok else "FAIL"


def observe(root, name, data):
    app = compose(Settings(workspace=root), clock("2026-01-01"))
    return intake(app, name, BytesIO(data))[1]


def read_receipt(report, row):
    ref = Path(row["receipt_ref"])
    path = report / ref
    if ref.is_absolute() or not path.resolve().is_relative_to(report.resolve()):
        raise ValueError("unsafe receipt")
    check_root(path)
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != row["receipt_sha256"]:
        raise ValueError("changed receipt")
    r = ReceiptSnapshot.model_validate_json(raw)
    if (r.run_id, r.cutoff, r.overview["invoice_id"], r.overview["version"]) != (
        row["run_id"],
        row["cutoff"],
        row["invoice_id"],
        row["version"],
    ):
        raise ValueError("wrong receipt")
    return r


def run(workspace):
    check_root(workspace)
    check_root(ORIGINALS)
    check_root(workspace / "reports")
    if workspace.resolve().is_relative_to(ORIGINALS):
        raise ValueError
    expected = attestations(MANIFEST)
    manifest = json.loads(MANIFEST.read_bytes())
    report = workspace / "reports/official"
    if (workspace / "runs").exists() or (workspace / "runs").is_symlink():
        raise ValueError("fresh runs required")
    report.mkdir(mode=0o700, parents=True, exist_ok=False)
    (report / "receipts").mkdir()
    found = {
        p.relative_to(ORIGINALS).as_posix(): p
        for p in ORIGINALS.rglob("*")
        if p.is_symlink() or p.is_file()
    }
    issues = dict(
        missing=sorted(expected.keys() - found.keys()),
        unexpected=sorted(found.keys() - expected.keys()),
        changed=[],
    )
    rows = []
    index = dict(
        source_revision=manifest["source_revision"],
        manifest_sha256=sha256(MANIFEST.read_bytes()).hexdigest(),
        source_discrepancies=issues,
        official_count=len(found),
        synthetic_count=0,
        rows=rows,
    )
    for n, fixture in enumerate(manifest["files"], 1):
        name = fixture["path"]
        label = fixture["expected_check"]
        row = dict(
            path=name,
            sha256=fixture["sha256"],
            variant="original",
            mode="offline",
            format=fixture["format"],
            expected_check=label,
            business_number=fixture["business_number"],
            ambiguity=fixture["ambiguity"],
            observed_checks=[],
            comparison="NOT_REACHED",
            run_id=None,
            invoice_id=None,
            version=None,
            cutoff=None,
            disposition=None,
        )
        rows.append(row)
        if name not in found:
            row.update(cause="SOURCE_MISSING", failure_ref=f"case-{n}")
            continue
        path = found[name]
        try:
            check_root(path)
            if path.stat().st_size != expected[name][0]:
                raise ValueError
            data = path.read_bytes()
            if (len(data), sha256(data).hexdigest()) != expected[name]:
                raise ValueError
        except (ValueError, OSError):
            issues["changed"].append(name)
            row.update(cause="SOURCE_CHANGED", failure_ref=f"case-{n}")
            continue
        try:
            r = observe(workspace / "runs" / str(n), name, data)
            ref = f"receipts/{r.receipt_id}.json"
            raw = r.model_dump_json(indent=2).encode()
            with (report / ref).open("xb") as stream:
                stream.write(raw)
            checks = r.validation["checks"]
            row.update(
                observed_checks=checks,
                comparison=compare(label, checks),
                run_id=r.run_id,
                invoice_id=r.overview["invoice_id"],
                version=r.overview["version"],
                cutoff=r.cutoff,
                disposition=r.overview["disposition"],
                reason_codes=r.overview["reason_codes"],
                critique=r.review["critique"],
                receipt_id=r.receipt_id,
                workspace_id=r.workspace_id,
                approval_status=r.approval["state"],
                payment_status=r.payment["state"],
                receipt_ref=ref,
                receipt_sha256=sha256(raw).hexdigest(),
            )
            if row["critique"] == "NOT_REACHED":
                row["critique_cause"] = r.review["reason"]
            if not r.run_id or row["comparison"] == "NOT_REACHED":
                row.update(
                    comparison="NOT_REACHED",
                    cause=r.overview["reason_codes"] or ["NO_LINE_CHECK"],
                )
            elif (
                r.overview["owner"] == "IT"
                or r.overview["business_number"] != fixture["business_number"]
            ):
                row.update(comparison="FAIL", cause="TECHNICAL_OR_IDENTITY")
            read_receipt(report, row)
        except Exception:
            row.update(comparison="FAIL", cause="EXECUTION_FAILURE", failure_ref=f"case-{n}")
    for name in issues["unexpected"]:
        rows.append(
            dict(
                path=name,
                variant="unverified",
                mode="offline",
                comparison="NOT_REACHED",
                cause="SOURCE_UNATTESTED",
                failure_ref="source_discrepancies.unexpected",
                observed_checks=[],
            )
        )
    index["passed"] = not any(issues.values()) and all(
        r["comparison"] in ("PASS", "UNSPECIFIED") for r in rows
    )
    temp = report / "index.tmp"
    with temp.open("x") as stream:
        json.dump(index, stream, indent=2)
    temp.rename(report / "index.json")
    return index
