import argparse
import json
import sqlite3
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
        description="Acme Payables • Offline by default. Local invoice intake.",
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
    args, settings = parse_args(argv)
    if args.scenario == "correction":
        from acme.evaluation.correction import demonstration

        try:
            for event in demonstration(settings.workspace):
                print(json.dumps(event))
                if event["event"] == "result":
                    return 3 if event["owner"] == "IT" else 0
        except (ValueError, OSError, sqlite3.Error):
            print("Correction scenario unavailable.", file=sys.stderr)
        return 3
    if args.invoice_path and settings.mode == Mode.OFFLINE:
        from acme.application.intake import ItemResult, Upload
        from acme.application.service import compose

        try:
            service = compose(settings)
            with args.invoice_path.open("rb") as source:
                result = service.execute(
                    service.fixture("editor"),
                    Upload(args.invoice_path.name, source),
                    0,
                    uuid4().hex,
                )
            if isinstance(result, ItemResult):
                facts = result.model_dump(mode="json", exclude={"signals"})
                facts.update(workspace_id=service.workspace_id, provider_calls=0)
                print(json.dumps(dict(event="intake.validation_completed", **facts)))
                print(json.dumps(dict(event="result", **facts)))
                return 0
        except (ValueError, OSError, sqlite3.Error):
            pass
        print("Intake unavailable. Check workspace and input.", file=sys.stderr)
        return 3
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
    print("Unsupported stage. Requested workflow unavailable.", file=sys.stderr)
    return 2
