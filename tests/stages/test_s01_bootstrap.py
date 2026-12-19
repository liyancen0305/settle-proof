import json
import re
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
from threading import Barrier

import pytest
from pytest_socket import SocketBlockedError

from acme.application.bootstrap import PROJECT, FrozenClock, Mode, Profile, Settings, bootstrap
from acme.entrypoints.cli import parse_args
from acme.evaluation.samples import attestations, import_samples, verify

MANIFEST = PROJECT / "data/official-manifest.json"
INPUTS = PROJECT / "data/invoices"


def command(tmp_path, *args):
    return subprocess.run(
        [sys.executable, "-B", *args],
        cwd=tmp_path,
        env={},
        text=True,
        capture_output=True,
        timeout=10,
    )


def test_t01_import_and_help(tmp_path):
    probe = f"""
import sys
sys.path.insert(0,{str(PROJECT)!r})
def deny(event,args):
    if event.startswith('socket.'):
        raise RuntimeError('network on import')
sys.addaudithook(deny)
import main, acme.application.bootstrap, acme.evaluation.samples
"""
    imported = command(tmp_path, "-c", probe)
    assert imported.returncode == 0 and not imported.stdout and not imported.stderr
    help_result = command(tmp_path, PROJECT / "main.py", "--help")
    assert help_result.returncode == 0
    assert all(
        arg in help_result.stdout
        for arg in (
            "--resume",
            "--invoice_path",
            "--scenario",
            "--workspace",
            "--isolated-eval",
            "--mode",
        )
    )
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "args",
    [
        ["--resume=i", "--scenario=correction"],
        ["--resume=i", "--isolated-eval"],
        ["--scenario=correction", "--mode=live"],
        ["--scenario=invalid"],
        ["--resume=i", "--api-key=never-echo"],
        ["--invoice_path=missing"],
        ["--resume=i", "--mode=live", "--mode=offline"],
    ],
    ids=[
        "two-actions",
        "eval-resume",
        "live-scenario",
        "unknown-scenario",
        "credential",
        "missing",
        "duplicate",
    ],
)
def test_t01_invalid(tmp_path, args):
    result = command(tmp_path, PROJECT / "main.py", "--workspace=store", *args)
    assert result.returncode == 2 and not result.stdout and result.stderr
    assert "never-echo" not in result.stderr
    assert not list(tmp_path.iterdir())


def test_t01_unsupported(tmp_path):
    result = command(tmp_path, PROJECT / "main.py", "--workspace=store", "--resume=i")
    assert result.returncode == 2
    event = json.loads(result.stdout)
    assert event["code"] == "UNSUPPORTED_STAGE" and event["mode"] == "offline"
    assert event["correlation_id"] and datetime.fromisoformat(event["timestamp"]).tzinfo == UTC
    assert not list(tmp_path.iterdir())


def test_t01_settings(tmp_path):
    args, settings = parse_args(
        [f"--invoice_path={INPUTS / 'invoice1.txt'}", "--isolated-eval"]
    )
    assert args.invoice_path.is_file() and settings.profile is Profile.EVALUATION
    assert settings.mode is Mode.OFFLINE
    clock = FrozenClock(datetime(2026, 1, 1, tzinfo=UTC), date(2025, 12, 31))
    demo = Settings(workspace=tmp_path / "demo")
    app = bootstrap(demo, clock)
    assert app.clock.now().date() != app.clock.today()
    assert app.root == demo.workspace and (app.root / "originals").is_dir()
    probe = app.root / "local"
    probe.write_bytes(b"preserve")
    assert (bootstrap(demo).root / "local").read_bytes() == b"preserve"
    with pytest.raises(ValueError):
        bootstrap(Settings(Profile.PILOT, workspace=app.root))
    with pytest.raises(ValueError):
        bootstrap(Settings(workspace=INPUTS / "forbidden"))
    assert not any(p.exists() for p in (app.app_db, app.inventory_db, app.bank_db))


def test_t01_concurrent_roots(tmp_path):
    start = Barrier(2)

    def create(_):
        start.wait(timeout=5)
        return bootstrap(Settings(Profile.EVALUATION, workspace=tmp_path)).root

    with ThreadPoolExecutor(2) as pool:
        a, b = pool.map(create, range(2))
    assert a != b and a.parent == b.parent == tmp_path
    (a / "private").touch()
    assert not (b / "private").exists()


def test_t01_floor():
    policy = Settings().policy
    assert [policy.amount_floor(c) for c in (1, 100000, 100001, 1000000, 1000001)] == [
        "L1",
        "L1",
        "L2",
        "L2",
        "L3",
    ]
    for invalid in (0, -1, True, 1.0, None):
        with pytest.raises(ValueError):
            policy.amount_floor(invalid)


def test_t01_network_guard():
    with pytest.raises(SocketBlockedError):
        socket.socket()
    pins = (PROJECT / "requirements.lock").read_text().splitlines()
    assert pins and all(re.fullmatch(r"[a-zA-Z0-9._-]+==[0-9a-zA-Z.+_-]+", pin) for pin in pins)


def test_t02_coverage(tmp_path):
    rows = json.loads(MANIFEST.read_bytes())["files"]
    assert {r["format"] for r in rows} == {"TXT", "JSON", "PDF", "CSV"}
    assert all(r["encoding"] and r["business_number"] for r in rows)
    assert sum(r["business_number"] == "INV-1004" for r in rows) >= 2
    expected = attestations(MANIFEST)
    assert "invoice1.txt" in verify(INPUTS, expected)
    dest = tmp_path / "copies"
    assert import_samples(INPUTS, dest, MANIFEST) == len(rows)
    case = dest / "invoice1.txt"
    stamp = case.stat().st_mtime_ns
    assert import_samples(INPUTS, dest, MANIFEST) == len(rows)
    assert case.stat().st_mtime_ns == stamp
    case.write_bytes(b"x" * case.stat().st_size)
    with pytest.raises(ValueError, match="changed: invoice1.txt"):
        import_samples(INPUTS, dest, MANIFEST)
    case.unlink()
    with pytest.raises(ValueError, match="missing: invoice1.txt"):
        verify(dest, expected)
    assert not case.exists()


def test_t02_paths(tmp_path):
    source = tmp_path / "source"
    folder = source / "nested"
    folder.mkdir(parents=True)
    file = folder / "case"
    file.write_bytes(b"abc")
    manifest = tmp_path / "samples.json"
    entry = dict(
        path="nested/case",
        size_bytes=3,
        sha256="ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
    )
    dest = tmp_path / "out"
    for rows in [
        [entry, entry],
        [dict(entry, path="../escape")],
        [dict(entry, path="/absolute")],
    ]:
        manifest.write_text(json.dumps(dict(files=rows)))
        with pytest.raises(ValueError, match="duplicate destination|unsafe sample path"):
            import_samples(source, dest, manifest)
        assert not dest.exists()
    manifest.write_text(json.dumps(dict(files=[entry])))
    assert import_samples(source, dest, manifest) == 1
    assert (dest / "nested/case").read_bytes() == b"abc"
    file.unlink()
    file.symlink_to(dest / "nested/case")
    with pytest.raises(ValueError, match="symlink"):
        import_samples(source, tmp_path / "new", manifest)
    assert not (tmp_path / "new").exists()


def test_t01_profiles(tmp_path):
    for profile in (Profile.DEMO, Profile.PILOT, Profile.SCENARIO, Profile.EVALUATION):
        config = Settings(profile, workspace=tmp_path / profile.value)
        app = bootstrap(config)
        assert app.root.is_relative_to(tmp_path / profile.value)
        with pytest.raises(ValueError, match="nested workspace"):
            bootstrap(Settings(workspace=app.root / "child"))
        if profile in (Profile.SCENARIO, Profile.EVALUATION):
            assert bootstrap(config).root != app.root


def test_t02_destination_symlink(tmp_path):
    destination = tmp_path / "alias"
    target = tmp_path / "empty"
    target.mkdir()
    destination.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        import_samples(INPUTS, destination, MANIFEST)
    assert not list(target.iterdir())


def test_t01_report_destination(tmp_path):
    from tools.check import prepare_report

    checkout = tmp_path / "checkout"
    for base in (checkout, tmp_path / "external"):
        report = base / "runner" / "nested" / "results.xml"
        prepare_report(report, checkout)
        assert report.parent.is_dir() and not report.exists()
        report.touch()
        prepare_report(report, checkout)
    source = checkout / "main.py"
    source.write_text("preserve")
    with pytest.raises(ValueError):
        prepare_report(source, checkout)
    assert source.read_text() == "preserve"
    inputs = checkout / "data/invoices"
    with pytest.raises(ValueError):
        prepare_report(inputs / "report.xml", checkout)
    assert not inputs.exists()
    alias = checkout / "alias.xml"
    alias.symlink_to(source)
    with pytest.raises(ValueError):
        prepare_report(alias, checkout)


def test_t01_runner_xml(tmp_path):
    from tools.check import prepare_report

    checkout = tmp_path / "copy"
    report = checkout / ".codex" / "output" / "suite.xml"
    prepare_report(report, checkout)
    assert report.parent.is_dir() and not report.exists()
    report.write_bytes(b"preserve")
    with pytest.raises(ValueError):
        prepare_report(report, checkout)
    assert report.read_bytes() == b"preserve"
    alias = checkout / "other"
    alias.symlink_to(report.parent, target_is_directory=True)
    with pytest.raises(ValueError):
        prepare_report(alias / "new.xml", checkout)
    for folder in (".git", ".venv", ".acme-wheels", ".aws", "data/invoices"):
        with pytest.raises(ValueError):
            prepare_report(checkout / folder / "suite.xml", checkout)
        assert not (checkout / folder).exists()


def test_t01_nested_host_report(tmp_path):
    from tools.check import prepare_report

    checkout = tmp_path / "synthetic"
    git = checkout / ".git"
    output = git / "runner-output"
    output.mkdir(parents=True)
    report = output / "attempt" / "results.xml"
    prepare_report(report, checkout)
    assert report.parent.is_dir() and not report.exists()
    report.write_bytes(b"private")
    with pytest.raises(ValueError):
        prepare_report(report, checkout)
    assert report.read_bytes() == b"private"
    for folder in ("refs", "hooks", "objects", "logs", "worktrees", "info"):
        protected = git / folder
        protected.mkdir()
        with pytest.raises(ValueError):
            prepare_report(protected / "new" / "report.xml", checkout)
        assert not list(protected.iterdir())
    for invalid in (git / "new" / "suite.xml", output / "config", git / "suite.xml"):
        with pytest.raises(ValueError):
            prepare_report(invalid, checkout)
        assert not invalid.exists()
