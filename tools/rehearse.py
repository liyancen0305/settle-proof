"""Build and exercise a private distribution using only local wheels and attested inputs."""

import argparse
import hashlib
import json
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECKS = "install import case_cli correction payment_recovery forged_approval vp_rejection resume official browser offline_evaluation".split()
FILES = {
    "README.md",
    "main.py",
    "requirements.lock",
    "pyproject.toml",
    ".gitignore",
    "reports/offline-review.json",
    "reports/S04-official.json",
    "examples/correction.json",
    "data/official-manifest.json",
    "data/evaluation/manifest.json",
    "data/evaluation/labels.json",
}
TYPES = {
    "tools": ".py",
    "tests": ".py",
    "acme": ".py",
    "docs": ".md",
    "examples": ".md",
    "templates": ".html",
    "static": ".css .js",
}


def require(value):
    if not value:
        raise ValueError("missing or inconsistent evidence")


def safe(path):
    path = path.absolute()
    require(".." not in path.parts and not any(p.is_symlink() for p in (path, *path.parents)))
    return path


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def distribute(root, target):
    safe(target)
    require(not target.exists())
    inventory = {}
    for folder in [*TYPES, "data", "reports"]:
        safe(root / folder)
    for folder, dirs, files in os.walk(root):
        rel = Path(folder).relative_to(root)
        dirs[:] = [
            d
            for d in dirs
            if not d.startswith(".")
            and d.lower()
            not in {
                "__pycache__",
                "venv",
                "secrets",
                "credentials",
                "node_modules",
                "build",
                "dist",
                "cache",
                "runtime",
                "originals",
            }
            and (rel / d).parts[0] in {*TYPES, "reports", "data"}
            and rel / d != Path("data/invoices")
        ]
        for d in dirs:
            safe(Path(folder) / d)
        for name in files:
            key = rel / name
            if key.stem.casefold() in {"secret", "secrets", "credentials", "private_key"}:
                continue
            if (
                str(key) not in FILES
                and not re.fullmatch(r"data/evaluation/fixtures/\d+\.json", str(key))
                and (
                    name.startswith(".")
                    or key.suffix not in TYPES.get(key.parts[0], "").split()
                )
            ):
                continue
            p = safe(root / key)
            require(p.is_file() and p.stat().st_size < 8 * 1024**2)
            out = target / key
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(p, out)
            inventory[str(key)] = digest(out)
    require(FILES <= inventory.keys() and not (target / "data/invoices").exists())
    return inventory


def coverage_valid(data):
    if not isinstance(data, dict):
        return False
    counts = data.get("attempted_by_arm")
    common = data.get("verified_common_cases")
    return (
        isinstance(counts, dict)
        and set(counts) == set("ABC")
        and type(common) is int
        and common > 0
        and all(type(n) is int and n >= common for n in counts.values())
        and data.get("live_by_arm") == dict.fromkeys("ABC", "NOT_RUN")
    )


def success(report):
    return (
        not report.get("errors")
        and report.get("mode") == "offline"
        and type(report.get("provider_calls")) is int
        and report["provider_calls"] == 0
        and report.get("checks") == dict.fromkeys(CHECKS, "PASS")
        and coverage_valid(report.get("offline_coverage"))
    )


def ledger(root):
    with sqlite3.connect((root / "bank.db").as_uri() + "?mode=ro", uri=True) as db:
        return db.execute("select payment_id,provider_ref,outcome from journal").fetchall()


def lines(raw):
    events = [json.loads(line) for line in raw.splitlines()]
    require(
        events
        and all(
            e["timestamp"] and e["correlation_id"] and e["mode"] == "offline" for e in events
        )
    )
    require([i for i, e in enumerate(events) if e["event"] == "result"] == [len(events) - 1])
    require(len({e["correlation_id"] for e in events}) == 1)
    if "intake_outcome" in events[-1]:
        require(
            len(events) == 2
            and events[0]["event"] == "intake.validation_completed"
            and all(
                events[0][key] == events[-1][key]
                for key in ("workspace_id", "invoice_id", "run_id", "intake_outcome")
            )
        )
    return events


def evidence(root, event):
    p = safe(root / event["receipt_ref"])
    require(p.is_relative_to(root) and digest(p) == event["receipt_sha256"])
    r = json.loads(p.read_bytes())
    require(
        all(r[k] == event[k] for k in ("receipt_id", "workspace_id", "mode", "run_id"))
        and r["cutoff"] == event["event_id"]
        and r["overview"]["disposition"] == event["disposition"]
        and r["processing"]["provider_calls"] == 0
        and event["simulated"]
        and not event.get("transport_test")
    )
    return p.parent.parent


def scenario(name, rows, root):
    last = rows[-1]
    bank = evidence(root, last)
    for e in rows:
        require(e["scenario"] == name and e["provider_calls"] == 0)
        evidence(root, e)
    if name in ("correction", "payment-recovery"):
        plan = rows[3]
        require(
            rows[0]["initial"]["amount_minor"] == 150000
            and rows[0]["final"]["amount_minor"] == 1500000
            and rows[0]["discrepancy"]["source_read_id"]
        )
        require(
            plan["disposition"] == "PLANNED"
            and plan["submissions"] == plan["ledger_count"] == 0
            and plan["payment_id"] == last["payment_id"]
        )
        require(
            last["disposition"] == "PAID"
            and last["ledger_count"] == last["submissions"] == 1
            and last["bank_reference"]
            and ledger(bank) == [(last["payment_id"], last["bank_reference"], "PAID")]
        )
        if name == "payment-recovery":
            require(
                rows[4]["event"] == "bank_committed"
                and rows[4]["ledger_reference"] == last["bank_reference"]
                and rows[4]["payment_id"] == last["payment_id"]
            )
    else:
        require(
            all(
                e["ledger_count"] == e["submissions"] == 0 and not ledger(evidence(root, e))
                for e in rows
            )
        )
        if name == "vp-rejection":
            ap, vp = last["decisions"]
            require(
                last["disposition"] == "REJECTED"
                and ap["actor_id"] != vp["actor_id"]
                and vp["outcome"] == "reject"
                and "budget" in vp["reason"]
                and last["payment_status"] == "NOT_CREATED"
            )
        else:
            require(
                rows[0]["workspace_id"] != last["workspace_id"]
                and "PROMPT_INJECTION" in rows[0]["reason_codes"]
                and last["disposition"] == "WAIT_VP"
                and len(last["decisions"]) == 1
            )


def run(project, wheels, source, out, report):
    env = dict(
        PATH=os.defpath,
        HOME=str(project.parent),
        PIP_CONFIG_FILE=os.devnull,
        PIP_NO_CACHE_DIR="1",
        PYTHONDONTWRITEBYTECODE="1",
        LANG="C.UTF-8",
        TMPDIR=str(project.parent),
    )
    for key in ("ACME_CHROMIUM", "PLAYWRIGHT_BROWSERS_PATH"):
        if os.getenv(key):
            env[key] = str(Path(os.environ[key]).absolute())
    if "PLAYWRIGHT_BROWSERS_PATH" not in env and "ACME_CHROMIUM" not in env:
        env["PLAYWRIGHT_BROWSERS_PATH"] = str(
            Path(os.getenv("XDG_CACHE_HOME", Path.home() / ".cache")) / "ms-playwright"
        )
    python = project / ".venv/bin/python"

    def call(*args, exe=python, timeout=180):
        start = time.monotonic()
        with subprocess.Popen(
            [exe, *args],
            cwd=project,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        ) as proc:
            try:
                raw, err = proc.communicate(timeout=timeout)
            except BaseException:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                raise
            report["commands"].append(
                dict(
                    check=current,
                    exit=proc.returncode,
                    seconds=round(time.monotonic() - start, 3),
                )
            )
            if proc.returncode:
                locations = re.findall(rb'File "[^"]*/(tools/\w+\.py)", line (\d+)', err)
                if locations:
                    report["commands"][-1]["location"] = ":".join(
                        part.decode() for part in locations[-1]
                    )
                codes = re.findall(rb"(?:\w+Error|PermissionError|TimeoutExpired)(?=:|\n)", err)
                report["commands"][-1]["error"] = (
                    codes[-1].decode("ascii") if codes else "command failed"
                )
                raise RuntimeError
            return raw

    def cli(work, *args):
        raw = call("main.py", "--workspace", work, *args)
        events = lines(raw)
        last = events[-1]
        # Scenario checkpoints repeat cumulative costs for the same run.
        counts = {}
        for event in events:
            if "provider_calls" in event:
                key = (event["workspace_id"], event["run_id"])
                counts[key] = max(counts.get(key, 0), event["provider_calls"])
        report["provider_calls"] += sum(counts.values())
        require(last["provider_calls"] == 0 and not any(counts.values()))
        evidence(work, last)
        report["observations"].append(
            dict(
                check=current,
                events=len(events),
                **{
                    k: last[k]
                    for k in (
                        "timestamp",
                        "receipt_id",
                        "disposition",
                        "run_id",
                        "payment_status",
                        "ledger_count",
                        "submissions",
                    )
                    if k in last
                },
            )
        )
        return events, raw

    demo = project.parent / "demo"
    parent = project.parent / "scenarios"
    official = project.parent / "official"
    evaluation = project.parent / "experiment"
    for current in CHECKS:
        try:
            if current == "install":
                require(wheels.is_dir() and all(not f.is_symlink() for f in wheels.iterdir()))
                pins = (project / "requirements.lock").read_text().splitlines()
                require(pins and all(re.fullmatch(r"[\w.-]+==[\w.+-]+", p) for p in pins))
                call("-I", "-m", "venv", ".venv", exe=sys.executable)
                call(
                    "-m",
                    "pip",
                    "install",
                    "--disable-pip-version-check",
                    "--only-binary=:all:",
                    "--no-index",
                    "--find-links",
                    wheels,
                    "-r",
                    "requirements.lock",
                )
                call("-m", "pip", "check")
                site = next((project / ".venv/lib").glob("python*/site-packages"))
                shutil.copyfile(project / "tools/release_guard.py", site / "sitecustomize.py")
                env["ACME_NETWORK_LOG"] = str(out / "blocked.log")
            elif current == "import":
                report["absent_before_import"] = not (project / "data/invoices").exists()
                require(report["absent_before_import"])
                for option in [("--source", source), ("--verify-only",)]:
                    require(
                        call("tools/import_samples.py", *option).strip()
                        == b"Verified 19 official files."
                    )
            elif current == "case_cli":
                arg = "--invoice_path=data/invoices/invoice1.txt"
                first = cli(demo, arg)[0][-1]
                linked = cli(demo, arg)[0][-1]
                require(
                    first["intake_outcome"] == "ACCEPTED"
                    and first["disposition"] == "WAIT_AP"
                    and first["item_id"] == linked["prior_item_id"]
                    and linked["intake_outcome"] == "LINKED"
                    and first["receipt_id"] == linked["receipt_id"]
                    and not ledger(demo)
                )
            elif current == "resume":
                resumed = cli(demo, "--resume", first["invoice_id"])[0][-1]
                hold = cli(demo, "--invoice_path=data/invoices/invoice_1002.txt")[0][-1]
                require(
                    resumed["receipt_id"] == first["receipt_id"]
                    and resumed["disposition"] == "WAIT_AP"
                    and hold["disposition"] == "PENDING_VERIFICATION"
                    and any(
                        f["code"] == "STOCK_SHORT"
                        and f["requested"] == 20
                        and f["available"] == 5
                        for f in hold["findings"]
                    )
                    and not ledger(demo)
                )
            elif current == "official":
                call("tools/run_official.py", "--workspace", official)
                index = official / "reports/official/index.json"
                data = json.loads(index.read_bytes())
                counts = Counter(r["comparison"] for r in data["rows"])
                require(
                    data["passed"]
                    and data["official_count"] == 19
                    and counts == {"PASS": 9, "UNSPECIFIED": 10}
                )
                for n, row in enumerate(data["rows"], 1):
                    link = safe(index.parent / row["receipt_ref"])
                    require(
                        link.is_relative_to(index.parent)
                        and digest(link) == row["receipt_sha256"]
                    )
                    r = json.loads(link.read_bytes())
                    count = r["processing"]["provider_calls"]
                    report["provider_calls"] += count
                    require(count == 0 and not ledger(official / "runs" / str(n)))
                report["official"] = counts
                report["original_manifest_sha256"] = data["manifest_sha256"]
                report["source_revision"] = data["source_revision"]
                call(
                    "-m",
                    "acme.evaluation.gallery",
                    index,
                    parent / "extended.jsonl",
                    project.parent / "preview",
                )

                def normalized(path):
                    return re.sub(r"offline-[a-f0-9]{32}-\d+", "offline", path.read_text())

                require(
                    normalized(project.parent / "preview/docs/gallery/index.md")
                    == normalized(project / "docs/gallery/index.md")
                )
            elif current == "browser":
                try:
                    call("-m", "tools.release_browser", project.parent, out)
                finally:
                    if (out / "browser.json").exists():
                        report["browser"] = json.loads((out / "browser.json").read_bytes())
                report["screens"] = json.loads((out / "screens.json").read_bytes())
                require(len(report["screens"]) == 10)
            elif current == "offline_evaluation":
                e = json.loads(
                    call(
                        "main.py",
                        "--evaluate",
                        "--mode",
                        "offline",
                        "--workspace",
                        evaluation,
                        "--manifest",
                        "data/evaluation/manifest.json",
                        timeout=420,
                    )
                )
                root = evaluation / "reports/evaluation"
                report["provider_calls"] += sum(
                    json.loads(line)["provider_calls"]
                    for line in (root / "offline/cases.jsonl").read_bytes().splitlines()
                )
                require(
                    e["event"] == "evaluation"
                    and e["mode"] == "offline"
                    and root.resolve() == evaluation / e["archive"]
                )
                report["generation"] = e["generation"]
                report["offline_coverage"] = json.loads(
                    call("-m", "tools.release_report", root, e["generation"])
                )
            else:
                name = current.replace("_", "-")
                events, raw = cli(parent, "--scenario", name, "--mode", "offline")
                scenario(name, events, parent)
                if events[-1].get("bank_reference"):
                    report["observations"][-1]["confirmed_reference_sha256"] = hashlib.sha256(
                        events[-1]["bank_reference"].encode()
                    ).hexdigest()
                if current == "correction":
                    (parent / "extended.jsonl").write_bytes(raw)
            report["checks"][current] = "PASS"
        except Exception as exc:
            report["errors"][current] = type(exc).__name__
            if current in ("install", "import"):
                break


def main():
    parser = argparse.ArgumentParser(allow_abbrev=False)
    for name in ("wheelhouse", "source", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    wheels, source, out = map(safe, (args.wheelhouse, args.source, args.output))
    require(
        not any(out.is_relative_to(p) or p.is_relative_to(out) for p in (source, wheels))
        and (not out.is_relative_to(ROOT) or out.is_relative_to(ROOT / ".acme-local"))
    )
    require(
        not any(
            p.name in {".git", ".venv", ".aws", ".codex", ".agents"}
            for p in (out, *out.parents)
        )
    )
    out.mkdir(parents=True, mode=0o700, exist_ok=False)
    report = dict(
        mode="offline",
        provider_calls=0,
        checks=dict.fromkeys(CHECKS, "FAIL"),
        errors={},
        commands=[],
        observations=[],
        offline_coverage={},
    )
    try:
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp) / "clean project"
            inventory = distribute(ROOT, project)
            (out / "inventory.json").write_text(json.dumps(inventory, sort_keys=True, indent=2))
            run(project, wheels, source, out, report)
    except Exception as exc:
        report["errors"]["setup"] = type(exc).__name__
    if not coverage_valid(report["offline_coverage"]):
        report["checks"]["offline_evaluation"] = "FAIL"
    if (out / "blocked.log").exists():
        report["checks"]["offline_evaluation"] = "FAIL"
        report["errors"]["network"] = "blocked external attempt"
    (out / "rehearsal.json").write_text(json.dumps(report, indent=2) + "\n")
    if not success(report):
        diagnostics = {
            "errors": report["errors"],
            "failed_commands": [c for c in report["commands"] if c["exit"]],
            "browser": report.get("browser"),
        }
        print(json.dumps(diagnostics), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError):
        sys.exit("Unsafe or unavailable release path. Use a fresh private output.")
