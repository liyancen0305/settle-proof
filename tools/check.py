"""Cumulative offline acceptance gate."""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def selection(limit):
    stages = set()
    modules = set()
    paths = []
    for path in sorted((ROOT / "tests").rglob("*.py")):
        if not (path.name.startswith("test_") or path.name.endswith("_test.py")):
            continue
        rel = path.relative_to(ROOT)
        if rel.parent == Path("tests/stages"):
            match = re.fullmatch(r"test_s(\d{2})_.+", path.stem)
            if not match:
                raise ValueError(f"invalid stage module {rel}")
            number = int(match[1])
            if number > limit:
                continue
            stages.add(number)
            modules.add(path.stem)
        paths.append(str(rel))
    if missing := set(range(1, limit + 1)) - stages:
        raise ValueError(f"missing stage modules {sorted(missing)}")
    return paths, modules


def check_report(report, counts, modules):
    root = ET.parse(report).getroot()
    suites = [s for s in root.iter("testsuite") if s.find("testsuite") is None]
    seen = set()
    total = 0
    for suite in suites:
        cases = suite.findall("testcase")
        if int(suite.attrib["tests"]) != len(cases) or any(
            int(suite.attrib[k]) != 0 for k in ("errors", "failures", "skipped")
        ):
            raise ValueError("invalid or unsuccessful suite")
        for case in cases:
            if (
                list(case.iter("failure"))
                or list(case.iter("error"))
                or list(case.iter("skipped"))
            ):
                raise ValueError("unsuccessful test")
            seen.update(case.attrib["classname"].split("."))
        total += len(cases)
    if (
        not total
        or total != counts["collected"]
        or total != counts["executed"]
        or modules - seen
    ):
        raise ValueError(f"incomplete coverage, absent modules {sorted(modules - seen)}")


def prepare_report(report: Path, root: Path):
    """A runner may keep its disposable output directory inside the checkout."""
    target = report.resolve()
    if report.is_symlink() or target != report.absolute():
        raise ValueError("unsafe report alias")
    for directory in (".venv", ".acme-wheels", ".aws", "data/invoices"):
        if target.is_relative_to(root / directory):
            raise ValueError(f"choose a report path outside {directory}")
    git = root / ".git"
    if target.is_relative_to(git):
        # Only the invoking host can provision a private output tree. Never
        # create a top-level Git entry or replace a previous private report.
        parts = target.relative_to(git).parts
        metadata = {
            "branches",
            "hooks",
            "info",
            "logs",
            "modules",
            "objects",
            "refs",
            "remotes",
            "rebase-apply",
            "rebase-merge",
            "rr-cache",
            "sequencer",
            "worktrees",
            "lfs",
            "lost-found",
        }
        if (
            len(parts) < 2
            or parts[0].casefold() in metadata
            or not (git / parts[0]).is_dir()
            or target.suffix != ".xml"
            or target.exists()
        ):
            raise ValueError("expected fresh XML in a host-provisioned output directory")
    # A host may reserve a fresh XML file in its own output tree. Never read
    # existing private output or follow an alias into that tree.
    if any(target.is_relative_to(root / d) for d in (".agents", ".codex")):
        if target != report.absolute() or target.suffix != ".xml" or target.exists():
            raise ValueError("runner output requires a fresh, direct XML path")
    if report.exists():
        if not report.is_file() or report.stat().st_nlink != 1:
            raise ValueError("unsafe report destination")
        if target.is_relative_to(root) and (
            target.suffix != ".xml"
            or (target.stat().st_size and ET.parse(target).getroot().tag != "testsuites")
        ):
            raise ValueError("refusing to overwrite project file")
    report.parent.mkdir(parents=True, exist_ok=True)


def run(args, tmp):
    tests, modules = selection(int(args.through[0]))
    env = {
        **os.environ,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTEST_ADDOPTS": "",
        "PYTEST_PLUGINS": "",
        "PYTHONPATH": "",
        "TMPDIR": str(tmp),
        "XDG_CACHE_HOME": str(tmp),
        "ACME_GATE_COUNTS": str(tmp / "counts.json"),
    }

    def invoke(command, timeout):
        return subprocess.run(
            [sys.executable, "-B", "-m", *command], env=env, cwd=ROOT, timeout=timeout
        ).returncode

    sources = [
        "main.py",
        *(
            d
            for d in (
                "acme",
                "tools",
                "tests",
                "scripts",
                "examples",
                "fixtures",
                "reports",
                "docs",
                "data",
                "assets",
                "static",
                "templates",
            )
            if (ROOT / d).is_dir()
        ),
    ]
    for action in [["check"], ["format", "--check"]]:
        if code := invoke(
            ["ruff", *action, "--no-cache", "--no-respect-gitignore", *sources], 60
        ):
            return code
    report = args.junit[0].absolute() if args.junit else tmp / "results.xml"
    prepare_report(report, ROOT)
    previous = report.stat() if report.exists() else None
    code = invoke(
        [
            "pytest",
            "-p",
            "pytest_timeout",
            "-p",
            "pytest_socket",
            "-p",
            "tools.gate_plugin",
            "--disable-socket",
            "--timeout=60",
            "--timeout-disable-debugger-detection",
            "-vv",
            "-s",
            "--rootdir",
            str(ROOT),
            "--junitxml",
            str(report),
            *tests,
        ],
        1200,
    )
    print(f"pytest return code={code}", flush=True)
    if not (tmp / "counts.json").exists():
        print("collected, executed, failed and skipped counts unavailable")
        return code or 1
    counts = json.loads((tmp / "counts.json").read_text())
    print(counts)
    if code:
        return code
    if report.stat() == previous:
        raise ValueError("stale report")
    check_report(report, counts, modules)
    return 0


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "--through", choices=[f"{i:02}" for i in range(1, 26)], required=True, action="append"
    )
    parser.add_argument("--junit", type=Path, action="append")
    args = parser.parse_args()
    if len(args.through) != 1 or len(args.junit or []) > 1:
        parser.error("repeated option")
    try:
        # Keep implicit output away from the source even with an in-tree TMPDIR.
        temp_base = Path(tempfile.gettempdir()).resolve()
        if temp_base.is_relative_to(ROOT):
            temp_base = Path("/tmp") if os.name == "posix" else ROOT / ".acme-local"
            temp_base.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=temp_base) as tmp:
            return run(args, Path(tmp))
    except (OSError, ValueError, KeyError, ET.ParseError, subprocess.TimeoutExpired) as exc:
        print(f"Gate failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
