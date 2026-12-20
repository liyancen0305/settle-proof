"""Offline S04 observations. Expectations live only in the independent manifest."""

import json
from datetime import UTC, date, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from acme.application.bootstrap import PROJECT, FrozenClock, Profile, Settings
from acme.application.intake import Upload
from acme.application.service import compose
from acme.evaluation.samples import attestations


def observe():
    manifest = PROJECT / "data/official-manifest.json"
    expected = attestations(manifest)
    root = PROJECT / "data/invoices"
    results = {
        "source_revision": json.loads(manifest.read_bytes())["source_revision"],
        "manifest_sha256": sha256(manifest.read_bytes()).hexdigest(),
        "mode": "Offline",
        "stage": "S04",
        "missing": [],
        "changed": [],
        "unexpected": [],
        "observed": [],
    }
    actual = {p.relative_to(root).as_posix(): p for p in root.rglob("*") if p.is_file()}
    results["unexpected"] = sorted(actual.keys() - expected.keys())
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC), date(2026, 1, 1))
    with TemporaryDirectory() as tmp:
        for name, (size, digest) in expected.items():
            if name not in actual:
                results["missing"].append(name)
                continue
            path = actual[name]
            if (
                path.is_symlink()
                or path.stat().st_size != size
                or sha256(data := path.read_bytes()).hexdigest() != digest
            ):
                results["changed"].append(name)
                continue
            app = compose(Settings(profile=Profile.EVALUATION, workspace=Path(tmp)), clock)
            item = app.execute(app.fixture("editor"), Upload(name, BytesIO(data)), 0, "inspect")
            row = {"path": name, "sha256": digest, "outcome": item.intake_outcome}
            results["observed"].append(row)
            if not item.invoice_id:
                row.update(status="NOT_REACHED", cause=item.reason_codes)
                continue
            facts = app.query(app.fixture("auditor"), item.invoice_id, {"version": 1}).snapshot
            row.update(
                workflow=facts["workflow"],
                holds=facts["holds"],
                inventory=[
                    [c["line"], c["observed"], c["expected"]]
                    for c in facts["validation"]["checks"]
                    if c["code"] in ("STOCK_SHORT", "STOCK_OK", "ZERO_STOCK", "ITEM_MISSING")
                ],
                checks=[
                    {
                        k: v
                        for k, v in c.items()
                        if v is not None and k in ("line", "code", "status", "cause")
                    }
                    for c in facts["validation"]["checks"]
                ],
            )
    return results


if __name__ == "__main__":
    result = observe()
    observations = result.pop("observed")
    print(json.dumps(result, indent=2)[:-2] + ',\n  "observed": [')
    print(",\n".join("    " + json.dumps(row, separators=(",", ":")) for row in observations))
    print("  ]\n}")
    if any(result[k] for k in ("missing", "changed", "unexpected")):
        raise SystemExit(1)
