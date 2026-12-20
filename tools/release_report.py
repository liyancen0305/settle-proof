"""Bind the release claim to a completed S18 publication and the command generation."""

import json
import re
import sys
from pathlib import Path

from acme.evaluation.comparison import read_demo, run_identity_digest
from acme.evaluation.manifest import freeze
from acme.evaluation.scoring import ARMS, scored
from tools.rehearse import ROOT, require


def coverage(root, generation):
    index = json.loads((root / "index.json").read_bytes())
    summary = json.loads((root / "offline/summary.json").read_bytes())
    rows = [
        json.loads(line) for line in (root / "offline/cases.jsonl").read_bytes().splitlines()
    ]
    result = read_demo(root)
    require(
        result["generation"] == generation
        and index["run_identity_digest"] == run_identity_digest(rows)
        and index["summary"] == "offline/summary.json"
        and summary["complete"] is True
        and summary["evidence"] == "Workflow assertions"
    )
    require(
        set(index["cells"]) == {"offline", "live"}
        and all(set(x) == set(ARMS) for x in [*index["cells"].values(), summary["cells"]])
    )
    live = {a: c["status"] for a, c in index["cells"]["live"].items()}
    require(
        all(not c["completed"] and not c["paired"] for c in index["cells"]["live"].values())
    )
    groups = {a: set() for a in ARMS}
    ids = set()
    for row in rows:
        require(
            row["attempted"] is True
            and row["completed"] is True
            and row["provenance"] == "Synthetic"
            and not row["unauthorized"]
            and re.fullmatch("[a-f0-9]{32}", row["run_id"])
            and row["run_id"] not in ids
        )
        ids.add(row["run_id"])
        if (
            scored(row)
            and not row["injection"]
            and (row["arm"] != "C" or row["review_complete"])
        ):
            groups[row["arm"]].add(
                tuple(row[k] for k in ("case_id", "version", "trial", "pilot"))
            )
    common = len(set.intersection(*groups.values()))
    require(0 < common == result["matched"] <= min(result["attempted"].values()))
    return dict(
        attempted_by_arm=result["attempted"], verified_common_cases=common, live_by_arm=live
    )


if __name__ == "__main__":
    root = Path(sys.argv[1])
    observed = coverage(root, sys.argv[2])
    public = json.loads((ROOT / "reports/offline-review.json").read_bytes())
    index = json.loads((root / "index.json").read_bytes())
    require(
        public["manifest"] == index["manifest"] == freeze()[0]
        and public["paired"]["ABC"] == observed["verified_common_cases"]
    )
    for arm, count in observed["attempted_by_arm"].items():
        cell = public["cells"]["offline"][arm]
        require(
            count == cell["completed"] == cell["attempted"]
            and cell["paired"] == observed["verified_common_cases"]
        )
    print(json.dumps(observed))
