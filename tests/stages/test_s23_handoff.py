"""Check the public reading path without invoking a provider or opening a demo."""

import json
import re
import shutil

import pytest

from acme.application.bootstrap import PROJECT
from acme.evaluation.manifest import freeze


def safe(text):
    assert not re.search(
        r"https?://(?!127\.0\.0\.1:8311/|github\.com/galatiq-ai/galatiq-case-invoices\))|"
        r"/(?:home|Users|tmp)/|file://|bearer\s+|sk-[\w-]{16,}|"
        r"XAI_API_KEY\s*=|raw_request|prompt_text|provider_ref|routing.number|account.number|"
        r"guaranteed savings|production.ready|proven ROI",
        text,
        re.I,
    ), "private or unsupported content"


def gallery(root):
    doc = (root / "docs/verification.md").read_text()
    folder = root / "docs/gallery"
    table = (folder / "index.md").read_text().split("## Official", 1)[1]
    assert (
        table.replace("](", "](gallery/")
        == doc.split("## Official", 1)[1].split("<!-- End Acme gallery -->")[0]
    ), "receipt reference"
    links = re.findall(r"\| \[([^]]+)\]\(([^)]+)\)", table)
    assert len(links) == len(set(path for _, path in links)) == 21
    assert table.count("| PASS |") == 11 and table.count("| UNSPECIFIED |") == 10
    for n, (label, path) in enumerate(links, 1):
        key = f"case-{n:02}-original" if n <= 19 else "synthetic-correction"
        match = re.fullmatch(key + r"-offline-([a-f0-9]{32})-(\d+)\.md", path)
        assert match
        run, event = match.groups()
        page = (folder / path).read_text()
        assert page.startswith("# Decision Receipt · " + label + "\n")
        assert f"Run `{run}`" in page and f"Event {event}\n" in page
        assert "0 provider calls" in page
        if n == 20:
            assert "[missing-zero]: gallery/" + path in doc
            assert all(
                x in page
                for x in (
                    "$1,500.00",
                    "$15,000.00",
                    "source read",
                    "AP approve then VP approve",
                    "Attempts 0",
                )
            )
        if n == 21:
            assert "PAID" in page and "Attempts 1" in page
    for file in folder.glob("*.md"):
        safe(file.read_text())
        assert "://" not in file.read_text()


def test_f77_identities():
    gallery(PROJECT)


@pytest.mark.parametrize("attack", ["reference", "url"], ids=["wrong-receipt", "private-url"])
def test_f77_corruption(tmp_path, attack):
    shutil.copytree(PROJECT / "docs/gallery", tmp_path / "docs/gallery")
    doc = tmp_path / "docs/verification.md"
    shutil.copyfile(PROJECT / "docs/verification.md", doc)
    if attack == "reference":
        doc.write_text(doc.read_text().replace("](gallery/case-01-", "](gallery/case-02-", 1))
        reason = "receipt reference"
    else:
        page = next((tmp_path / "docs/gallery").glob("case-01*"))
        page.write_text(page.read_text() + "\nhttps://private.invalid/hidden")
        reason = "private or unsupported"
    with pytest.raises(AssertionError, match=reason):
        gallery(tmp_path)


def test_f78_reading_path():
    for name in (
        "README.md",
        "docs/verification.md",
        "docs/evaluation-criteria.md",
        "docs/client-brief.md",
        "docs/evaluation.md",
        "docs/video-plan.md",
        "docs/it-runbook.md",
    ):
        file = PROJECT / name
        body = file.read_text()
        if name == "README.md":
            assert re.findall(r"^#{1,2} (.+)$", body, re.M) == [
                "SettleProof",
                "Quick Start",
                "How It Works",
                "Key Design Decisions",
                "Evaluation & Results",
                "Documentation",
                "Why I Built It This Way",
            ]
            for target in (
                "docs/gallery/index.md#extended",
                "docs/evaluation-criteria.md",
                "docs/assets/settleproof-workflow.svg",
                "docs/verification.md#offline-setup",
            ):
                assert f"]({target})" in body
            command = "git clone https://github.com/liyancen0305/settle-proof.git\ncd settle-proof\n./start.sh"
            assert body.count(command) == 1
            safe(body.replace(command, ""))
        else:
            safe(body)
        for link in re.findall(r"\]\(([^)]+)\)", body):
            if "://" in link:
                continue
            path, _, anchor = link.partition("#")
            dest = (file.parent / path).resolve() if path else file
            assert dest.is_relative_to(PROJECT) and dest.is_file(), link
            if anchor:
                headings = re.findall(r"^#+ (.+)$", dest.read_text(), re.M)
                assert anchor in {
                    re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings
                }, link


def test_f71_review_counts():
    body = (PROJECT / "docs/evaluation.md").read_text()
    evidence = (PROJECT / "reports/offline-review.json").read_text()
    safe(evidence)
    report = json.loads(evidence)
    digest, _, cases, _ = freeze()
    assert report["manifest"] == digest and digest in body and report["generation"] in body
    assert len(cases) == 24 and report["paired"] == dict(AB=3, BC=3, ABC=3)
    assert report["within_c"]["unassisted"]["right_right"] == 3
    assert report["within_c"]["synthetic_probes"]["wrong_right"] == 1
    for mode in ("offline", "live"):
        for arm in "ABC":
            c = report["cells"][mode][arm]
            assert c["status"] == ("NOT_RUN" if mode == "live" else "COMPLETE")
            fields = "eligible attempted completed failed missing unscored paired".split()
            values = [c[k] for k in fields]
            assert values == (
                [24, 0, 0, 0, 24, 24, 0] if mode == "live" else [24, 24, 24, 0, 0, 20, 3]
            )
            row = [mode.title(), arm, c["status"], *map(str, values)]
            assert "| " + " | ".join(row) + " |" in body
    for disclosure in (
        "Case Provided",
        "Estimated",
        "Measured",
        "Synthetic",
        "Assumption",
        "N/A",
        "BUDGET_HOLD",
        "unpaired",
        "0/3",
    ):
        assert disclosure in body
