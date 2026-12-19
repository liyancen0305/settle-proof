import argparse
import json
import sys
from pathlib import Path
from uuid import uuid4

from acme.application.bootstrap import Mode, Profile, Settings, SystemClock

SCENARIOS = ("correction", "payment-recovery", "vp-rejection", "forged-approval")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "Invalid command or configuration. See --help.\n")


def parse_args(argv=None):
    parser = Parser(
        description="Acme Payables • Offline by default. Workflow unavailable in S01.",
        allow_abbrev=False,
    )
    selectors = parser.add_mutually_exclusive_group(required=True)
    selectors.add_argument("--invoice_path", type=Path)
    selectors.add_argument("--scenario", choices=SCENARIOS)
    selectors.add_argument("--resume", metavar="INVOICE_ID")
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--mode", choices=list(Mode), type=Mode, default=Mode.OFFLINE)
    parser.add_argument("--isolated-eval", action="store_true")
    args = list(sys.argv[1:] if argv is None else argv)
    keys = [a.partition("=")[0] for a in args if a.startswith("--")]
    if len(keys) != len(set(keys)) or any(a.endswith("=") or not a.strip() for a in args):
        parser.error("invalid option")
    parsed = parser.parse_args(args)
    if parsed.isolated_eval and not parsed.invoice_path:
        parser.error("evaluation requires intake")
    if parsed.scenario and parsed.mode != Mode.OFFLINE:
        parser.error("scenarios are offline")
    if parsed.invoice_path and not parsed.invoice_path.is_file():
        parser.exit(
            2, "Invoice unavailable. Check --invoice_path and verify sample coverage.\n"
        )
    profile = (
        Profile.SCENARIO
        if parsed.scenario
        else Profile.EVALUATION
        if parsed.isolated_eval
        else Profile.DEMO
    )
    return parsed, Settings(profile, parsed.mode, parsed.workspace)


def main(argv=None):
    _, settings = parse_args(argv)
    print(
        json.dumps(
            dict(
                timestamp=SystemClock().now().isoformat(),
                event="result",
                mode=settings.mode,
                correlation_id=str(uuid4()),
                code="UNSUPPORTED_STAGE",
                retryable=False,
                next_action="Use tools/import_samples.py --verify-only for sample coverage.",
            )
        )
    )
    print("Unsupported stage. Invoice workflows are unavailable in S01.", file=sys.stderr)
    return 2
