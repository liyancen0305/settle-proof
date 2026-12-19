"""Require one real call per collected node, including supporting tests."""

import json
import os
import sys
from collections import Counter
from pathlib import Path

import pytest

calls = Counter()
failures = set()
skips = set()
invalid = False


def pytest_runtest_logreport(report):
    global invalid
    if report.when == "call":
        calls[report.nodeid] += 1
    if report.failed:
        failures.add(report.nodeid)
    if report.skipped:
        skips.add(report.nodeid)
    if hasattr(report, "wasxfail") or report.outcome not in {"passed", "failed", "skipped"}:
        invalid = True


def pytest_sessionfinish(session, exitstatus):
    nodes = Counter(item.nodeid for item in session.items)
    counts = dict(
        collected=session.testscollected,
        executed=calls.total(),
        failed=len(failures),
        skipped=len(skips),
    )
    Path(os.environ["ACME_GATE_COUNTS"]).write_text(json.dumps(counts))
    if not exitstatus and (
        invalid
        or skips
        or failures
        or calls != nodes
        or set(nodes.values()) != {1}
        or any(item.get_closest_marker("xfail") for item in session.items)
    ):
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


def pytest_configure(config):
    # Include collection and DNS, outside pytest-socket's per-test protection.
    def deny_network(event, args):
        if event in {
            "socket.connect",
            "socket.sendto",
            "socket.sendmsg",
            "socket.getaddrinfo",
            "socket.gethostbyname",
            "socket.gethostbyaddr",
            "socket.getnameinfo",
        }:
            raise PermissionError("Offline gate denies network access")

    sys.addaudithook(deny_network)
